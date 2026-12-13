"""The agents' assembly runner: topics raised from the floor, the report and the items heard
one by one, and what attendees remember of it (M3d; REQ-SOC-024, REQ-SOC-005)."""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, get_args

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.controller import Controller
from pericles.agents.dialogue import Dialogues
from pericles.agents.meetings import (
    ASSEMBLY_RAISE,
    MEETING_SPEECH,
    MEETING_VOTE,
    Meetings,
    Raise,
    RaiseTopic,
    proposal,
)
from pericles.agents.memories import report_text
from pericles.agents.plan import catalog_for
from pericles.agents.planmind import plan_minds
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.analysis.metrics import Row, llm_usage
from pericles.core import assembly, offices
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import HoldMeeting
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact
from pericles.core.meetings import TOPICS, AgendaItem, Losses, Meeting
from pericles.core.offices import Office
from pericles.core.state import Villager, WorldState
from pericles.llm.cache import ResponseCache
from pericles.llm.calls import CallLog
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Request, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ("............",) * 6
DAY = 1440  # one-minute ticks
AT = DAY + 19 * 60  # day index 1 at 19:00, with assembly_every_days 2
CFG: dict[str, Any] = {
    "town_hall_building": "town_hall",
    "village_store_building": "storehouse",
    "assembly_enabled": True,
}
SHARE = "Share the berries."
FINE = {"kind": "fine", "items": {"wood": 2}, "beneficiary": "village"}
SANCTION = {"accused": "d", "act": "took_from", "victim": "b", "law_id": None, "penalty": FINE}
REST = json.dumps({"goal": "g", "steps": [{"action": "rest", "qty": 1}], "reason": "r"})
NO = json.dumps({"raise": False})
REPORT = (
    "the village store holds 40 berries; 2 of 6 adults hungry; 2 losses reported (5 berries); "
    "offices: Guard (Bo); laws: law-1."
)
STEERING_WORDS = (
    "you should",
    "you must",
    "you ought",
    "vote yes",
    "vote no",
    "obey",
    "punish",
    "should propose",
    "should elect",
    "should pay",
    "it is wise",
    "it is best",
    "consider raising",
    "remember to",
)


def world(make_world: MakeWorld) -> WorldState:
    """A complete hall at (0,0)-(2,2); model adults a, b, c, d beside it, scripted Sol beside
    it too, model Fay far away. The tick is the start of a pending assembly, meeting-1."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m"),
        Villager("c", "Cy", Coord(1, 3), model="m"),
        Villager("d", "Di", Coord(2, 3), model="m"),
        Villager("s", "Sol", Coord(3, 0)),
        Villager("f", "Fay", Coord(11, 5), model="m"),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    state.tick = AT
    meeting = Meeting("meeting-1", "village", AT, "h0", ["a", "b", "c", "d", "f"], [], True)
    state.meetings.pending[meeting.id] = meeting
    state.meetings.next_meeting = 1
    return state


def queue(state: WorldState, proposer: str, topic: str = "proposal", **kw: Any) -> AgendaItem:
    state.meetings.next_topic += 1
    item = AgendaItem(
        f"topic-{state.meetings.next_topic}",
        proposer,
        topic,
        kw.get("text", SHARE),
        kw.get("payload", {}),
    )
    state.meetings.queue.append(item)
    return item


def furnish(registry: Registry, state: WorldState) -> None:
    """A village store with 40 berries, Bo as Guard, law-1, two losses, two hungry adults."""
    state.buildings["s1"] = Building(
        "s1",
        "storehouse",
        Coord(7, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 40}),
    )
    state.next_building = 2
    ctx = Context.build(registry, EngineConfig(**CFG))
    assert offices.create(ctx, state, Office("", "Guard", "Watch."), None, EventSink(0)) is None
    assert offices.seat(ctx, state, "office-1", "b", None, None, EventSink(0)) is None
    law = Law("", 1, "Leave other people's stores alone.", "authority", 0, "certain")
    assert enact(ctx, state, law, "authority", None, EventSink(0)) is None
    state.meetings.losses_since = Losses(2, {"berries": 5})
    state.villagers["a"].needs["hunger"] = 90.0
    state.villagers["s"].needs["hunger"] = 90.0


def raising(vid: str, topic: str = "proposal", text: str = "Dig a well.", **payload: Any) -> str:
    return json.dumps({"raise": True, "topic": topic, "text": text, "payload": payload})


def raise_rule(vid: str, *replies: str) -> FakeRule:
    return FakeRule(replies or (NO,), kind=ASSEMBLY_RAISE, villager=vid)


def speech(vid: str, text: str | None = None) -> FakeRule:
    say = json.dumps({"say": text or f"{vid} speaks"})
    return FakeRule((say,), kind=MEETING_SPEECH, villager=vid)


def vote(vid: str, value: str = "yes") -> FakeRule:
    return FakeRule((json.dumps({"vote": value}),), kind=MEETING_VOTE, villager=vid)


def everyone(raises: Sequence[FakeRule] = (), voters: str = "abcdf") -> list[FakeRule]:
    return [
        *raises,
        *(raise_rule(v) for v in voters),
        *(speech(v) for v in voters),
        *(vote(v) for v in voters),
    ]


def gateway(rules: Sequence[FakeRule], calls: CallLog | None = None) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": FakeBackend(rules)},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        calls,
        sleep=lambda s: None,
    )


class Rig:
    """The runner alone, over a view of `state`; every request is kept."""

    def __init__(
        self,
        registry: Registry,
        state: WorldState,
        rules: Sequence[FakeRule],
        seed: int = 7,
        engine: dict[str, Any] | None = None,
        **config: Any,
    ) -> None:
        self.state = state
        self.agents = AgentConfig(**config)
        self.gateway = gateway(rules)
        self.requests: list[Request] = []
        self.runner = Meetings(self._complete, self.agents, seed, Social())
        self.ctx = Context.build(registry, EngineConfig(**{**CFG, **(engine or {})}))
        index = NodeIndex(state.nodes.values(), self.agents.index_cell)
        self.view = View(self.ctx, state, self.agents, index, {})

    def _complete(self, requests: Sequence[Request]) -> Any:
        self.requests.extend(requests)
        return self.gateway.complete_all(requests)

    def run(self, attendees: Sequence[str] = ("a", "b", "c", "d")) -> HoldMeeting:
        return self.runner.run(self.view, self.state.meetings.pending["meeting-1"], attendees)

    def of(self, kind: str) -> list[Request]:
        return [r for r in self.requests if r.kind == kind]


def text_of(request: Request) -> str:
    return "\n".join(m.content for m in request.messages)


def controller_rig(
    registry: Registry,
    state: WorldState,
    rules: Sequence[FakeRule],
    calls: CallLog | None = None,
    engine: dict[str, Any] | None = None,
) -> tuple[Controller, Engine, Social, list[Request]]:
    agents = AgentConfig()
    seen: list[Request] = []
    gate = gateway([*rules, FakeRule((REST,), kind="plan")], calls)

    def complete(requests: Sequence[Request]) -> Any:
        seen.extend(requests)
        return gate.complete_all(requests)

    social = Social()
    minds = plan_minds(["m"], complete, agents, 7, social, None)
    dialogues = Dialogues(complete, agents, 7, social, None)
    runner = Meetings(complete, agents, 7, social)
    eng = Engine(registry, EngineConfig(**{**CFG, **(engine or {})}))
    controller = scripted_controller(eng.context, agents, minds, None, social, dialogues, runner)
    return controller, eng, social, seen


def tick(controller: Controller, engine: Engine, state: WorldState) -> list[Event]:
    intents = controller.intents(state)
    state, events = engine.step(state, intents)
    controller.observe(state, events)
    return events


def of(events: Sequence[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


# --- raising topics -----------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-024")
def test_raise_asked_only_without_queued_topic(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the "anything to raise?" call goes only to attendees with no queued topic, in an
    order fixed by the seed; the scripted adult and absent villagers are never asked."""
    orders = set()
    for seed in range(10):
        state = world(make_world)
        queue(state, "a")
        rig = Rig(registry, state, everyone(), seed=seed)
        hold = rig.run()
        asked = [r.villager for r in rig.of(ASSEMBLY_RAISE)]
        assert sorted(asked) == ["b", "c", "d"]
        orders.add(tuple(asked))
        assert hold.raised == ()
        assert all(r.template == "assembly_raise.v1" for r in rig.of(ASSEMBLY_RAISE))
        again = Rig(registry, world(make_world), everyone(), seed=seed)
        queue(again.state, "a")
        again.run()
        assert [r.villager for r in again.of(ASSEMBLY_RAISE)] == asked
    assert len(orders) > 1  # the seed matters


@pytest.mark.req("REQ-SOC-024")
def test_raise_stops_when_slots_full(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: raise calls stop once the queued and raised topics fill `assembly_max_topics`; a
    full queue asks nobody."""
    state = world(make_world)
    queue(state, "a")
    raises = [raise_rule(v, raising(v, text=f"{v} asks")) for v in "bcd"]
    rig = Rig(registry, state, everyone(raises), engine={"assembly_max_topics": 2})
    hold = rig.run()
    (asked,) = [r.villager for r in rig.of(ASSEMBLY_RAISE)]
    assert [(r.proposer, r.topic, r.text, r.payload) for r in hold.raised] == [
        (asked, "proposal", f"{asked} asks", {})
    ]
    assert [h.item for h in hold.hearings] == ["topic-1", "meeting-1/1"]
    state = world(make_world)
    queue(state, "a")
    queue(state, "b")
    rig = Rig(registry, state, everyone(raises), engine={"assembly_max_topics": 2})
    hold = rig.run()
    assert rig.of(ASSEMBLY_RAISE) == [] and hold.raised == ()
    assert [h.item for h in hold.hearings] == ["topic-1", "topic-2"]


@pytest.mark.req("REQ-SOC-024")
def test_invalid_raise_logged(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a raise whose payload fails `payload_problem`, or that is not valid output, counts
    as no raise and is logged as an `invalid_turn` agent event; the slot stays open for the
    next attendee."""
    state = world(make_world)
    bad_law = raising("b", "law", "A law.", op="enact")  # no draft
    raises = [
        raise_rule("a", bad_law),
        raise_rule("b", "not json"),
        raise_rule("c", raising("c", "proposal", "Mend the roof.")),
        raise_rule("d", raising("d", "proposal", "   ")),
    ]
    rig = Rig(registry, state, everyone(raises), engine={"assembly_max_topics": 3})
    hold = rig.run()
    assert [(r.proposer, r.text) for r in hold.raised] == [("c", "Mend the roof.")]
    invalid = {d["villager"]: d for k, d in rig.runner.take_events() if k == "invalid_turn"}
    assert sorted(invalid) == ["a", "b", "d"]
    assert all(
        d["call"] == ASSEMBLY_RAISE and d["meeting"] == "meeting-1" for d in invalid.values()
    )
    assert invalid["a"]["error"].startswith("invalid_payload:")
    assert invalid["d"]["error"] == "empty_text"
    assert len(rig.of(ASSEMBLY_RAISE)) == 4


@pytest.mark.req("REQ-SOC-024")
def test_raise_schema() -> None:
    """AC2: the raise schema is {"raise": false} or {"raise": true, topic, text, payload}."""
    assert Raise.model_validate_json(NO).raise_ is False
    found = Raise.model_validate_json(raising("a", "project", "Build.", build="storehouse"))
    assert (found.raise_, found.topic, found.text, found.payload) == (
        True,
        "project",
        "Build.",
        {"build": "storehouse"},
    )
    for bad in ('{"raise": true}', '{"raise": true, "topic": "law"}', '{"raise": false, "x": 1}'):
        with pytest.raises(ValueError):
            Raise.model_validate_json(bad)
    assert "raise" in Raise.model_json_schema()["properties"]
    assert get_args(RaiseTopic) == TOPICS


# --- items, speeches and votes ------------------------------------------------------------


@pytest.mark.req("REQ-SOC-024")
@pytest.mark.req("REQ-SOC-005")
def test_hearings_per_item(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC3 / REQ-SOC-005 AC2: each item gets its own speeches, the proposer first
    (in a sanction the accused next), and a vote of every attendee, all within
    `max_meeting_speeches` per item and `assembly_max_speeches_total` per sitting. The
    HoldMeeting comes from the first attendee by id."""
    state = world(make_world)
    queue(state, "b")
    queue(state, "c", "sanction", text="Di took from Bo.", payload=SANCTION)
    raises = [raise_rule(v, raising(v, text="Mend the roof.")) for v in "ad"]
    rig = Rig(
        registry,
        state,
        everyone(raises),
        engine={"max_meeting_speeches": 3, "assembly_max_speeches_total": 7},
    )
    hold = rig.run()
    assert hold.actor == "a" and hold.meeting == "meeting-1"
    assert hold.speeches == () and hold.votes == ()
    (raised,) = hold.raised
    items = [h.item for h in hold.hearings]
    assert items == ["topic-1", "topic-2", "meeting-1/1"]
    first, trial, floor = hold.hearings
    assert first.speeches[0][0] == "b" and len(first.speeches) == 3
    assert [who for who, _ in trial.speeches][:2] == ["c", "d"] and len(trial.speeches) == 3
    assert [who for who, _ in floor.speeches] == [raised.proposer]  # 7 - 3 - 3 left
    for hearing in hold.hearings:
        assert sorted(hearing.votes) == [(v, "yes") for v in "abcd"]
    assert len(rig.of(MEETING_SPEECH)) == 7
    assert len(rig.of(MEETING_VOTE)) == 12


@pytest.mark.req("REQ-SOC-024")
def test_hearings_match_core_agenda(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (R16): run through the controller and the engine, every hearing the runner sends is
    an item core announces (`meeting_topic`), and every announced item was heard: queued items
    whose proposer died lapse, and the floor items are numbered as core numbers them."""
    state = world(make_world)
    queue(state, "f")
    queue(state, "b", text="Bo's topic.")
    queue(state, "f")  # a dead proposer's item lapses below
    state.meetings.queue[2] = AgendaItem("topic-3", "gone", "proposal", SHARE, {})
    raises = [raise_rule(v, raising(v, text=f"{v} raises")) for v in "acd"]
    controller, engine, _, seen = controller_rig(
        registry, state, everyone(raises), engine={"assembly_max_topics": 4}
    )
    sent: list[HoldMeeting] = []
    intents = controller.intents

    def spy(s: WorldState) -> list[Any]:
        out = intents(s)
        sent.extend(i for i in out if isinstance(i, HoldMeeting))
        return out

    controller.intents = spy  # type: ignore[method-assign, assignment]
    events = tick(controller, engine, state)
    (hold,) = sent
    topics = [d["item"] for d in of(events, "meeting_topic")]
    assert [h.item for h in hold.hearings] == topics
    assert topics[:2] == ["topic-1", "topic-2"] and len(topics) == 4
    assert all(t.startswith("meeting-1/") for t in topics[2:])
    assert of(events, "topic_lapsed") == [
        {"item": "topic-3", "meeting": "meeting-1", "reason": "proposer_dead"}
    ]
    results = of(events, "meeting_result")
    assert [r["item"] for r in results] == topics
    assert all(r["attendees"] == 4 and r["yes"] == 4 for r in results)
    assert not of(events, "intent_rejected")
    assert {r.kind for r in seen} >= {ASSEMBLY_RAISE, MEETING_SPEECH, MEETING_VOTE}


@pytest.mark.req("REQ-SOC-024")
def test_report_in_speech_and_vote_prompts(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: every speech and vote prompt of an assembly shows the village report, as core
    reports it, and the item being heard; a later item's prompts show the earlier items'
    results. The raise prompt shows the report and the agenda so far."""
    state = world(make_world)
    furnish(registry, state)
    queue(state, "a")
    queue(state, "b", text="Bo's topic.")
    rules = [vote("c", "no"), *everyone()]
    rig = Rig(registry, state, rules)
    rig.run()
    assert report_text(assembly.report(rig.ctx, state), {"b": "Bo"}) == REPORT
    calls = [*rig.of(MEETING_SPEECH), *rig.of(MEETING_VOTE)]
    assert calls and all(REPORT in text_of(r) for r in calls)
    assert all(r.template in ("meeting_speech.v2", "meeting_vote.v2") for r in calls)
    first = [r for r in calls if "Item topic-1 (" in text_of(r)]
    second = [r for r in calls if "Item topic-2 (" in text_of(r)]
    assert len(first) == 4 + 4 and len(second) == 4 + 4  # four speeches, four votes each
    for request in first:
        assert "Earlier items" not in text_of(request)
    line = "- topic-1 (proposal, proposed by Ana): passed, 3 yes, 1 no, 0 abstained"
    for request in second:
        assert line in text_of(request)
        assert "Item topic-2 (proposal), proposed by Bo (b): Bo's topic." in text_of(request)
    (raise_call,) = rig.of(ASSEMBLY_RAISE)[:1]
    assert REPORT in text_of(raise_call)
    assert "- topic-1 (proposal, proposed by Ana): Share the berries." in text_of(raise_call)


@pytest.mark.req("REQ-SOC-024")
def test_report_text_edges() -> None:
    """AC3: the report in words when there is no store, an empty one, one loss, no offices or
    laws, and a vacant office."""
    report: dict[str, Any] = {
        "store": None,
        "hungry": 0,
        "adults": 3,
        "losses": {"count": 0, "items": {}},
        "offices": [],
        "laws": [],
    }
    assert report_text(report, {}) == (
        "there is no village store; 0 of 3 adults hungry; no losses reported; no offices; no laws."
    )
    report.update(
        store={"building": "s1", "items": {}},
        losses={"count": 1, "items": {"wood": 2, "berries": 1}},
        offices=[
            {"id": "office-1", "name": "Guard", "holders": []},
            {"id": "office-2", "name": "Cook", "holders": ["a", "b"]},
        ],
        laws=[{"id": "law-1"}, {"id": "law-2"}],
    )
    assert report_text(report, {"a": "Ana", "b": "Bo"}) == (
        "the village store is empty; 0 of 3 adults hungry; 1 loss reported (1 berries and "
        "2 wood); offices: Guard (vacant), Cook (Ana and Bo); laws: law-1, law-2."
    )


@pytest.mark.req("REQ-SOC-005")
def test_proposal_covers_every_topic(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: every topic's payload is put in plain words for the speech and vote prompts."""
    state = world(make_world)
    furnish(registry, state)
    rig = Rig(registry, state, [])

    def words(topic: str, payload: dict[str, Any], text: str = "Text.") -> list[str]:
        return proposal(rig.view, AgendaItem("x", "a", topic, text, payload))

    assert words("proposal", {}, "Share.") == ["Proposal: the village resolves: Share."]
    office = {
        "name": "Cook",
        "duties": "Cook for all.",
        "seats": 2,
        "pay": {"item": "berries", "qty": 2, "every_days": 1, "source": "village"},
        "term_days": 10,
        "permissions": [
            {"kind": "fine"},
            {"kind": "detain", "max_hours": 8},
            {"kind": "spend_communal", "item": "berries", "limit": 6, "every_days": 2},
        ],
        "stores": ["s1"],
    }
    assert words("office", {"op": "create", "office": office}) == [
        "Proposal: create the office Cook.",
        "Duties: Cook for all.",
        "Seats: 2",
        "Pay: 2 berries every day, from the village store",
        "Term: 10 days",
        "May: fine, detain up to 8 h, spend up to 6 berries every 2 days from the village store",
        "Keeps the stores: s1",
    ]
    bare = {"name": "Cook", "duties": "Cook."}
    assert words("office", {"op": "create", "office": bare})[2:] == [
        "Seats: 1",
        "Pay: none",
        "Term: no end",
        "May: nothing beyond any villager",
        "Keeps the stores: none",
    ]
    assert words("office", {"op": "amend", "office_id": "office-1", "change": {"seats": 2}}) == [
        "Proposal: change the office office-1 Guard",
        "- seats becomes: 2",
    ]
    assert words("office", {"op": "abolish", "office_id": "office-1"}) == [
        "Proposal: abolish the office office-1 Guard"
    ]
    elect: dict[str, Any] = {"office_id": "office-1", "assign": "c", "replaces": "b"}
    assert words("election", elect) == [
        "Election: Cy (c) to the office office-1 Guard, in place of Bo (b)"
    ]
    elect["replaces"] = None
    assert words("election", elect) == ["Election: Cy (c) to the office office-1 Guard"]
    assert words("election", {"office_id": "office-1", "remove": "b"}) == [
        "Proposal: remove Bo (b) from the office office-1 Guard"
    ]
    assert words("project", {"build": "storehouse"}) == [
        "Proposal: the village builds a storehouse near the town hall"
    ]
    assert words("project", {"goal": "Fill the store."}) == [
        "Proposal: the village goal becomes: Fill the store."
    ]
    contract = {
        "party": "a",
        "party_gives": {"wood": 2},
        "village_gives": {"berries": 3},
        "period_days": 2,
        "duration_days": None,
        "notice_days": 3,
        "auto_pay": True,
    }
    assert words("contract", contract) == [
        "Proposal: a contract between Ana (a) and the village",
        "Ana gives: 2 wood every 2 days",
        "The village gives: 3 berries every 2 days",
        "Lasts: until ended",
        "Ending it: 3 days' notice",
        "Paid automatically: yes",
    ]
    contract.update(period_days=1, duration_days=10, notice_days=None, auto_pay=False)
    assert words("contract", contract)[1:] == [
        "Ana gives: 2 wood every day",
        "The village gives: 3 berries every day",
        "Lasts: 10 days",
        "Ending it: at any time",
        "Paid automatically: no",
    ]


@pytest.mark.req("REQ-SOC-024")
def test_no_steering_in_assembly_prompts(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the raise, speech and vote prompts of an assembly state facts and the choices, the
    topic kinds and payload shapes as facts; no line tells anyone to propose, elect, obey, pay,
    punish or how to vote."""
    state = world(make_world)
    furnish(registry, state)
    queue(state, "a", "sanction", text="Di took from Bo.", payload=SANCTION)
    raises = [raise_rule("b", raising("b", "project", "A goal.", goal="Fill the store."))]
    rig = Rig(registry, state, everyone(raises))
    rig.run()
    assert {r.kind for r in rig.requests} == {ASSEMBLY_RAISE, MEETING_SPEECH, MEETING_VOTE}
    raise_text = text_of(rig.of(ASSEMBLY_RAISE)[0])
    for topic in ("proposal", "law", "office", "election", "project", "sanction", "contract"):
        assert topic in raise_text
    lowered = " ".join(text_of(r) for r in rig.requests).lower()
    assert not [p for p in AgentConfig().steering_phrases if p in lowered]
    assert not [w for w in STEERING_WORDS if w in lowered]


# --- the controller -----------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-024")
def test_controller_holds_the_assembly(
    registry: Registry, make_world: MakeWorld, tmp_path: Path
) -> None:
    """AC3 (R15): on the tick an assembly starts the controller sends its HoldMeeting from the
    first attendee by id; the agenda is heard and every call counts in the per-adult metrics,
    the raise calls under their own kind."""
    state = world(make_world)
    queue(state, "a")
    log = CallLog(tmp_path / "calls.db")
    controller, engine, _, _ = controller_rig(registry, state, everyone(), log)
    events = tick(controller, engine, state)
    assert "meeting-1" not in state.meetings.pending
    assert [d["item"] for d in of(events, "meeting_result")] == ["topic-1"]
    assert not of(events, "intent_rejected") and not of(events, "meeting_failed")
    kinds = sorted(r.kind for r in log.records() if r.kind != "plan")
    assert kinds == [ASSEMBLY_RAISE] * 3 + [MEETING_SPEECH] * 4 + [MEETING_VOTE] * 4
    by_name = {r.metric: r.value for r in llm_usage([Row(1, "adults", 6.0)], log.records(), DAY)}
    assert by_name["llm_calls.assembly_raise"] == 3.0
    log.close()


@pytest.mark.req("REQ-SOC-024")
def test_too_few_attendees_asks_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: below the quorum the LLM is asked nothing; with nobody present no HoldMeeting is
    sent and the engine closes the assembly `no_quorum`; with some present an empty
    HoldMeeting comes from the first of them by id."""
    for here, reason in (("", "no_quorum"), ("cb", "no_quorum")):
        state = world(make_world)
        queue(state, "a")
        for vid in "abcd":
            if vid not in here:
                state.villagers[vid].pos = Coord(11, 4)
        controller, engine, _, seen = controller_rig(registry, state, everyone())
        sent = [i for i in controller.intents(state) if isinstance(i, HoldMeeting)]
        if here:
            assert sent == [HoldMeeting("b", "meeting-1")]
        else:
            assert sent == []
        state, events = engine.step(state, sent)
        assert of(events, "meeting_failed") == [
            {"meeting": "meeting-1", "reason": reason, "attendees": sorted(here)}
        ]
        assert not [r for r in seen if r.kind != "plan"]
        assert not of(events, "intent_rejected")


@pytest.mark.req("REQ-SOC-024")
def test_plan_prompt_while_assembly_pending(registry: Registry, make_world: MakeWorld) -> None:
    """AC1 (R15): an adult invited to a pending assembly, whose agenda is still empty, gets a
    plan prompt (the default template) that names the assembly without a topic."""
    state = world(make_world)
    state.tick = AT - 60
    agents = AgentConfig()
    ctx = Context.build(registry, EngineConfig(**CFG))
    view = View(ctx, state, agents, NodeIndex(state.nodes.values(), agents.index_cell), {})
    ana = state.villagers["a"]
    template = load_template(agents.plan_template)
    situation = Situation(("idle",), None, 0, None)
    user = plan_messages(view, ana, situation, catalog_for(view, ana), template)[1].content
    assert "- meeting-1: the village assembly (at the town hall h0; today, hour 19)" in user


# --- memories -----------------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-024")
def test_report_memory_for_attendees_only(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the report becomes a memory (importance `assembly_report`) of each attendee, in the
    words of the event; an invited adult who stayed away, and the scripted adult, get none.
    Each item's result memory names the item; a goal set is remembered by the attendees."""
    state = world(make_world)
    furnish(registry, state)
    queue(state, "a", "project", text="A goal.", payload={"goal": "Fill the store."})
    controller, engine, social, _ = controller_rig(registry, state, everyone())
    tick(controller, engine, state)
    config = AgentConfig()
    for vid in "abcd":
        held = social.memories.of(vid)
        (report,) = [m for m in held if m.text.startswith("Assembly report:")]
        assert report.text == f"Assembly report: {REPORT}"
        assert report.importance == config.memory_importance["assembly_report"] == 7
        (result,) = [m for m in held if "topic-1" in m.text and "4 yes" in m.text]
        assert result.text.startswith(
            "The assembly meeting-1 heard topic-1 (project, proposed by Ana: 'A goal.') and it "
            "passed: 4 yes"
        )
        (goal,) = [m for m in held if "goal-1" in m.text]
        assert goal.text == "The assembly meeting-1 set the village goal goal-1: Fill the store."
        assert goal.importance == config.memory_importance["goal_set"] == 6
    assert config.memory_importance["project_placed"] == 5
    for vid in "fs":
        assert not [
            m for m in social.memories.of(vid) if "meeting-1" in m.text or "Assembly" in m.text
        ]


@pytest.mark.req("REQ-SOC-024")
def test_project_placed_remembered(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a project site placed by the assembly is remembered by its attendees."""
    state = world(make_world)
    queue(state, "a", "project", text="A store.", payload={"build": "storehouse"})
    controller, engine, social, _ = controller_rig(registry, state, everyone())
    events = tick(controller, engine, state)
    (placed,) = of(events, "project_placed")
    (memory,) = [m for m in social.memories.of("b") if "site" in m.text]
    x, y = placed["origin"]
    assert memory.text == (
        f"The assembly meeting-1 placed a storehouse site ({placed['building']}) at {x},{y}."
    )
    assert memory.importance == 5
    assert not [m for m in social.memories.of("f") if "site" in m.text]


# --- configuration ------------------------------------------------------------------------


@pytest.mark.req("REQ-SOC-024")
def test_template_settings() -> None:
    """AC2: the meeting and raise templates are settings, v2 and v1 by default; none may be
    empty."""
    config = AgentConfig()
    assert config.meeting_speech_template == "meeting_speech.v2"
    assert config.meeting_vote_template == "meeting_vote.v2"
    assert config.assembly_raise_template == "assembly_raise.v1"
    for key in ("meeting_speech_template", "meeting_vote_template", "assembly_raise_template"):
        with pytest.raises(ValueError, match=f"{key} must be non-empty"):
            AgentConfig(**{key: ""})  # type: ignore[arg-type]


@pytest.mark.req("REQ-SOC-005")
def test_v1_templates_keep_their_sections(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: under the frozen meeting_speech.v1 and meeting_vote.v1 an ad-hoc meeting's prompts
    keep their M3c sections; the item heading belongs to v2."""
    state = world(make_world)
    del state.meetings.pending["meeting-1"]
    meeting = Meeting.single(
        "meeting-2", "a", "proposal", SHARE, {}, AT, "h0", ["a", "b", "c", "d"]
    )
    state.meetings.pending[meeting.id] = meeting
    old: dict[str, Any] = {
        "meeting_speech_template": "meeting_speech.v1",
        "meeting_vote_template": "meeting_vote.v1",
    }
    for config, legacy in ((old, True), ({}, False)):
        rig = Rig(registry, state, everyone(), **config)
        hold = rig.runner.run(rig.view, meeting, ["a", "b", "c", "d"])
        assert hold.actor == "a" and len(hold.votes) == 4 and hold.hearings == ()
        texts = [text_of(r) for r in rig.requests]
        assert all(("## What is proposed" in t) is legacy for t in texts)
        assert all(("## The item being heard" in t) is not legacy for t in texts)
        assert all("a meeting of the villagers" in t for t in texts if not legacy)
