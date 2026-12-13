"""The plan actions of the assembly and institutions, from plan.v7 (M3d; REQ-SOC-018,
REQ-SOC-020, REQ-SOC-024)."""

import inspect
import json
from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents import rules, scripted
from pericles.agents.config import PLAN_ACTIONS, AgentConfig
from pericles.agents.executor import advance, begin
from pericles.agents.plan import (
    ACTIONS,
    INSTITUTION_ACTIONS,
    NO_OFFICE,
    TOPIC_NAMES,
    Catalog,
    Plan,
    Step,
    catalog_for,
    check_plan,
    plan_schema,
    step_payload,
)
from pericles.agents.scripted import ScriptedMind
from pericles.agents.view import NodeIndex, View
from pericles.core import offices
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.contracts import Contract
from pericles.core.engine import Engine
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Confiscate,
    Detain,
    Fine,
    MoveTo,
    ProposeTopic,
    Release,
    Resign,
    SpendCommunal,
    TerminateContract,
)
from pericles.core.inventory import Inventory
from pericles.core.meetings import TOPICS
from pericles.core.offices import Office, Permission
from pericles.core.permissions import Detention
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = tuple("." * 16 for _ in range(8))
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
PERMISSION_ACTIONS = ("fine", "confiscate", "detain", "release", "spend_communal")
# The v6 plan schema's Step properties and action list, as on main before M3d
V6_PROPS = [
    "action",
    "target",
    "item",
    "qty",
    "text",
    "accusation",
    "about",
    "act",
    "victim",
    "law_id",
    "topic",
    "payload",
]
V6_ACTIONS = [a for a in PLAN_ACTIONS if a not in INSTITUTION_ACTIONS]
V6_TOPIC = {
    "anyOf": [{"enum": ["law", "sanction"], "type": "string"}, {"type": "null"}],
    "default": None,
    "title": "Topic",
}


def world(make_world: MakeWorld) -> WorldState:
    """A complete town hall h0 at (0,0) and a communal storehouse s0 at (12,0) with berries;
    Ana (model) at (3,1), Bo (model) at (11,6) far from Ana, Cy (model) at (4,1) next to Ana,
    Sol (scripted) at (3,3)."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(11, 6), model="m"),
        Villager("c", "Cy", Coord(4, 1), model="m"),
        Villager("s", "Sol", Coord(3, 3)),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(12, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 20}),
    )
    state.next_building = 2
    return state


def ctx_of(registry: Registry, **cfg: Any) -> Context:
    return Context.build(registry, default_config(**{**CFG, **cfg}))


def view_of(registry: Registry, state: WorldState, **cfg: Any) -> View:
    config = AgentConfig()
    ctx = ctx_of(registry, **cfg)
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def seat_guard(registry: Registry, state: WorldState, holder: str) -> str:
    ctx = ctx_of(registry)
    assert offices.create(ctx, state, GUARD, None, EventSink(state.tick)) is None
    oid = f"office-{state.next_office}"
    assert offices.seat(ctx, state, oid, holder, None, None, EventSink(state.tick)) is None
    return oid


def check(catalog: Catalog, *steps: Step) -> str | None:
    return check_plan(Plan(goal="g", steps=steps, reason="r"), catalog, 6)


def run(view: View, villager: Villager, step: Step) -> Any:
    out = advance(view, villager, step, begin(view.tick, villager, step))
    assert out.decision is not None, out
    return out.decision.intent


@pytest.mark.req("REQ-SOC-024")
def test_propose_topic_step_valid_and_executes(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC2: from plan.v7 propose_topic takes a topic (any of the seven), text and
    payload, checked as core checks them; the step sends one ProposeTopic at once, from where
    the villager stands. It is unavailable without an assembly or with a topic already queued."""
    assert TOPIC_NAMES == TOPICS
    assert set(INSTITUTION_ACTIONS) <= set(ACTIONS) and ACTIONS == PLAN_ACTIONS
    state = world(make_world)
    view = view_of(registry, state)
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana).for_template("plan.v7")
    step = Step(action="propose_topic", topic="proposal", text="Store more food.", payload={})
    assert check(catalog, step) is None
    # a proposal may leave its payload out: it takes none
    assert check(catalog, step.model_copy(update={"payload": None})) is None
    goal = Step(action="propose_topic", topic="project", text="A goal.", payload={"goal": "Eat"})
    assert check(catalog, goal) is None
    assert any(line.startswith("- propose_topic") for line in catalog.lines())
    # the core reason for a bad payload, the text and the topic are needed
    problem = check(catalog, step.model_copy(update={"payload": {"x": 1}}))
    assert problem == "steps[0].payload: proposal takes no payload"
    assert check(catalog, step.model_copy(update={"text": None})) == (
        "steps[0].text: propose_topic needs the notice in text"
    )
    assert check(catalog, step.model_copy(update={"topic": None})) == (
        "steps[0].topic: propose_topic needs topic, one of " + ", ".join(TOPICS)
    )
    # contract consent: the payload's party must be the proposer
    deal = {
        "party": "b",
        "party_gives": {"berries": 1},
        "village_gives": {},
        "period_days": 1,
        "duration_days": None,
        "notice_days": None,
        "auto_pay": False,
    }
    contract = Step(action="propose_topic", topic="contract", text="A deal.", payload=deal)
    assert (check(catalog, contract) or "").startswith("steps[0].payload: ")
    assert check(catalog, contract.model_copy(update={"payload": {**deal, "party": "a"}})) is None
    # execution: one intent, at once, even far from the hall
    state.villagers["a"].pos = Coord(14, 7)
    progress = begin(0, ana, step)
    out = advance(view, ana, step, progress)
    assert out.decision is not None
    assert out.decision.intent == ProposeTopic("a", "proposal", "Store more food.", {})
    assert advance(view, ana, step, progress).done
    assert run(view, ana, goal) == ProposeTopic("a", "project", "A goal.", {"goal": "Eat"})
    # unavailable: no assembly, or a topic already queued
    off = catalog_for(view_of(registry, state, assembly_enabled=False), ana)
    assert off.unavailable["propose_topic"] == "there is no village assembly"
    assert check(off.for_template("plan.v7"), step) == (
        "steps[0].action: propose_topic is not possible now: there is no village assembly"
    )
    engine = Engine(registry, default_config(**CFG))
    engine.step(state, [ProposeTopic("a", "proposal", "Store more food.", {})])
    queued = catalog_for(view_of(registry, state), ana)
    assert queued.unavailable["propose_topic"] == (
        "you already have a topic queued for the next assembly"
    )
    assert (
        "propose_topic"
        not in catalog_for(view_of(registry, state), state.villagers["c"]).unavailable
    )


@pytest.mark.req("REQ-SOC-020")
def test_permission_actions_only_for_holders(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-020 AC2: fine, confiscate, detain, release and spend_communal are offered only to
    a holder of the matching permission (release with detain); to anyone else each is
    unavailable with "you hold no office that allows it". The holder's steps send the intents,
    with the step text as the reason and qty 1 when left out. resign and terminate_contract
    take one of the villager's own seats and contracts, a contract already under notice not."""
    state = world(make_world)
    plain = catalog_for(view_of(registry, state), state.villagers["c"]).for_template("plan.v7")
    for action in PERMISSION_ACTIONS:
        assert plain.unavailable[action] == NO_OFFICE == "you hold no office that allows it"
        assert not any(line.startswith(f"- {action}") for line in plain.lines())
    fine = Step(action="fine", target="b", item="berries", qty=2, text="For the theft.")
    assert check(plain, fine) == (
        "steps[0].action: fine is not possible now: you hold no office that allows it"
    )
    assert plain.unavailable["resign"] == "you hold no office"
    assert plain.unavailable["terminate_contract"] == "you are party to no contract"
    oid = seat_guard(registry, state, "a")
    state.detentions["b"] = Detention("b", "a", oid, "h0", 0, 10, "x")
    ana = state.villagers["a"]
    view = view_of(registry, state)
    catalog = catalog_for(view, ana).for_template("plan.v7")
    for action in PERMISSION_ACTIONS:
        assert action not in catalog.unavailable
    assert "resign" not in catalog.unavailable
    lines = catalog.lines()
    for action in (*PERMISSION_ACTIONS, "resign"):
        assert any(line.startswith(f"- {action}") for line in lines), action
    assert f"- resign; office: {oid}" in lines
    assert catalog.targets["fine"] == ("b", "c", "s")
    assert catalog.targets["release"] == ("b",)
    assert catalog.targets["spend_communal"] == ("a", "b", "c", "s")
    assert check(catalog, fine) is None
    assert check(catalog, fine.model_copy(update={"item": None})) == (
        "steps[0].item: fine needs an item id; got None"
    )
    assert check(catalog, Step(action="resign", office=oid)) is None
    assert check(catalog, Step(action="resign", office="office-9")) == (
        f"steps[0].office: resign needs office, one of {oid}"
    )
    assert check(catalog, Step(action="rest", office=oid)) == (
        "steps[0].office: only resign takes office"
    )
    assert check(catalog, Step(action="rest", contract="contract-1")) == (
        "steps[0].contract: only terminate_contract takes contract"
    )
    assert (
        check(catalog, Step(action="rest", hours=1.0)) == "steps[0].hours: only detain takes hours"
    )
    assert (
        check(catalog, Step(action="rest", place="h0")) == "steps[0].place: only detain takes place"
    )
    # the intents, sent at once
    assert run(view, ana, fine) == Fine("a", "b", (("berries", 2),), "For the theft.")
    confiscate = Step(action="confiscate", target="c", item="berries")
    assert run(view, ana, confiscate) == Confiscate("a", "c", (("berries", 1),), "")
    assert run(view, ana, Step(action="release", target="b", text="Enough.")) == Release(
        "a", "b", "Enough."
    )
    spend = Step(action="spend_communal", target="c", item="berries", qty=3, text="Hungry.")
    assert check(catalog, spend) is None
    assert run(view, ana, spend) == SpendCommunal("a", "berries", 3, "c", "Hungry.")
    assert run(view, ana, Step(action="resign", office=oid)) == Resign("a", oid)
    # a contract of Ana's: terminate_contract takes its id
    state.contracts["contract-1"] = _contract("contract-1", "a")
    catalog = catalog_for(view_of(registry, state), ana).for_template("plan.v7")
    end = Step(action="terminate_contract", contract="contract-1", text="Too dear.")
    assert check(catalog, end) is None
    assert check(catalog, end.model_copy(update={"contract": "contract-2"})) == (
        "steps[0].contract: terminate_contract needs contract, one of contract-1"
    )
    assert run(view, ana, end) == TerminateContract("a", "contract-1", "Too dear.")
    # a contract under notice is not offered again (its end is within its notice from now)
    day = view.ctx.config.calendar.ticks_per_day
    state.contracts["contract-1"].notice_days = 1
    state.contracts["contract-1"].end_tick = state.tick + day
    under = catalog_for(view_of(registry, state), ana).for_template("plan.v7")
    assert under.unavailable["terminate_contract"] == "your contracts are ending already"
    state.contracts["contract-1"].end_tick = state.tick + day + 1
    assert check(catalog_for(view_of(registry, state), ana).for_template("plan.v7"), end) is None
    # the schema limits the new ids to the villager's own
    props = plan_schema(catalog, 50)["$defs"]["Step"]["properties"]
    assert props["office"] == {"anyOf": [{"enum": [oid]}, {"type": "null"}]}
    assert props["contract"] == {"anyOf": [{"enum": ["contract-1"]}, {"type": "null"}]}
    assert props["place"] == {"anyOf": [{"enum": ["h0", "s0"]}, {"type": "null"}]}
    assert json.loads(json.dumps(props["topic"]))["anyOf"][0]["enum"] == list(TOPICS)


def _contract(cid: str, party: str) -> Contract:
    return Contract(
        id=cid,
        parties=(party, "village"),
        gives={party: {"berries": 1}, "village": {}},
        period_days=1,
        start_tick=0,
        end_tick=None,
        notice_days=None,
        auto_pay=False,
        made_by="dialogue",
    )


@pytest.mark.req("REQ-SOC-020")
def test_detain_walks_then_detains(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-020 AC3: detain takes a villager in sight, a building in place and hours; the
    holder walks until within intervene_reach of the target, then sends one Detain with the
    step text as the reason. A target that is gone fails the step."""
    state = world(make_world)
    seat_guard(registry, state, "a")
    state.villagers["b"].pos = Coord(9, 1)
    ana = state.villagers["a"]
    view = view_of(registry, state)
    catalog = catalog_for(view, ana).for_template("plan.v7")
    step = Step(action="detain", target="b", place="h0", hours=2.0, text="Caught stealing.")
    assert check(catalog, step) is None
    assert check(catalog, step.model_copy(update={"hours": None})) == (
        "steps[0].hours: detain needs hours"
    )
    assert check(catalog, step.model_copy(update={"place": "z9"})) == (
        "steps[0].place: detain needs place, a building id; got 'z9'"
    )
    assert check(catalog, step.model_copy(update={"place": None})) == (
        "steps[0].place: detain needs place, a building id; got None"
    )
    progress = begin(0, ana, step)
    out = advance(view, ana, step, progress)
    assert out.decision is not None and isinstance(out.decision.intent, MoveTo)
    assert out.decision.target == "b"
    reach = view.ctx.config.intervene_reach
    ana.pos = Coord(9 - reach, 1)  # at reach exactly: no more walking
    out = advance(view_of(registry, state), ana, step, progress)
    assert out.decision is not None
    assert out.decision.intent == Detain("a", "b", "h0", 2.0, "Caught stealing.")
    assert advance(view_of(registry, state), ana, step, progress).done
    ana.pos = Coord(9 - reach - 1, 1)  # one tile beyond reach: walk
    out = advance(view_of(registry, state), ana, step, begin(0, ana, step))
    assert out.decision is not None and isinstance(out.decision.intent, MoveTo)
    del state.villagers["b"]
    out = advance(view_of(registry, state), ana, step, begin(0, ana, step))
    assert out.failed == "b is not here"


@pytest.mark.req("REQ-SOC-018")
def test_v6_rejects_new_topics(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC5: under plan.v6 the new actions, topics and fields are neither offered
    nor accepted: a topic outside law and sanction fails with the v6 message, and the schema
    keeps its v6 shape (only law and sanction, none of the new actions or fields)."""
    state = world(make_world)
    seat_guard(registry, state, "a")
    full = catalog_for(view_of(registry, state), state.villagers["a"])
    v6 = full.for_template("plan.v6")
    election = Step(
        action="call_meeting",
        target="h0",
        topic="election",
        text="Elect Cy.",
        payload={"office_id": "office-1", "assign": "c", "replaces": "a"},
    )
    assert check(v6, election) == "steps[0].topic: call_meeting needs topic, one of law, sanction"
    assert check(full.for_template("plan.v7"), election) is None
    for step in (
        Step(action="propose_topic", topic="law", text="x", payload={}),
        Step(action="fine", target="b", item="berries"),
        Step(action="resign", office="office-1"),
    ):
        assert check(v6, step) == f"steps[0].action: {step.action} is not an action you can use"
    assert check(v6, Step(action="rest", topic="law")) == (
        "steps[0].topic: only call_meeting takes topic"
    )
    v7 = full.for_template("plan.v7")
    assert check(v7, Step(action="rest", topic="law")) == (
        "steps[0].topic: only call_meeting and propose_topic take topic"
    )
    assert check(v6, Step(action="rest", office="office-1")) == (
        "steps[0].office: no action you can use takes office"
    )
    v5 = full.for_template("plan.v5")
    assert check(v5, Step(action="rest", topic="law")) == (
        "steps[0].topic: no action you can use takes topic"
    )
    assert check(v6, Step(action="rest", item="berries")) == (
        "steps[0].item: rest takes no item (only give does)"
    )
    assert check(v7, Step(action="rest", item="berries")) == (
        "steps[0].item: rest takes no item "
        "(only give, fine, confiscate, spend_communal, and take or eat at a store do)"
    )
    lines = v6.lines()
    assert not any(line.startswith(tuple(f"- {a}" for a in INSTITUTION_ACTIONS)) for line in lines)
    schema = plan_schema(v6, 50)["$defs"]["Step"]
    assert list(schema["properties"]) == V6_PROPS
    assert schema["properties"]["action"]["enum"] == V6_ACTIONS
    assert schema["properties"]["topic"] == V6_TOPIC
    v7 = plan_schema(full.for_template("plan.v7"), 50)["$defs"]["Step"]["properties"]
    assert list(v7) == [*V6_PROPS, "office", "contract", "hours", "place"]
    assert v7["action"]["enum"] == list(PLAN_ACTIONS)
    # plan.v5 keeps neither
    v5 = plan_schema(full.for_template("plan.v5"), 50)["$defs"]["Step"]["properties"]
    assert not {"topic", "office", "hours"} & set(v5)


# The v6 schema target enum for Ana in `world` with Bo out of sight and a site s2, rendered at
# main 37557a7 (before M3d): only in-sight villagers, no site, no self
V6_TARGETS = [
    *("axe", "bake_bread", "bakery", "berries", "board", "bread", "c", "coin", "crop_rotation"),
    *("farm", "fish", "fishing_hut", "fishing_rod", "flour", "gold_ore", "grain", "grind_flour"),
    *("h0", "hide", "house", "iron", "iron_ore", "lumber_camp", "make_fishing_rod", "meat"),
    *("metallurgy", "mill", "mine", "mint", "mint_coins", "palisade", "pickaxe", "plank"),
    *("quarry", "s", "s0", "s2", "saw_planks", "school", "smelt_iron", "smithy", "stone"),
    *("storehouse", "town_hall", "wood"),
]


def _target_enum(catalog: Catalog) -> list[str]:
    target = plan_schema(catalog, 1000)["$defs"]["Step"]["properties"]["target"]
    return list(target["anyOf"][0]["enum"])


@pytest.mark.req("REQ-SOC-018")
def test_schema_targets_gain_nothing_from_unusable_institution_actions(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-018 AC5: the schema's target enum takes an institution action's targets only
    when the template offers it and the villager can use it: a v6 schema (even a holder's) and
    a non-holder's v7 schema are as before M3d; a holder's v7 schema adds whom they may fine."""
    state = world(make_world)
    state.villagers["b"].pos = Coord(15, 7)
    state.buildings["s2"] = Building("s2", "house", Coord(8, 5), Ownership("communal"))
    state.next_building = 3
    ana = state.villagers["a"]
    plain = catalog_for(view_of(registry, state), ana)
    assert _target_enum(plain.for_template("plan.v6")) == V6_TARGETS
    assert _target_enum(plain.for_template("plan.v7")) == V6_TARGETS
    oid = seat_guard(registry, state, "a")
    state.detentions["b"] = Detention("b", "a", oid, "h0", 0, 10, "x")
    holder = catalog_for(view_of(registry, state), ana)
    assert _target_enum(holder.for_template("plan.v6")) == V6_TARGETS
    assert _target_enum(holder.for_template("plan.v7")) == sorted({*V6_TARGETS, "a", "b"})


@pytest.mark.req("REQ-SOC-018")
def test_step_payload_unchanged_for_v6() -> None:
    """REQ-SOC-018 AC5: a step's event and snapshot data has the new fields only when they are
    set, so a v6 step's data is as before M3d."""
    rest = step_payload(Step(action="rest"))
    assert rest == {"action": "rest", "target": None, "item": None, "qty": None}
    call = step_payload(Step(action="call_meeting", target="h0", topic="law", text="t", payload={}))
    assert list(call) == ["action", "target", "item", "qty", "text", "topic", "payload"]
    detain = step_payload(Step(action="detain", target="b", place="h0", hours=1.5, text="r"))
    assert detain["place"] == "h0" and detain["hours"] == 1.5
    assert "office" not in detain and "contract" not in detain
    assert step_payload(Step(action="resign", office="office-1"))["office"] == "office-1"
    data = step_payload(Step(action="terminate_contract", contract="contract-2"))
    assert data["contract"] == "contract-2" and "hours" not in data


@pytest.mark.req("REQ-SOC-020")
def test_scripted_never_uses_institutions(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-020 AC2: scripted minds never use the institution actions: a scripted holder of
    every permission, with the assembly on, decides only other intents for 200 ticks (the
    guard); as a quick tripwire, their rules also construct none of the intents."""
    names = (
        "ProposeTopic",
        "Resign",
        "Fine",
        "Confiscate",
        "Detain",
        "Release",
        "SpendCommunal",
        "TerminateContract",
    )
    for module in (rules, scripted):
        source = inspect.getsource(module)
        assert not [n for n in names if f"{n}(" in source], module.__name__
    state = world(make_world)
    seat_guard(registry, state, "s")
    kinds = {"propose_topic", "resign", *PERMISSION_ACTIONS, "terminate_contract"}
    mind = ScriptedMind()
    engine = Engine(registry, default_config(**CFG))
    for _ in range(200):
        view = view_of(registry, state)
        decision = mind.decide(view, state.villagers["s"])
        assert decision.intent.kind not in kinds
        state, _ = engine.step(state, [decision.intent])
