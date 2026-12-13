"""The plan actions call_meeting and attend, and the accusation of a broken law (M3c;
REQ-SOC-005, REQ-SOC-016, REQ-SOC-017)."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from pericles.agents.config import AgentConfig
from pericles.agents.executor import Progress, advance, begin
from pericles.agents.plan import (
    ACTIONS,
    CLAIM_ACTS,
    Catalog,
    Plan,
    Step,
    catalog_for,
    check_plan,
    plan_schema,
    step_payload,
)
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CallMeeting, MoveTo, Wait
from pericles.core.intents import Post as PostIntent
from pericles.core.laws import Law, Penalty, enact, learn
from pericles.core.meetings import Meeting
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ("............", "............", "............", "............", "............")
CFG: dict[str, Any] = {"board_building": "board", "town_hall_building": "town_hall"}
FINE = {"kind": "fine", "items": {"wood": 2}, "beneficiary": "victim"}
ENACT = {
    "op": "enact",
    "law": {"text": "No taking.", "mode": "by_villagers", "penalty": FINE, "rule": None},
}
REACH = 3


def world(make_world: MakeWorld) -> WorldState:
    """A complete town hall at (0,0)-(2,2) (reach 3) and a board; Ana (model) stands at the
    hall, Bo (model) far away, Cy (model) is not invited to anything, Sol is scripted."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(11, 4), model="m"),
        Villager("c", "Cy", Coord(11, 3), model="m"),
        Villager("s", "Sol", Coord(3, 3)),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.buildings["b0"] = Building(
        "b0", "board", Coord(6, 0), Ownership("communal"), complete=True
    )
    return state


def view_of(registry: Registry, state: WorldState) -> View:
    config = AgentConfig()
    ctx = Context.build(registry, default_config(**CFG))
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def invite(state: WorldState, *who: str, at: int = 120, meeting: str = "meeting-1") -> Meeting:
    called = Meeting.single(meeting, "b", "law", "A rule.", ENACT, at, "h0", list(who))
    state.meetings.pending[meeting] = called
    return called


def check(catalog: Catalog, *steps: Step) -> str | None:
    return check_plan(Plan(goal="g", steps=steps, reason="r"), catalog, 5)


def call_step(**fields: Any) -> Step:
    base: dict[str, Any] = {
        "action": "call_meeting",
        "target": "h0",
        "topic": "law",
        "text": "Let us agree a rule.",
        "payload": ENACT,
    }
    return Step(**{**base, **fields})


@pytest.mark.req("REQ-SOC-005")
def test_call_meeting_and_attend_steps_valid(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC1: call_meeting takes the town hall as target with topic, text and payload;
    attend takes a meeting the villager is invited to. An invalid payload makes the plan fail
    with the core reason, and the plan data stays JSON."""
    assert "call_meeting" in ACTIONS and "attend" in ACTIONS
    state = world(make_world)
    invite(state, "a", "b")
    invite(state, "b", meeting="meeting-2")
    catalog = catalog_for(view_of(registry, state), state.villagers["a"])
    assert catalog.targets["call_meeting"] == ("h0",)
    assert catalog.targets["attend"] == ("meeting-1",)
    assert check(catalog, call_step(), Step(action="attend", target="meeting-1")) is None
    assert any(line.startswith("- call_meeting ") for line in catalog.lines())
    assert any(line.startswith("- attend ") for line in catalog.lines())
    # not invited, not a meeting, not a hall
    problem = check(catalog, Step(action="attend", target="meeting-2"))
    assert problem is not None and "meeting-2" in problem
    assert check(catalog, call_step(target="b0")) is not None
    # an invalid payload gives the reason core gives
    bad = {"op": "enact", "law": {"text": "", "mode": "by_villagers"}}
    problem = check(catalog, call_step(payload=bad))
    assert problem is not None and problem.startswith("steps[0].payload: ")
    assert problem.endswith("empty text")
    problem = check(catalog, call_step(payload={"op": "invent"}))
    assert problem is not None and "op must be one of" in problem
    problem = check(catalog, call_step(topic="sanction", payload=ENACT))
    assert problem is not None and "payload needs exactly" in problem
    # topic, payload and text are all needed, and only call_meeting takes topic and payload
    assert "topic" in (check(catalog, call_step(topic=None)) or "")
    assert "payload" in (check(catalog, call_step(payload=None)) or "")
    assert "text" in (check(catalog, call_step(text=None)) or "")
    assert "topic" in (check(catalog, Step(action="rest", topic="law")) or "")
    assert "payload" in (check(catalog, Step(action="rest", payload={})) or "")
    with pytest.raises(ValidationError):
        Step(action="call_meeting", target="h0", topic="feast")
    # plan.v6 allows only law and sanction (plan.v7 adds the M3d topics)
    v6 = catalog.for_template("plan.v6")
    assert "law, sanction" in (check(v6, call_step(topic="election")) or "")
    # plan data is JSON, and empty fields are left out
    data = step_payload(call_step())
    assert json.loads(json.dumps(data))["payload"] == ENACT
    assert data["topic"] == "law" and data["text"] == "Let us agree a rule."
    assert "topic" not in step_payload(Step(action="rest"))
    assert "payload" not in step_payload(Step(action="rest"))
    plan = Plan(goal="g", steps=(call_step(),), reason="r")
    assert Plan.model_validate(json.loads(json.dumps(plan.model_dump(mode="json")))) == plan


@pytest.mark.req("REQ-SOC-005")
def test_meeting_actions_unavailable_without_a_hall(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC1: with no complete town hall call_meeting is unavailable with a reason, and
    with no invitation attend has no target and is left out of the prompt."""
    state = world(make_world)
    state.buildings["h0"].complete = False
    catalog = catalog_for(view_of(registry, state), state.villagers["a"])
    assert "call_meeting" in catalog.unavailable
    assert "town hall" in (check(catalog, call_step()) or "")
    assert not any(line.startswith(("- call_meeting", "- attend")) for line in catalog.lines())
    assert "attend" in (check(catalog, Step(action="attend", target="meeting-1")) or "")


@pytest.mark.req("REQ-SOC-005")
def test_plan_schema_limits_the_new_fields(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC1: the schema allows only the two topics, an object payload and the laws
    the villager knows."""
    state = world(make_world)
    law = Law(
        "",
        1,
        "No taking.",
        "villagers",
        0,
        "by_villagers",
        Penalty("fine", (("wood", 1),), "victim"),
    )
    ctx = Context.build(registry, default_config(**CFG))
    assert enact(ctx, state, law, "villagers", None, EventSink(0)) is None
    learn(state, "a", "law-1", 1, "board", EventSink(0))
    catalog = catalog_for(view_of(registry, state), state.villagers["a"])
    props = plan_schema(catalog, 50)["$defs"]["Step"]["properties"]
    assert "law" in json.dumps(props["topic"]) and "sanction" in json.dumps(props["topic"])
    assert "object" in json.dumps(props["payload"])
    assert "law-1" in json.dumps(props["law_id"])


@pytest.mark.req("REQ-SOC-005")
def test_call_meeting_step_walks_to_the_hall_then_calls_once(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC1: the step walks until within meeting_reach of the hall, then sends one
    CallMeeting with its topic, text and payload; the step is done once the call went through and
    fails if it did not."""
    state = world(make_world)
    step = call_step()
    view = view_of(registry, state)
    far, near = state.villagers["b"], state.villagers["a"]
    progress = begin(0, far, step)
    out = advance(view, far, step, progress)
    assert out.decision is not None and isinstance(out.decision.intent, MoveTo)
    progress = begin(0, near, step)
    out = advance(view, near, step, progress)
    assert out.decision is not None
    assert out.decision.intent == CallMeeting("a", "law", "Let us agree a rule.", ENACT)
    state.tick = 1  # the engine accepted it: the call is on record
    state.meetings.last_call["a"] = 0
    assert advance(view_of(registry, state), near, step, progress).done
    # the engine refused it: the step fails
    state.meetings.last_call.clear()
    assert advance(view_of(registry, state), near, step, progress).failed is not None
    # a hall that is gone fails the step at once
    state.buildings["h0"].complete = False
    assert advance(view_of(registry, state), near, step, begin(0, near, step)).failed is not None


@pytest.mark.req("REQ-SOC-005")
def test_attend_walks_to_the_hall_and_waits_for_the_start(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: attend walks to within meeting_reach of the meeting's hall, then waits
    there every tick (so a re-deciding controller keeps them in place) until the meeting is no
    longer pending; it fails for a meeting that is not theirs; a meeting nobody held ends the
    wait after its start tick."""
    state = world(make_world)
    invite(state, "a", "b", at=120)
    step = Step(action="attend", target="meeting-1")
    far, near = state.villagers["b"], state.villagers["a"]
    view = view_of(registry, state)
    walking = advance(view, far, step, begin(0, far, step))
    assert walking.decision is not None and isinstance(walking.decision.intent, MoveTo)
    progress = begin(0, near, step)
    for tick in (0, 5, 60, 119, 120):  # re-decided every tick, still waiting at the start tick
        state.tick = tick
        out = advance(view_of(registry, state), near, step, progress)
        assert out.decision is not None and out.decision.intent == Wait("a")
        assert not out.done and out.failed is None
    # held or failed: nothing pending any more, the wait is over
    del state.meetings.pending["meeting-1"]
    assert advance(view_of(registry, state), near, step, progress).done
    # not invited, or unknown
    invite(state, "b")
    outsider = state.villagers["c"]
    assert advance(view_of(registry, state), outsider, step, begin(0, outsider, step)).failed
    assert advance(
        view_of(registry, state), near, Step(action="attend", target="meeting-9"), Progress()
    ).failed
    # still pending after its start tick (the engine closes it within that tick): stop waiting
    state.meetings.pending["meeting-1"].invited.append("a")
    state.tick = 122
    assert advance(view_of(registry, state), near, step, progress).done


@pytest.mark.req("REQ-SOC-012")
def test_accusing_a_broken_law_needs_a_known_law(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-012 AC1: broke_law is a claim act; an accusation with it carries law_id, which must
    be a law the villager knows; the executor posts it with the law."""
    assert CLAIM_ACTS == ("took_from", "broke_promise", "broke_law", "other")
    state = world(make_world)
    law = Law("", 1, "No taking.", "villagers", 0, "by_villagers", None)
    ctx = Context.build(registry, default_config(**CFG))
    enact(ctx, state, law, "villagers", None, EventSink(0))
    enact(ctx, state, law, "villagers", None, EventSink(0))
    learn(state, "a", "law-1", 1, "board", EventSink(0))
    catalog = catalog_for(view_of(registry, state), state.villagers["a"])

    def accuse(**fields: Any) -> Step:
        base: dict[str, Any] = {
            "action": "post",
            "text": "He broke it",
            "accusation": True,
            "about": "b",
            "act": "broke_law",
            "law_id": "law-1",
        }
        return Step(**{**base, **fields})

    assert check(catalog, accuse()) is None
    for bad, word in (
        (accuse(law_id=None), "law_id"),
        (accuse(law_id="law-2"), "law_id"),  # exists, but the villager does not know it
        (accuse(law_id="law-9"), "law_id"),
        (accuse(act="took_from"), "law_id"),
    ):
        problem = check(catalog, bad)
        assert problem is not None and word in problem
    assert "law_id" in (check(catalog, Step(action="rest", law_id="law-1")) or "")
    assert step_payload(accuse())["law_id"] == "law-1"
    assert "law_id" not in step_payload(Step(action="post", text="x"))
    # the executor sends the law with the post
    view = view_of(registry, state)
    near = state.villagers["a"]
    state.villagers["a"].pos = Coord(5, 0)
    step = accuse(about="b", victim="c")
    out = advance(view_of(registry, state), near, step, begin(0, near, step))
    assert out.decision is not None
    assert out.decision.intent == PostIntent(
        "a", "He broke it", True, "b", "broke_law", "c", "law-1"
    )
    assert view is not None


POST_M3B = (
    "- post: walk to the town-square board and pin a short notice; put the notice in text. "
    "To accuse a villager, also set accusation to true, about to them, act to took_from, "
    "broke_promise or other, and victim to who it was done to (or null)"
)


@pytest.mark.req("REQ-SOC-012")
def test_plan_v5_keeps_its_m3b_vocabulary(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-012 AC1: broke_law, law_id, call_meeting and attend exist only from plan.v6: the
    plan.v5 prompt's post line, action lines and schema keep their M3b values."""
    state = world(make_world)
    invite(state, "a")
    view = view_of(registry, state)
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    template = load_template("plan.v5")
    user = plan_messages(view, ana, Situation(("idle",), None, 0, None), catalog, template)[1]
    assert POST_M3B in user.content.splitlines()
    for word in ("broke_law", "law_id", "call_meeting", "attend"):
        assert word not in user.content
    v6 = load_template("plan.v6")
    shown = plan_messages(view, ana, Situation(("idle",), None, 0, None), catalog, v6)[1].content
    assert POST_M3B not in shown.splitlines() and "broke_law" in shown and "call_meeting" in shown
    # the schema and the checks of a plan.v5 catalog
    old = catalog.for_template("plan.v5")
    props = plan_schema(old, 50)["$defs"]["Step"]["properties"]
    assert props["act"]["anyOf"][0]["enum"] == ["took_from", "broke_promise", "other"]
    for field in ("law_id", "topic", "payload"):
        assert field not in props
    assert "call_meeting" not in props["action"]["enum"] and "attend" not in props["action"]["enum"]
    assert check(old, call_step()) is not None
    assert check(old, Step(action="post", text="x", accusation=True, about="b", act="broke_law"))
