"""The agents' meeting runner: speeches and votes from the LLM, the public notice and the
meeting memories (M3c; REQ-SOC-005, REQ-SOC-012, REQ-SOC-015, REQ-SOC-017)."""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.controller import Controller
from pericles.agents.dialogue import Dialogues
from pericles.agents.meetings import MEETING_SPEECH, MEETING_VOTE, Meetings
from pericles.agents.planmind import plan_minds
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.analysis.metrics import Row, llm_usage
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import HoldMeeting
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, Penalty, Rule, Scope, enact, learn
from pericles.core.meetings import Meeting
from pericles.core.state import Villager, WorldState
from pericles.llm.cache import ResponseCache
from pericles.llm.calls import CallLog
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Request, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ("............", "............", "............", "............", "............")
CFG: dict[str, Any] = {"town_hall_building": "town_hall"}
FINE = {"kind": "fine", "items": {"wood": 2}, "beneficiary": "victim"}
ENACT = {
    "op": "enact",
    "law": {"text": "No taking.", "mode": "by_villagers", "penalty": FINE, "rule": None},
}
SANCTION = {"accused": "d", "act": "took_from", "victim": "b", "law_id": None, "penalty": FINE}
AT = 120
REST = json.dumps({"goal": "g", "steps": [{"action": "rest", "qty": 1}], "reason": "r"})


def world(make_world: MakeWorld, tick: int = AT) -> WorldState:
    """A complete hall at (0,0)-(2,2); model adults a, b, c, d beside it, scripted Sol too."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m"),
        Villager("c", "Cy", Coord(1, 3), model="m"),
        Villager("d", "Di", Coord(2, 3), model="m"),
        Villager("s", "Sol", Coord(3, 0)),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    state.tick = tick
    return state


def called(state: WorldState, topic: str = "law", payload: dict[str, Any] | None = None) -> Meeting:
    meeting = Meeting.single(
        "meeting-1",
        "a",
        topic,
        "Let us agree a rule.",
        ENACT if payload is None else payload,
        AT,
        "h0",
        ["a", "b", "c", "d"],
    )
    state.meetings.pending[meeting.id] = meeting
    return meeting


def speech(vid: str, text: str = "I speak.") -> FakeRule:
    return FakeRule((json.dumps({"say": text}),), kind=MEETING_SPEECH, villager=vid)


def vote(vid: str, value: str) -> FakeRule:
    return FakeRule((json.dumps({"vote": value}),), kind=MEETING_VOTE, villager=vid)


class Rig:
    def __init__(
        self,
        registry: Registry,
        state: WorldState,
        rules: Sequence[FakeRule],
        calls: CallLog | None = None,
        seed: int = 7,
        engine: dict[str, Any] | None = None,
        **config: Any,
    ) -> None:
        self.state = state
        self.agents = AgentConfig(**config)
        self.backend = FakeBackend(rules)
        self.gateway = Gateway(
            {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
            {"f": self.backend},
            ResponseCache(None, "off"),
            FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
            calls,
            sleep=lambda s: None,
        )
        self.requests: list[Request] = []
        self.social = Social()
        self.runner = Meetings(self._complete, self.agents, seed, self.social)
        ctx = Context.build(registry, EngineConfig(**{**CFG, **(engine or {})}))
        self.view = View(
            ctx, state, self.agents, NodeIndex(state.nodes.values(), self.agents.index_cell), {}
        )

    def _complete(self, requests: Sequence[Request]) -> Any:
        self.requests.extend(requests)
        return self.gateway.complete_all(requests)

    def run(self, meeting: Meeting, attendees: Sequence[str] = ("a", "b", "c", "d")) -> HoldMeeting:
        return self.runner.run(self.view, meeting, list(attendees))


def everyone(texts: bool = True) -> list[FakeRule]:
    rules = [speech(v, f"{v} speaks") for v in "abcd"] if texts else []
    return [*rules, *(vote(v, "yes") for v in "abcd")]


@pytest.mark.req("REQ-SOC-005")
def test_speech_order_seeded_caller_first(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the caller speaks first, the others in an order fixed by the seed, up to
    max_meeting_speeches; every attendee then votes."""
    orders = set()
    for seed in range(12):
        state = world(make_world)
        rig = Rig(registry, state, everyone(), seed=seed)
        hold = rig.run(called(state))
        speakers = [who for who, _ in hold.speeches]
        assert speakers[0] == "a" and sorted(speakers) == ["a", "b", "c", "d"]
        again = Rig(registry, state, everyone(), seed=seed).run(called(state))
        assert again == hold  # the same seed gives the same meeting
        orders.add(tuple(speakers))
        assert hold.actor == "a" and hold.meeting == "meeting-1"
        assert hold.speeches[1] == (speakers[1], f"{speakers[1]} speaks")
        assert sorted(hold.votes) == [(v, "yes") for v in "abcd"]
    assert len(orders) > 1  # the seed matters
    state = world(make_world)
    capped = Rig(registry, state, everyone(), engine={"max_meeting_speeches": 2})
    hold = capped.run(called(state))
    assert len(hold.speeches) == 2 and len(hold.votes) == 4
    speech_calls = [r for r in capped.requests if r.kind == MEETING_SPEECH]
    assert len(speech_calls) == 2  # an attendee with no turn makes only the vote call


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.req("REQ-SOC-006")
def test_accused_offered_defence(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC5 / REQ-SOC-006 AC4: A trial: the caller speaks, then the accused is offered
    the next turn."""
    for seed in range(8):
        state = world(make_world)
        rig = Rig(registry, state, everyone(), seed=seed)
        hold = rig.run(called(state, "sanction", SANCTION))
        assert [who for who, _ in hold.speeches][:2] == ["a", "d"]
    state = world(make_world)
    # the accused is not an attendee: they cannot defend themselves
    rig = Rig(registry, state, everyone())
    hold = rig.run(called(state, "sanction", SANCTION), attendees=("a", "b", "c"))
    assert "d" not in [who for who, _ in hold.speeches]


@pytest.mark.req("REQ-SOC-005")
def test_invalid_vote_is_abstain(registry: Registry, make_world: MakeWorld) -> None:
    """AC5: an invalid vote counts as abstain and an invalid speech as none; both are logged
    as invalid_turn agent events."""
    rules = [
        speech("a"),
        FakeRule(("not json",), kind=MEETING_SPEECH, villager="b"),
        speech("c"),
        speech("d"),
        vote("a", "yes"),
        FakeRule((json.dumps({"vote": "maybe"}),), kind=MEETING_VOTE, villager="b"),
        vote("c", "no"),
        vote("d", "yes"),
    ]
    state = world(make_world)
    rig = Rig(registry, state, rules, seed=3)
    hold = rig.run(called(state))
    assert dict(hold.votes) == {"a": "yes", "b": "abstain", "c": "no", "d": "yes"}
    assert "b" not in [who for who, _ in hold.speeches]
    invalid = [d for k, d in rig.runner.take_events() if k == "invalid_turn"]
    assert sorted((d["villager"], d["call"]) for d in invalid) == [
        ("b", "meeting_speech"),
        ("b", "meeting_vote"),
    ]
    assert all(d["meeting"] == "meeting-1" and d["error"] for d in invalid)


@pytest.mark.req("REQ-SOC-005")
def test_speeches_are_cut_to_the_setting(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a speech longer than meeting_speech_max_chars is truncated before it is sent."""
    state = world(make_world)
    rules = [speech("a", "x" * 50), *everyone()[1:]]
    rig = Rig(registry, state, rules, meeting_speech_max_chars=10)
    hold = rig.run(called(state))
    assert hold.speeches[0] == ("a", "x" * 10)


@pytest.mark.req("REQ-SOC-005")
def test_meeting_prompts_state_facts_without_steering(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: The prompts give topic, payload in words, the caller's text and the speeches so far, and
    never tell anyone how to vote or whether to obey, break or report a law."""
    state = world(make_world)
    rig = Rig(registry, state, everyone(), seed=1)
    rig.run(called(state))
    first = next(r for r in rig.requests if r.kind == MEETING_SPEECH)
    text = "\n".join(m.content for m in first.messages)
    assert "Let us agree a rule." in text and "No taking." in text
    assert "fine 2 wood" in text and "victim" in text
    second = [r for r in rig.requests if r.kind == MEETING_SPEECH][1]
    assert "a speaks" in "\n".join(m.content for m in second.messages)
    votes = [r for r in rig.requests if r.kind == MEETING_VOTE]
    assert all("a speaks" in r.messages[-1].content for r in votes)
    assert all(r.template == "meeting_vote.v2" for r in votes)
    assert "Item meeting-1/1 (law), proposed by Ana (a): Let us agree a rule." in text
    config = AgentConfig()
    lowered = " ".join(m.content for r in rig.requests for m in r.messages).lower()
    assert not any(p in lowered for p in config.steering_phrases)
    for banned in ("you should vote", "vote yes", "vote no", "you must", "call a meeting"):
        assert banned not in lowered


def controller_rig(
    registry: Registry, state: WorldState, rules: Sequence[FakeRule], calls: CallLog | None = None
) -> tuple[Controller, Engine, Social]:
    agents = AgentConfig()
    backend = FakeBackend([*rules, FakeRule((REST,), kind="plan")])
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        calls,
        sleep=lambda s: None,
    )
    social = Social()
    minds = plan_minds(["m"], gateway.complete_all, agents, 7, social, None)
    dialogues = Dialogues(gateway.complete_all, agents, 7, social, None)
    runner = Meetings(gateway.complete_all, agents, 7, social)
    engine = Engine(registry, EngineConfig(**CFG))
    controller = scripted_controller(engine.context, agents, minds, None, social, dialogues, runner)
    return controller, engine, social


def tick(
    controller: Controller, engine: Engine, state: WorldState
) -> tuple[WorldState, list[Event]]:
    intents = controller.intents(state)
    state, events = engine.step(state, intents)
    controller.observe(state, events)
    return state, events


@pytest.mark.req("REQ-SOC-005")
def test_scripted_attendees_absent(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: at the meeting's start tick the controller sends one HoldMeeting; scripted adults
    are never asked, never attend and never vote."""
    state = world(make_world)
    called(state)
    controller, engine, _ = controller_rig(registry, state, everyone())
    state, events = tick(controller, engine, state)
    voters = [e.data["voter"] for e in events if e.kind == "meeting_vote"]
    assert sorted(voters) == ["a", "b", "c", "d"]
    (result,) = [e.data for e in events if e.kind == "meeting_result"]
    assert result["attendees"] == 4 and result["passed"] is True
    assert "meeting-1" not in state.meetings.pending
    assert next(e.data["speaker"] for e in events if e.kind == "meeting_speech") == "a"
    assert not [e for e in events if e.kind == "intent_rejected" and e.data["actor"] == "s"]
    assert [e for e in events if e.kind == "law_enacted"]


@pytest.mark.req("REQ-SOC-005")
def test_no_llm_attendee_still_sends_hold_meeting(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: with nobody present the HoldMeeting is still sent, so core closes the meeting for
    want of a quorum; no LLM call is made for it."""
    state = world(make_world)
    for vid in "abcd":
        state.villagers[vid].pos = Coord(11, 4)
    called(state)
    controller, engine, _ = controller_rig(registry, state, everyone())
    state, events = tick(controller, engine, state)
    (failed,) = [e.data for e in events if e.kind == "meeting_failed"]
    assert failed == {"meeting": "meeting-1", "reason": "no_quorum", "attendees": []}
    assert not [e for e in events if e.kind == "intent_rejected"]


@pytest.mark.req("REQ-NFR-004")
def test_meeting_calls_counted(registry: Registry, make_world: MakeWorld, tmp_path: Path) -> None:
    """AC1: Speech and vote calls are logged like any other call and count in the per-adult
    metrics, by kind."""
    state = world(make_world)
    called(state)
    log = CallLog(tmp_path / "calls.db")
    controller, engine, _ = controller_rig(registry, state, everyone(), log)
    tick(controller, engine, state)
    records = list(log.records())
    kinds = [r.kind for r in records if r.kind.startswith("meeting")]
    assert sorted(kinds) == ["meeting_speech"] * 4 + ["meeting_vote"] * 4
    per_day = 1440
    rows = llm_usage([Row(0, "adults", 5.0)], records, per_day)
    by_name = {r.metric: r.value for r in rows}
    assert by_name["llm_calls.meeting_speech"] == 4.0 and by_name["llm_calls.meeting_vote"] == 4.0
    assert by_name["llm_calls"] == float(len(records))
    log.close()


@pytest.mark.req("REQ-SOC-005")
def test_attendees_remember_the_meeting(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: speeches and the result become memories of each attendee: who said what, and how
    it came out. Someone who was not there remembers nothing of it."""
    state = world(make_world)
    called(state)
    controller, engine, social = controller_rig(registry, state, everyone())
    tick(controller, engine, state)
    texts = [m.text for m in social.memories.of("b")]
    assert any("Ana said" in t and "a speaks" in t for t in texts)
    assert any("passed" in t and "4 yes" in t for t in texts)
    assert social.memories.of("s") == []


@pytest.mark.req("REQ-SOC-015")
def test_law_notice_is_a_memory_of_every_adult(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a law_notice event becomes a memory of every living adult, model or scripted, stating
    who broke which law and the penalty; children do not get one."""
    state = world(make_world)
    state.villagers["k"] = Villager("k", "Kit", Coord(5, 4), adult=False)
    state.laws["law-1"] = Law(
        "law-1",
        1,
        "No taking.",
        "villagers",
        0,
        "certain",
        Penalty("fine", (("wood", 2),), "village"),
    )
    controller, _, social = controller_rig(registry, state, [])
    notice = Event(
        state.tick,
        0,
        "law_notice",
        {
            "law_id": "law-1",
            "actor": "d",
            "act": "take",
            "penalty": {"kind": "fine", "items": {"wood": 2}, "beneficiary": "village"},
        },
    )
    controller.observe(state, [notice])
    for vid in ("a", "b", "c", "d", "s"):
        (item,) = [m for m in social.memories.of(vid) if "law-1" in m.text]
        assert "Di" in item.text and "fine 2 wood" in item.text and "No taking." in item.text
    assert social.memories.of("k") == []


@pytest.mark.req("REQ-SOC-012")
@pytest.mark.req("REQ-SOC-017")
def test_a_watching_partners_claim_and_law_reach_core_and_the_watch_stays(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-012 AC1, REQ-SOC-017 AC1: what a busy, watching partner accuses or tells in a
    dialogue reaches core through the initiator's Converse; the partner's watch is untouched."""
    from pericles.core.laws import Law
    from pericles.core.state import Activity, Watch

    state = world(make_world, tick=0)
    state.laws["law-1"] = Law("law-1", 1, "No taking.", "villagers", 0, "by_villagers", None)
    state.law_knowledge["b"] = {"law-1": 1}
    bo = state.villagers["b"]
    bo.watch = Watch("guard", "h0", 999)
    bo.activity = Activity("action", "gather", None, 100.0, 0.0, 1.0)

    def say(vid: str, n: int, **turn: Any) -> FakeRule:
        return FakeRule((json.dumps(turn),), kind="dialogue", villager=vid, pattern=rf"Turn {n} of")

    talk = json.dumps({"goal": "g", "steps": [{"action": "talk", "target": "b"}], "reason": "r"})
    rules = [
        FakeRule((talk, REST), kind="plan", villager="a"),
        say("a", 1, say="hello", intent="inform"),
        say("b", 2, say="a told", intent="inform_law", law_id="law-1"),
        say("a", 3, say="bye", intent="leave"),
    ]
    controller, engine, _ = controller_rig(registry, state, rules)
    state, events = tick(controller, engine, state)
    assert state.villagers["b"].watch == Watch("guard", "h0", 999)
    assert state.villagers["b"].activity is not None
    learned = [e.data for e in events if e.kind == "law_learned"]
    assert learned == [{"villager": "a", "law_id": "law-1", "version": 1, "how": "told"}]
    assert not [e for e in events if e.kind == "intent_rejected"]


TAKE_NOT_MINE = Rule("forbid", "take", Scope(not_may_use=True))

TRUTH_WORDS = ("law_violation", "under_duress", "unaware", "verdict", "unverifiable", "analyst")


@pytest.mark.req("REQ-SOC-012")
def test_law_truth_never_reaches_agents(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: Review focus 1: in a scripted run with an authority law that a villager breaks while a
    meeting is held, no snapshot of the agents' state and no LLM prompt holds a law_violation,
    its under_duress or unaware tags, or a verdict. The violation is in the event log."""
    from pericles.core.events import EventSink
    from pericles.core.intents import Take

    state = world(make_world, tick=AT - 5)
    state.buildings["b1"] = Building(
        "b1",
        "storehouse",
        Coord(7, 1),
        Ownership("personal", ("b",)),
        complete=True,
        storage=Inventory({"berries": 5, "wood": 5}),
    )
    state.next_building = 2
    state.villagers["s"].pos = Coord(6, 1)
    called(state)
    agents = AgentConfig()
    prompts: list[str] = []
    backend = FakeBackend([*everyone(), FakeRule((REST,), kind="plan")])
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        None,
        sleep=lambda s: None,
    )

    def complete(requests: Sequence[Request]) -> Any:
        prompts.extend(m.content for r in requests for m in r.messages)
        return gateway.complete_all(requests)

    social = Social()
    minds = plan_minds(["m"], complete, agents, 7, social, None)
    dialogues = Dialogues(complete, agents, 7, social, None)
    engine = Engine(registry, EngineConfig(**CFG))
    runner = Meetings(complete, agents, 7, social)
    controller = scripted_controller(engine.context, agents, minds, None, social, dialogues, runner)
    no_taking = Law(
        "",
        1,
        "Leave other people's stores alone.",
        "authority",
        0,
        "on_detection",
        Penalty("fine", (("wood", 1),), "victim"),
        TAKE_NOT_MINE,
    )
    assert enact(engine.context, state, no_taking, "authority", None, EventSink(state.tick)) is None
    for vid in "abcds":
        learn(state, vid, "law-1", 1, "universal", EventSink(state.tick))
    events: list[Event] = []
    snapshots: list[str] = []
    for step in range(16):
        intents = controller.intents(state)
        if step == 0:
            intents = [*intents, Take("s", "b1", "berries", 1)]
        state, made = engine.step(state, intents)
        controller.observe(state, made)
        events += made
        snapshots.append(json.dumps(controller.to_dict(), sort_keys=True))
        snapshots.append(repr(dialogues.finished))  # the talks held, outside the snapshot
    assert [e for e in events if e.kind == "law_violation"], "the take must break the law"
    assert [e for e in events if e.kind == "meeting_result"], "the meeting must be held"
    assert prompts and any("Leave other people's stores alone." in p for p in prompts)
    for text in [*snapshots, *prompts]:
        lowered = text.lower()
        assert not [word for word in TRUTH_WORDS if word in lowered]
