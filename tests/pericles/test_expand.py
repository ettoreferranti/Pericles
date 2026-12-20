"""The step planner: an intention becomes today's plan steps (REQ-AGT-013)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import HOURS_PER_DAY, AgentConfig
from pericles.agents.expand import NOTHING_TO_STORE, RECIPES, Unexpandable, expand, still_possible
from pericles.agents.intents import CARRY_ON, INTENT_KINDS, NONE_VALUE, Intent, menu_for
from pericles.agents.intents_civic import TOPIC_OF
from pericles.agents.plan import Catalog, Plan, Step, catalog_for, check_plan
from pericles.agents.view import Memory, NodeIndex, View
from pericles.core import offices
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.contracts import Contract
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory, Tool
from pericles.core.laws import Law
from pericles.core.meetings import Meeting
from pericles.core.nodes import Node
from pericles.core.offices import Office, Permission
from pericles.core.permissions import Detention
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 24] * 16
CONFIG = AgentConfig()
CFG: dict[str, Any] = {
    "board_building": "board",
    "town_hall_building": "town_hall",
    "assembly_enabled": True,
}
GUARD = Office(
    id="",
    name="Guard",
    duties="Keep the peace.",
    permissions=(
        Permission("fine"),
        Permission("confiscate"),
        Permission("detain", max_hours=3.0),
        Permission("spend_communal", item="berries", limit=5, every_days=1),
    ),
)
ENACT = {"op": "enact", "law": {"text": "A rule.", "mode": "by_villagers"}}


def ctx_of(registry: Registry, **cfg: Any) -> Context:
    return Context.build(registry, default_config(**{**CFG, **cfg}))


def view_of(
    registry: Registry, state: WorldState, config: AgentConfig = CONFIG, **cfg: Any
) -> View:
    ctx = ctx_of(registry, **cfg)
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def world(registry: Registry, make_world: MakeWorld) -> WorldState:
    """Ana (model, hungry, carrying berries and an axe, home hs) at (3,1) by the town hall h0,
    which stores an axe; a berry bush, a tree and a boulder in reach; a board b0; a communal
    storehouse s0 (6 away) with berries, wood, stone and an axe; Ana's own empty storehouse s1
    (7 away); Bo and Cy (models) in sight.
    Ana holds the one seat of a Guard office with every power, knows law-1, is invited to
    meeting-1 (at the far town hall h9), is party to contract-1, and Bo is detained."""
    ana = Villager(
        "a",
        "Ana",
        Coord(3, 1),
        model="m",
        sex="female",
        needs={"hunger": 60.0},
        inventory=Inventory({"berries": 3}, [Tool("axe", 3)]),
        home="hs",
    )
    bo = Villager("b", "Bo", Coord(5, 1), model="m", sex="male")
    cy = Villager("c", "Cy", Coord(6, 2), model="m", sex="female")
    sources = (
        Node("n0", "berry_bush", Coord(10, 6), 20),
        Node("t0", "tree", Coord(12, 6), 20),
        Node("r0", "boulder", Coord(14, 6), 20),
    )
    state = make_world(ROWS, [ana, bo, cy], sources)
    communal = Ownership("communal")
    hall = Inventory(tools=[Tool("axe", 3)])  # the hall stores too, and is the nearest store
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), communal, complete=True, storage=hall
    )
    state.buildings["b0"] = Building("b0", "board", Coord(6, 4), communal, complete=True)
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(8, 0),
        communal,
        complete=True,
        storage=Inventory({"berries": 20, "wood": 30, "stone": 10}, [Tool("axe", 3)]),
    )
    mine = Ownership("personal", ("a",))
    state.buildings["s1"] = Building("s1", "storehouse", Coord(3, 8), mine, complete=True)
    state.buildings["hs"] = Building("hs", "house", Coord(12, 1), mine, complete=True)
    state.next_building = 5
    ctx = ctx_of(registry)
    assert offices.create(ctx, state, GUARD, None, EventSink(state.tick)) is None
    oid = f"office-{state.next_office}"
    assert offices.seat(ctx, state, oid, "a", None, None, EventSink(state.tick)) is None
    state.office_knowledge["a"] = [oid]
    state.laws["law-1"] = Law("law-1", 1, "No taking.", "villagers", 0, "by_villagers")
    state.law_knowledge["a"] = {"law-1": 1}
    # meeting-1 is at a far town hall h9, so the engine would still take a call at h0
    state.buildings["h9"] = Building("h9", "town_hall", Coord(20, 12), communal, complete=True)
    meeting = Meeting.single("meeting-1", "b", "law", "A rule.", ENACT, 120, "h9", ["a", "b"])
    state.meetings.pending["meeting-1"] = meeting
    state.contracts["contract-1"] = Contract(
        id="contract-1",
        parties=("a", "village"),
        gives={"a": {"berries": 1}, "village": {}},
        period_days=1,
        start_tick=0,
        end_tick=None,
        notice_days=None,
        auto_pay=False,
        made_by="dialogue",
    )
    state.detentions["b"] = Detention("b", "a", oid, "h0", 0, 10, "x")
    return state


def setting(registry: Registry, make_world: MakeWorld) -> tuple[View, Villager, Catalog]:
    state = world(registry, make_world)
    view = view_of(registry, state)
    ana = state.villagers["a"]
    return view, ana, catalog_for(view, ana)


def intent(kind: str, **fields: Any) -> Intent:
    return Intent(kind=kind, fields=fields, reason="Because.")


def first_values(view: View, ana: Villager, catalog: Catalog) -> dict[str, dict[str, Any]]:
    """Every kind on the menu with the first menu value of each field (a list field gets a
    one-value list, a text field short text)."""
    menu = menu_for(view, ana, catalog, carry_on=True, config=CONFIG)
    found = {}
    for option in menu.options:
        values: dict[str, Any] = {}
        for f in option.fields:
            if f.values is None:
                values[f.name] = "Hear me."
            else:
                values[f.name] = [f.values[0]] if f.many else f.values[0]
        found[option.kind] = values
    return found


def payload_of(plan: Plan) -> tuple[str, dict[str, Any]]:
    step = plan.steps[-1]
    assert step.topic is not None and step.payload is not None
    return step.topic, step.payload


@pytest.mark.req("REQ-AGT-013")
def test_every_expansion_passes_check_plan(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (no mechanical errors): in a world where every option is offered, each kind with the
    first menu value of every field expands to a plan that check_plan accepts, and each civic
    payload passes core's payload check (with Ana as proposer)."""
    state = world(registry, make_world)
    # an unfinished village mill, the storehouse holding what it needs
    state.buildings["m1"] = Building("m1", "mill", Coord(16, 8), Ownership("communal"))
    view = view_of(registry, state)
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    ana.inventory.add(registry, "hide", 1)  # something to store: the berries are her day's food
    chosen = first_values(view, ana, catalog)
    assert set(chosen) == set(INTENT_KINDS)
    # the first get_item equals the first give_item, which core rejects as a contract
    chosen["propose_contract"]["get_item"] = NONE_VALUE
    # the first office is not the village's to name
    chosen["propose_tax"]["office"] = NONE_VALUE
    for kind, fields in chosen.items():
        if kind == CARRY_ON:
            continue
        plan = expand(view, ana, intent(kind, **fields), catalog, CONFIG)
        assert isinstance(plan, Plan), (kind, plan)
        assert (
            check_plan(plan, catalog, CONFIG.max_plan_steps, max_build_hours=HOURS_PER_DAY) is None
        ), kind
        assert (plan.goal, plan.reason) == (kind, "Because.")
        if kind in TOPIC_OF:
            topic, payload = payload_of(plan)
            assert topic == TOPIC_OF[kind]
            assert catalog.payload_check is not None
            assert catalog.payload_check(topic, payload) is None, kind
    assert set(RECIPES) == set(INTENT_KINDS)


@pytest.mark.req("REQ-AGT-013")
def test_carry_on_is_unexpandable(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: carry_on is the scorer's moment, never a plan."""
    view, ana, catalog = setting(registry, make_world)
    assert expand(view, ana, intent(CARRY_ON), catalog, CONFIG) == Unexpandable("carry on")


@pytest.mark.req("REQ-AGT-013")
def test_eat_fetches_from_own_store_when_none_carried(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: with food carried, eat is one plain step; with none, it names the nearest store
    Ana may use that holds food, and that food."""
    view, ana, catalog = setting(registry, make_world)
    assert expand(view, ana, intent("eat"), catalog, CONFIG) == Plan(
        goal="eat", steps=(Step(action="eat"),), reason="Because."
    )
    ana.inventory.items.clear()
    state = view.state
    state.buildings["s1"].storage.items["bread"] = 1  # Ana's own store, farther than s0
    plan = expand(view, ana, intent("eat"), catalog_for(view, ana), CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps == (Step(action="eat", target="s0", item="berries"),)
    state.buildings["s0"].storage.items.pop("berries")
    plan = expand(view_of(registry, state), ana, intent("eat"), catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps == (Step(action="eat", target="s1", item="bread"),)


@pytest.mark.req("REQ-AGT-013")
def test_eat_without_food_is_unexpandable(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: no food carried and none in a store Ana may use and can see: a plain reason."""
    view, ana, catalog = setting(registry, make_world)
    ana.inventory.items.clear()
    view.state.buildings["s0"].storage.items.pop("berries")
    fresh = view_of(registry, view.state)
    assert expand(fresh, ana, intent("eat"), catalog, CONFIG) == Unexpandable(
        "no food you may use within reach"
    )


@pytest.mark.req("REQ-AGT-013")
def test_propose_law_payload_passes_core_check(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: propose_law assembles core's enact payload from the flat fields."""
    view, ana, catalog = setting(registry, make_world)
    law = intent(
        "propose_law",
        where="meeting",
        text="No taking from the barn.",
        forbid="take",
        mode="on_detection",
        penalty="confiscate",
        penalty_item="wood",
        penalty_qty="3",
        beneficiary="village",
    )
    plan = expand(view, ana, law, catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps == (
        Step(
            action="call_meeting",
            target="h0",
            topic="law",
            text="No taking from the barn.",
            payload={
                "op": "enact",
                "law": {
                    "text": "No taking from the barn.",
                    "mode": "on_detection",
                    "penalty": {
                        "kind": "confiscate",
                        "items": {"wood": 3},
                        "beneficiary": "village",
                    },
                    "rule": {"hook": "forbid", "action": "take", "scope": None},
                },
            },
        ),
    )
    assert catalog.payload_check is not None
    assert catalog.payload_check(*payload_of(plan)) is None
    plain = law.model_copy(
        update={"fields": {**law.fields, "forbid": NONE_VALUE, "penalty": NONE_VALUE}}
    )
    plan = expand(view, ana, plain, catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert payload_of(plan)[1]["law"] == {
        "text": "No taking from the barn.",
        "mode": "on_detection",
        "penalty": None,
        "rule": None,
    }


@pytest.mark.req("REQ-AGT-013")
def test_penalty_without_item_is_unexpandable(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a law penalty with penalty_item none cannot be assembled: a plain reason."""
    view, ana, catalog = setting(registry, make_world)
    law = intent(
        "propose_law",
        where="meeting",
        text="No taking.",
        forbid="take",
        mode="by_villagers",
        penalty="fine",
        penalty_item=NONE_VALUE,
        penalty_qty="1",
        beneficiary="victim",
    )
    assert expand(view, ana, law, catalog, CONFIG) == Unexpandable(
        "a fine needs an item to pay it in"
    )


@pytest.mark.req("REQ-AGT-013")
def test_propose_office_assembles_permissions(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: permissions [fine, detain] become [{kind: fine}, {kind: detain, max_hours}], the
    detain limit from the settings; pay is item, qty and every_days."""
    view, ana, catalog = setting(registry, make_world)
    config = AgentConfig(intent_office_detain_hours=5.5)
    office = intent(
        "propose_office",
        where="meeting",
        name="Warden",
        duties="Keep the store.",
        seats="2",
        pay_item="berries",
        pay_qty="4",
        pay_every_days="3",
        permissions=["fine", "detain"],
        spend_item=NONE_VALUE,
    )
    plan = expand(view, ana, office, catalog, config)
    assert isinstance(plan, Plan)
    assert payload_of(plan) == (
        "office",
        {
            "op": "create",
            "office": {
                "name": "Warden",
                "duties": "Keep the store.",
                "seats": 2,
                "pay": {"item": "berries", "qty": 4, "every_days": 3},
                "permissions": [{"kind": "fine"}, {"kind": "detain", "max_hours": 5.5}],
            },
        },
    )
    assert catalog.payload_check is not None
    assert catalog.payload_check(*payload_of(plan)) is None


@pytest.mark.req("REQ-AGT-013")
def test_office_spend_power_and_no_pay(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: spend_communal takes spend_item and the configured limit and period; pay_item none
    leaves out the pay block; spend_communal with spend_item none is unexpandable."""
    view, ana, catalog = setting(registry, make_world)
    config = AgentConfig(intent_office_spend_limit=7, intent_office_spend_every_days=2)
    fields = {
        "where": "meeting",
        "name": "Cook",
        "duties": "Feed us.",
        "seats": "1",
        "pay_item": NONE_VALUE,
        "pay_qty": "4",
        "pay_every_days": "3",
        "permissions": ["spend_communal", "spend_communal"],
        "spend_item": "bread",
    }
    plan = expand(view, ana, intent("propose_office", **fields), catalog, config)
    assert isinstance(plan, Plan)
    assert payload_of(plan)[1]["office"] == {
        "name": "Cook",
        "duties": "Feed us.",
        "seats": 1,
        "permissions": [{"kind": "spend_communal", "item": "bread", "limit": 7, "every_days": 2}],
    }
    fields["spend_item"] = NONE_VALUE
    assert expand(view, ana, intent("propose_office", **fields), catalog, config) == Unexpandable(
        "a spend_communal power needs an item to spend"
    )


@pytest.mark.req("REQ-AGT-013")
def test_assembly_venue_uses_propose_topic(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: where=assembly queues the topic with propose_topic, with no town hall."""
    view, ana, catalog = setting(registry, make_world)
    resolution = intent("propose_resolution", where="assembly", text="Feast on midsummer.")
    plan = expand(view, ana, resolution, catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps == (
        Step(action="propose_topic", topic="proposal", text="Feast on midsummer.", payload={}),
    )
    assert check_plan(plan, catalog, CONFIG.max_plan_steps) is None


@pytest.mark.req("REQ-AGT-013")
def test_still_possible_reports_emptied_store(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: take stays possible while the store holds the item; once emptied, the reason says
    so. A take of an item the store never held is unexpandable with the same reason."""
    view, ana, catalog = setting(registry, make_world)
    take = intent("take", store="s0", item="wood")
    assert still_possible(view, ana, take, catalog) is None
    plan = expand(view, ana, take, catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps == (Step(action="take", target="s0", item="wood"),)
    view.state.buildings["s0"].storage.items.pop("wood")
    fresh = view_of(registry, view.state)
    assert still_possible(fresh, ana, take, catalog) == "s0 holds no wood"
    assert expand(fresh, ana, intent("take", store="s0", item="plank"), catalog, CONFIG) == (
        Unexpandable("s0 holds no plank")
    )


@pytest.mark.req("REQ-AGT-013")
def test_expand_is_deterministic(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the same intention in the same world expands to the same plan, kind by kind."""
    first = setting(registry, make_world)
    second = setting(registry, make_world)
    for kind, fields in first_values(*first).items():
        a = expand(*first[:2], intent(kind, **fields), first[2], CONFIG)
        b = expand(*second[:2], intent(kind, **fields), second[2], CONFIG)
        assert a == b, kind


@pytest.mark.req("REQ-AGT-013")
def test_elect_needs_a_seat_to_fill(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: electing into a full office without replacing someone, or replacing someone who
    does not hold that office, is unexpandable; replacing the holder works."""
    view, ana, catalog = setting(registry, make_world)
    oid = catalog.offices[0]
    elect = intent("elect", where="meeting", office=oid, person="b", replaces=NONE_VALUE)
    assert expand(view, ana, elect, catalog, CONFIG) == Unexpandable(
        f"{oid} is full: name a holder to replace"
    )
    other = elect.model_copy(update={"fields": {**elect.fields, "replaces": "c"}})
    assert expand(view, ana, other, catalog, CONFIG) == Unexpandable(f"c does not hold {oid}")
    swap = elect.model_copy(update={"fields": {**elect.fields, "replaces": "a"}})
    plan = expand(view, ana, swap, catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert payload_of(plan) == ("election", {"office_id": oid, "assign": "b", "replaces": "a"})


@pytest.mark.req("REQ-AGT-013")
def test_contract_duration_outside_core_limits_is_unexpandable(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a configured contract duration shorter than the period or longer than core's
    max_contract_duration_days is unexpandable; within them it is the payload's."""
    view, ana, catalog = setting(registry, make_world)
    deal = intent(
        "propose_contract",
        where="meeting",
        give_item="wood",
        give_qty="2",
        get_item="berries",
        get_qty="5",
        every_days="3",
    )
    longest = view.ctx.config.max_contract_duration_days
    assert isinstance(
        expand(view, ana, deal, catalog, AgentConfig(intent_contract_duration_days=longest)), Plan
    )
    for days in (2, longest + 1):
        config = AgentConfig(intent_contract_duration_days=days)
        assert expand(view, ana, deal, catalog, config) == Unexpandable(
            f"a contract lasts from 3 to {longest} days"
        )
    config = AgentConfig(
        intent_contract_duration_days=3,
        intent_contract_notice_days=1,
        intent_contract_auto_pay=False,
    )
    plan = expand(view, ana, deal, catalog, config)
    assert isinstance(plan, Plan)
    assert payload_of(plan) == (
        "contract",
        {
            "party": "a",
            "party_gives": {"wood": 2},
            "village_gives": {"berries": 5},
            "period_days": 3,
            "duration_days": 3,
            "notice_days": 1,
            "auto_pay": False,
        },
    )


def steps_of(view: View, ana: Villager, catalog: Catalog, kind: str, **fields: Any) -> Any:
    found = expand(view, ana, intent(kind, **fields), catalog, CONFIG)
    return found.steps if isinstance(found, Plan) else found


@pytest.mark.req("REQ-AGT-013")
def test_self_and_social_recipes_give_exact_steps(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: each self and social kind expands to its recipe's exact steps in the world."""
    view, ana, catalog = setting(registry, make_world)

    def run(kind: str, **fields: Any) -> Any:
        return steps_of(view, ana, catalog, kind, **fields)

    ana.needs["fatigue"] = 30.0
    assert run("sleep") == (Step(action="sleep"),)
    ana.needs["fatigue"] = 0.0
    assert run("store") == Unexpandable(NOTHING_TO_STORE)  # 3 berries: less than a day's food
    ana.inventory.add(registry, "hide", 1)
    assert run("store") == (Step(action="store"),)
    ana.inventory.remove("hide", 1)
    assert run("shelter") == (Step(action="go_home"),)
    assert run("go_home") == (Step(action="go_home"),)
    assert run("work", job="berries") == (
        Step(action="gather", target="berries"),
        Step(action="store", target="berries"),
    )
    # 30 carry limit: 2.6 carried, then 4 stone (12) and as much wood as fits (7, 14)
    assert run("build_my_house") == (
        Step(action="take", target="stone", qty=4),
        Step(action="take", target="wood", qty=7),
        Step(action="build", target="house"),
    )
    assert run("talk", person="c", about="the harvest") == (Step(action="talk", target="c"),)
    assert run("court", person="b") == (Step(action="court", target="b"),)
    assert run("inspect", store="s1") == (Step(action="inspect", target="s1"),)
    assert run("intervene", person="c") == (Step(action="intervene", target="c"),)
    assert run("give", person="c", item="berries", qty="2") == (
        Step(action="give", target="c", item="berries", qty=2),
    )
    assert run("give", person="c", item="wood", qty="3") == (
        Step(action="take", target="wood", qty=3),
        Step(action="give", target="c", item="wood", qty=3),
    )
    assert run("give", person="c", item="plank", qty="1") == Unexpandable(
        "no plank to take or gather"
    )
    assert run("give", person="c", item="stone", qty="10") == Unexpandable(
        "no room to carry 10 stone"
    )
    assert run("post", text="  Market at noon.  ") == (Step(action="post", text="Market at noon."),)
    assert run("post", text="   ") == Unexpandable("the notice is empty")


@pytest.mark.req("REQ-AGT-013")
def test_work_crafts_with_fetched_inputs(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a craft job fetches its missing inputs first and stores every output."""
    view, ana, catalog = setting(registry, make_world)
    view.state.villagers["a"].knowledge |= set(registry.technologies)
    catalog = catalog_for(view, ana)
    assert steps_of(view, ana, catalog, "work", job="saw_planks") == (
        Step(action="take", target="wood", qty=1),
        Step(action="craft", target="saw_planks"),
        Step(action="store", target="plank"),
    )
    assert steps_of(view, ana, catalog, "work", job="no_such_job") == Unexpandable(
        "no_such_job cannot be gathered or crafted now"
    )


@pytest.mark.req("REQ-AGT-013")
def test_build_continues_a_site_with_what_it_still_needs(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: with a house site under way, only its remaining cost is fetched, less what is
    carried; a villager carrying all of it just builds."""
    view, ana, catalog = setting(registry, make_world)
    state = view.state
    state.buildings["site"] = Building(
        "site", "house", Coord(16, 8), Ownership("personal", ("a",)), delivered={"wood": 8}
    )
    ana.inventory.items["stone"] = 1
    fresh = view_of(registry, state)
    assert steps_of(fresh, ana, catalog, "build_my_house") == (
        Step(action="take", target="stone", qty=3),
        Step(action="take", target="wood", qty=2),
        Step(action="build", target="house"),
    )
    ana.inventory.items |= {"stone": 4, "wood": 2}
    assert steps_of(view_of(registry, state), ana, catalog, "build_my_house") == (
        Step(action="build", target="house"),
    )
    no_house = AgentConfig(house_building="lodge")
    found = expand(fresh, ana, intent("build_my_house"), catalog, no_house)
    assert found == Unexpandable("you cannot build a lodge now")


@pytest.mark.req("REQ-AGT-013")
def test_watching_lasts_its_hours_in_watch_steps(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a watch of `hours` is one watch step per watch_minutes, rounded up, and at most a
    plan's steps."""
    view, ana, catalog = setting(registry, make_world)
    assert CONFIG.watch_minutes == 120
    guard = Step(action="guard", target="s0")
    assert steps_of(view, ana, catalog, "guard", building="s0", hours="5") == (guard,) * 3
    assert steps_of(view, ana, catalog, "guard", building="s0", hours="4") == (guard,) * 2
    assert steps_of(view, ana, catalog, "patrol", building="s0", hours="2") == (
        Step(action="patrol", target="s0"),
    )
    assert (
        steps_of(view, ana, catalog, "follow", person="c", hours="3")
        == (Step(action="follow", target="c"),) * 2
    )
    assert steps_of(view, ana, catalog, "keep_watch", hours="1") == (Step(action="keep_watch"),)
    short = AgentConfig(max_plan_steps=2)
    found = expand(view, ana, intent("keep_watch", hours="8"), catalog, short)
    assert isinstance(found, Plan) and found.steps == (Step(action="keep_watch"),) * 2


@pytest.mark.req("REQ-AGT-013")
def test_shelter_and_home_need_a_house(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a homeless villager shelters by moving into a house with room and going there;
    with none, shelter and go_home are unexpandable."""
    view, ana, catalog = setting(registry, make_world)
    ana.home = None
    fresh = view_of(registry, view.state)
    assert steps_of(fresh, ana, catalog, "shelter") == (
        Step(action="move_in"),
        Step(action="go_home"),
    )
    assert steps_of(fresh, ana, catalog, "go_home") == Unexpandable("you have no home")
    del view.state.buildings["hs"]
    fresh = view_of(registry, view.state)
    assert steps_of(fresh, ana, catalog, "shelter") == Unexpandable("no house with a free bed")


@pytest.mark.req("REQ-AGT-013")
def test_accusation_names_the_act_and_law(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: accuse posts a claim; with no reason its notice says who did what; broke_law
    carries the law and needs one; another act drops the law."""
    view, ana, catalog = setting(registry, make_world)
    plain = Intent(
        kind="accuse",
        fields={"person": "b", "act": "broke_law", "victim": NONE_VALUE, "law": "law-1"},
    )
    found = expand(view, ana, plain, catalog, CONFIG)
    assert isinstance(found, Plan)
    assert found.steps == (
        Step(
            action="post",
            text="Bo broke a law",
            accusation=True,
            about="b",
            act="broke_law",
            law_id="law-1",
        ),
    )
    took = intent("accuse", person="b", act="took_from", victim="c", law="law-1")
    assert steps_of(view, ana, catalog, "accuse", **took.fields) == (
        Step(
            action="post",
            text="Because.",
            accusation=True,
            about="b",
            act="took_from",
            victim="c",
        ),
    )
    no_law = {"person": "b", "act": "broke_law", "victim": "c", "law": NONE_VALUE}
    assert steps_of(view, ana, catalog, "accuse", **no_law) == Unexpandable(
        "an accusation of a broken law needs the law"
    )
    for act, words in (
        ("took_from", "took what was not theirs"),
        ("broke_promise", "broke a promise"),
        ("other", "did wrong"),
    ):
        fields = {"person": "c", "act": act, "victim": NONE_VALUE, "law": NONE_VALUE}
        found = expand(view, ana, Intent(kind="accuse", fields=fields), catalog, CONFIG)
        assert isinstance(found, Plan) and found.steps[0].text == f"Cy {words}"


@pytest.mark.req("REQ-AGT-013")
def test_expand_reports_what_it_cannot_do(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an unknown kind, a missing field and a plan check_plan refuses (eating when not
    hungry) are unexpandable with a reason, never a plan."""
    view, ana, catalog = setting(registry, make_world)
    assert expand(view, ana, intent("dance"), catalog, CONFIG) == Unexpandable(
        "there is no intention 'dance'"
    )
    assert expand(view, ana, intent("talk"), catalog, CONFIG) == Unexpandable("talk needs person")
    ana.needs["hunger"] = 0.0
    found = expand(view, ana, intent("eat"), catalog_for(view, ana), CONFIG)
    assert found == Unexpandable(
        "steps[0].action: eat is not possible now: you are not hungry enough (eating works "
        "from 50, you are at 0)"
    )
    assert isinstance(found, Unexpandable)
    assert still_possible(view, ana, intent("eat"), catalog_for(view, ana)) == found.reason
    assert still_possible(view, ana, intent("sleep"), catalog) is None


@pytest.mark.req("REQ-AGT-013")
def test_office_powers_give_exact_steps(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: each office power is one step with its fields; the reason is the step's text, and
    a blank reason gives none."""
    view, ana, catalog = setting(registry, make_world)

    def run(kind: str, **fields: Any) -> Any:
        return steps_of(view, ana, catalog, kind, **fields)

    because = "Because."
    assert run("fine", person="c", item="berries", qty="2") == (
        Step(action="fine", target="c", item="berries", qty=2, text=because),
    )
    assert run("confiscate", person="c", item="wood", qty="3") == (
        Step(action="confiscate", target="c", item="wood", qty=3, text=because),
    )
    assert run("spend_communal", target="c", item="berries", qty="4") == (
        Step(action="spend_communal", target="c", item="berries", qty=4, text=because),
    )
    assert run("detain", person="c", place="s0", hours="3") == (
        Step(action="detain", target="c", place="s0", hours=3.0, text=because),
    )
    assert run("release", person="b") == (Step(action="release", target="b", text=because),)
    oid = catalog.seats[0]
    assert run("resign", office=oid) == (Step(action="resign", office=oid),)
    assert run("terminate_contract", contract="contract-1") == (
        Step(action="terminate_contract", contract="contract-1", text=because),
    )
    assert run("attend", meeting="meeting-1") == (Step(action="attend", target="meeting-1"),)
    quiet = Intent(kind="release", fields={"person": "b"}, reason="  ")
    found = expand(view, ana, quiet, catalog, CONFIG)
    assert isinstance(found, Plan) and found.steps == (Step(action="release", target="b"),)


@pytest.mark.req("REQ-AGT-013")
def test_civic_payloads_are_exact(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: amend, repeal, project, sanction and contract payloads, each passing core's
    check; the notice of a kind without text is the reason, else a plain line."""
    view, ana, catalog = setting(registry, make_world)
    assert catalog.payload_check is not None

    def put(kind: str, reason: str = "Because.", **fields: Any) -> tuple[str, str, dict[str, Any]]:
        found = expand(view, ana, Intent(kind=kind, fields=fields, reason=reason), catalog, CONFIG)
        assert isinstance(found, Plan), found
        step = found.steps[0]
        assert step.payload is not None and step.text is not None and step.topic is not None
        assert catalog.payload_check(step.topic, step.payload) is None  # type: ignore[misc]
        return step.topic, step.text, step.payload

    assert put("amend_law", where="meeting", law="law-1", text="No taking at night.") == (
        "law",
        "No taking at night.",
        {"op": "amend", "law_id": "law-1", "change": {"text": "No taking at night."}},
    )
    assert put("repeal_law", where="meeting", law="law-1") == (
        "law",
        "Because.",
        {"op": "repeal", "law_id": "law-1"},
    )
    assert put("repeal_law", "", where="meeting", law="law-1")[1] == "repeal law-1"
    building = catalog.targets["build"][0]
    assert put("propose_project", where="meeting", building=building, text="Bread for all.") == (
        "project",
        "Bread for all.",
        {"build": building},
    )
    sanction = {
        "where": "meeting",
        "person": "b",
        "act": "broke_law",
        "victim": NONE_VALUE,
        "law": "law-1",
        "penalty": "confiscate",
        "penalty_item": "wood",
        "penalty_qty": "2",
        "beneficiary": "village",
    }
    assert put("propose_sanction", "", **sanction) == (
        "sanction",
        "sanction Bo",
        {
            "accused": "b",
            "act": "broke_law",
            "victim": None,
            "law_id": "law-1",
            "penalty": {"kind": "confiscate", "items": {"wood": 2}, "beneficiary": "village"},
        },
    )
    sanction["law"] = NONE_VALUE
    found = expand(view, ana, intent("propose_sanction", **sanction), catalog, CONFIG)
    assert found == Unexpandable("a sanction for a broken law needs the law")
    sanction |= {"act": "other", "law": "law-1"}
    assert put("propose_sanction", **sanction)[2]["law_id"] is None
    deal = {
        "where": "meeting",
        "give_item": NONE_VALUE,
        "give_qty": "1",
        "get_item": "berries",
        "get_qty": "2",
        "every_days": "1",
    }
    assert put("propose_contract", "", **deal)[1:] == (
        "a contract with Ana",
        {
            "party": "a",
            "party_gives": {},
            "village_gives": {"berries": 2},
            "period_days": 1,
            "duration_days": None,
            "notice_days": None,
            "auto_pay": True,
        },
    )
    for give, get, reason in (
        (NONE_VALUE, NONE_VALUE, "a contract needs something given or received"),
        ("berries", "berries", "a contract cannot give and receive the same item"),
    ):
        fields = deal | {"give_item": give, "get_item": get}
        found = expand(view, ana, intent("propose_contract", **fields), catalog, CONFIG)
        assert found == Unexpandable(reason)
    elect = {"where": "meeting", "office": "office-9", "person": "b", "replaces": NONE_VALUE}
    assert put("elect", "", **(elect | {"office": catalog.offices[0], "replaces": "a"}))[1] == (
        f"elect Bo to {catalog.offices[0]}"
    )
    found = expand(view, ana, intent("elect", **elect), catalog, CONFIG)
    assert found == Unexpandable("office-9 is not an office now")
    office = {
        "where": "assembly",
        "name": "Warden",
        "duties": "Watch.",
        "seats": "1",
        "pay_item": NONE_VALUE,
        "pay_qty": "1",
        "pay_every_days": "1",
        "permissions": [],
        "spend_item": NONE_VALUE,
    }
    assert put("propose_office", "", **office)[1] == "create the office Warden"


@pytest.mark.req("REQ-AGT-013")
def test_meeting_goes_to_the_nearest_town_hall(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a meeting is called at the nearest town hall, then the lowest id; without one the
    catalog's reason is given; blank proposal text is unexpandable."""
    view, ana, _ = setting(registry, make_world)
    state = view.state
    communal = Ownership("communal")
    for hid, at in (("h2", Coord(3, 4)), ("h1", Coord(3, 4)), ("h3", Coord(20, 10))):
        state.buildings[hid] = Building(hid, "town_hall", at, communal, complete=True)
    ana.pos = Coord(3, 8)
    fresh = view_of(registry, state)
    cat = catalog_for(fresh, ana)
    resolution = {"where": "meeting", "text": "Feast."}
    found = steps_of(fresh, ana, cat, "propose_resolution", **resolution)
    assert found[0].target == "h1"
    blank = {"where": "meeting", "text": "  "}
    assert steps_of(fresh, ana, cat, "propose_resolution", **blank) == Unexpandable(
        "say in text what you propose"
    )
    for hid in ("h0", "h1", "h2", "h3", "h9"):
        del state.buildings[hid]
    fresh = view_of(registry, state)
    cat = catalog_for(fresh, ana)
    assert steps_of(fresh, ana, cat, "propose_resolution", **resolution) == Unexpandable(
        "there is no town hall yet"
    )
    bare = Catalog({"call_meeting": ()}, payload_check=cat.payload_check)
    assert steps_of(fresh, ana, bare, "propose_resolution", **resolution) == Unexpandable(
        "there is no town hall"
    )


@pytest.mark.req("REQ-AGT-013")
def test_fetching_takes_from_stores_else_gathers(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: what is missing is taken when the usable stores hold all of it, else gathered;
    a craft whose inputs do not fit is unexpandable."""
    view, ana, catalog = setting(registry, make_world)
    s0 = view.state.buildings["s0"].storage.items
    s0["wood"] = 3
    give = {"person": "c", "item": "wood", "qty": "3"}
    assert steps_of(view_of(registry, view.state), ana, catalog, "give", **give)[0] == Step(
        action="take", target="wood", qty=3
    )
    s0["wood"] = 2
    assert steps_of(view_of(registry, view.state), ana, catalog, "give", **give)[0] == Step(
        action="gather", target="wood", qty=3
    )
    del s0["stone"]
    stone = {"person": "c", "item": "stone", "qty": "2"}
    assert steps_of(view_of(registry, view.state), ana, catalog, "give", **stone) == (
        Step(action="gather", target="stone", qty=2),
        Step(action="give", target="c", item="stone", qty=2),
    )
    ana.inventory.items["plank"] = 27  # 29.6 carried: no room for a wood
    view.state.villagers["a"].knowledge |= set(registry.technologies)
    fresh = view_of(registry, view.state)
    assert steps_of(fresh, ana, catalog_for(fresh, ana), "work", job="saw_planks") == (
        Unexpandable("no room to carry 1 wood")
    )


@pytest.mark.req("REQ-AGT-013")
def test_build_fetches_what_fits_by_weight(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a house's materials are fetched by item id while they fit the carry limit; an
    item that does not fit is skipped for a lighter one; other kinds of site are not joined."""
    view, ana, catalog = setting(registry, make_world)
    ana.inventory.items["plank"] = 1  # 3.6 carried, then 4 stone (12): 14.4 left, 7 wood
    view.state.buildings["a-site"] = Building(
        "a-site", "board", Coord(16, 12), Ownership("communal")
    )
    fresh = view_of(registry, view.state)
    assert steps_of(fresh, ana, catalog, "build_my_house") == (
        Step(action="take", target="stone", qty=4),
        Step(action="take", target="wood", qty=7),
        Step(action="build", target="house"),
    )
    # a house site Ana avoids is not joined: the whole cost is fetched as before
    view.state.buildings["b-site"] = Building(
        "b-site", "house", Coord(16, 8), Ownership("personal", ("a",)), delivered={"wood": 9}
    )
    memory = {"a": Memory(avoid={"b-site": view.state.tick + 10})}
    index = NodeIndex(view.state.nodes.values(), CONFIG.index_cell)
    avoiding = View(ctx_of(registry), view.state, CONFIG, index, memory)
    assert steps_of(avoiding, ana, catalog, "build_my_house")[1] == Step(
        action="take", target="wood", qty=7
    )
    ana.inventory.items["plank"] = 25  # 27.6 carried: no stone fits, one wood does
    assert steps_of(fresh, ana, catalog, "build_my_house") == (
        Step(action="take", target="wood", qty=1),
        Step(action="build", target="house"),
    )


@pytest.mark.req("REQ-AGT-013")
def test_accusing_someone_gone_names_their_id(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a villager no longer living is named by id in the notice."""
    view, ana, catalog = setting(registry, make_world)
    known = replace(catalog, villagers=(*catalog.villagers, "zed"))
    fields = {"person": "zed", "act": "other", "victim": NONE_VALUE, "law": NONE_VALUE}
    found = expand(view, ana, Intent(kind="accuse", fields=fields), known, CONFIG)
    assert isinstance(found, Plan) and found.steps[0].text == "zed did wrong"


@pytest.mark.req("REQ-AGT-013")
def test_public_reason_is_capped_at_the_limit_core_applies(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a reason others hear is cut at the limit core sets for that text: the board post
    limit for an accusation, the law text limit for a repeal, the proposal text limit for the
    rest (a notice, an office act); a shorter one is kept whole."""
    state = world(registry, make_world)
    view = view_of(
        registry, state, board_post_max_chars=30, law_text_max_chars=50, proposal_text_max_chars=80
    )
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    long = "w" * 200

    def text_of(kind: str, reason: str, **fields: Any) -> str:
        found = expand(view, ana, Intent(kind=kind, fields=fields, reason=reason), catalog, CONFIG)
        assert isinstance(found, Plan), found
        assert found.steps[-1].text is not None
        return found.steps[-1].text

    accuse = {"person": "b", "act": "other", "victim": NONE_VALUE, "law": NONE_VALUE}
    assert text_of("accuse", long, **accuse) == "w" * 30
    assert text_of("accuse", "w" * 30, **accuse) == "w" * 30
    assert text_of("repeal_law", long, where="meeting", law="law-1") == "w" * 50
    elect = {"where": "meeting", "office": catalog.offices[0], "person": "b", "replaces": "a"}
    assert text_of("elect", long, **elect) == "w" * 80
    assert text_of("release", long, person="b") == "w" * 80
    assert text_of("release", "  short  ", person="b") == "short"
