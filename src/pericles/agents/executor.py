"""Turns plan steps into engine intents, without LLM calls (REQ-AGT-004; ADR-0018 §3)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from pericles.agents import rules
from pericles.agents.config import ticks_for_hours
from pericles.agents.plan import AT_STORE, Step, talkable
from pericles.agents.view import CONSTRUCT, PLACE, Decision, View
from pericles.core.board import on_square, square_tiles
from pericles.core.buildings import Building, footprint, remaining_cost, storage_capacity
from pericles.core.geometry import Coord
from pericles.core.intents import (
    AcceptCouple,
    CallMeeting,
    Confiscate,
    Construct,
    Craft,
    Deliver,
    Deposit,
    Detain,
    Eat,
    Fine,
    Give,
    Inspect,
    Intent,
    Intervene,
    MoveTo,
    PlaceBuilding,
    Post,
    ProposeCouple,
    ProposeTopic,
    Release,
    Research,
    Resign,
    SetHome,
    Sleep,
    SpendCommunal,
    StartWatch,
    Take,
    TerminateContract,
    Wait,
)
from pericles.core.inventory import bundle_weight, capacity_for, fits
from pericles.core.life import MINUTES_PER_HOUR, SLEEP
from pericles.core.state import Villager
from pericles.core.work import WORKPLACE_KINDS

EAT = "eat"
COUNTED = ("gather", "take", "store")  # steps measured against the held count at their start


@dataclass
class Progress:
    """How far the current step got; saved in snapshots (ADR-0018 §7)."""

    start: int = 0
    base: int = 0
    issued: bool = False
    count: int = 0
    site: str | None = None
    origin: tuple[int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["origin"] = None if self.origin is None else list(self.origin)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Progress:
        origin = data["origin"]
        site = data["site"]
        return cls(
            start=int(data["start"]),
            base=int(data["base"]),
            issued=bool(data["issued"]),
            count=int(data["count"]),
            site=None if site is None else str(site),
            origin=None if origin is None else (int(origin[0]), int(origin[1])),
        )


@dataclass(frozen=True)
class Outcome:
    """A decision to send now, the step done, the step failed, a villager to talk with now
    (`talk`, which the controller pairs and runs), or (all empty) carry on."""

    decision: Decision | None = None
    done: bool = False
    failed: str | None = None
    talk: str | None = None


DONE = Outcome(done=True)
CARRY_ON = Outcome()
Handler = Callable[[View, Villager, Step, Progress], Outcome]


def act(decision: Decision) -> Outcome:
    return Outcome(decision=decision)


def fail(reason: str) -> Outcome:
    return Outcome(failed=reason)


def begin(tick: int, villager: Villager, step: Step) -> Progress:
    item = step.item if step.action in AT_STORE and step.item is not None else step.target
    counted = step.action in COUNTED and item is not None
    base = villager.inventory.count(item) if counted and item else 0
    return Progress(start=tick, base=base)


def advance(view: View, villager: Villager, step: Step, progress: Progress) -> Outcome:
    return HANDLERS[step.action](view, villager, step, progress)


FULL_CARRY = "no room to carry more"  # a gather step failed for a full load (REQ-AGT-012)


def _gather(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    item = str(step.target)
    if step.qty is not None and villager.inventory.count(item) - p.base >= step.qty:
        return DONE
    found = rules.gather_next(view, villager, item)
    if found is None:
        return DONE if step.qty is None else fail(f"{FULL_CARRY} {item}")
    return fail(found) if isinstance(found, str) else act(found)


def _named_store(view: View, step: Step) -> Building | None:
    """The complete store a `take` or `eat` step names in its target, if it names one."""
    if step.target is None or step.action not in AT_STORE:
        return None
    building = view.state.buildings.get(step.target)
    if building is None or storage_capacity(view.ctx.registry, building) == 0:
        return None
    return building


def _fetch(
    view: View, villager: Villager, foods: Sequence[str], stores: Sequence[Building] | None = None
) -> Decision | None:
    for building in view.stores(villager) if stores is None else stores:
        stock = view.held(building)
        for food in foods:
            qty = min(stock.get(food, 0), rules.portion(view, villager, food))
            if qty <= 0:
                continue
            move = view.go(villager, view.tiles(building))
            if move is not None:
                return Decision(move, target=building.id)
            return Decision(Take(villager.id, building.id, food, qty), target=building.id)
    return None


def food_at_hand(view: View, villager: Villager) -> bool:
    """Whether an untargeted `eat` step could act now: food carried or in a store `_fetch` uses."""
    if any(villager.inventory.count(food) for food in view.foods):
        return True
    return _fetch(view, villager, view.foods) is not None


def _eat(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if p.issued:
        return DONE
    named = _named_store(view, step)
    if named is not None:
        foods = (step.item,) if step.item is not None else view.foods
    else:
        foods = (step.target,) if step.target is not None else view.foods
    items = view.ctx.registry.items
    level = view.level(villager, EAT)
    if level < view.config.act_at[EAT]:
        return DONE  # skipped: eating now would waste food (the engine eats at least one)
    for food in foods:
        have = villager.inventory.count(food)
        if have:
            p.issued = True
            qty = min(have, max(1, math.ceil(level / items[food].nutrition)))
            return act(Decision(Eat(villager.id, food, qty)))
    fetch = _fetch(view, villager, foods, None if named is None else [named])
    if fetch is not None:
        return act(fetch)
    return fail("no food to eat" if len(foods) != 1 else f"no {foods[0]} to eat")


def _sleep(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if p.issued:
        asleep = villager.activity is not None and villager.activity.kind == SLEEP
        return CARRY_ON if asleep else DONE
    home = view.home(villager)
    if home is not None and not view.avoided(villager, home.id) and not view.at_home(villager):
        move = view.go(villager, view.tiles(home))
        if move is not None:
            return act(Decision(move, target=home.id))
    p.issued = True
    return act(Decision(Sleep(villager.id)))


def _rest(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    hours = step.qty if step.qty is not None else view.config.rest_hours
    if view.tick >= p.start + ticks_for_hours(view.ctx.config.calendar.tick_minutes, hours):
        return DONE
    return act(Decision(Wait(villager.id)))


def _go_home(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    home = view.home(villager)
    if home is None:
        return fail("no home")
    if view.at_home(villager):
        return DONE
    move = view.go(villager, view.tiles(home))
    return DONE if move is None else act(Decision(move, target=home.id))


def _move_in(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if p.issued:
        return DONE if villager.home is not None else fail("could not move in")
    house = view.couple_house(villager) if villager.partner is not None else None
    house = house if house is not None else view.house_for(villager)
    if house is None:
        return fail("no house with a free bed")
    if house.id == villager.home:
        return DONE
    p.issued = True
    return act(Decision(SetHome(villager.id, house.id), target=house.id))


def _court(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    target = str(step.target)
    if villager.partner == target:
        return DONE
    other = view.state.villagers.get(target)
    if (
        villager.partner is not None
        or other is None
        or not other.adult
        or other.partner is not None
        or not rules.compatible(view, villager, other)
    ):
        return fail(f"{target} is not a possible partner")
    proposal = view.state.proposals.get(target)
    if (
        proposal is not None
        and proposal.target == villager.id
        and proposal.expires_tick > view.tick
    ):
        return act(Decision(AcceptCouple(villager.id, target), target=target))
    if p.issued:
        return DONE
    p.issued = True
    return act(Decision(ProposeCouple(villager.id, target), target=target))


def _store(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if step.target is None:
        extra = rules.surplus(view, villager)
        if not extra:
            return DONE
        item, qty = extra[0]
    else:
        item = step.target
        held = villager.inventory.count(item)
        stored = p.base - held
        if held == 0 or (step.qty is not None and stored >= step.qty):
            return DONE
        qty = held if step.qty is None else min(held, step.qty - stored)
    for building in view.stores(villager):
        room = view.room(building)
        if room <= 0:
            continue
        move = view.go(villager, view.tiles(building))
        if move is not None:
            return act(Decision(move, target=building.id))
        deposit = Deposit(villager.id, building.id, item, min(qty, room))
        return act(Decision(deposit, target=building.id))
    return fail("no store with room")


def _take(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    named = _named_store(view, step)
    if step.item is not None and step.target is not None and named is None:
        return fail(f"{step.target} is not a store you can reach")
    item = str(step.item if named is not None else step.target)
    taken = villager.inventory.count(item) - p.base
    if step.qty is not None and taken >= step.qty:
        return DONE
    registry = view.ctx.registry
    room = capacity_for(registry, villager.inventory, item, view.ctx.config.carry_limit)
    if room <= 0:
        return DONE if step.qty is None and taken > 0 else fail(f"no room to carry {item}")
    left = room if step.qty is None else min(room, step.qty - taken)
    for building in view.stores(villager) if named is None else [named]:
        stock = view.held(building).get(item, 0)
        if stock <= 0:
            continue
        move = view.go(villager, view.tiles(building))
        if move is not None:
            return act(Decision(move, target=building.id))
        return act(
            Decision(Take(villager.id, building.id, item, min(left, stock)), target=building.id)
        )
    if step.qty is None and taken > 0:
        return DONE
    return fail(
        f"no {item} in a store you may use" if named is None else f"no {item} in {named.id}"
    )


def _inspect(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk to one of your own stores and look it over (REQ-SOC-023 AC2)."""
    if p.issued:
        return DONE
    building = view.state.buildings.get(str(step.target))
    if building is None or villager.id not in building.ownership.owners:
        return fail(f"{step.target} is not your store")
    move = view.go(villager, view.tiles(building))
    if move is not None:
        return act(Decision(move, target=building.id))
    p.issued = True
    return act(Decision(Inspect(villager.id, building.id), target=building.id))


def _working(view: View, building: Building) -> int:
    """Villagers working at `building`, counted as the engine counts them (core.work)."""
    return sum(
        1
        for v in view.state.villagers.values()
        if v.activity is not None
        and v.activity.kind in WORKPLACE_KINDS
        and v.activity.target == building.id
    )


def workplace(view: View, villager: Villager, kind: str) -> Building | None:
    """The nearest complete building of `kind` with a free worker slot, by Manhattan distance
    then id. The engine rejects work at a full one (building_full)."""
    slots = view.ctx.registry.buildings[kind].workers
    free = [
        b
        for b in view.state.buildings.values()
        if b.kind == kind and b.complete and _working(view, b) < slots
    ]
    return min(free, key=lambda b: (villager.pos.manhattan(b.origin), b.id), default=None)


def _missing(villager: Villager, bundle: Mapping[str, int]) -> str:
    have = villager.inventory
    return ", ".join(
        f"{qty - have.count(item)} {item}"
        for item, qty in sorted(bundle.items())
        if have.count(item) < qty
    )


def _site(view: View, villager: Villager, kind: str, p: Progress) -> Building | Outcome:
    """The site this step works on, or the outcome of finding or placing one."""
    if p.site is not None:
        site = view.state.buildings.get(p.site)
        return site if site is not None else fail(f"the {kind} site is gone")
    if p.origin is not None:
        placed = next(
            (b for b in view.sites() if b.kind == kind and (b.origin.x, b.origin.y) == p.origin),
            None,
        )
        if placed is None:
            return fail(f"could not place a {kind}")
        p.site = placed.id
        return placed
    joined = next(
        (b for b in view.sites() if b.kind == kind and not view.avoided(villager, b.id)), None
    )
    if joined is not None:
        p.site = joined.id
        return joined
    origin = view.free_origin(kind, villager.pos)
    if origin is None:
        return fail(f"no free place for a {kind}")
    size = view.ctx.registry.buildings[kind].footprint
    move = view.go(villager, footprint(origin, size))
    if move is not None:
        return act(Decision(move, target=PLACE + kind))
    p.origin = (origin.x, origin.y)
    place = PlaceBuilding(villager.id, kind, origin, ownership=view.ownership_for(kind))
    return act(Decision(place, target=PLACE + kind))


def _build(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Place or join a site of the kind, deliver what is carried, then construct. A step with
    `hours` (a village project, intent mode) joins a site only, is done once it has delivered
    what it could, and constructs for `hours`; one without them fails when materials are
    missing and builds until the site is complete."""
    kind = str(step.target)
    if step.hours is not None and p.site is None and not _joinable(view, villager, kind):
        return fail(f"no {kind} site to work on")
    site = _site(view, villager, kind, p)
    if isinstance(site, Outcome):
        return site
    if site.complete:
        return DONE
    if step.hours is not None and p.issued:
        if view.tick >= p.base + _hours_in_ticks(view, step.hours):
            return DONE
        if villager.activity is not None:
            return CARRY_ON
    remaining = remaining_cost(site, view.ctx.registry)
    for item, qty in remaining.items():
        have = villager.inventory.count(item)
        if have:
            move = view.go(villager, view.tiles(site))
            if move is not None:
                return act(Decision(move, target=site.id))
            deliver = Deliver(villager.id, site.id, item, min(have, qty))
            return act(Decision(deliver, target=site.id))
    if remaining:
        if step.hours is not None:
            return DONE  # it delivered what it could
        needs = ", ".join(f"{qty} {item}" for item, qty in remaining.items())
        return fail(f"the {kind} still needs {needs}")
    move = view.go(villager, view.tiles(site))
    if move is not None:
        return act(Decision(move, target=site.id, job=CONSTRUCT))
    if step.hours is not None and not p.issued:
        p.issued, p.base = True, view.tick  # the hours run from the start of the work
    return act(Decision(Construct(villager.id, site.id), target=site.id, job=CONSTRUCT))


def _joinable(view: View, villager: Villager, kind: str) -> bool:
    """Whether there is a site of `kind` that `villager` does not avoid, as `_site` joins."""
    return any(b.kind == kind and not view.avoided(villager, b.id) for b in view.sites())


def _hours_in_ticks(view: View, hours: float) -> int:
    return ticks_for_hours(view.ctx.config.calendar.tick_minutes, hours)


def _work_at(
    view: View,
    villager: Villager,
    kind: str,
    make: Callable[[str], Decision],
    p: Progress,
) -> Outcome:
    building = workplace(view, villager, kind)
    if building is None:
        return fail(f"no {kind} to work at")
    move = view.go(villager, view.tiles(building))
    if move is not None:
        return act(Decision(move, target=building.id))
    p.issued = True
    return act(make(building.id))


def _craft(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    recipe = view.ctx.registry.recipes[str(step.target)]
    if p.issued and villager.activity is not None:
        return CARRY_ON
    output = min(recipe.outputs)  # a rejected or interrupted craft leaves this count unchanged
    if p.issued:
        if villager.inventory.count(output) > p.base:
            p.count += 1
        p.issued = False
    if p.count >= (step.qty if step.qty is not None else 1):
        return DONE
    if not villager.inventory.has(recipe.inputs):
        return fail(f"{recipe.id} needs {_missing(villager, recipe.inputs)}")
    registry = view.ctx.registry
    freed = bundle_weight(registry, recipe.inputs)
    if not fits(registry, villager.inventory, recipe.outputs, view.ctx.config.carry_limit, freed):
        return fail(f"no room to carry the {recipe.id} output")  # the engine's carry_limit

    def make(building: str) -> Decision:
        p.base = villager.inventory.count(output)
        return Decision(Craft(villager.id, recipe.id, building), target=building, job=recipe.id)

    return _work_at(view, villager, recipe.building, make, p)


def _research(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    tech = view.ctx.registry.technologies[str(step.target)]
    known = view.state.village_knowledge if tech.scope == "village" else villager.knowledge
    if tech.id in known:
        return DONE
    if p.issued and villager.activity is not None:
        return CARRY_ON
    if not villager.inventory.has(tech.cost):
        return fail(f"{tech.id} needs {_missing(villager, tech.cost)}")

    def make(building: str) -> Decision:
        return Decision(Research(villager.id, tech.id, building), target=building)

    return _work_at(view, villager, tech.building, make, p)


def _name(view: View, vid: str) -> str:
    villager = view.state.villagers.get(vid)
    return villager.name if villager is not None else vid


def busy_ticks(view: View, turns: int) -> int:
    """The ticks a dialogue of `turns` turns keeps its initiator busy."""
    minutes = turns * view.config.dialogue_turn_minutes
    return ticks_for_hours(view.ctx.config.calendar.tick_minutes, minutes / MINUTES_PER_HOUR)


def _approach(
    view: View, villager: Villager, other: Villager, reach: int | None = None
) -> Outcome | None:
    """None once `other` is within `reach` (default dialogue_radius); else the move toward
    them, or a failure."""
    if reach is None:
        reach = view.ctx.config.dialogue_radius
    if villager.pos.manhattan(other.pos) <= reach:
        return None
    move = view.go(villager, [other.pos])
    if move is None:
        return fail(f"cannot reach {other.name}")
    return act(Decision(move, target=other.id))


def _talk(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk up to the partner and talk; then stay `turns x dialogue_turn_minutes` (`p.count`
    holds the turns and `p.start` the tick of the dialogue)."""
    if p.issued:
        done = view.tick >= p.start + busy_ticks(view, p.count)
        return DONE if done else act(Decision(Wait(villager.id)))
    target = str(step.target)
    other = view.state.villagers.get(target)
    if (
        other is None
        or not talkable(other)
        or villager.pos.manhattan(other.pos) > view.config.perception_radius
    ):
        return fail(f"{_name(view, target)} cannot talk now")
    walking = _approach(view, villager, other)
    return walking if walking is not None else Outcome(talk=target)


def _give(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if p.issued:
        return DONE
    target, item = str(step.target), str(step.item)
    qty = step.qty if step.qty is not None else 1
    other = view.state.villagers.get(target)
    if other is None:
        return fail(f"{target} is not here")
    if villager.inventory.count(item) < qty:
        return fail(f"you do not carry {qty} {item}")
    walking = _approach(view, villager, other)
    if walking is not None:
        return walking
    p.issued = True
    return act(Decision(Give(villager.id, target, ((item, qty),)), target=target))


def _intervene(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk up to the villager, then stop their work once (REQ-SOC-022). If there is nothing
    to stop by then, the engine rejects it and the step fails."""
    if p.issued:
        return DONE
    target = str(step.target)
    other = view.state.villagers.get(target)
    if other is None:
        return fail(f"{target} is not here")
    walking = _approach(view, villager, other, view.ctx.config.intervene_reach)
    if walking is not None:
        return walking
    p.issued = True
    return act(Decision(Intervene(villager.id, target), target=target))


def _post(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk to the town-square board and pin the step's text once (REQ-SOC-004)."""
    if p.issued:
        return DONE
    tiles = square_tiles(view.ctx, view.state)
    if not tiles:
        return fail("there is no town-square board")
    if not on_square(view.ctx, view.state, villager.pos):
        nearest = min(tiles, key=lambda t: (villager.pos.manhattan(t), t.y, t.x))
        move = view.go(villager, [nearest])
        if move is None:
            return fail("could not reach the town-square board")
        return act(Decision(move))
    p.issued = True
    claim = Post(
        villager.id,
        str(step.text),
        bool(step.accusation),
        step.about,
        step.act,
        step.victim,
        step.law_id,
    )
    return act(Decision(claim))


def _hall_distance(view: View, villager: Villager, hall: Building) -> int:
    return min(villager.pos.manhattan(tile) for tile in view.tiles(hall))


def _to_hall(view: View, villager: Villager, hall: Building) -> Outcome | None:
    """None once `villager` is within `meeting_reach` of `hall`; else the move toward it, or a
    failure."""
    if _hall_distance(view, villager, hall) <= view.ctx.config.meeting_reach:
        return None
    move = view.go(villager, view.tiles(hall))
    if move is None:
        return fail(f"cannot reach the town hall {hall.id}")
    return act(Decision(move, target=hall.id))


def _call_meeting(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk to the town hall and call the meeting once (REQ-SOC-005). `p.count` holds the tick
    of the call; the step is done when the engine recorded it, and fails when it did not (the
    controller then also has the engine's reason)."""
    if p.issued:
        called = view.state.meetings.last_call.get(villager.id) == p.count
        return DONE if called else fail("the meeting could not be called")
    hall = view.state.buildings.get(str(step.target))
    if hall is None or not hall.complete:
        return fail(f"{step.target} is not a town hall now")
    walking = _to_hall(view, villager, hall)
    if walking is not None:
        return walking
    p.issued, p.count = True, view.tick
    intent = CallMeeting(villager.id, str(step.topic), str(step.text), dict(step.payload or {}))
    return act(Decision(intent, target=hall.id))


def _attend(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk to within `meeting_reach` of the meeting's town hall and wait there, every tick,
    until the meeting is no longer pending (held or failed) or the tick after its start has
    passed (REQ-SOC-005). `p.issued` says the villager has arrived."""
    meeting = view.state.meetings.pending.get(str(step.target))
    if meeting is None:
        return DONE if p.issued else fail(f"{step.target} is not a meeting now")
    if villager.id not in meeting.invited:
        return fail(f"you are not invited to {meeting.id}")
    if view.tick > meeting.at_tick + 1:
        return DONE
    hall = view.state.buildings.get(meeting.town_hall)
    if hall is None:
        return fail(f"the town hall {meeting.town_hall} is gone")
    walking = _to_hall(view, villager, hall)
    if walking is not None:
        return walking
    p.issued = True
    return act(Decision(Wait(villager.id)))


def _at_once(intent: Callable[[Villager, Step], Intent]) -> Handler:
    """A handler that sends one intent made from the step, from where the villager stands,
    and is then done; whether the engine accepted it is the controller's to tell."""

    def handler(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
        if p.issued:
            return DONE
        p.issued = True
        return act(Decision(intent(villager, step), target=step.target))

    return handler


def _reason(step: Step) -> str:
    return step.text or ""


def _bundle(step: Step) -> tuple[tuple[str, int], ...]:
    return ((str(step.item), step.qty if step.qty is not None else 1),)


def _propose_topic(villager: Villager, step: Step) -> Intent:
    """Queue the step's topic for the next assembly (REQ-SOC-024)."""
    payload = dict(step.payload or {})
    return ProposeTopic(villager.id, str(step.topic), str(step.text), payload)


def _fine(villager: Villager, step: Step) -> Intent:
    return Fine(villager.id, str(step.target), _bundle(step), _reason(step))


def _confiscate(villager: Villager, step: Step) -> Intent:
    return Confiscate(villager.id, str(step.target), _bundle(step), _reason(step))


def _release(villager: Villager, step: Step) -> Intent:
    return Release(villager.id, str(step.target), _reason(step))


def _spend_communal(villager: Villager, step: Step) -> Intent:
    qty = step.qty if step.qty is not None else 1
    return SpendCommunal(villager.id, str(step.item), qty, str(step.target), _reason(step))


def _resign(villager: Villager, step: Step) -> Intent:
    return Resign(villager.id, str(step.office))


def _terminate_contract(villager: Villager, step: Step) -> Intent:
    return TerminateContract(villager.id, str(step.contract), _reason(step))


def _detain(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk up to the villager, then detain them once at the step's place (REQ-SOC-020)."""
    if p.issued:
        return DONE
    target = str(step.target)
    other = view.state.villagers.get(target)
    if other is None:
        return fail(f"{target} is not here")
    walking = _approach(view, villager, other, view.ctx.config.intervene_reach)
    if walking is not None:
        return walking
    p.issued = True
    hours = float(step.hours or 0)
    detain = Detain(villager.id, target, str(step.place), hours, _reason(step))
    return act(Decision(detain, target=target))


def _start_watch(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Send the one StartWatch of a watch step; it lasts `watch_minutes`."""
    p.issued = True
    minutes = view.config.watch_minutes
    mode = step.action
    return act(Decision(StartWatch(villager.id, mode, step.target, minutes), target=step.target))


def _watch_over(villager: Villager, p: Progress) -> bool:
    """A watch step has run its course once its watch, started by this step, has ended."""
    return p.issued and villager.watch is None


def _guard(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Walk to the building, then stand there until the watch ends."""
    if _watch_over(villager, p):
        return DONE
    if p.issued:
        return CARRY_ON
    building = view.state.buildings.get(str(step.target))
    if building is None:
        return fail(f"{step.target} is gone")
    move = view.go(villager, view.tiles(building))
    if move is not None:
        return act(Decision(move, target=building.id))
    return _start_watch(view, villager, step, p)


def _keep_watch(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    if _watch_over(villager, p):
        return DONE
    return CARRY_ON if p.issued else _start_watch(view, villager, step, p)


def _patrol(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Watch from the start, walking a loop of `patrol_radius` around the building: `p.count`
    legs begun, `p.origin` the tile of the current one. Asked again mid-leg (an urgent need),
    it repeats the same move, which the controller drops as redundant."""
    if _watch_over(villager, p):
        return DONE
    building = view.state.buildings.get(str(step.target))
    if building is None:
        return fail(f"{step.target} is gone")
    if not p.issued:
        return _start_watch(view, villager, step, p)
    if p.origin is not None and villager.pos != Coord(*p.origin):
        return act(
            Decision(MoveTo(villager.id, Coord(*p.origin), keep_watch=True), target=building.id)
        )
    r, (x, y) = view.config.patrol_radius, building.origin
    legs = (Coord(x + r, y), Coord(x, y + r), Coord(x - r, y), Coord(x, y - r))
    for skipped in range(len(legs)):
        leg = legs[(p.count + skipped) % len(legs)]
        if leg != villager.pos and view.walkable(leg):
            p.count += skipped + 1
            p.origin = (leg.x, leg.y)
            move = MoveTo(villager.id, leg, keep_watch=True)
            return act(Decision(move, target=building.id))
    return fail(f"nowhere to patrol around {building.id}")


def _follow(view: View, villager: Villager, step: Step, p: Progress) -> Outcome:
    """Watch from the start, hopping one tile at a time toward the villager so the follower is
    asked again each tick; it hops once the gap reaches `follow_distance`, so a walker stays
    within that distance."""
    if _watch_over(villager, p):
        return DONE
    if not p.issued:
        return _start_watch(view, villager, step, p)
    other = view.state.villagers.get(str(step.target))
    if other is None:
        return DONE
    gap = villager.pos.manhattan(other.pos)
    if gap < view.config.follow_distance:
        return CARRY_ON
    steps = [c for c in villager.pos.neighbours4() if view.walkable(c)]
    nearest = min(steps, key=lambda c: (c.manhattan(other.pos), c.y, c.x), default=None)
    if nearest is not None and nearest.manhattan(other.pos) < gap:
        return act(Decision(MoveTo(villager.id, nearest, keep_watch=True), target=other.id))
    move = view.go(villager, [other.pos])  # round an obstacle: the whole way
    if move is None:
        return CARRY_ON
    return act(Decision(replace(move, keep_watch=True), target=other.id))


HANDLERS: dict[str, Handler] = {
    "gather": _gather,
    "eat": _eat,
    "sleep": _sleep,
    "rest": _rest,
    "go_home": _go_home,
    "move_in": _move_in,
    "court": _court,
    "store": _store,
    "take": _take,
    "build": _build,
    "craft": _craft,
    "research": _research,
    "talk": _talk,
    "give": _give,
    "inspect": _inspect,
    "guard": _guard,
    "patrol": _patrol,
    "follow": _follow,
    "keep_watch": _keep_watch,
    "intervene": _intervene,
    "post": _post,
    "call_meeting": _call_meeting,
    "attend": _attend,
    "propose_topic": _at_once(_propose_topic),
    "fine": _at_once(_fine),
    "confiscate": _at_once(_confiscate),
    "detain": _detain,
    "release": _at_once(_release),
    "spend_communal": _at_once(_spend_communal),
    "resign": _at_once(_resign),
    "terminate_contract": _at_once(_terminate_contract),
}
