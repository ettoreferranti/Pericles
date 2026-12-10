"""What a scripted mind may see: read-only queries over the world (ADR-0016 §2-§4)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar, cast

from pericles.agents.config import RELIEFS, AgentConfig, witness_range
from pericles.agents.memories import MemoryItem
from pericles.agents.social import ASSEMBLY_REPORT, Post, Social
from pericles.core import assembly
from pericles.core.buildings import (
    COMMUNAL,
    Building,
    building_tiles,
    footprint,
    may_use,
    near,
    remaining_cost,
)
from pericles.core.construction import blocked_tiles
from pericles.core.context import Context
from pericles.core.contracts import Contract, contract_order
from pericles.core.geometry import Coord
from pericles.core.intents import Intent, MoveTo
from pericles.core.laws import Law
from pericles.core.life import at_home, sleeping
from pericles.core.lifecycle import food_stock
from pericles.core.meetings import AgendaItem, Meeting
from pericles.core.nodes import Node
from pericles.core.offices import Office, Seat, office_order
from pericles.core.state import Goal, Villager, WorldState

PLACE = "place:"
T = TypeVar("T")
CONSTRUCT = "construct"


def beds_needed(villager: Villager) -> int:
    """Beds a villager takes when moving in: one, and one more for a child on the way."""
    return 1 + (1 if villager.pregnancy is not None else 0)


@dataclass(frozen=True)
class FamilyMember:
    """A partner or child in critical state: `needs` at or above the duress level (need ->
    level) and `health`, as the villager can tell."""

    relation: str
    villager: Villager
    needs: Mapping[str, float]
    health: float


@dataclass
class Memory:
    """What the controller remembers about one villager between ticks (ADR-0016 §2)."""

    target: str | None = None
    job: str | None = None
    idle_until: int = 0
    avoid: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "job": self.job,
            "idle_until": self.idle_until,
            "avoid": dict(sorted(self.avoid.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Memory:
        target, job = data["target"], data["job"]
        return cls(
            target=None if target is None else str(target),
            job=None if job is None else str(job),
            idle_until=int(data["idle_until"]),
            avoid={str(k): int(v) for k, v in data["avoid"].items()},
        )


@dataclass(frozen=True)
class Decision:
    intent: Intent
    target: str | None = None
    job: str | None = None
    template: str | None = None  # a rule-made plan's label, for its `plan_made` (not an LLM plan)


def _ring(cx: int, cy: int, r: int) -> Iterator[tuple[int, int]]:
    if r == 0:
        yield (cx, cy)
        return
    for dx in range(-r, r + 1):
        yield (cx + dx, cy - r)
        yield (cx + dx, cy + r)
    for dy in range(-r + 1, r):
        yield (cx - r, cy + dy)
        yield (cx + r, cy + dy)


Rings = tuple[tuple[tuple[int, int], ...], ...]


class NodeIndex:
    """Nodes bucketed by kind and grid cell; nodes never move (ADR-0016 §3)."""

    def __init__(self, nodes: Iterable[Node], cell: int) -> None:
        self.cell = cell
        self._rings: dict[tuple[str, int, int, int], Rings] = {}
        self._cells: dict[str, dict[tuple[int, int], list[Node]]] = {}
        for node in sorted(nodes, key=lambda n: n.id):
            bucket = self._cells.setdefault(node.kind, {})
            bucket.setdefault((node.pos.x // cell, node.pos.y // cell), []).append(node)

    def nearest(
        self, kind: str, origin: Coord, radius: int, accept: Callable[[Node], bool]
    ) -> Node | None:
        cells = self._cells.get(kind)
        if not cells:
            return None
        ox, oy = origin
        cx, cy = ox // self.cell, oy // self.cell
        best: Node | None = None
        # The best (distance, id) so far; `reach` is its distance (`radius` before any).
        # `accept` is pure, so it is asked only of nodes that could still win.
        best_key: tuple[int, str] | None = None
        reach = radius
        rings = self._occupied_rings(kind, cx, cy, radius // self.cell + 1 + 1)
        for ring, keys in enumerate(rings):
            if best_key is not None and (ring - 1) * self.cell >= reach:
                break
            for key in keys:
                for node in cells[key]:
                    pos = node.pos
                    distance = abs(ox - pos.x) + abs(oy - pos.y)  # origin.manhattan(pos)
                    if distance > reach:
                        continue
                    candidate = (distance, node.id)
                    if best_key is not None and candidate >= best_key:
                        continue
                    if accept(node):
                        best, best_key, reach = node, candidate, distance
        return best

    def _occupied_rings(self, kind: str, cx: int, cy: int, count: int) -> Rings:
        """For rings 0..count-1 around cell (cx, cy): the cells of `kind` holding nodes, in
        `_ring` order. Nodes never move, so this is kept per kind, cell and ring count."""
        key = (kind, cx, cy, count)
        rings = self._rings.get(key)
        if rings is None:
            cells = self._cells[kind]
            rings = tuple(
                tuple(c for c in _ring(cx, cy, ring) if c in cells) for ring in range(count)
            )
            self._rings[key] = rings
        return rings


Reach = frozenset[int] | None  # the regions a walker may enter; None for anywhere


class OriginCache:
    """Free site origins kept across ticks while the inputs `free_origin` reads are unchanged:
    the tilemap, the nodes, the buildings (id, kind, origin) and the village centre. The
    regions of the walkable field (`regions`) depend on fewer of them, so they are kept with
    the origins and worked out again only when the key changes."""

    def __init__(self) -> None:
        self.key: tuple[object, ...] | None = None
        self.origins: dict[tuple[str, Reach], Coord | None] = {}
        self.regions: list[int] | None = None

    def lookup(self, key: tuple[object, ...]) -> dict[tuple[str, Reach], Coord | None]:
        if key != self.key:
            self.key, self.origins, self.regions = key, {}, None
        return self.origins


def regions(walkable: Sequence[bool], width: int, height: int) -> list[int]:
    """A label per tile (`y * width + x`): walkable tiles joined by 4-neighbour steps share
    one, labelled 0, 1, ... in row order of their first tile; impassable tiles get -1."""
    labels = [-1] * (width * height)
    label = 0
    for first in range(width * height):
        if not walkable[first] or labels[first] >= 0:
            continue
        labels[first] = label
        stack = [first]
        while stack:
            tile = stack.pop()
            x = tile % width
            for nb in (
                tile - width if tile >= width else -1,
                tile + 1 if x + 1 < width else -1,
                tile + width if tile + width < width * height else -1,
                tile - 1 if x > 0 else -1,
            ):
                if nb >= 0 and walkable[nb] and labels[nb] < 0:
                    labels[nb] = label
                    stack.append(nb)
        label += 1
    return labels


class View:
    """Per-tick, read-only queries for minds; results are cached for the tick.

    The world does not change while minds decide, so world-only queries are cached on first
    use. Queries that read `memory` targets and jobs are not: minds update those as they go.
    """

    def __init__(
        self,
        ctx: Context,
        state: WorldState,
        config: AgentConfig,
        index: NodeIndex,
        memory: Mapping[str, Memory],
        origins: OriginCache | None = None,
        social: Social | None = None,
    ) -> None:
        self.social = social
        self.ctx = ctx
        self.state = state
        self.config = config
        self.index = index
        self.memory = memory
        items = ctx.registry.items
        self.foods = tuple(
            sorted(
                (i for i in items if items[i].nutrition > 0), key=lambda i: (-items[i].nutrition, i)
            )
        )
        needs = ctx.registry.needs
        self._relief: dict[str, tuple[str, ...]] = {}
        for need in sorted(needs):
            relief = needs[need].relief
            if relief is not None:
                self._relief[relief] = (*self._relief.get(relief, ()), need)
        self._blocked: frozenset[Coord] | None = None
        self._needed: Counter[str] | None = None
        self._stock: float | None = None
        self._stored: dict[tuple[str, ...], float] = {}
        self._origin_cache = origins if origins is not None else OriginCache()
        self._origins: dict[tuple[str, Reach], Coord | None] | None = None
        self._occupancy: dict[str, int] | None = None
        self._sites: tuple[Building, ...] | None = None
        self._storage: tuple[Building, ...] | None = None
        self._usable: dict[str, tuple[Building, ...]] = {}
        self._owners: tuple[tuple[Building, ...], frozenset[str], frozenset[str]] | None = None
        self._housing_shortfall: int | None = None
        self._storage_shortfall: float | None = None
        self._center: Coord | None = None
        self._food: dict[str, float] = {}
        self._food_demand: dict[str, float] = {}
        self._memo: dict[Hashable, object] = {}
        self._held: dict[str, Mapping[str, int]] = {}
        self._jobs: Counter[str] | None = None
        self._targets: Counter[tuple[str | None, str]] | None = None
        self._producing: dict[str, frozenset[str]] = {}
        self._houses: tuple[tuple[Building, int], ...] | None = None
        self._family: dict[tuple[str, ...], Building | None] = {}
        self._urgent = [
            (need, config.urgent_at[relief])
            for relief in RELIEFS
            for need in self._relief.get(relief, ())
        ]

    @property
    def tick(self) -> int:
        return self.state.tick

    def level(self, villager: Villager, relief: str) -> float:
        return max((villager.needs.get(n, 0.0) for n in self._relief.get(relief, ())), default=0.0)

    def urgent(self, villager: Villager) -> bool:
        """True if any relief's `level` is at or past its `urgent_at`. A relief no need
        uses has level 0, below every `urgent_at` (levels are positive, `AgentConfig`)."""
        needs = villager.needs
        for need, at in self._urgent:  # noqa: SIM110 - a loop beats a generator here
            if needs.get(need, 0.0) >= at:
                return True
        return False

    def avoided(self, villager: Villager, target: str) -> bool:
        memory = self.memory.get(villager.id)
        if memory is None or not memory.avoid:
            return False
        tick = self.state.tick
        return memory.avoid.get(target, tick) > tick

    def nearest_node(
        self, villager: Villager, kind: str, origin: Coord | None = None, radius: int | None = None
    ) -> Node | None:
        return self.index.nearest(
            kind,
            villager.pos if origin is None else origin,
            self.config.node_search_radius if radius is None else radius,
            lambda node: node.stock > 0 and not self.avoided(villager, node.id),
        )

    def _blocked_tiles(self) -> frozenset[Coord]:
        if self._blocked is None:
            self._blocked = blocked_tiles(self.ctx, self.state)
        return self._blocked

    def walkable(self, c: Coord) -> bool:
        tilemap = self.state.tilemap
        return (
            tilemap.in_bounds(c)
            and self.ctx.registry.terrains[tilemap.terrain_at(c)].walkable
            and c not in self._blocked_tiles()
        )

    def go(self, villager: Villager, tiles: Sequence[Coord]) -> MoveTo | None:
        """None if `tiles` are within reach; else a move to the nearest walkable tile by them."""
        if not tiles or near(villager.pos, tiles):
            return None
        candidates = {c for t in tiles for c in (t, *t.neighbours4()) if self.walkable(c)}
        if not candidates:
            return MoveTo(villager.id, tiles[0])
        return MoveTo(
            villager.id, min(candidates, key=lambda c: (villager.pos.manhattan(c), c.y, c.x))
        )

    def tiles(self, building: Building) -> list[Coord]:
        return building_tiles(building, self.ctx.registry)

    def board_for(self, villager: Villager) -> list[Post]:
        """The latest `board_visible_posts`, newest first, if `villager` spent a tick on the
        square within `board_recall_days`; else none (REQ-SOC-004 AC2)."""
        if self.social is None:
            return []
        visited = self.social.square_visits.get(villager.id)
        recall = self.config.board_recall_days * self.ctx.config.calendar.ticks_per_day
        if visited is None or self.state.tick - visited > recall:
            return []
        seen = [p for p in reversed(self.social.board) if p.tick <= visited]  # only what was there
        return seen[: self.config.board_visible_posts]

    def known_laws(self, villager: Villager) -> list[Law]:
        """The laws `villager` knows, each at the version they know (superseded and repealed
        versions come from the law history), by law id."""
        state = self.state
        found: list[Law] = []
        for law_id, version in sorted(
            state.law_knowledge.get(villager.id, {}).items(), key=lambda kv: (len(kv[0]), kv[0])
        ):
            versions = [*state.law_history, *state.laws.values()]
            law = next((x for x in versions if x.id == law_id and x.version == version), None)
            if law is not None:
                found.append(law)
        return found

    def meetings_for(self, villager: Villager) -> list[Meeting]:
        """The pending meetings that invite `villager`, soonest first."""
        pending = self.state.meetings.pending.values()
        return sorted(
            (m for m in pending if villager.id in m.invited), key=lambda m: (m.at_tick, m.id)
        )

    def known_offices(self, villager: Villager) -> list[Office]:
        """The offices in force that `villager` knows, by id."""
        offices = self.state.offices
        known = self.state.office_knowledge.get(villager.id, ())
        return [offices[o] for o in sorted(known, key=office_order) if o in offices]

    def own_seats(self, villager: Villager) -> list[tuple[Office, Seat]]:
        """The seats `villager` holds, with their offices, by office id."""
        offices = self.state.offices
        return [
            (offices[o], seat)
            for o in sorted(offices, key=office_order)
            for seat in offices[o].holders
            if seat.villager == villager.id
        ]

    def contracts_of(self, villager: Villager) -> list[Contract]:
        """The contracts `villager` is a party to, by id."""
        contracts = self.state.contracts
        return [
            contracts[c]
            for c in sorted(contracts, key=contract_order)
            if villager.id in contracts[c].parties
        ]

    def goals(self) -> list[Goal]:
        """The village goals, visible to all, by id."""
        goals = self.state.goals
        return [goals[g] for g in sorted(goals, key=lambda g: (len(g), g))]

    def next_assembly(self) -> int | None:
        """The start tick of the next assembly, or None when none is coming."""
        return assembly.next_tick(self.ctx, self.state)

    def queued_topic(self, villager: Villager) -> AgendaItem | None:
        """The topic `villager` queued for the next assembly, if any."""
        return next((i for i in self.state.meetings.queue if i.proposer == villager.id), None)

    def last_report(self, villager: Villager) -> MemoryItem | None:
        """The newest assembly report `villager` remembers hearing, if any: a memory made from an
        `assembly_report` event (its `kind`), never one whose text merely reads like one."""
        if self.social is None:
            return None
        heard = [m for m in self.social.memories.of(villager.id) if m.kind == ASSEMBLY_REPORT]
        return max(heard, key=lambda m: m.tick, default=None)

    def town_halls(self) -> tuple[str, ...]:
        """The ids of the complete town halls."""
        kind = self.ctx.config.town_hall_building
        return tuple(
            sorted(b.id for b in self.state.buildings.values() if b.kind == kind and b.complete)
        )

    def family_state(self, villager: Villager) -> list[FamilyMember]:
        """The partner and children of `villager` that they can tell are in critical state:
        seen within the perception radius or sharing their home, with a need at or above
        `duress_fraction` of its critical level, or hurt. Partner first, then children by id."""
        state, ctx = self.state, self.ctx
        kin = [state.villagers[p] for p in (villager.partner,) if p in state.villagers]
        kin += [c for _, c in sorted(state.villagers.items()) if villager.id in c.parents]
        shown = []
        for member in kin:
            seen = villager.pos.manhattan(member.pos) <= self.config.perception_radius
            if not (seen or (villager.home is not None and member.home == villager.home)):
                continue
            needs = {
                need_id: level
                for need_id, level in sorted(member.needs.items())
                if level >= ctx.config.duress_fraction * ctx.registry.needs[need_id].critical
            }
            if needs or member.damage > 0:
                relation = "partner" if member.id == villager.partner else "child"
                shown.append(
                    FamilyMember(relation, member, needs, ctx.config.max_health - member.damage)
                )
        return shown

    def watchers(self, villager: Villager) -> list[Villager]:
        """The awake adults who could see `villager`: within their witness range, by id."""
        return [
            other
            for _, other in sorted(self.state.villagers.items())
            if other.id != villager.id
            and other.adult
            and not sleeping(other)
            and other.pos.manhattan(villager.pos) <= witness_range(self.config, other)
        ]

    def home(self, villager: Villager) -> Building | None:
        home = self.state.buildings.get(villager.home) if villager.home is not None else None
        return home if home is not None and home.complete else None

    def occupants(self, building_id: str) -> int:
        """Residents plus their unborn children (`lifecycle.occupants`), counted once a tick."""
        if self._occupancy is None:
            table: dict[str, int] = {}
            for v in self.state.villagers.values():
                if v.home is not None:
                    table[v.home] = table.get(v.home, 0) + beds_needed(v)
            self._occupancy = table
        return self._occupancy.get(building_id, 0)

    def at_home(self, villager: Villager) -> bool:
        return at_home(self.ctx, self.state, villager)

    def _storehouses(self) -> tuple[Building, ...]:
        """Complete buildings with storage, by id."""
        if self._storage is None:
            registry = self.ctx.registry
            self._storage = tuple(
                sorted(
                    (
                        b
                        for b in self.state.buildings.values()
                        if b.complete and registry.buildings[b.kind].storage > 0
                    ),
                    key=lambda b: b.id,
                )
            )
        return self._storage

    def _usable_stores(self, villager: Villager) -> tuple[Building, ...]:
        """The stores `villager` may use (their household's, then the communal ones) and does
        not avoid, by id (avoidance is fixed while minds decide: only `Controller.observe`
        changes it)."""
        usable = self._usable.get(villager.id)
        if usable is None:
            memory = self.memory.get(villager.id)
            avoid = memory.avoid if memory is not None else {}
            tick = self.state.tick
            communal, owners, ids = self._store_owners()
            if (
                villager.id in owners
                or (villager.partner is not None and villager.partner in owners)
                or any(until > tick and target in ids for target, until in avoid.items())
            ):
                # the household's stores first, then the communal ones
                stores = self._storehouses()
                mine = (b for b in stores if b.ownership.kind != COMMUNAL)
                usable = tuple(
                    b
                    for b in (
                        *(b for b in mine if may_use(villager, b, self.state)),
                        *communal,
                    )
                    if avoid.get(b.id, tick) <= tick
                )
            else:  # no store of its own and none avoided: just the communal ones
                usable = communal
            self._usable[villager.id] = usable
        return usable

    def _store_owners(self) -> tuple[tuple[Building, ...], frozenset[str], frozenset[str]]:
        """Once a tick: the communal `_storehouses`, the owners of the others, and the ids of
        all of them."""
        if self._owners is None:
            stores = self._storehouses()
            self._owners = (
                tuple(b for b in stores if b.ownership.kind == COMMUNAL),
                frozenset(owner for b in stores for owner in b.ownership.owners),
                frozenset(b.id for b in stores),
            )
        return self._owners

    def ownership_for(self, kind: str) -> str:
        """The ownership a placed building of `kind` gets: houses follow `house_ownership`."""
        return self.config.house_ownership if kind == self.config.house_building else COMMUNAL

    def stores(self, villager: Villager) -> list[Building]:
        return sorted(
            self._usable_stores(villager),
            key=lambda b: (villager.pos.manhattan(b.origin), b.id),
        )

    def visible_stores(self, villager: Villager) -> list[tuple[Building, Mapping[str, int]]]:
        """Every complete store within `store_sight_radius` of `villager`, usable or not, with
        its contents, nearest first (then by id)."""
        radius = self.config.store_sight_radius
        near = [b for b in self._storehouses() if villager.pos.manhattan(b.origin) <= radius]
        near.sort(key=lambda b: (villager.pos.manhattan(b.origin), b.id))
        return [(b, self.held(b)) for b in near]

    def room(self, building: Building) -> int:
        capacity = self.ctx.registry.buildings[building.kind].storage
        return capacity - sum(building.storage.totals().values())

    def sites(self) -> tuple[Building, ...]:
        if self._sites is None:
            self._sites = tuple(
                self.state.buildings[b]
                for b in sorted(self.state.buildings)
                if not self.state.buildings[b].complete
            )
        return self._sites

    def needed(self) -> Counter[str]:
        if self._needed is None:
            self._needed = Counter()
            for site in self.sites():
                self._needed.update(remaining_cost(site, self.ctx.registry))
        return self._needed

    def population(self) -> int:
        return len(self.state.villagers)

    def food_stock(self) -> float:
        if self._stock is None:
            self._stock = food_stock(self.ctx, self.state)
        return self._stock

    def stored_food(self, villager: Villager) -> float:
        """Nutrition in the stores `villager` can fetch from (`stores`): complete buildings
        with storage it may use and does not avoid. Summed in id and item order."""
        known = self._food.get(villager.id)
        if known is not None:
            return known
        usable = self._usable_stores(villager)
        key = tuple(b.id for b in usable)
        if key not in self._stored:
            items = self.ctx.registry.items
            self._stored[key] = sum(
                items[item].nutrition * qty
                for building in usable
                for item, qty in sorted(self.held(building).items())
            )
        self._food[villager.id] = self._stored[key]
        return self._stored[key]

    def memo(self, key: Hashable, compute: Callable[[], T]) -> T:
        """`compute()` once a tick per `key`; the key must name everything it depends on."""
        if key not in self._memo:
            self._memo[key] = compute()
        return cast(T, self._memo[key])

    def food_demand(self, villager: Villager) -> float:
        """How much `villager` sees food wanted, 0..1: the shortfall of `stored_food` against
        `food_target`, as a share of the target (ADR-0016 §4, amended)."""
        known = self._food_demand.get(villager.id)
        if known is None:
            target = self.food_target()
            known = 0.0 if target <= 0 else max(0.0, target - self.stored_food(villager)) / target
            self._food_demand[villager.id] = known
        return known

    def held(self, building: Building) -> Mapping[str, int]:
        """`building.storage.totals()`, counted once a tick; a store without tools holds
        just its items, so they are read as they are. Read only, with `get(item, 0)`."""
        found = self._held.get(building.id)
        if found is None:
            storage = building.storage
            found = storage.items if not storage.tools else storage.totals()
            self._held[building.id] = found
        return found

    def food_target(self) -> float:
        return self.config.food_reserve_per_capita * self.population()

    def _job_counts(self) -> Counter[str]:
        """Living villagers per remembered job; kept current by `remember`."""
        if self._jobs is None:
            self._count_memory()
        assert self._jobs is not None
        return self._jobs

    def _target_counts(self) -> Counter[tuple[str | None, str]]:
        """Living villagers per remembered (job, target); kept current by `remember`."""
        if self._targets is None:
            self._count_memory()
        assert self._targets is not None
        return self._targets

    def _count_memory(self) -> None:
        villagers = self.state.villagers
        living = [m for vid, m in self.memory.items() if vid in villagers]
        self._jobs = Counter(m.job for m in living if m.job is not None)
        self._targets = Counter((m.job, m.target) for m in living if m.target is not None)

    def _producers(self, item: str) -> frozenset[str]:
        """The actions with `item` among their outputs."""
        found = self._producing.get(item)
        if found is None:
            actions = self.ctx.registry.actions
            found = frozenset(a for a in actions if item in actions[a].outputs)
            self._producing[item] = found
        return found

    def remember(self, vid: str, memory: Memory, target: str | None, job: str | None) -> None:
        """Record a decision's target and job in `memory` (minds' one write while deciding)."""
        if vid in self.state.villagers:
            if self._jobs is not None:
                if memory.job is not None:
                    self._jobs[memory.job] -= 1
                if job is not None:
                    self._jobs[job] += 1
            if self._targets is not None:
                if memory.target is not None:
                    self._targets[(memory.job, memory.target)] -= 1
                if target is not None:
                    self._targets[(job, target)] += 1
        memory.target, memory.job = target, job

    def _others(self, job: str | None, target: str, exclude: str) -> int:
        """Living villagers other than `exclude` remembering (job, target)."""
        total = self._target_counts()[(job, target)]
        mine = self.memory.get(exclude)
        if (
            mine is not None
            and (mine.job, mine.target) == (job, target)
            and exclude in self.state.villagers
        ):
            total -= 1
        return total

    def workers(self, item: str, exclude: str) -> int:
        """Living villagers other than `exclude` whose remembered job produces `item`."""
        producers = self._producers(item)
        counts = self._job_counts()
        total = sum(counts[job] for job in producers)
        mine = self.memory.get(exclude)
        if mine is not None and mine.job in producers and exclude in self.state.villagers:
            total -= 1
        return total

    def builders(self, site_id: str, exclude: str) -> int:
        return self._others(CONSTRUCT, site_id, exclude)

    def placing(self, kind: str, exclude: str) -> bool:
        """True if another living villager has claimed a site for `kind` (no job, as `build`
        decides a placement)."""
        claim = PLACE + kind
        return any(
            self._others(job, claim, exclude) > 0
            for job, target in self._target_counts()
            if target == claim
        )

    def house_for(self, villager: Villager) -> Building | None:
        """A complete house this villager may live in with room for it and does not avoid,
        the partner's first."""
        registry = self.ctx.registry
        buildings = self.state.buildings
        partner = self.state.villagers.get(villager.partner) if villager.partner else None
        incoming = beds_needed(villager)

        def fits(b: Building) -> bool:
            housing = registry.buildings[b.kind].housing
            allowed = b.ownership.owned_by(villager.id) or (
                partner is not None and b.ownership.owned_by(partner.id)
            )
            room = villager.home == b.id or self.occupants(b.id) + incoming <= housing
            return (
                b.complete and housing > 0 and allowed and room and not self.avoided(villager, b.id)
            )

        if partner is not None and partner.home in buildings and fits(buildings[partner.home]):
            return buildings[partner.home]
        options = sorted(
            (b for b in buildings.values() if fits(b)),
            key=lambda b: (villager.pos.manhattan(b.origin), b.id),
        )
        return options[0] if options else None

    def full(self, building: Building) -> bool:
        """True if every bed of `building` is taken."""
        housing = self.ctx.registry.buildings[building.kind].housing
        return self.occupants(building.id) >= housing

    def _pair_rank(self, a: Villager, b: Villager) -> Callable[[Building], tuple[int, str]]:
        """The same order for both partners: summed distance, then id."""
        return lambda h: (a.pos.manhattan(h.origin) + b.pos.manhattan(h.origin), h.id)

    def _fits_pair(self, building: Building, a: Villager, b: Villager) -> bool:
        """A complete house either partner may live in, with beds for both and one to spare,
        not counting the partners' own beds in it."""
        housing = self.ctx.registry.buildings[building.kind].housing
        allowed = building.ownership.owned_by(a.id) or building.ownership.owned_by(b.id)
        others = self.occupants(building.id) - sum(1 for v in (a, b) if v.home == building.id)
        room = others + beds_needed(a) + beds_needed(b) + 1 <= housing
        return building.complete and allowed and room

    def family_house(self, villager: Villager) -> Building | None:
        """For a couple without a roomy shared home: the other complete house nearest to both
        partners (summed distance, ties to the lower id) with beds for both and one to spare."""
        partner = self.state.villagers.get(villager.partner) if villager.partner else None
        if partner is None:
            return None
        pair = tuple(sorted((villager.id, partner.id)))
        if pair not in self._family:
            # Neither partner lives in the candidate, so `_fits_pair` reduces to free beds.
            homes = {villager.home, partner.home}
            beds = beds_needed(villager) + beds_needed(partner) + 1
            options = sorted(
                (
                    b
                    for b, free in self._free_beds()
                    if free >= beds
                    and b.id not in homes
                    and (b.ownership.owned_by(villager.id) or b.ownership.owned_by(partner.id))
                ),
                key=self._pair_rank(villager, partner),
            )
            self._family[pair] = options[0] if options else None
        return self._family[pair]

    def _free_beds(self) -> tuple[tuple[Building, int], ...]:
        """Complete buildings with beds, in building order, with their beds not taken."""
        if self._houses is None:
            registry = self.ctx.registry
            self._houses = tuple(
                (b, registry.buildings[b.kind].housing - self.occupants(b.id))
                for b in self.state.buildings.values()
                if b.complete and registry.buildings[b.kind].housing > 0
            )
        return self._houses

    def couple_house(self, villager: Villager) -> Building | None:
        """Where a housed couple should live; both partners compute the same house.

        Together in a home with a free bed: that home. Together in a full home: the family
        house, if any. Apart: whichever partner's home fits the pair (summed distance, then
        id), else the family house. None while the partner has no home or nothing fits.
        """
        partner = self.state.villagers.get(villager.partner) if villager.partner else None
        if partner is None or partner.home is None:
            return None
        home = self.home(villager)
        if villager.home == partner.home:
            if home is None or not self.full(home):
                return home
            return self.family_house(villager) or home
        buildings = self.state.buildings
        pair_homes = sorted(
            (
                buildings[h]
                for h in {villager.home, partner.home}
                if h in buildings and self._fits_pair(buildings[h], villager, partner)
            ),
            key=self._pair_rank(villager, partner),
        )
        return pair_homes[0] if pair_homes else self.family_house(villager)

    def _communal(self, attribute: str, *, complete: bool) -> int:
        registry = self.ctx.registry
        return sum(
            getattr(registry.buildings[b.kind], attribute)
            for b in self.state.buildings.values()
            if b.complete == complete and b.ownership.kind == COMMUNAL
        )

    def crowded_couples(self) -> int:
        """Couples who do not share a complete home with a free bed: no room for a child.

        Each couple counts once, by its bearing partner (ADR-0016 §4, amended).
        """
        villagers = self.state.villagers
        crowded = 0
        for villager in villagers.values():
            partner = villagers.get(villager.partner) if villager.partner is not None else None
            if partner is None or villager.sex != self.ctx.config.bearing_sex:
                continue
            home = self.home(villager)
            roomy = home is not None and partner.home == home.id and not self.full(home)
            crowded += 0 if roomy else 1
        return crowded

    def housing_shortfall(self) -> int:
        """Homeless villagers' beds, plus a bed per crowded couple, less free communal beds
        and beds under construction.

        Negative when the village has more beds, built or planned, than it needs.
        """
        if self._housing_shortfall is None:
            self._housing_shortfall = self._count_housing_shortfall()
        return self._housing_shortfall

    def _count_housing_shortfall(self) -> int:
        homeless = sum(
            beds_needed(v) for v in self.state.villagers.values() if self.home(v) is None
        )
        homeless += self.crowded_couples()
        registry = self.ctx.registry
        free = sum(
            registry.buildings[b.kind].housing - self.occupants(b.id)
            for b in self.state.buildings.values()
            if b.complete and b.ownership.kind == COMMUNAL and registry.buildings[b.kind].housing
        )
        building = self._communal("housing", complete=False)
        return homeless - free - building

    def storage_shortfall(self) -> float:
        if self._storage_shortfall is None:
            self._storage_shortfall = self._count_storage_shortfall()
        return self._storage_shortfall

    def _count_storage_shortfall(self) -> float:
        storage = self._communal("storage", complete=True) + self._communal(
            "storage", complete=False
        )
        return max(0.0, self.config.storage_per_capita * self.population() - storage)

    def center(self) -> Coord:
        if self._center is None:
            self._center = self._find_center()
        return self._center

    def _find_center(self) -> Coord:
        registry = self.ctx.registry
        stores = sorted(
            (
                b
                for b in self.state.buildings.values()
                if b.complete
                and b.ownership.kind == COMMUNAL
                and registry.buildings[b.kind].storage
            ),
            key=lambda b: b.id,
        )
        return stores[0].origin if stores else self.state.tilemap.start()

    def _origin_table(self) -> dict[tuple[str, Reach], Coord | None]:
        """This tick's entry in the `OriginCache`, looked up once a tick."""
        if self._origins is None:
            state = self.state
            buildings = tuple((b.id, b.kind, b.origin) for b in state.buildings.values())
            key = (state.tilemap, state.nodes, buildings, self.center())
            self._origins = self._origin_cache.lookup(key)
        return self._origins

    def _regions(self) -> list[int]:
        """`regions` of the walkable field, kept in the `OriginCache`."""
        self._origin_table()
        cache = self._origin_cache
        if cache.regions is None:
            tilemap = self.state.tilemap
            width = tilemap.width
            walkable = [
                self.walkable(Coord(i % width, i // width)) for i in range(width * tilemap.height)
            ]
            cache.regions = regions(walkable, width, tilemap.height)
        return cache.regions

    def reach(self, start: Coord) -> frozenset[int]:
        """The regions a walk from `start` may enter: its own and those beside it (a path
        may begin on an impassable tile)."""
        tilemap = self.state.tilemap
        labels = self._regions()
        return frozenset(
            labels[c.y * tilemap.width + c.x]
            for c in (start, *start.neighbours4())
            if tilemap.in_bounds(c) and labels[c.y * tilemap.width + c.x] >= 0
        )

    def free_origin(self, kind: str, start: Coord | None = None) -> Coord | None:
        """The clear footprint origin nearest the village centre, with `site_gap` around it;
        with `start`, only one a walk from `start` can reach."""
        origins = self._origin_table()
        reach = None if start is None else self.reach(start)
        if (kind, reach) in origins:
            return origins[(kind, reach)]
        labels: Sequence[int] = () if reach is None else self._regions()
        map_width = self.state.tilemap.width
        width, height = self.ctx.registry.buildings[kind].footprint
        gap = self.config.site_gap
        taken = {t for b in self.state.buildings.values() for t in self.tiles(b)}
        nodes = {n.pos for n in self.state.nodes.values()}
        centre = self.center()
        radius = self.config.site_search_radius
        candidates = sorted(
            (
                Coord(centre.x + dx, centre.y + dy)
                for dy in range(-radius, radius + 1)
                for dx in range(-radius, radius + 1)
            ),
            key=lambda c: (centre.manhattan(c), c.y, c.x),
        )
        found: Coord | None = None
        for origin in candidates:
            tiles = footprint(origin, (width, height))
            if not all(self.walkable(t) and t not in nodes for t in tiles):
                continue
            # A walkable footprint lies in one region: the origin's.
            if reach is not None and labels[origin.y * map_width + origin.x] not in reach:
                continue
            margin = footprint(
                Coord(origin.x - gap, origin.y - gap), (width + gap + gap, height + gap + gap)
            )
            if any(t in taken for t in margin):
                continue
            found = origin
            break
        origins[(kind, reach)] = found
        return found

    def guardian(self, child: Villager) -> Villager | None:
        for parent in sorted(child.parents):
            if parent in self.state.villagers:
                return self.state.villagers[parent]
        return None
