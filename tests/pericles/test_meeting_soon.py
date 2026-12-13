"""The `meeting_soon` plan trigger: an invited, awake adult replans once per meeting shortly
before it starts, and the LLM answers, never a routine plan (M3d R23; REQ-SOC-005, REQ-SOC-024)."""

import json
from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import DEFAULT_TRIGGERS, TRIGGERS, AgentConfig, ticks_for_hours
from pericles.agents.controller import Controller
from pericles.agents.plan import Catalog, Plan, Step
from pericles.agents.planmind import PlanMind, Record, plan_minds
from pericles.agents.routine import routine
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.life import SLEEP
from pericles.core.meetings import Meeting
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
CFG: dict[str, Any] = {"board_building": "board", "town_hall_building": "town_hall"}
ENGINE = default_config(**CFG)
SOON = ticks_for_hours(ENGINE.calendar.tick_minutes, AgentConfig().meeting_soon_hours)
ENACT = {
    "op": "enact",
    "law": {"text": "No taking.", "mode": "by_villagers", "penalty": None, "rule": None},
}
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "r"})
RESTING = Plan(goal="rest", steps=(Step(action="rest"),), reason="r")


def llm_world(
    registry: Registry, make_world: MakeWorld, agents: AgentConfig | None = None
) -> tuple[Controller, Engine, WorldState, FakeBackend]:
    """Ana and Bo (models) by a town hall; Cy (model) is never invited."""
    agents = agents or AgentConfig()
    backend = FakeBackend([FakeRule((REST,) * 8, kind="plan")])
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )
    engine = Engine(registry, ENGINE)
    controller = scripted_controller(
        engine.context, agents, plan_minds(["m"], gateway.complete_all, agents, 7, Social(), None)
    )
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(5, 1), model="m"),
        Villager("c", "Cy", Coord(7, 1), model="m"),
    ]
    state = make_world(["." * 12] * 6, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    return controller, engine, state, backend


def mind_of(controller: Controller) -> PlanMind:
    mind = controller.minds["m"]
    assert isinstance(mind, PlanMind)
    return mind


def invite(state: WorldState, at: int, meeting: str = "meeting-1") -> Meeting:
    called = Meeting.single(meeting, "b", "law", "A rule.", ENACT, at, "h0", ["a", "b"])
    state.meetings.pending[meeting] = called
    return called


def planned(state: WorldState) -> Record:
    """A record with a fresh plan, so no idle, periodic or need trigger fires."""
    return Record(plan=RESTING, planned_tick=state.tick)


def fired(controller: Controller, state: WorldState, vid: str, record: Record) -> tuple[str, ...]:
    return mind_of(controller)._fired(controller.view(state), state.villagers[vid], record)


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_is_a_default_trigger_with_a_two_hour_window() -> None:
    """REQ-SOC-005 AC2 (invited adults decide whether to attend): `meeting_soon` is a trigger,
    on by default, `meeting_soon_hours` (2.0) before the start; the hours must be positive."""
    assert "meeting_soon" in TRIGGERS and "meeting_soon" in DEFAULT_TRIGGERS
    assert AgentConfig().meeting_soon_hours == 2.0
    assert SOON == 120  # one-minute ticks
    for bad in (0.0, -1.0):
        with pytest.raises(ValueError, match="hours and chars_per_token must be positive"):
            AgentConfig(meeting_soon_hours=bad)
    with pytest.raises(ValueError, match="numeric parameters must be finite"):
        AgentConfig(meeting_soon_hours=float("nan"))


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_fires_once_inside_the_window(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2 / REQ-SOC-024 AC1: an invited adult gets `meeting_soon` once when the
    start is at most `meeting_soon_hours` away: not before the window, not twice for the same
    meeting, and again for another meeting."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    record = planned(state)
    invite(state, state.tick + SOON + 1)
    assert fired(controller, state, "a", record) == ()  # one tick before the window
    assert record.meetings_soon == []
    state.tick += 1
    record.planned_tick = state.tick
    assert fired(controller, state, "a", record) == ("meeting_soon",)  # exactly at its edge
    assert record.meetings_soon == ["meeting-1"]
    assert record.pending == ["meeting_soon"]  # kept until the LLM is asked
    record.pending = []
    state.tick += 1
    assert fired(controller, state, "a", record) == ()  # not twice for one meeting
    invite(state, state.tick + 1, "meeting-2")  # one tick before it starts
    assert fired(controller, state, "a", record) == ("meeting_soon",)
    assert record.meetings_soon == ["meeting-1", "meeting-2"]


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_not_at_or_after_the_start_nor_uninvited(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: no `meeting_soon` once the meeting's start tick has come, and none for
    a villager the meeting does not invite."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick)
    record = planned(state)
    assert fired(controller, state, "a", record) == ()
    invite(state, state.tick - 1)
    assert fired(controller, state, "a", record) == ()
    invite(state, state.tick + 10)
    uninvited = planned(state)
    assert fired(controller, state, "c", uninvited) == ()
    assert uninvited.meetings_soon == []


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_waits_for_a_sleeper_to_wake(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: a sleeper is not woken by it: the trigger fires once they are awake,
    if the meeting has not started."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick + 30)
    ana, record = state.villagers["a"], planned(state)
    ana.activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    assert fired(controller, state, "a", record) == ()
    assert record.meetings_soon == []
    ana.activity = None
    assert fired(controller, state, "a", record) == ("meeting_soon",)


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_forgets_meetings_no_longer_pending(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: the record keeps only meetings still pending, so it stays bounded."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick + 30)
    record = planned(state)
    fired(controller, state, "a", record)
    assert record.meetings_soon == ["meeting-1"]
    del state.meetings.pending["meeting-1"]
    record.pending = []
    assert fired(controller, state, "a", record) == ()
    assert record.meetings_soon == []


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_a_kept_meeting_soon_lapses_with_its_meeting(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: a `meeting_soon` kept in `pending` (a stalled plan's fallback) lapses
    once no meeting it fired for is still pending, so the next ask does not give it as a
    reason; other pending triggers stay. While one is still pending it is kept."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick + 30)
    invite(state, state.tick + 40, "meeting-2")
    record = planned(state)
    assert fired(controller, state, "a", record) == ("meeting_soon",)
    record.pending.append("dialogue")
    del state.meetings.pending["meeting-1"]
    assert fired(controller, state, "a", record) == ("dialogue", "meeting_soon")
    assert record.pending == ["meeting_soon", "dialogue"]
    del state.meetings.pending["meeting-2"]
    assert fired(controller, state, "a", record) == ("dialogue",)
    assert record.pending == ["dialogue"] and record.meetings_soon == []


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_off_when_not_among_the_triggers(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: with `meeting_soon` left out of `agents.triggers` nothing fires or is
    remembered."""
    triggers = tuple(t for t in DEFAULT_TRIGGERS if t != "meeting_soon")
    controller, _, state, _ = llm_world(registry, make_world, AgentConfig(triggers=triggers))
    state.tick = 1000
    invite(state, state.tick + 30)
    record = planned(state)
    assert fired(controller, state, "a", record) == ()
    assert record.meetings_soon == [] and record.pending == []


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_goes_to_the_llm_not_the_routine(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2: a hungry adult with food would get a routine `eat` plan, but with a
    meeting soon the LLM is asked, and the prompt says why."""
    controller, engine, state, backend = llm_world(registry, make_world)
    ana = state.villagers["a"]
    ana.needs["hunger"] = AgentConfig().act_at["eat"] + 1
    ana.inventory = Inventory({"berries": 2})
    view = controller.view(state)
    cat = Catalog({"eat": ("berries",)}, {}, ("berries",))
    assert routine(view, ana, ("need",), cat, None, None, 0) is not None
    assert routine(view, ana, ("need", "meeting_soon"), cat, None, None, 0) is None
    mind_of(controller).records = {"a": planned(state)}  # `need` fires: hunger is past act_at
    invite(state, state.tick + 30)
    state, _ = engine.step(state, controller.intents(state))
    notes = controller.events()
    made = [d for kind, d in notes if kind == "plan_made" and d["actor"] == "a"]
    assert [d["triggers"] for d in made] == [["need", "meeting_soon"]]
    assert not [d for kind, d in notes if kind == "plan_routine" and d["actor"] == "a"]
    asked = [c for c in backend.calls if c.kind == "plan" and c.villager == "a"]
    assert len(asked) == 1
    assert mind_of(controller).records["a"].pending == []  # answered: the trigger is spent
    assert "Deciding now because: need, meeting_soon\n" in asked[0].messages[1].content


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_meeting_soon_record_survives_a_snapshot(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC2: the meetings already fired for are saved and restored, so a resumed
    run does not fire again; a snapshot from before M3d loads with none."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    invite(state, state.tick + 30)
    record = planned(state)
    fired(controller, state, "a", record)
    data = record.to_dict()
    assert data["meetings_soon"] == ["meeting-1"]
    back = Record.from_dict(json.loads(json.dumps(data)))
    assert back.meetings_soon == ["meeting-1"]
    back.pending = []
    assert fired(controller, state, "a", back) == ()
    old = {k: v for k, v in data.items() if k != "meetings_soon"}
    assert Record.from_dict(old).meetings_soon == []


def plan_calls(backend: FakeBackend, vid: str) -> list[str]:
    """The user message of each plan call made for `vid`."""
    return [c.messages[1].content for c in backend.calls if c.kind == "plan" and c.villager == vid]


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_a_working_invitee_is_made_due_once_in_the_window(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2 (R23a): a villager in the middle of long work is not asked before the
    window; once the meeting is `meeting_soon_hours` away they are made due and asked once,
    and the same meeting does not make them due again."""
    controller, _, state, backend = llm_world(registry, make_world)
    state.tick = 1000
    ana, mind = state.villagers["a"], mind_of(controller)
    ana.activity = Activity("action", "berries", None, 600.0, 0.0, 1.0)  # hours of work
    mind.records = {"a": planned(state)}
    invite(state, state.tick + SOON + 1)
    view = controller.view(state)
    assert not mind.meeting_soon_due(view, ana)
    controller.intents(state)
    assert plan_calls(backend, "a") == []  # busy and outside the window: not due
    state.tick += 1
    assert mind.meeting_soon_due(controller.view(state), ana)
    controller.intents(state)
    calls = plan_calls(backend, "a")
    assert len(calls) == 1
    because = next(line for line in calls[0].splitlines() if line.startswith("Deciding now"))
    assert "meeting_soon" in because.split(": ")[1].split(", ")
    assert not mind.meeting_soon_due(controller.view(state), ana)
    for _ in range(3):
        state.tick += 1
        ana.activity = Activity("action", "berries", None, 600.0, 0.0, 1.0)
        controller.intents(state)
    assert len(plan_calls(backend, "a")) == 1


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_a_sleeping_invitee_is_not_made_due(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC2 (R23a): a sleeper inside the window is not woken for the meeting."""
    controller, _, state, backend = llm_world(registry, make_world)
    state.tick = 1000
    ana, mind = state.villagers["a"], mind_of(controller)
    ana.activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    mind.records = {"a": planned(state)}
    invite(state, state.tick + 30)
    for _ in range(3):
        assert not mind.meeting_soon_due(controller.view(state), ana)
        controller.intents(state)
        state.tick += 1
    assert plan_calls(backend, "a") == []
    assert mind.records["a"].meetings_soon == []


@pytest.mark.req("REQ-SOC-005", "REQ-SOC-024")
def test_no_meeting_soon_due_during_a_fallback_window(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-005 AC2 (R23a): while the scripted mind drives a villager (`fallback_until`)
    `prepare` asks nothing, so a busy villager is not made due every tick for it."""
    controller, _, state, _ = llm_world(registry, make_world)
    state.tick = 1000
    ana, mind = state.villagers["a"], mind_of(controller)
    record = planned(state)
    record.fallback_until = state.tick + 1
    mind.records = {"a": record}
    invite(state, state.tick + 30)
    assert not mind.meeting_soon_due(controller.view(state), ana)
    state.tick += 1
    assert mind.meeting_soon_due(controller.view(state), ana)
