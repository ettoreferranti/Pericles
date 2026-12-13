"""The standing assembly: schedule, agenda, village report and sitting (REQ-SOC-024)."""

import re
from collections.abc import Callable
from typing import Any

import pytest

from pericles.core import assembly, inspection, meetings, offices
from pericles.core.buildings import Building, Ownership
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CallMeeting, Hearing, HoldMeeting, ProposeTopic, Raised
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact, repeal
from pericles.core.meetings import AgendaItem, Losses, Meetings
from pericles.core.offices import Office
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("............",) * 6
FAR = Coord(11, 5)
DAY = 1440  # one-minute ticks
NOTICE = 120  # meeting_notice_hours 2.0
AT = DAY + 19 * 60  # day index 1 at 19:00, with assembly_every_days 2
CFG: dict[str, Any] = {
    "town_hall_building": "town_hall",
    "village_store_building": "storehouse",
    "assembly_enabled": True,
    "debug_invariants": True,
}
CONFIG = EngineConfig(**CFG)
SHARE = "Share the berries."


def world(make_world: MakeWorld) -> WorldState:
    """A complete hall at (0,0)-(2,2). Models a, b, c, d, e stand beside it, scripted adult s
    too, Kit (a child) too, and model f is far away."""
    people = [
        Villager("a", "Ana", Coord(1, 3), model="m"),
        Villager("b", "Bo", Coord(0, 3), model="m"),
        Villager("c", "Cy", Coord(2, 3), model="m"),
        Villager("d", "Di", Coord(0, 4), model="m"),
        Villager("e", "Ed", Coord(3, 3), model="m"),
        Villager("s", "Sol", Coord(1, 4)),
        Villager("k", "Kit", Coord(2, 4), adult=False),
        Villager("f", "Fay", FAR, model="m"),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    return state


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def reasons(events: list[Event]) -> list[str]:
    return [str(d["reason"]) for d in of(events, "intent_rejected")]


def propose(
    engine: Engine,
    state: WorldState,
    actor: str,
    topic: str = "proposal",
    text: str = SHARE,
    payload: dict[str, Any] | None = None,
) -> list[Event]:
    return engine.step(state, [ProposeTopic(actor, topic, text, payload or {})])[1]


def convene(engine: Engine, state: WorldState) -> str:
    """Let the engine call the day-1 assembly, then move to its start tick; its id."""
    state.tick = AT - NOTICE
    (called,) = of(engine.step(state, [])[1], "meeting_called")
    state.tick = AT
    return str(called["meeting"])


def sit(
    engine: Engine,
    state: WorldState,
    meeting: str,
    hearings: tuple[Hearing, ...] = (),
    raised: tuple[Raised, ...] = (),
    actor: str = "a",
) -> list[Event]:
    intent = HoldMeeting(actor, meeting, hearings=hearings, raised=raised)
    return engine.step(state, [intent])[1]


def yes(item: str, voters: str = "abcde") -> Hearing:
    return Hearing(item, (), tuple((v, "yes") for v in voters))


@pytest.mark.req("REQ-SOC-024")
def test_assembly_notice_day_is_within_its_year(registry: Registry, make_world: MakeWorld) -> None:
    """AC1 (R27): in a 3-day year, the assembly on day index 3 is noticed as day 1 of year 2,
    the same numbering as the villager's "It is …, day 1 of year 2" line."""
    calendar = Calendar(seasons=(Season("year", 3),))
    engine = Engine(registry, EngineConfig(**CFG, calendar=calendar))
    state = world(make_world)
    state.tick = 3 * DAY + 19 * 60 - NOTICE
    sink = EventSink(state.tick)
    assembly.schedule(engine.context, state, sink)
    (called,) = [dict(e.data) for e in sink.events if e.kind == "meeting_called"]
    assert called["text"] == (
        "The village assembly meets at the town hall h0 on day 1 of year 2, hour 19."
    )


@pytest.mark.req("REQ-SOC-024")
def test_assembly_called_on_schedule(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with `assembly_every_days` 2 the assembly is called on day indexes 1 and 3, the
    meeting notice before `assembly_hour`, by the village: every living model adult is
    invited, it is posted on the board, and it touches no cooldown or daily count. The notice
    names the day as the villager's calendar line does: 1-based day of a 1-based year (R27)."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    called: list[tuple[int, dict[str, Any]]] = []
    for tick in range(4 * DAY):
        state.tick = tick
        sink = EventSink(tick)
        assembly.schedule(engine.context, state, sink)
        called += [(tick, dict(e.data)) for e in sink.events if e.kind == "meeting_called"]
    assert [t for t, _ in called] == [AT - NOTICE, 3 * DAY + 19 * 60 - NOTICE]
    assert called[0][1] == {
        "meeting": "meeting-1",
        "caller": "village",
        "topic": None,
        "text": "The village assembly meets at the town hall h0 on day 2 of year 1, hour 19.",
        "payload": {},
        "at_tick": AT,
        "town_hall": "h0",
        "invited": ["a", "b", "c", "d", "e", "f"],
        "assembly": True,
    }
    assert called[1][1]["at_tick"] == 3 * DAY + 19 * 60
    assert called[1][1]["text"] == (
        "The village assembly meets at the town hall h0 on day 4 of year 1, hour 19."
    )
    pending = state.meetings.pending["meeting-1"]
    assert pending.assembly and pending.caller == "village" and pending.agenda == []
    assert state.meetings.last_call == {} and state.meetings.call_ticks == []
    state.meetings.pending.clear()
    state.tick = AT - NOTICE
    events = engine.step(state, [])[1]  # the engine calls it too, and pins the notice
    assert [(p["actor"], p["text"]) for p in of(events, "board_posted")] == [
        ("village", "The village assembly meets at the town hall h0 on day 2 of year 1, hour 19.")
    ]
    del state.buildings["h0"]
    state.tick = AT - NOTICE
    events = engine.step(state, [])[1]
    assert of(events, "assembly_skipped") == [{"day": 1, "reason": "no_town_hall"}]
    assert not of(events, "meeting_called")


@pytest.mark.req("REQ-SOC-024")
def test_assembly_off_by_default(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with the assembly disabled (the default) nothing is called or skipped, no assembly
    is coming, and no topic can be queued."""
    assert EngineConfig().assembly_enabled is False
    state, engine = (
        world(make_world),
        Engine(registry, EngineConfig(**{**CFG, "assembly_enabled": False})),
    )
    assert assembly.next_tick(engine.context, state) is None
    state.tick = AT - NOTICE
    events = engine.step(state, [])[1]
    assert not of(events, "meeting_called") and not of(events, "assembly_skipped")
    assert state.meetings.pending == {}
    assert reasons(propose(engine, state, "a")) == ["no_assembly"]
    assert state.meetings.queue == []


@pytest.mark.req("REQ-SOC-024")
def test_propose_topic_queues_once(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: an adult with a model queues one topic from anywhere, validated as a call; a second
    is refused `topic_queued`; a bad payload `bad_payload:<reason>`; a scripted adult
    `no_model`."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = propose(engine, state, "f", text="  Share the berries.  ")
    assert of(events, "topic_proposed") == [
        {"actor": "f", "item": "topic-1", "topic": "proposal", "text": SHARE, "payload": {}}
    ]
    assert reasons(propose(engine, state, "f", text="Another.")) == ["topic_queued"]
    assert reasons(propose(engine, state, "a", "project", payload={"build": "castle"})) == [
        "bad_payload:unknown building"
    ]
    assert reasons(propose(engine, state, "a", "riddle")) == ["unknown_topic"]
    assert reasons(propose(engine, state, "a", text="  ")) == ["empty_text"]
    assert reasons(propose(engine, state, "s")) == ["no_model"]
    assert of(propose(engine, state, "a"), "topic_proposed")[0]["item"] == "topic-2"
    assert state.meetings.queue == [
        AgendaItem("topic-1", "f", "proposal", SHARE, {}),
        AgendaItem("topic-2", "a", "proposal", SHARE, {}),
    ]
    assert state.meetings.next_topic == 2


@pytest.mark.req("REQ-SOC-024")
def test_agenda_order_and_max_topics(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: queued topics come first, in order, then topics raised from the floor; at most
    `assembly_max_topics` (3) are taken and the rest lapse `max_topics`. A raise by an attendee
    with a queued topic lapses `topic_queued`, a second raise `already_raised`, a bad one
    `invalid_payload:<r>`, and a raise by a non-attendee is ignored."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    propose(engine, state, "a", text="First.")
    propose(engine, state, "b", text="Second.")
    meeting = convene(engine, state)
    raised = (
        Raised("f", "proposal", "Far away.", {}),
        Raised("c", "proposal", "Third.", {}),
        Raised("a", "proposal", "Again.", {}),
        Raised("e", "project", "A castle.", {"build": "castle"}),
        Raised("d", "proposal", "Fourth.", {}),
        Raised("c", "proposal", "Twice.", {}),
    )
    events = sit(engine, state, meeting, raised=raised)
    assert of(events, "meeting_topic") == [
        {
            "meeting": meeting,
            "item": "topic-1",
            "proposer": "a",
            "topic": "proposal",
            "text": "First.",
            "payload": {},
            "raised": False,
        },
        {
            "meeting": meeting,
            "item": "topic-2",
            "proposer": "b",
            "topic": "proposal",
            "text": "Second.",
            "payload": {},
            "raised": False,
        },
        {
            "meeting": meeting,
            "item": f"{meeting}/1",
            "proposer": "c",
            "topic": "proposal",
            "text": "Third.",
            "payload": {},
            "raised": True,
        },
    ]
    assert of(events, "topic_lapsed") == [
        {"item": f"{meeting}/2", "meeting": meeting, "reason": "topic_queued"},
        {"item": f"{meeting}/3", "meeting": meeting, "reason": "invalid_payload:unknown building"},
        {"item": f"{meeting}/4", "meeting": meeting, "reason": "max_topics"},
        {"item": f"{meeting}/5", "meeting": meeting, "reason": "already_raised"},
    ]
    assert [r["item"] for r in of(events, "meeting_result")] == [
        "topic-1",
        "topic-2",
        f"{meeting}/1",
    ]
    kinds = [e.kind for e in events]
    assert (
        kinds.index("topic_lapsed") < kinds.index("assembly_report") < kinds.index("meeting_topic")
    )
    assert state.meetings.queue == [] and meeting not in state.meetings.pending


@pytest.mark.req("REQ-SOC-024")
def test_queued_topics_beyond_max_lapse(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: queued topics beyond `assembly_max_topics` lapse `max_topics` too, in queue order."""
    state = world(make_world)
    engine = Engine(registry, EngineConfig(**{**CFG, "assembly_max_topics": 1}))
    propose(engine, state, "a", text="First.")
    propose(engine, state, "b", text="Second.")
    meeting = convene(engine, state)
    events = sit(engine, state, meeting, raised=(Raised("c", "proposal", "Third.", {}),))
    assert [t["item"] for t in of(events, "meeting_topic")] == ["topic-1"]
    assert of(events, "topic_lapsed") == [
        {"item": "topic-2", "meeting": meeting, "reason": "max_topics"},
        {"item": f"{meeting}/1", "meeting": meeting, "reason": "max_topics"},
    ]


@pytest.mark.req("REQ-SOC-024")
def test_report_heard_by_attendees_only(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the sitting opens with `assembly_report` for its attendees: the village store's
    contents, hungry adults (hunger at least `report_hunger_fraction` of critical) out of all
    living adults, losses discovered since the last assembly (then reset), offices with their
    holders and the laws in force. `report` itself is pure."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    state.buildings["s1"] = Building(
        "s1",
        "storehouse",
        Coord(6, 0),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"wood": 2, "berries": 4}),
    )
    state.buildings["p1"] = Building(
        "p1",
        "storehouse",
        Coord(9, 0),
        Ownership("personal", ("c",)),
        complete=True,
        storage=Inventory({"wood": 2}),
    )
    state.next_building = 3
    draft = Office("", "Guard", "Watch the stores at night.")
    assert offices.create(engine.context, state, draft, None, EventSink(0)) is None
    assert offices.seat(engine.context, state, "office-1", "b", None, None, EventSink(0)) is None
    law = Law("", 1, "Leave other people's stores alone.", "authority", 0, "certain")
    assert enact(engine.context, state, law, "authority", None, EventSink(0)) is None
    meeting = convene(engine, state)
    state.store_seen = {"c": {"p1": {"wood": 5, "stone": 1}}}
    state.store_seen_at = {"c": {"p1": 0}}
    inspection.inspect_store(state, "c", state.buildings["p1"], EventSink(AT))
    for vid, hunger in {"a": 50.0, "b": 49.9, "s": 80.0, "k": 90.0, "f": 100.0}.items():
        state.villagers[vid].needs["hunger"] = hunger
    expected = {
        "store": {"building": "s1", "items": {"berries": 4, "wood": 2}},
        "hungry": 3,
        "adults": 7,
        "losses": {"count": 1, "items": {"stone": 1, "wood": 3}},
        "offices": [{"id": "office-1", "name": "Guard", "holders": ["b"]}],
        "laws": [
            {
                "id": "law-1",
                "version": 1,
                "text": "Leave other people's stores alone.",
                "author": "authority",
            }
        ],
    }
    assert assembly.report(engine.context, state) == expected
    assert assembly.report(engine.context, state) == expected  # pure: nothing reset
    events = sit(engine, state, meeting)
    assert of(events, "assembly_report") == [
        {"meeting": meeting, "attendees": ["a", "b", "c", "d", "e"], **expected}
    ]
    assert state.meetings.losses_since == Losses()
    assert assembly.report(engine.context, state)["losses"] == {"count": 0, "items": {}}
    del state.buildings["s1"]
    assert assembly.report(engine.context, state)["store"] is None


@pytest.mark.req("REQ-SOC-024")
def test_losses_accumulate_between_assemblies(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: every `loss_discovered` adds one to the count and its items to the totals."""
    state = world(make_world)
    store = Building("p1", "storehouse", Coord(9, 0), Ownership("personal", ("c",)), complete=True)
    state.buildings["p1"] = store
    for seen in ({"wood": 3}, {"wood": 2, "stone": 4}):
        state.store_seen = {"c": {"p1": seen}}
        state.store_seen_at = {"c": {"p1": 0}}
        inspection.inspect_store(state, "c", store, EventSink(0))
    assert state.meetings.losses_since == Losses(2, {"stone": 4, "wood": 5})
    inspection.inspect_store(state, "c", store, EventSink(0))  # nothing missing: no loss
    assert state.meetings.losses_since.count == 2


@pytest.mark.req("REQ-SOC-024")
def test_one_attendance_count_per_sitting(
    registry: Registry, make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC4: attendance is counted once, at the start, and every item's majority uses that
    count; votes of non-attendees are ignored."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    for who in "abc":
        propose(engine, state, who, text=f"Topic of {who}.")
    meeting = convene(engine, state)
    counted: list[str] = []
    real = meetings.present_at

    def counting(ctx: Any, s: WorldState, m: meetings.Meeting) -> list[str]:
        counted.append(m.id)
        return real(ctx, s, m)

    monkeypatch.setattr(meetings, "present_at", counting)
    hearings = (yes("topic-1", "abcf"), yes("topic-2", "ab"), yes("topic-3", "abcde"))
    events = sit(engine, state, meeting, hearings)
    assert counted == [meeting]
    assert [
        (r["item"], r["passed"], r["yes"], r["attendees"]) for r in of(events, "meeting_result")
    ] == [
        ("topic-1", True, 3, 5),
        ("topic-2", False, 2, 5),
        ("topic-3", True, 5, 5),
    ]
    assert len(of(events, "resolution_passed")) == 2


@pytest.mark.req("REQ-SOC-024")
def test_speech_cap_per_sitting(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: speeches are capped per item by `max_meeting_speeches` and per sitting by
    `assembly_max_speeches_total`."""
    state = world(make_world)
    config = {**CFG, "max_meeting_speeches": 2, "assembly_max_speeches_total": 3}
    engine = Engine(registry, EngineConfig(**config))
    for who in "abc":
        propose(engine, state, who, text=f"Topic of {who}.")
    meeting = convene(engine, state)
    talk = tuple((v, f"{v} speaks.") for v in "abc")
    hearings = tuple(Hearing(f"topic-{n}", talk, ()) for n in (1, 2, 3))
    events = sit(engine, state, meeting, hearings)
    assert [(s["item"], s["speaker"], s["order"]) for s in of(events, "meeting_speech")] == [
        ("topic-1", "a", 0),
        ("topic-1", "b", 1),
        ("topic-2", "a", 0),
    ]


@pytest.mark.req("REQ-SOC-024")
def test_assembly_failures_close_cleanly(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: an assembly nobody holds, held by a non-attendee, short of quorum, or whose hall is
    gone, closes with `meeting_failed` and a reason; never `caller_dead`; its queued topics
    stay queued for the next assembly."""
    queued = [AgendaItem("topic-1", "a", "proposal", SHARE, {})]

    def fresh() -> tuple[WorldState, Engine, str]:
        state, engine = world(make_world), Engine(registry, CONFIG)
        propose(engine, state, "a")
        return state, engine, convene(engine, state)

    state, engine, meeting = fresh()
    events = engine.step(state, [])[1]
    assert of(events, "meeting_failed") == [
        {"meeting": meeting, "reason": "not_held", "attendees": []}
    ]
    assert state.meetings.queue == queued and state.meetings.pending == {}

    state, engine, meeting = fresh()
    events = sit(engine, state, meeting, actor="f")
    assert reasons(events) == ["not_attendee"]
    assert of(events, "meeting_failed") == [
        {"meeting": meeting, "reason": "not_held", "attendees": []}
    ]
    assert not of(events, "assembly_report") and state.meetings.queue == queued

    state, engine, meeting = fresh()
    for vid in "bcde":
        state.villagers[vid].pos = FAR
    events = sit(engine, state, meeting)
    assert of(events, "meeting_failed") == [
        {"meeting": meeting, "reason": "no_quorum", "attendees": ["a"]}
    ]
    assert not of(events, "assembly_report") and state.meetings.queue == queued

    state, engine, meeting = fresh()
    del state.buildings["h0"]
    events = sit(engine, state, meeting)
    assert of(events, "meeting_failed") == [
        {"meeting": meeting, "reason": "town_hall_gone", "attendees": []}
    ]
    assert state.meetings.queue == queued and state.meetings.pending == {}


@pytest.mark.req("REQ-SOC-024")
def test_queued_topic_invalidated_lapses(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a queued topic invalidated by opening lapses with a reason: its proposer is dead,
    its law or office is gone, or its candidate is dead; a still-valid one is heard."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    ctx, quiet = engine.context, EventSink(0)
    for name in ("Guard", "Scribe"):
        assert offices.create(ctx, state, Office("", name, "Serve."), None, quiet) is None
    law = Law("", 1, "Leave other people's stores alone.", "authority", 0, "certain")
    assert enact(ctx, state, law, "authority", None, quiet) is None
    propose(engine, state, "e")
    propose(engine, state, "b", "law", "Repeal it.", {"op": "repeal", "law_id": "law-1"})
    election = {"office_id": "office-2", "assign": "f", "replaces": None}
    propose(engine, state, "c", "election", "Fay as scribe.", election)
    propose(engine, state, "d", "office", "No guard.", {"op": "abolish", "office_id": "office-1"})
    propose(engine, state, "a")
    assert [i.id for i in state.meetings.queue] == [f"topic-{n}" for n in range(1, 6)]
    meeting = convene(engine, state)
    for vid in "ef":
        engine.kill(state, vid, "accident", quiet)
    assert repeal(ctx, state, "law-1", "authority", None, quiet) is None
    offices.abolish(ctx, state, "office-1", None, quiet)
    events = sit(engine, state, meeting, (yes("topic-5", "abcd"),))
    assert of(events, "topic_lapsed") == [
        {"item": "topic-1", "meeting": meeting, "reason": "proposer_dead"},
        {"item": "topic-2", "meeting": meeting, "reason": "invalid_payload:unknown law"},
        {
            "item": "topic-3",
            "meeting": meeting,
            "reason": "invalid_payload:candidate must be an adult with a model",
        },
        {"item": "topic-4", "meeting": meeting, "reason": "invalid_payload:unknown office"},
    ]
    assert [r["item"] for r in of(events, "meeting_result")] == ["topic-5"]
    assert of(events, "resolution_passed") == [
        {"meeting": meeting, "item": "topic-5", "text": SHARE}
    ]


@pytest.mark.req("REQ-SOC-024")
def test_hall_busy(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: `next_tick` is the start of the next assembly (None when disabled or with no hall);
    an ad-hoc call that would start on it at the assembly's hall is refused `hall_busy`."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    ctx = engine.context
    for now, expected in ((0, AT), (AT, AT), (AT + 1, 3 * DAY + 19 * 60)):
        state.tick = now
        assert assembly.next_tick(ctx, state) == expected
    state.tick = AT - NOTICE
    events = engine.step(state, [CallMeeting("a", "proposal", SHARE, {})])[1]
    assert reasons(events) == ["hall_busy"]
    state.meetings.pending.clear()
    state.tick = AT - NOTICE - 1
    events = engine.step(state, [CallMeeting("a", "proposal", SHARE, {})])[1]
    assert reasons(events) == [] and of(events, "meeting_called")
    del state.buildings["h0"]
    assert assembly.next_tick(ctx, state) is None


@pytest.mark.req("REQ-SOC-024")
def test_meetings_state_round_trips(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the queue, the topic counter and the losses since the last assembly are saved and
    restored; an M3c snapshot without them loads empty."""
    record = Meetings(
        queue=[AgendaItem("topic-3", "a", "proposal", SHARE, {})],
        next_topic=3,
        losses_since=Losses(2, {"wood": 5}),
    )
    data = record.to_dict()
    assert data["queue"] == [
        {
            "id": "topic-3",
            "proposer": "a",
            "topic": "proposal",
            "text": SHARE,
            "payload": {},
            "raised": False,
        }
    ]
    assert (data["next_topic"], data["losses_since"]) == (3, {"count": 2, "items": {"wood": 5}})
    assert Meetings.from_dict(data) == record
    assert Meetings.from_dict({}) == Meetings()


ON: dict[str, Any] = {"assembly_enabled": True}


@pytest.mark.req("REQ-SOC-024")
@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"assembly_every_days": 0}, "assembly_every_days must be at least 1"),
        ({"assembly_hour": -1}, "assembly_hour must be an hour of the day"),
        ({**ON, "assembly_hour": 24}, "assembly_hour must be an hour of the day"),
        ({"assembly_max_topics": 0}, "assembly_max_topics must be at least 1"),
        ({"assembly_max_speeches_total": 0}, "assembly_max_speeches_total must be at least 1"),
        ({"report_hunger_fraction": 0.0}, "report_hunger_fraction must be in (0, 1]"),
        ({"report_hunger_fraction": 1.5}, "report_hunger_fraction must be in (0, 1]"),
    ],
)
def test_assembly_settings_validated(settings: dict[str, Any], message: str) -> None:
    """AC1: the assembly settings are validated; the hour must fall within the calendar's day
    only when the assembly is enabled."""
    with pytest.raises(ValueError, match=re.escape(message)):
        EngineConfig(**settings)
    assert EngineConfig(**{**ON, "assembly_hour": 23}).assembly_hour == 23
    assert EngineConfig(assembly_hour=24).assembly_hour == 24
    assert EngineConfig(report_hunger_fraction=1.0).report_hunger_fraction == 1.0
    defaults = EngineConfig()
    assert (
        defaults.assembly_every_days,
        defaults.assembly_hour,
        defaults.assembly_max_topics,
        defaults.assembly_max_speeches_total,
        defaults.report_hunger_fraction,
    ) == (2, 19, 3, 12, 0.5)
