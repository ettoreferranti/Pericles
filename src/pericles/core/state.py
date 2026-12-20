"""The complete, serialisable world state (ADR-0013, ADR-0014)."""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pericles.core.buildings import Building
from pericles.core.canonical import digest
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.mapgen import TileMap
from pericles.core.modifiers import Modifier
from pericles.core.nodes import Node

if TYPE_CHECKING:
    from pericles.core.contracts import Contract
    from pericles.core.laws import Law
    from pericles.core.lessons import Lesson
    from pericles.core.meetings import Meetings
    from pericles.core.offices import Office
    from pericles.core.penalties import Pending
    from pericles.core.permissions import Detention
    from pericles.core.promises import Promise


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _by_number(ident: str) -> tuple[int, str]:
    """`office-2` before `office-10`."""
    return (len(ident), ident)


def _no_meetings() -> Meetings:
    from pericles.core.meetings import Meetings

    return Meetings()


@dataclass
class Activity:
    """Work in progress: an action, recipe, research or construction (ADR-0014)."""

    kind: str
    ident: str
    target: str | None
    work: float
    done: float
    speed: float
    reserved: Inventory = field(default_factory=Inventory)
    qty: int = 0  # a `take`: how many items move on completion

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "ident": self.ident,
            "target": self.target,
            "work": self.work,
            "done": self.done,
            "speed": self.speed,
            "reserved": self.reserved.to_dict(),
            "qty": self.qty,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Activity:
        target = data["target"]
        return cls(
            str(data["kind"]),
            str(data["ident"]),
            None if target is None else str(target),
            float(data["work"]),
            float(data["done"]),
            float(data["speed"]),
            Inventory.from_dict(data["reserved"]),
            int(data.get("qty", 0)),
        )


@dataclass
class Watch:
    """A villager's standing watch: its mode, its target (a building, a villager or none)
    and the tick it ends (REQ-SOC-021). Watching is not an `Activity`."""

    mode: str
    target: str | None
    until_tick: int

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "target": self.target, "until_tick": self.until_tick}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Watch:
        return cls(str(data["mode"]), _optional_str(data["target"]), int(data["until_tick"]))


@dataclass
class Pregnancy:
    father: str
    due_tick: int

    def to_dict(self) -> dict[str, Any]:
        return {"father": self.father, "due_tick": self.due_tick}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Pregnancy:
        return cls(str(data["father"]), int(data["due_tick"]))


@dataclass(frozen=True)
class Proposal:
    """An open couple proposal to `target`, lapsing after `expires_tick` (ADR-0015 §6)."""

    target: str
    expires_tick: int

    def to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "expires_tick": self.expires_tick}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Proposal:
        return cls(str(data["target"]), int(data["expires_tick"]))


@dataclass(frozen=True)
class Deceased:
    """What the world remembers of a dead villager: lineage and the model they ran on."""

    id: str
    name: str
    sex: str | None
    born_tick: int
    died_tick: int
    cause: str
    parents: tuple[str, ...]
    model: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "sex": self.sex,
            "born_tick": self.born_tick,
            "died_tick": self.died_tick,
            "cause": self.cause,
            "parents": list(self.parents),
            "model": self.model,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Deceased:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            sex=_optional_str(data["sex"]),
            born_tick=int(data["born_tick"]),
            died_tick=int(data["died_tick"]),
            cause=str(data["cause"]),
            parents=tuple(str(p) for p in data["parents"]),
            model=_optional_str(data["model"]),
        )


@dataclass
class Villager:
    id: str
    name: str
    pos: Coord
    path: list[Coord] = field(default_factory=list)
    move_progress: float = 0.0
    inventory: Inventory = field(default_factory=Inventory)
    skills: dict[str, float] = field(default_factory=dict)
    knowledge: set[str] = field(default_factory=set)
    traits: tuple[str, ...] = ()
    activity: Activity | None = None
    sex: str | None = None
    born_tick: int = 0
    adult: bool = True
    needs: dict[str, float] = field(default_factory=dict)
    damage: float = 0.0
    home: str | None = None
    partner: str | None = None
    parents: tuple[str, ...] = ()
    pregnancy: Pregnancy | None = None
    last_birth_tick: int | None = None
    model: str | None = None
    witnessed: list[dict[str, Any]] = field(default_factory=list)
    memories: list[dict[str, Any]] = field(default_factory=list)
    watch: Watch | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "pos": list(self.pos),
            "path": [list(c) for c in self.path],
            "move_progress": self.move_progress,
            "inventory": self.inventory.to_dict(),
            "skills": dict(sorted(self.skills.items())),
            "knowledge": sorted(self.knowledge),
            "traits": list(self.traits),
            "activity": None if self.activity is None else self.activity.to_dict(),
            "sex": self.sex,
            "born_tick": self.born_tick,
            "adult": self.adult,
            "needs": dict(sorted(self.needs.items())),
            "damage": self.damage,
            "home": self.home,
            "partner": self.partner,
            "parents": list(self.parents),
            "pregnancy": None if self.pregnancy is None else self.pregnancy.to_dict(),
            "last_birth_tick": self.last_birth_tick,
            "model": self.model,
            "witnessed": [dict(record) for record in self.witnessed],
            "memories": [dict(record) for record in self.memories],
            "watch": None if self.watch is None else self.watch.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Villager:
        activity = data["activity"]
        pregnancy = data["pregnancy"]
        last_birth = data["last_birth_tick"]
        watch = data.get("watch")
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            pos=Coord(*data["pos"]),
            path=[Coord(*c) for c in data["path"]],
            move_progress=float(data["move_progress"]),
            inventory=Inventory.from_dict(data["inventory"]),
            skills={str(k): float(v) for k, v in data["skills"].items()},
            knowledge={str(k) for k in data["knowledge"]},
            traits=tuple(str(t) for t in data["traits"]),
            activity=None if activity is None else Activity.from_dict(activity),
            sex=_optional_str(data["sex"]),
            born_tick=int(data["born_tick"]),
            adult=bool(data["adult"]),
            needs={str(k): float(v) for k, v in data["needs"].items()},
            damage=float(data["damage"]),
            home=_optional_str(data["home"]),
            partner=_optional_str(data["partner"]),
            parents=tuple(str(p) for p in data["parents"]),
            pregnancy=None if pregnancy is None else Pregnancy.from_dict(pregnancy),
            last_birth_tick=None if last_birth is None else int(last_birth),
            model=_optional_str(data["model"]),
            witnessed=[dict(record) for record in data["witnessed"]],
            memories=[dict(record) for record in data["memories"]],
            watch=None if watch is None else Watch.from_dict(watch),
        )


def _rng_to_json(rng: random.Random) -> dict[str, Any]:
    version, internal, gauss = rng.getstate()
    return {"version": version, "internal": list(internal), "gauss": gauss}


def _rng_from_json(data: Mapping[str, Any]) -> random.Random:
    rng = random.Random()
    rng.setstate((data["version"], tuple(data["internal"]), data["gauss"]))
    return rng


@dataclass(frozen=True)
class Goal:
    """A communal goal a meeting set (REQ-SOC-006 AC3), visible to all."""

    id: str
    text: str
    meeting: str
    tick: int

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "text": self.text, "meeting": self.meeting, "tick": self.tick}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Goal:
        return cls(str(data["id"]), str(data["text"]), str(data["meeting"]), int(data["tick"]))


@dataclass
class WorldState:
    seed: int
    tick: int
    tilemap: TileMap
    villagers: dict[str, Villager]
    modifiers: tuple[Modifier, ...]
    rng: random.Random
    nodes: dict[str, Node] = field(default_factory=dict)
    buildings: dict[str, Building] = field(default_factory=dict)
    village_knowledge: set[str] = field(default_factory=set)
    next_building: int = 0
    dead: dict[str, Deceased] = field(default_factory=dict)
    proposals: dict[str, Proposal] = field(default_factory=dict)
    next_villager: int = 0
    promises: dict[str, Promise] = field(default_factory=dict)
    lessons: list[Lesson] = field(default_factory=list)
    # What each owner last saw in each of their stores (REQ-SOC-023): owner -> store -> item
    # counts, and the tick of that view; see `pericles.core.inspection`.
    store_seen: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    store_seen_at: dict[str, dict[str, int]] = field(default_factory=dict)
    # Laws (M3c): the laws in force, every superseded or repealed version, the tick each repealed
    # law was repealed, who knows which version (villager -> law id -> version), and the id counter.
    laws: dict[str, Law] = field(default_factory=dict)
    law_history: list[Law] = field(default_factory=list)
    law_repealed: dict[str, int] = field(default_factory=dict)
    law_knowledge: dict[str, dict[str, int]] = field(default_factory=dict)
    next_law: int = 0
    # The tick each villager last looked at the town-square board for laws (M3c)
    board_laws_since: dict[str, int] = field(default_factory=dict)
    # Violations of `on_detection` laws still awaiting a witness or a claim (M3c).
    pending_detection: list[Pending] = field(default_factory=list)
    # Meetings (M3c): the pending ones, each caller's last call and the day's call count.
    meetings: Meetings = field(default_factory=_no_meetings)
    # Offices (M3d): those in force, who knows which (villager -> office ids, in id order), and
    # the id counter. The board look in `board_laws_since` covers offices too.
    offices: dict[str, Office] = field(default_factory=dict)
    office_knowledge: dict[str, list[str]] = field(default_factory=dict)
    next_office: int = 0
    # Permissions (M3d): detentions by detainee; each office's `spend_communal` uses in the
    # current window (office -> item -> [tick, qty] pairs); and each villager's `law_violation`
    # ticks within `report_window_hours`, for the analyst's abuse-of-office flag only.
    detentions: dict[str, Detention] = field(default_factory=dict)
    spent: dict[str, dict[str, list[list[int]]]] = field(default_factory=dict)
    violation_ticks: dict[str, list[int]] = field(default_factory=dict)
    # Contracts (M3d): those in force, by id, and the id counter.
    contracts: dict[str, Contract] = field(default_factory=dict)
    next_contract: int = 0
    # Communal goals set by meetings (M3d), by id, and the id counter.
    goals: dict[str, Goal] = field(default_factory=dict)
    next_goal: int = 0
    # Taxes (M3f): the hundredths of an item a payer owes a tax law but has not yet paid, as
    # payer -> law id -> item -> hundredths. Written to the snapshot only when non-empty.
    tax_carry: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    # Quotas (M3f): a villager's takes under a quota law today, as villager -> law id ->
    # [day, qty]; a different day restarts at 0. Written to the snapshot only when non-empty.
    quota_taken: dict[str, dict[str, list[int]]] = field(default_factory=dict)

    @classmethod
    def new(
        cls,
        seed: int,
        tilemap: TileMap,
        villagers: Iterable[Villager] = (),
        nodes: Iterable[Node] = (),
    ) -> WorldState:
        by_id: dict[str, Villager] = {}
        for villager in sorted(villagers, key=lambda v: v.id):
            if villager.id in by_id:
                raise ValueError(f"duplicate villager id {villager.id!r}")
            by_id[villager.id] = villager
        nodes_by_id: dict[str, Node] = {}
        for node in nodes:
            if node.id in nodes_by_id:
                raise ValueError(f"duplicate node id {node.id!r}")
            nodes_by_id[node.id] = node
        return cls(
            seed=seed,
            tick=0,
            tilemap=tilemap,
            villagers=by_id,
            modifiers=(),
            rng=random.Random(f"pericles-world-{seed}"),
            nodes=nodes_by_id,
        )

    def to_dict(self) -> dict[str, Any]:
        data = self._core_dict()
        if self.tax_carry:
            data["tax_carry"] = {
                payer: {law: dict(sorted(items.items())) for law, items in sorted(by_law.items())}
                for payer, by_law in sorted(self.tax_carry.items())
            }
        if self.quota_taken:
            data["quota_taken"] = {
                villager: {law: list(tally) for law, tally in sorted(by_law.items())}
                for villager, by_law in sorted(self.quota_taken.items())
            }
        return data

    def _core_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "tick": self.tick,
            "tilemap": self.tilemap.to_dict(),
            "villagers": [self.villagers[k].to_dict() for k in sorted(self.villagers)],
            "modifiers": [m.to_dict() for m in self.modifiers],
            "rng": _rng_to_json(self.rng),
            "nodes": [self.nodes[k].to_dict() for k in sorted(self.nodes)],
            "buildings": [self.buildings[k].to_dict() for k in sorted(self.buildings)],
            "village_knowledge": sorted(self.village_knowledge),
            "next_building": self.next_building,
            "dead": [self.dead[k].to_dict() for k in sorted(self.dead)],
            "proposals": {k: self.proposals[k].to_dict() for k in sorted(self.proposals)},
            "next_villager": self.next_villager,
            "promises": [self.promises[k].to_dict() for k in sorted(self.promises)],
            "lessons": [lesson.to_dict() for lesson in self.lessons],
            "store_seen": {
                owner: {store: dict(sorted(items.items())) for store, items in sorted(seen.items())}
                for owner, seen in sorted(self.store_seen.items())
            },
            "store_seen_at": {
                owner: dict(sorted(ticks.items()))
                for owner, ticks in sorted(self.store_seen_at.items())
            },
            "laws": [self.laws[k].to_dict() for k in sorted(self.laws)],
            "law_history": [law.to_dict() for law in self.law_history],
            "law_repealed": dict(sorted(self.law_repealed.items())),
            "law_knowledge": {
                villager: dict(sorted(known.items()))
                for villager, known in sorted(self.law_knowledge.items())
            },
            "next_law": self.next_law,
            "board_laws_since": dict(sorted(self.board_laws_since.items())),
            "pending_detection": [p.to_dict() for p in self.pending_detection],
            "meetings": self.meetings.to_dict(),
            "offices": [self.offices[k].to_dict() for k in sorted(self.offices, key=_by_number)],
            "office_knowledge": {
                villager: list(known) for villager, known in sorted(self.office_knowledge.items())
            },
            "next_office": self.next_office,
            "detentions": {k: self.detentions[k].to_dict() for k in sorted(self.detentions)},
            "spent": {
                office: {item: [list(use) for use in uses] for item, uses in sorted(by.items())}
                for office, by in sorted(self.spent.items(), key=lambda kv: _by_number(kv[0]))
            },
            "violation_ticks": {
                villager: list(ticks) for villager, ticks in sorted(self.violation_ticks.items())
            },
            "contracts": [
                self.contracts[k].to_dict() for k in sorted(self.contracts, key=_by_number)
            ],
            "next_contract": self.next_contract,
            "goals": [self.goals[k].to_dict() for k in sorted(self.goals, key=_by_number)],
            "next_goal": self.next_goal,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WorldState:
        from pericles.core.contracts import Contract
        from pericles.core.laws import Law
        from pericles.core.lessons import Lesson
        from pericles.core.meetings import Meetings
        from pericles.core.offices import Office
        from pericles.core.penalties import Pending
        from pericles.core.permissions import Detention
        from pericles.core.promises import Promise

        villagers = [Villager.from_dict(v) for v in data["villagers"]]
        nodes = [Node.from_dict(n) for n in data["nodes"]]
        buildings = [Building.from_dict(b) for b in data["buildings"]]
        return cls(
            seed=int(data["seed"]),
            tick=int(data["tick"]),
            tilemap=TileMap.from_dict(data["tilemap"]),
            villagers={v.id: v for v in villagers},
            modifiers=tuple(Modifier.from_dict(m) for m in data["modifiers"]),
            rng=_rng_from_json(data["rng"]),
            nodes={n.id: n for n in nodes},
            buildings={b.id: b for b in buildings},
            village_knowledge={str(k) for k in data["village_knowledge"]},
            next_building=int(data["next_building"]),
            dead={d.id: d for d in (Deceased.from_dict(x) for x in data["dead"])},
            proposals={str(k): Proposal.from_dict(v) for k, v in data["proposals"].items()},
            next_villager=int(data["next_villager"]),
            promises={p.id: p for p in (Promise.from_dict(x) for x in data.get("promises", ()))},
            lessons=[Lesson.from_dict(x) for x in data.get("lessons", ())],
            store_seen={
                str(owner): {
                    str(store): {str(i): int(q) for i, q in items.items()}
                    for store, items in seen.items()
                }
                for owner, seen in data.get("store_seen", {}).items()
            },
            store_seen_at={
                str(owner): {str(store): int(tick) for store, tick in ticks.items()}
                for owner, ticks in data.get("store_seen_at", {}).items()
            },
            laws={law.id: law for law in (Law.from_dict(x) for x in data.get("laws", ()))},
            law_history=[Law.from_dict(x) for x in data.get("law_history", ())],
            law_repealed={str(k): int(v) for k, v in data.get("law_repealed", {}).items()},
            law_knowledge={
                str(villager): {str(law): int(v) for law, v in known.items()}
                for villager, known in data.get("law_knowledge", {}).items()
            },
            next_law=int(data.get("next_law", 0)),
            board_laws_since={str(v): int(t) for v, t in data.get("board_laws_since", {}).items()},
            pending_detection=[Pending.from_dict(x) for x in data.get("pending_detection", ())],
            meetings=Meetings.from_dict(data.get("meetings", {})),
            offices={o.id: o for o in (Office.from_dict(x) for x in data.get("offices", ()))},
            office_knowledge={
                str(villager): [str(o) for o in known]
                for villager, known in data.get("office_knowledge", {}).items()
            },
            next_office=int(data.get("next_office", 0)),
            detentions={
                str(k): Detention.from_dict(v) for k, v in data.get("detentions", {}).items()
            },
            spent={
                str(office): {
                    str(item): [[int(tick), int(qty)] for tick, qty in uses]
                    for item, uses in by.items()
                }
                for office, by in data.get("spent", {}).items()
            },
            violation_ticks={
                str(v): [int(t) for t in ticks]
                for v, ticks in data.get("violation_ticks", {}).items()
            },
            contracts={c.id: c for c in (Contract.from_dict(x) for x in data.get("contracts", ()))},
            next_contract=int(data.get("next_contract", 0)),
            goals={g.id: g for g in (Goal.from_dict(x) for x in data.get("goals", ()))},
            next_goal=int(data.get("next_goal", 0)),
            tax_carry={
                str(payer): {
                    str(law): {str(item): int(n) for item, n in items.items()}
                    for law, items in by_law.items()
                }
                for payer, by_law in data.get("tax_carry", {}).items()
            },
            quota_taken={
                str(villager): {str(law): [int(n) for n in tally] for law, tally in by_law.items()}
                for villager, by_law in data.get("quota_taken", {}).items()
            },
        )

    def digest(self) -> str:
        return digest(self.to_dict())
