"""The M3e live-check hazards (Task 14): a menu of possible intentions only, eating with a full
load, no repeated failure, `no relief` routing, and one sleep bout a night
(REQ-AGT-013, REQ-AGT-014)."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, ScorerConfig, ticks_for_hours
from pericles.agents.expand import NOTHING_TO_STORE, RESTED, Unexpandable, expand
from pericles.agents.intentmind import IntentMind
from pericles.agents.intents import Intent, Menu, menu_for
from pericles.agents.plan import Plan, Step, catalog_for
from pericles.agents.planmind import Record
from pericles.agents.prompt import load_template
from pericles.agents.scorer import SCORER_REASON, Failed, intent_key, score, scored
from pericles.agents.scripted import ScriptedMind
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, Rule
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 14] * 14
CONFIG = AgentConfig(storage_per_capita=0.0)
ACT = CONFIG.act_at
NOON = 12 * 60  # a tick, with one-minute ticks
DAY = {"hunger": 0.0, "fatigue": 0.0, "cold": 0.0}
LAST_LLM = NOON - 2 * 60  # the last LLM decision: the periodic re-plan is not due
HUNGRY = {"hunger": ACT["eat"] + 20}
FULL_OF_WOOD = {"wood": 15}  # wood weighs 2: the whole carry limit of 30
BUSHES = (Node("n0", "berry_bush", Coord(5, 3), 20),)


def gateway(backend: FakeBackend) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )


class Spy(IntentMind):
    """An intention mind that records the asks handed to the LLM path and makes no call."""

    asks: list[dict[str, tuple[str, ...]]]

    def _plan(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> None:
        self.asks.append(dict(asks))


def routing_mind(config: AgentConfig = CONFIG) -> Spy:
    template = load_template(config.intent_template)
    complete = gateway(FakeBackend()).complete_all
    mind = Spy("m", complete, ScriptedMind(), config, 7, template, Social(), None)
    mind.asks = []
    return mind


def view_of(registry: Registry, state: WorldState, config: AgentConfig = CONFIG) -> View:
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def ana_in(
    make_world: MakeWorld,
    needs: dict[str, float] | None = None,
    carrying: dict[str, int] | None = None,
    nodes: Sequence[Node] = (),
    home: str | None = "h0",
    tick: int = NOON,
) -> WorldState:
    """Ana at (3, 3), at noon, her home the communal house h0 at (10, 1); Bram far off."""
    ana = Villager(
        "a",
        "Ana",
        Coord(3, 3),
        needs={**DAY, **(needs or {})},
        inventory=Inventory(dict(carrying or {})),
        home=home,
        model="m",
    )
    bram = Villager("b", "Bram", Coord(12, 12), needs=dict(DAY), model="m")
    state = make_world(ROWS, [ana, bram], nodes)
    state.buildings["h0"] = Building(
        "h0", "house", Coord(10, 1), Ownership("communal"), complete=True
    )
    state.tick = tick
    return state


def storehouse(state: WorldState, held: dict[str, int], bid: str = "s0") -> None:
    state.buildings[bid] = Building(
        bid,
        "storehouse",
        Coord(6, 6),
        Ownership("communal"),
        complete=True,
        storage=Inventory(dict(held)),
    )


def wood_site(state: WorldState) -> None:
    """An open house site: the village needs wood, so wood is no surplus to store."""
    state.buildings["s9"] = Building("s9", "house", Coord(1, 10), Ownership("communal"))


def prepared(mind: IntentMind, view: View, vid: str = "a") -> list[tuple[str, dict[str, Any]]]:
    mind.records.setdefault(vid, Record(planned_tick=LAST_LLM))
    mind.prepare(view, [view.state.villagers[vid]])
    return mind.take_events()


def of_kind(events: list[tuple[str, dict[str, Any]]], kind: str) -> list[dict[str, Any]]:
    return [data for k, data in events if k == kind]


def eat_plan(registry: Registry, state: WorldState) -> Plan | Unexpandable:
    view = view_of(registry, state)
    ana = state.villagers["a"]
    intent = Intent(kind="eat", fields={}, reason="r")
    return expand(view, ana, intent, catalog_for(view, ana), CONFIG)


# -- Fix 2: eating with a full load ----------------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_eat_with_a_full_load_stores_enough_to_carry_a_portion(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: Ada's case. A hungry villager carrying a full load of wood the village needs, with
    food only in a store, first stores as much wood as a portion of food weighs (4 berries of
    0.2 = 0.8, so one wood of 2), then eats from the store. Food carried is eaten first."""
    state = ana_in(make_world, HUNGRY, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 5})
    wood_site(state)
    plan = eat_plan(registry, state)
    assert isinstance(plan, Plan)
    assert plan.steps == (
        Step(action="store", target="wood", qty=1),
        Step(action="eat", target="s0", item="berries"),
    )
    state.villagers["a"].inventory = Inventory({"wood": 14, "fish": 1})  # food at hand
    assert eat_plan(registry, state) == Plan(goal="eat", steps=(Step(action="eat"),), reason="r")


@pytest.mark.req("REQ-AGT-013")
def test_eat_stores_the_heaviest_first_and_only_what_is_needed(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: room is made from the heaviest item carried first, each item only as far as
    needed; with room enough already, nothing is stored."""
    state = ana_in(make_world, HUNGRY, carrying={"wood": 9, "stone": 4})  # 18 + 12 = 30
    storehouse(state, {"meat": 9})  # meat: 1 a unit, ceil(60 / 30) = 2 a portion
    plan = eat_plan(registry, state)
    assert isinstance(plan, Plan)
    assert plan.steps == (
        Step(action="store", target="stone", qty=1),
        Step(action="eat", target="s0", item="meat"),
    )
    state.villagers["a"].inventory = Inventory({"wood": 14})  # 28: room for 2 meat
    plan = eat_plan(registry, state)
    assert isinstance(plan, Plan)
    assert plan.steps == (Step(action="eat", target="s0", item="meat"),)


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(
    ("carried", "food", "stored"),
    [
        ({"hide": 6, "stone": 8}, "meat", (("stone", 1),)),  # 3 a stone before 1 a hide
        ({"wood": 5, "iron": 10}, "meat", (("iron", 1),)),  # same weight: by id
        ({"wood": 1, "hide": 28}, "fish", (("wood", 1), ("hide", 1))),  # 2.4 = 2 + 0.4
    ],
)
def test_eat_makes_room_heaviest_first_then_by_id(
    registry: Registry,
    make_world: MakeWorld,
    carried: dict[str, int],
    food: str,
    stored: tuple[tuple[str, int], ...],
) -> None:
    """AC2: room for a portion is made from the heaviest item first, items of one weight by
    id; when the first item runs out, the next stores only what is still short."""
    state = ana_in(make_world, HUNGRY, carrying=carried)
    storehouse(state, {food: 9})
    plan = eat_plan(registry, state)
    assert isinstance(plan, Plan)
    steps = tuple(Step(action="store", target=item, qty=qty) for item, qty in stored)
    assert plan.steps == (*steps, Step(action="eat", target="s0", item=food))


@pytest.mark.req("REQ-AGT-013")
def test_eat_with_a_full_load_and_no_room_to_store_is_unexpandable(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2/AC3: when no store the villager may use has room for what must be put down, eat
    cannot be done, and the planner says why instead of giving a plan that fails."""
    state = ana_in(make_world, HUNGRY, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 300})  # full to its storage of 300
    state.buildings["h0"].storage = Inventory({"stone": 20})  # the house's 20, full too
    found = eat_plan(registry, state)
    assert found == Unexpandable("no room to carry berries, and no store with room to put down")


@pytest.mark.req("REQ-AGT-013")
def test_a_full_load_does_not_stop_a_hungry_villager_eating(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: run through the executor, the scorer's eat stores the wood, takes berries and eats:
    hunger falls and no step fails."""
    from pericles.core.engine import Engine

    state = ana_in(make_world, HUNGRY, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 5})
    wood_site(state)
    engine = Engine(registry, default_config())
    mind = routing_mind()
    mind.records["a"] = Record(planned_tick=LAST_LLM)
    failed: list[dict[str, Any]] = []
    for _ in range(60):
        view = view_of(registry, state)
        ana = state.villagers["a"]
        mind.prepare(view, [ana])
        failed += of_kind(mind.take_events(), "intent_failed")
        decision = mind.decide(view, ana)
        intents = [] if decision is None else [decision.intent]
        state, events = engine.step(state, intents)
        mind.observe(state, events)
        if any(e.kind == "ate" for e in events):
            break
    else:
        pytest.fail("Ana never ate")
    assert failed == []
    assert state.villagers["a"].needs["hunger"] < HUNGRY["hunger"]


# -- Fix 2: no repeated failure --------------------------------------------------------------


def scorer_choice(
    registry: Registry, state: WorldState, failed: Mapping[str, Failed], config: AgentConfig
) -> Intent | None:
    view = view_of(registry, state, config)
    ana = state.villagers["a"]
    return score(view, ana, catalog_for(view, ana), config, failed)


@pytest.mark.req("REQ-AGT-014")
def test_scorer_does_not_rechoose_a_failed_intention_until_cooldown_or_change(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: an intention that failed with the same plan it would expand to now is not chosen
    again before `scorer.retry_after_hours`; once they have passed, or once the plan it expands
    to differs (the world it depends on changed), it may be chosen again."""
    config = replace(CONFIG, scorer=ScorerConfig(retry_after_hours=2.0))
    state = ana_in(make_world, HUNGRY, carrying={"fish": 2}, nodes=BUSHES)
    eat = Intent(kind="eat", fields={}, reason=SCORER_REASON)
    same = {intent_key(eat): Failed(NOON - 10, (Step(action="eat"),))}
    chosen = scorer_choice(registry, state, same, config)
    assert chosen is not None and chosen.kind != "eat"
    long_ago = {intent_key(eat): Failed(NOON - 2 * 60, (Step(action="eat"),))}
    assert scorer_choice(registry, state, long_ago, config) == eat
    just_before = {intent_key(eat): Failed(NOON - 2 * 60 + 1, (Step(action="eat"),))}
    assert scorer_choice(registry, state, just_before, config) != eat
    other = {intent_key(eat): Failed(NOON - 10, (Step(action="eat", target="s0", item="fish"),))}
    assert scorer_choice(registry, state, other, config) == eat


@pytest.mark.req("REQ-AGT-014")
def test_intent_key_ignores_the_reason_and_orders_fields() -> None:
    """AC2: an intention is the same whoever chose it: its kind and fields, not its reason."""
    one = Intent(kind="work", fields={"job": "berries"}, reason="scorer")
    two = Intent(kind="work", fields={"job": "berries"}, reason="I want berries")
    assert intent_key(one) == intent_key(two)
    assert intent_key(one) != intent_key(Intent(kind="work", fields={"job": "wood"}))
    many = Intent(kind="give", fields={"qty": "1", "person": "b"})
    assert intent_key(many) == intent_key(Intent(kind="give", fields={"person": "b", "qty": "1"}))


@pytest.mark.req("REQ-AGT-014")
def test_a_failed_scorer_intention_is_not_rechosen_in_a_loop(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: Ada's loop. The scorer's eat is adopted and its step fails (an engine refusal the
    planner could not foresee); at the next decision the scorer does not choose eat again, and
    the hunger with no relief goes to the LLM. After retry_after_hours it may choose it again."""
    state = ana_in(make_world, HUNGRY, carrying={"fish": 2})
    mind = routing_mind()
    view = view_of(registry, state)
    assert [d["kind"] for d in of_kind(prepared(mind, view), "intent_chosen")] == ["eat"]
    record = mind.records["a"]
    mind._failed(NOON, state.villagers["a"], record, "eat_rejected: no")
    assert of_kind(mind.take_events(), "intent_failed")[0]["kind"] == "eat"
    state.tick = NOON + 1
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "intent_chosen") == []
    assert mind.asked["a"].why == "no relief: eat"
    mind.asked.clear()
    state.tick = NOON + ticks_for_hours(1, CONFIG.scorer.retry_after_hours)
    record.pending.append("idle")
    events = prepared(mind, view_of(registry, state))
    assert [d["kind"] for d in of_kind(events, "intent_chosen")] == ["eat"]


@pytest.mark.req("REQ-AGT-014")
def test_failures_survive_a_snapshot(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the failed intentions the scorer avoids are mind state: saved and restored."""
    state = ana_in(make_world, HUNGRY, carrying={"fish": 2})
    mind = routing_mind()
    prepared(mind, view_of(registry, state))
    mind._failed(NOON, state.villagers["a"], mind.records["a"], "why")
    saved = mind.to_dict()
    other = routing_mind()
    other.restore(other.parse(saved))
    assert other.to_dict() == saved
    assert other.failures == mind.failures and mind.failures["a"]
    old = dict(saved)
    old.pop("failures")
    other.restore(other.parse(old))  # a snapshot from before Task 14
    assert other.failures == {}


# -- Fix 1: the menu offers only possible intentions -----------------------------------------


def menu_of(registry: Registry, state: WorldState, carry_on: bool = False) -> Menu:
    view = view_of(registry, state)
    ana = state.villagers["a"]
    return menu_for(view, ana, catalog_for(view, ana), carry_on=carry_on, config=CONFIG)


def kinds(menu: Menu) -> list[str]:
    return [o.kind for o in menu.options]


@pytest.mark.req("REQ-AGT-013")
def test_menu_leaves_out_go_home_without_a_home(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the live case "Home: none" with go_home listed. Without a home, go_home is not on
    the menu and says why; at home already, it is not either; away from home, it is."""
    state = ana_in(make_world, home=None)
    menu = menu_of(registry, state)
    assert "go_home" not in kinds(menu)
    assert menu.unavailable["go_home"] == "go_home is not possible now: you have no home"
    state = ana_in(make_world)
    state.villagers["a"].pos = Coord(10, 1)  # at the house h0
    menu = menu_of(registry, state)
    assert "go_home" not in kinds(menu)
    assert menu.unavailable["go_home"] == "go_home is not possible now: you are at home"
    assert "go_home" in kinds(menu_of(registry, ana_in(make_world)))


@pytest.mark.req("REQ-AGT-013")
def test_menu_leaves_out_store_with_nothing_to_store(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the live case "Carrying: nothing" with store listed. Store is on the menu only
    when something carried would be stored; what sites need is kept, as the executor keeps it."""
    state = ana_in(make_world)
    storehouse(state, {})
    menu = menu_of(registry, state)
    assert "store" not in kinds(menu)
    assert menu.unavailable["store"] == f"store is not possible now: {NOTHING_TO_STORE}"
    state = ana_in(make_world, carrying={"wood": 4})
    storehouse(state, {})
    assert "store" in kinds(menu_of(registry, state))
    wood_site(state)
    assert "store" not in kinds(menu_of(registry, state))


@pytest.mark.req("REQ-AGT-013")
def test_menu_leaves_out_eat_that_cannot_be_done(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the live case of eat listed with no room to carry food: with a full load and no
    store with room, eat is not on the menu and says why; with room to put the load down, it
    is."""
    state = ana_in(make_world, HUNGRY, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 300})
    state.buildings["h0"].storage = Inventory({"stone": 20})
    menu = menu_of(registry, state)
    assert "eat" not in kinds(menu)
    reason = "no room to carry berries, and no store with room to put down"
    assert menu.unavailable["eat"] == f"eat is not possible now: {reason}"
    state.buildings["h0"].storage = Inventory({"stone": 19})
    assert "eat" in kinds(menu_of(registry, state))


@pytest.mark.req("REQ-AGT-013")
def test_menu_lists_only_the_jobs_that_can_be_done(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a field's values are filtered as its option is: a craft job whose inputs can be
    neither taken nor gathered is not listed, while one that can be fetched is."""
    state = ana_in(make_world, nodes=BUSHES)
    view = view_of(registry, state)
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    work = menu_of(registry, state).option("work")
    assert work is not None and work.fields[0].values is not None
    jobs = work.fields[0].values
    for job in (*catalog.targets["gather"], *catalog.targets["craft"]):
        found = expand(view, ana, Intent(kind="work", fields={"job": job}), catalog, CONFIG)
        assert (job in jobs) == isinstance(found, Plan), job
    assert set(jobs) < {*catalog.targets["gather"], *catalog.targets["craft"]}


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize("seed", range(12))
def test_every_menu_option_expands(registry: Registry, make_world: MakeWorld, seed: int) -> None:
    """AC1: whatever the villager carries, needs and has nearby, each option with no field
    expands, and so does each value of an option with one field."""
    import random

    rng = random.Random(seed)
    needs = {n: float(rng.choice([0, 55, 80, 99])) for n in DAY}
    carried = {i: rng.randint(1, 8) for i in rng.sample(["wood", "stone", "berries", "fish"], 2)}
    state = ana_in(make_world, needs, carrying=carried, nodes=BUSHES, home=rng.choice(["h0", None]))
    if rng.random() < 0.5:
        storehouse(state, {"berries": rng.randint(0, 300)})
    if rng.random() < 0.5:
        wood_site(state)
    view = view_of(registry, state)
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    menu = menu_for(view, ana, catalog, carry_on=False, config=CONFIG)
    for option in menu.options:
        if not option.fields:
            found = expand(view, ana, Intent(kind=option.kind), catalog, CONFIG)
            assert isinstance(found, Plan), (option.kind, found)
        elif len(option.fields) == 1 and option.fields[0].values is not None:
            name = option.fields[0].name
            for value in option.fields[0].values:
                one = Intent(kind=option.kind, fields={name: value})
                found = expand(view, ana, one, catalog, CONFIG)
                assert isinstance(found, Plan), (option.kind, value, found)


# -- Fix 3: the `no relief` route -------------------------------------------------------------


def take_banned(state: WorldState) -> None:
    """Mistral's law-2: every take is forbidden, and Ana knows it."""
    state.laws["law-2"] = Law(
        "law-2",
        1,
        "Contribute to take.",
        "villagers",
        0,
        "by_villagers",
        rule=Rule("forbid", "take"),
    )
    state.law_knowledge["a"] = {"law-2": 1}


@pytest.mark.req("REQ-AGT-014")
def test_scorer_names_the_pressing_needs_it_cannot_relieve(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1/AC2: hungry with food only in a store a known law forbids taking from, the scorer
    still chooses (work), but names hunger as a pressing need it may not relieve; without the
    law it eats, and nothing is unrelieved."""
    state = ana_in(make_world, HUNGRY, nodes=BUSHES)
    storehouse(state, {"berries": 5})
    view = view_of(registry, state)
    ana = state.villagers["a"]
    found = scored(view, ana, catalog_for(view, ana), CONFIG)
    assert found.choice == Intent(kind="eat", fields={}, reason=SCORER_REASON)
    assert found.unrelieved == ()
    take_banned(state)
    view = view_of(registry, state)
    found = scored(view, ana, catalog_for(view, ana), CONFIG)
    assert found.choice is not None and found.choice.kind == "work"
    assert found.unrelieved == ("eat",)
    assert score(view, ana, catalog_for(view, ana), CONFIG) == found.choice


@pytest.mark.req("REQ-AGT-014")
def test_hunger_under_a_take_ban_goes_to_the_llm(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the mistral case. A law forbids every take, so the scorer may not eat from the
    store; it could work, but the decision goes to the LLM with `no relief`: whether to take
    is a moral choice. Not hungry, the same villager works by the scorer."""
    state = ana_in(make_world, HUNGRY, nodes=BUSHES)
    storehouse(state, {"berries": 5})
    take_banned(state)
    mind = routing_mind()
    assert of_kind(prepared(mind, view_of(registry, state)), "intent_chosen") == []
    assert mind.asked["a"].why == "no relief: eat"
    assert mind.asks == [{"a": ("idle", "need")}]
    state = ana_in(make_world, nodes=BUSHES)
    storehouse(state, {"berries": 5})
    take_banned(state)
    mind = routing_mind()
    chosen = of_kind(prepared(mind, view_of(registry, state)), "intent_chosen")
    assert [(c["kind"], c["why"]) for c in chosen] == [("work", "self")]


@pytest.mark.req("REQ-AGT-014")
def test_urgent_need_with_no_relief_during_an_llm_intention_asks_the_llm(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a need newly urgent while an LLM intention runs, with no relief the scorer may
    choose, goes to the LLM (the intention waits as interrupted), and the scorer's other
    choice (work) does not take over."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, nodes=BUSHES)
    storehouse(state, {"berries": 5})
    take_banned(state)
    mind = routing_mind()
    watch = Intent(kind="keep_watch", fields={"hours": "2"}, reason="r")
    plan = Plan(goal="keep_watch", steps=(Step(action="keep_watch"),) * 4, reason="r")
    record = Record(
        planned_tick=NOON - 1,
        intent=watch,
        plan=plan,
        llm_intent=True,
        above=["eat"],
    )
    mind.records["a"] = record
    state.villagers["a"].needs["hunger"] = CONFIG.urgent_at["eat"] + 1
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "intent_chosen") == []
    assert mind.asked["a"].why == "no relief: eat"
    assert record.interrupted == watch


# -- Fix 4: one sleep bout a night -----------------------------------------------------------

NIGHT = 22 * 60  # 22:00 on day 0
NIGHT_TICKS = 8 * 60  # until 06:00


def sleep_plan(registry: Registry, state: WorldState) -> Plan | Unexpandable:
    view = view_of(registry, state)
    ana = state.villagers["a"]
    sleep = Intent(kind="sleep", fields={}, reason="r")
    return expand(view, ana, sleep, catalog_for(view, ana), CONFIG)


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(
    ("tick", "fatigue", "pos", "steps"),
    [
        (NOON, 30.0, (3, 3), (Step(action="sleep"),)),
        (NIGHT, 0.5, (3, 3), (Step(action="sleep"),)),
        (NIGHT, 30.0, (3, 3), (Step(action="sleep"),)),
        (NIGHT, 0.0, (3, 3), (Step(action="go_home"), Step(action="rest", qty=8))),
        (NIGHT, 0.0, (10, 1), (Step(action="rest", qty=8),)),
        (5 * 60 + 30, 0.0, (10, 1), (Step(action="rest", qty=1),)),
        (21 * 60 + 1, 0.0, (10, 1), (Step(action="rest", qty=9),)),
    ],
)
def test_a_rested_villager_rests_until_the_night_ends(
    registry: Registry,
    make_world: MakeWorld,
    tick: int,
    fatigue: float,
    pos: tuple[int, int],
    steps: tuple[Step, ...],
) -> None:
    """AC2: sleep relieves tiredness while there is some; a villager already rested (who would
    wake at once) goes home and rests until night_to instead, in whole hours, so no sleep
    lasts zero ticks."""
    state = ana_in(make_world, {"fatigue": fatigue}, tick=tick)
    state.villagers["a"].pos = Coord(*pos)
    plan = sleep_plan(registry, state)
    assert isinstance(plan, Plan) and plan.steps == steps


@pytest.mark.req("REQ-AGT-013")
def test_sleep_when_rested_by_day_is_not_possible(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1/AC3: by day a rested villager cannot sleep: the planner says so, and the menu
    shows sleep as not possible with that reason."""
    state = ana_in(make_world)
    assert sleep_plan(registry, state) == Unexpandable(RESTED)
    menu = menu_of(registry, state)
    assert menu.unavailable["sleep"] == f"sleep is not possible now: {RESTED}"


def night_of(registry: Registry, make_world: MakeWorld, fatigue: float) -> list[str]:
    """Ana, idle at 22:00 with `fatigue`, through the night to 06:00: her sleep events."""
    from pericles.core.engine import Engine

    state = ana_in(make_world, {"fatigue": fatigue}, tick=NIGHT)
    engine = Engine(registry, default_config())
    mind = routing_mind()
    mind.records["a"] = Record(planned_tick=NIGHT - 60)
    kinds: list[str] = []
    index = NodeIndex(state.nodes.values(), CONFIG.index_cell)
    for _ in range(NIGHT_TICKS):
        view = View(engine.context, state, CONFIG, index, {})
        ana = state.villagers["a"]
        mind.prepare(view, [ana])
        mind.take_events()
        decision = mind.decide(view, ana)
        state, events = engine.step(state, [] if decision is None else [decision.intent])
        mind.observe(state, events)
        kinds += [
            e.kind for e in events if e.kind in ("fell_asleep", "woke") and e.data["actor"] == "a"
        ]
    return kinds


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize("fatigue", [0.0, 20.0, 60.0])
def test_a_night_has_at_most_one_sleep_bout(
    registry: Registry, make_world: MakeWorld, fatigue: float
) -> None:
    """AC1: the live churn (rested villagers falling asleep and waking every tick from 22:00
    to 05:59). Rested, the villager does not sleep at all; tired, she sleeps once, until
    rested, and then rests: at most one bout a night."""
    kinds = night_of(registry, make_world, fatigue)
    assert kinds.count("fell_asleep") <= 1
    assert kinds.count("fell_asleep") == (0 if fatigue == 0.0 else 1)


# -- Fix round 1 -----------------------------------------------------------------------------

COLD = {"cold": ACT["shelter"] + 10}


def llm_mind(*texts: str, config: AgentConfig = CONFIG) -> IntentMind:
    """An intention mind whose LLM answers Ana's requests with `texts`, the last repeated."""
    backend = FakeBackend([FakeRule(tuple(texts), kind="plan", villager="a")])
    template = load_template(config.intent_template)
    return IntentMind(
        "m", gateway(backend).complete_all, ScriptedMind(), config, 7, template, Social(), None
    )


@pytest.mark.req("REQ-AGT-014")
def test_homeless_and_cold_builds_a_house_by_the_scorer(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1/AC2: cold is relieved at home, so for a homeless villager building their house is
    the relief: the scorer chooses build_my_house, and cold is not unrelieved."""
    state = ana_in(make_world, COLD, home=None)
    state.buildings.pop("h0")  # no house with a free bed: shelter cannot be done
    storehouse(state, {"wood": 20, "stone": 10})
    view = view_of(registry, state)
    ana = state.villagers["a"]
    found = scored(view, ana, catalog_for(view, ana), CONFIG)
    assert found.choice == Intent(kind="build_my_house", fields={}, reason=SCORER_REASON)
    assert found.unrelieved == ()
    mind = routing_mind()
    chosen = of_kind(prepared(mind, view), "intent_chosen")
    assert [(c["kind"], c["decided_by"]) for c in chosen] == [("build_my_house", "scorer")]


@pytest.mark.req("REQ-AGT-014")
def test_homeless_and_cold_with_nothing_buildable_goes_to_the_llm(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: with no house to move into and none that can be built (the mint needs iron, which
    can be neither taken nor gathered), cold has no relief: the LLM decides, and the route
    names the need."""
    config = replace(CONFIG, house_building="mint")
    state = ana_in(make_world, COLD, home=None)
    state.buildings.pop("h0")
    view = view_of(registry, state, config)
    ana = state.villagers["a"]
    assert scored(view, ana, catalog_for(view, ana), config).unrelieved == ("shelter",)
    mind = routing_mind(config)
    prepared(mind, view)
    assert mind.asked["a"].why == "no relief: shelter"


@pytest.mark.req("REQ-AGT-014")
def test_no_relief_names_every_unrelieved_need(registry: Registry, make_world: MakeWorld) -> None:
    """AC1/AC4: the route's reason names the needs with no relief, so analysis can count
    them by need."""
    state = ana_in(make_world, {**HUNGRY, **COLD}, home=None)
    state.buildings.pop("h0")
    config = replace(CONFIG, house_building="mint")
    mind = routing_mind(config)
    prepared(mind, view_of(registry, state, config))
    assert mind.asked["a"].why == "no relief: eat, shelter"


@pytest.mark.req("REQ-AGT-014")
def test_an_urgent_need_the_scorer_can_relieve_goes_first(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: hunger has no relief, but tiredness is urgent and sleep relieves it: the scorer
    sleeps; the unrelieved hunger does not send this decision to the LLM."""
    tired = {**HUNGRY, "fatigue": CONFIG.urgent_at["sleep"] + 1}
    state = ana_in(make_world, tired)
    mind = routing_mind()
    chosen = of_kind(prepared(mind, view_of(registry, state)), "intent_chosen")
    assert [(c["kind"], c["decided_by"]) for c in chosen] == [("sleep", "scorer")]
    assert mind.asks == []


@pytest.mark.req("REQ-AGT-014")
def test_urgent_need_mid_intention_routes_on_the_need_that_fired(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: while an LLM intention runs, tiredness turns urgent and sleep relieves it; hunger
    is pressing with no relief but did not fire. The scorer's sleep cuts in, not the LLM."""
    state = ana_in(make_world, {**HUNGRY, "fatigue": CONFIG.urgent_at["sleep"] + 1})
    mind = routing_mind()
    watch = Intent(kind="keep_watch", fields={"hours": "2"}, reason="r")
    plan = Plan(goal="keep_watch", steps=(Step(action="keep_watch"),) * 4, reason="r")
    mind.records["a"] = Record(
        planned_tick=NOON - 1,
        intent=watch,
        plan=plan,
        llm_intent=True,
        above=["eat"],
    )
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["why"]) for c in chosen] == [("sleep", "urgent")]
    assert mind.asks == []


@pytest.mark.req("REQ-AGT-014")
def test_a_failing_llm_does_not_freeze_an_unrelieved_villager(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: hungry under a take ban, the LLM answers nothing valid, so the villager rests and
    is not asked again within fallback_rest_hours. Inside that rest the scorer still acts: a
    no-relief decision with a scorer choice falls to the scorer (Settled 3), so she works."""
    state = ana_in(make_world, HUNGRY, nodes=BUSHES)
    storehouse(state, {"berries": 5})
    take_banned(state)
    mind = llm_mind("not json")
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "mind_fallback")
    record = mind.records["a"]
    assert record.rest_until > NOON and record.plan is None
    state.tick = NOON + 1
    record.pending.append("idle")
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["decided_by"], c["why"]) for c in chosen] == [
        ("work", "scorer", "resting")
    ]
    assert record.plan is not None
    assert mind.decide(view_of(registry, state), state.villagers["a"]) is not None


# -- Fix round 1: kinds with several fields --------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_take_with_a_full_load_is_not_on_the_menu(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a kind with several fields is listed only if some combination of its values
    expands. Under Ada's full load nothing can be taken; with room, take is listed, with the
    items its stores hold (Task 15d)."""
    state = ana_in(make_world, HUNGRY, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 5})
    assert "take" not in kinds(menu_of(registry, state))
    state.villagers["a"].inventory = Inventory({"wood": 10})
    menu = menu_of(registry, state)
    take = menu.option("take")
    assert take is not None
    items = {f.name: f.values for f in take.fields}["item"]
    assert items == ("berries",)  # s0 holds berries only


@pytest.mark.req("REQ-AGT-013")
def test_take_with_no_room_is_unexpandable(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the planner gives no take the villager has no room to carry."""
    state = ana_in(make_world, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 5})
    view = view_of(registry, state)
    ana = state.villagers["a"]
    take = Intent(kind="take", fields={"store": "s0", "item": "berries"}, reason="r")
    assert expand(view, ana, take, catalog_for(view, ana), CONFIG) == Unexpandable(
        "no room to carry berries"
    )


@pytest.mark.req("REQ-AGT-013")
def test_the_existence_check_is_bounded(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: at most `intent_menu_max_checks` combinations are tried per kind; past that the
    kind is listed and left to the planner, so building the menu stays cheap."""
    state = ana_in(make_world, carrying=FULL_OF_WOOD)
    storehouse(state, {"berries": 5, "fish": 5})
    view = view_of(registry, state)
    ana = state.villagers["a"]
    one = replace(CONFIG, intent_menu_max_checks=1)
    menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=one)
    assert "take" in kinds(menu)  # one try found nothing, so it is the planner's to judge
    menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG)
    assert "take" not in kinds(menu)


# -- Task 15: what the second live check still found offered but impossible -----------------

HALLED = {"town_hall_building": "town_hall", "assembly_enabled": True}
RESOLUTION = Intent(kind="propose_resolution", fields={"where": "meeting", "text": "Feast."})


def hall_world(make_world: MakeWorld) -> WorldState:
    """Ana at (3, 3), at noon, with a complete town hall b1 at (5, 5) (llama's only hall)."""
    state = ana_in(make_world)
    state.buildings["b1"] = Building(
        "b1", "town_hall", Coord(5, 5), Ownership("communal"), complete=True
    )
    return state


def civic_view(registry: Registry, state: WorldState, **cfg: Any) -> View:
    ctx = Context.build(registry, default_config(**{**HALLED, **cfg}))
    return View(ctx, state, CONFIG, NodeIndex(state.nodes.values(), CONFIG.index_cell), {})


def venues_on(view: View, kind: str = "propose_resolution") -> tuple[str, ...] | str:
    """The `where` values `kind` offers on Ana's menu, or why it is not possible now."""
    ana = view.state.villagers["a"]
    menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG)
    option = menu.option(kind)
    if option is None:
        return menu.unavailable.get(kind, "left out")
    where = {f.name: f.values for f in option.fields}["where"]
    assert where is not None
    return where


def refusal_of(view: View) -> Unexpandable | Plan:
    ana = view.state.villagers["a"]
    return expand(view, ana, RESOLUTION, catalog_for(view, ana), CONFIG)


@pytest.mark.req("REQ-AGT-013")
def test_a_meeting_is_offered_only_when_the_engine_would_take_the_call(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: llama's refused proposals. A meeting is a `where` value only while core's own check
    of a call (`meetings._call_problem`, asked as if Ana stood at the hall) would accept it:
    not while a meeting is pending at the hall (Elin, tick 1931), within the caller's cooldown
    (Elin, tick 2328, after her call at 1930) or once the village called its meetings for the
    day (Dov, tick 3600). The planner says the same, in plain words."""
    from pericles.core.meetings import Meeting

    state = hall_world(make_world)
    view = civic_view(registry, state)
    assert venues_on(view) == ("meeting", "assembly")
    found = refusal_of(view)
    assert isinstance(found, Plan) and found.steps[0].action == "call_meeting"
    pending = Meeting.single("meeting-2", "b", "proposal", "Store.", {}, NOON + 120, "b1", ["a"])
    state.meetings.pending["meeting-2"] = pending
    assert venues_on(civic_view(registry, state)) == ("assembly",)
    assert refusal_of(civic_view(registry, state)) == Unexpandable(
        "a meeting is already called at b1"
    )
    del state.meetings.pending["meeting-2"]
    state.meetings.last_call["a"] = NOON - 398
    assert venues_on(civic_view(registry, state)) == ("assembly",)
    assert refusal_of(civic_view(registry, state)) == Unexpandable(
        "you called a meeting not long ago"
    )
    assert venues_on(civic_view(registry, state, meeting_cooldown_hours=6.0)) == (
        "meeting",
        "assembly",
    )
    del state.meetings.last_call["a"]
    state.meetings.call_ticks = [NOON - 300, NOON - 60]  # two calls today, by others
    assert venues_on(civic_view(registry, state)) == ("assembly",)
    assert refusal_of(civic_view(registry, state)) == Unexpandable(
        "the village has called as many meetings as it may today"
    )
    assert venues_on(civic_view(registry, state, max_meetings_per_day=3)) == (
        "meeting",
        "assembly",
    )
    state.meetings.call_ticks = [NOON - 24 * 60]  # yesterday's call does not count
    assert venues_on(civic_view(registry, state)) == ("meeting", "assembly")


@pytest.mark.req("REQ-AGT-013")
def test_with_no_venue_the_proposals_say_why(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with the assembly off and the call refused, no proposal or election is listed;
    each is not possible now, for the engine's reason."""
    state = hall_world(make_world)
    state.meetings.last_call["a"] = NOON - 10
    view = civic_view(registry, state, assembly_enabled=False)
    for kind in ("propose_resolution", "propose_project", "elect"):
        assert venues_on(view, kind) == (
            f"{kind} is not possible now: you called a meeting not long ago"
        )


@pytest.mark.req("REQ-AGT-013")
def test_the_call_check_is_core_s_own(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the menu's verdict on a call is core's: for each refusal core gives a call made at
    the hall, the menu leaves the meeting out, and where core accepts, it offers it."""
    from dataclasses import replace as copy

    from pericles.core.intents import CallMeeting
    from pericles.core.meetings import Meeting, _call_problem

    cases: list[Callable[[WorldState], None]] = [
        lambda s: None,
        lambda s: s.meetings.pending.__setitem__(
            "m", Meeting.single("m", "b", "proposal", "x", {}, NOON + 9, "b1", ["a"])
        ),
        lambda s: s.meetings.last_call.__setitem__("a", NOON - 1),
        lambda s: setattr(s.meetings, "call_ticks", [NOON - 2, NOON - 1]),
    ]
    for case in cases:
        state = hall_world(make_world)
        case(state)
        view = civic_view(registry, state)
        there = copy(state.villagers["a"], pos=Coord(5, 5))
        at_hall = copy(state, villagers={**state.villagers, "a": there})
        call = CallMeeting("a", "proposal", "Feast.", {})
        accepted = _call_problem(view.ctx, at_hall, call) is None
        assert ("meeting" in venues_on(view)) == accepted
        assert isinstance(refusal_of(view), Plan) == accepted


@pytest.mark.req("REQ-AGT-013")
def test_a_gather_job_is_offered_only_with_a_source_in_reach(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the `work: berries` live case ("no berries source within reach", 12 times in the
    tick it was chosen). The planner judges a gather job as the executor does
    (`rules.first_reachable`): with the only bush beyond `node_search_radius`, or picked bare,
    berries is not a job on the menu, the scorer does not choose it, and work, give and craft
    steps that would gather it are unexpandable with the executor's words."""
    far = (Node("n0", "berry_bush", Coord(13, 13), 20),)
    for nodes, config in (
        (BUSHES, replace(CONFIG, node_search_radius=1)),
        ((replace(BUSHES[0], stock=0),), CONFIG),
        (far, replace(CONFIG, node_search_radius=5)),
    ):
        state = ana_in(make_world, carrying={"berries": 1}, nodes=nodes)
        state.villagers["b"].pos = Coord(4, 3)  # Bram beside her, to give to
        view = view_of(registry, state, config)
        ana = state.villagers["a"]
        catalog = catalog_for(view, ana)
        assert "berries" in catalog.targets["gather"]  # the catalog judges content only
        menu = menu_for(view, ana, catalog, carry_on=False, config=config)
        work = menu.option("work")
        assert work is None or "berries" not in (work.fields[0].values or ())
        out = Unexpandable("no berries source within reach")
        job = Intent(kind="work", fields={"job": "berries"})
        assert expand(view, ana, job, catalog, config) == out
        give = Intent(kind="give", fields={"person": "b", "item": "berries", "qty": "3"})
        assert expand(view, ana, give, catalog, config) == out
        choice = score(view, ana, catalog, config)
        assert choice is None or choice.fields.get("job") != "berries"
    state = ana_in(make_world, nodes=BUSHES)
    view = view_of(registry, state)
    ana = state.villagers["a"]
    work = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG).option("work")
    assert work is not None and "berries" in (work.fields[0].values or ())


@pytest.mark.req("REQ-AGT-013")
def test_give_offers_only_items_carried(registry: Registry, make_world: MakeWorld) -> None:
    """AC1 (valid values): give's items are the ones Ana carries, in the catalog's order, its
    quantities as before; carrying nothing, give is not on the menu."""
    state = ana_in(make_world, carrying={"wood": 4, "berries": 2})
    storehouse(state, {"stone": 9, "fish": 3})
    state.villagers["b"].pos = Coord(4, 3)
    give = menu_of(registry, state).option("give")
    assert give is not None
    values = {f.name: f.values for f in give.fields}
    assert values["item"] == ("berries", "wood")
    assert values["qty"] == tuple(str(n) for n in range(1, CONFIG.intent_give_max_qty + 1))
    state.villagers["a"].inventory = Inventory()
    assert "give" not in kinds(menu_of(registry, state))


@pytest.mark.req("REQ-AGT-013")
def test_a_build_brings_only_what_has_a_source_in_reach(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1/AC2: a house's materials are gathered only from a source in reach; one out of reach
    waits for a later round while the rest is fetched. With nothing to bring and nothing in
    hand, building is unexpandable for the first such reason; with some in hand, it delivers."""
    build = Intent(kind="build_my_house", reason="r")

    def plan_of(state: WorldState) -> Plan | Unexpandable:
        view = view_of(registry, state)
        ana = state.villagers["a"]
        return expand(view, ana, build, catalog_for(view, ana), CONFIG)

    trees = (Node("t0", "tree", Coord(5, 3), 20),)
    state = ana_in(make_world, home=None, nodes=trees)
    state.buildings.pop("h0")
    found = plan_of(state)
    assert isinstance(found, Plan)
    assert [(s.action, s.target) for s in found.steps] == [("gather", "wood"), ("build", "house")]
    state = ana_in(make_world, home=None)
    state.buildings.pop("h0")
    assert plan_of(state) == Unexpandable("no stone source within reach")
    state.villagers["a"].inventory = Inventory({"wood": 2})
    found = plan_of(state)
    assert isinstance(found, Plan) and [s.action for s in found.steps] == ["build"]


@pytest.mark.req("REQ-AGT-013")
def test_a_call_goes_to_the_nearest_hall_that_would_take_it(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1/AC2: with a meeting pending at the nearest hall, the call goes to the next one that
    would take it; with every hall refusing, the reason is the nearest hall's; a refusal core
    gives no plain words for is named by its code."""
    from pericles.agents.meeting_call import call_refusal
    from pericles.core.meetings import Meeting

    state = hall_world(make_world)
    for hid, at in (("b3", Coord(2, 10)), ("b2", Coord(10, 3))):  # 8 and 7 away
        state.buildings[hid] = Building(hid, "town_hall", at, Ownership("communal"), complete=True)
    for hid in ("b1", "b2"):
        meeting = Meeting.single(f"m-{hid}", "b", "proposal", "x", {}, NOON + 99, hid, ["a"])
        state.meetings.pending[meeting.id] = meeting
    found = refusal_of(civic_view(registry, state))
    assert isinstance(found, Plan) and found.steps[0].target == "b3"
    state.meetings.pending["m-b3"] = replace(state.meetings.pending["m-b2"], town_hall="b3")
    assert refusal_of(civic_view(registry, state)) == Unexpandable(
        "a meeting is already called at b1"
    )
    state.meetings.pending.clear()
    state.villagers["a"].model = None
    view = civic_view(registry, state)
    assert call_refusal(view, state.villagers["a"], "b2") == (
        "a meeting cannot be called at b2 now (no_model)"
    )


# -- Task 15d: take lists only stores that hold something, and what they hold ----------------


@pytest.mark.req("REQ-AGT-013")
def test_take_offers_only_stores_that_hold_something_and_their_items(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1 (valid values): Dov's live case, `take` wood from b11 when his prompt showed "Greta's
    house: nothing (b11)". Take's stores are the visible stores holding an item (others' stores
    included: whether to take is the model's choice), its items those a listed store holds, as
    `View.held` counts them; with every visible store empty, take is not on the menu."""
    state = ana_in(make_world)
    # the communal house h0, in sight and holding nothing, is Dov's b11
    state.buildings["h0"] = replace(state.buildings["h0"], origin=Coord(0, 0))
    storehouse(state, {"berries": 5, "stone": 0})
    state.buildings["s1"] = Building(
        "s1", "storehouse", Coord(0, 6), Ownership("communal"), complete=True
    )
    state.buildings["s2"] = Building(
        "s2",
        "storehouse",
        Coord(9, 3),
        Ownership("personal", ("b",)),
        complete=True,
        storage=Inventory({"wood": 1}),  # one is enough to take
    )
    view = view_of(registry, state)
    ana = state.villagers["a"]
    assert {"h0", "s0", "s1", "s2"} <= set(catalog_for(view, ana).stores)
    take = menu_of(registry, state).option("take")
    assert take is not None
    values = {f.name: f.values for f in take.fields}
    assert values == {"store": ("s0", "s2"), "item": ("berries", "wood")}
    state.buildings["s0"].storage = Inventory()
    state.buildings["s2"].storage = Inventory()
    assert "take" not in kinds(menu_of(registry, state))
