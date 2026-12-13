"""Meetings, votes and trials in core (M3c; REQ-SOC-005, REQ-SOC-006)."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.core import meetings
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CallMeeting, HoldMeeting, Wait
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, enact, learn
from pericles.core.life import SLEEP
from pericles.core.meetings import present_at
from pericles.core.state import Activity, Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("............", "............", "............", "............", "............")
FAR = Coord(11, 4)
NOTICE = 120  # meeting_notice_hours 2.0 at one minute a tick
CFG: dict[str, Any] = {"town_hall_building": "town_hall", "debug_invariants": True}
CONFIG = EngineConfig(**CFG)
FINE = {"kind": "fine", "items": {"wood": 2}, "beneficiary": "victim"}
LAW_DRAFT: dict[str, Any] = {
    "text": "Leave other people's stores alone.",
    "mode": "by_villagers",
    "penalty": FINE,
    "rule": {"hook": "forbid", "action": "take", "scope": {"not_may_use": True}},
}
ENACT = {"op": "enact", "law": LAW_DRAFT}
YES, NO, ABSTAIN = "yes", "no", "abstain"
I1 = "meeting-1/1"  # the one agenda item of an ad-hoc meeting-1


def world(make_world: MakeWorld) -> WorldState:
    """A complete hall at (0,0)-(2,2). Models a, b, c, d stand beside it, scripted adult s too,
    Kit (a child) too, and model f is far away."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m", inventory=Inventory({"wood": 1})),
        Villager("c", "Cy", Coord(1, 3), model="m"),
        Villager("d", "Di", Coord(2, 3), model="m", inventory=Inventory({"wood": 5})),
        Villager("s", "Sol", Coord(3, 0)),
        Villager("k", "Kit", Coord(3, 3), adult=False),
        Villager("f", "Fay", FAR, model="m"),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    return state


def engine_for(registry: Registry, config: EngineConfig = CONFIG) -> Engine:
    return Engine(registry, config)


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def reasons(events: list[Event]) -> list[str]:
    return [str(d["reason"]) for d in of(events, "intent_rejected")]


def call(
    engine: Engine,
    state: WorldState,
    topic: str = "law",
    payload: dict[str, Any] | None = None,
    actor: str = "a",
    text: str = "Let us agree a rule.",
) -> list[Event]:
    intent = CallMeeting(actor, topic, text, ENACT if payload is None else payload)
    return engine.step(state, [intent])[1]


def hold(
    engine: Engine,
    state: WorldState,
    meeting: str = "meeting-1",
    speeches: tuple[tuple[str, str], ...] = (),
    votes: tuple[tuple[str, str], ...] = (),
    actor: str = "a",
    tick: int | None = None,
) -> list[Event]:
    """Jump to the meeting's start tick (or `tick`) and send the HoldMeeting."""
    state.tick = state.meetings.pending[meeting].at_tick if tick is None else tick
    return engine.step(state, [HoldMeeting(actor, meeting, speeches, votes)])[1]


def everyone(vote: str, who: str = "abcd") -> tuple[tuple[str, str], ...]:
    return tuple((v, vote) for v in who)


def sanction(**changes: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "accused": "d",
        "act": "took_from",
        "victim": "b",
        "law_id": None,
        "penalty": FINE,
    }
    return {**payload, **changes}


@pytest.mark.req("REQ-SOC-005")
def test_valid_call_emits_everything(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a model adult at the hall calls a meeting; the event lists the invited model adults
    only, the start is call tick + notice, and the call is posted on the board by the caller."""
    state, engine = world(make_world), engine_for(registry)
    events = call(engine, state)
    (called,) = of(events, "meeting_called")
    assert called == {
        "meeting": "meeting-1",
        "caller": "a",
        "topic": "law",
        "text": "Let us agree a rule.",
        "payload": ENACT,
        "at_tick": NOTICE,
        "town_hall": "h0",
        "invited": ["a", "b", "c", "d", "f"],
        "assembly": False,
    }
    (post,) = of(events, "board_posted")
    assert post["actor"] == "a" and post["text"] == "Let us agree a rule."
    assert post["accusation"] is False and post["law_id"] is None
    assert "meeting-1" in state.meetings.pending


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.parametrize(
    ("actor", "topic", "payload", "reason"),
    [
        ("s", "law", ENACT, "no_model"),
        ("k", "law", ENACT, "too_young"),
        ("f", "law", ENACT, "not_at_town_hall"),
        ("a", "election", {}, "bad_payload"),
        ("a", "office", {}, "bad_payload"),
        ("a", "chat", {}, "unknown_topic"),
        ("a", "law", {"op": "enact"}, "bad_payload"),
        ("a", "law", {"op": "burn", "law_id": "law-1"}, "bad_payload"),
        ("a", "law", {"op": "repeal", "law_id": "law-9"}, "bad_payload"),
        ("a", "sanction", {"accused": "nobody"}, "bad_payload"),
    ],
)
def test_call_meeting_validates(
    registry: Registry,
    make_world: MakeWorld,
    actor: str,
    topic: str,
    payload: dict[str, Any],
    reason: str,
) -> None:
    """AC1/AC5: each way a call can be invalid is rejected with its reason and starts nothing."""
    state, engine = world(make_world), engine_for(registry)
    events = call(engine, state, topic, payload, actor)
    got = reasons(events)
    assert len(got) == 1 and got[0].split(":")[0] == reason
    assert not of(events, "meeting_called") and not of(events, "board_posted")
    assert not state.meetings.pending and not state.meetings.last_call


@pytest.mark.req("REQ-SOC-005")
def test_call_needs_a_town_hall_and_empty_text(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: no complete hall (none configured, or unfinished) is `no_town_hall`; blank text is
    `empty_text`."""
    state = world(make_world)
    assert reasons(call(engine_for(registry, EngineConfig()), state)) == ["no_town_hall"]
    state.buildings["h0"].complete = False
    assert reasons(call(engine_for(registry), state)) == ["no_town_hall"]
    state.buildings["h0"].complete = True
    assert reasons(call(engine_for(registry), state, text="   ")) == ["empty_text"]


@pytest.mark.req("REQ-SOC-005")
def test_one_pending_meeting_per_hall_cooldown_and_daily_cap(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a second call while one is pending, a repeat call within the caller's cooldown and a
    third call in a day are each rejected; rejected calls count for nothing."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state, payload={"op": "repeal", "law_id": "law-9"})  # rejected: counts nothing
    assert not state.meetings.last_call
    call(engine, state)
    assert reasons(call(engine, state, actor="b")) == ["meeting_pending"]
    hold(engine, state, tick=NOTICE + 1)  # nobody held it: it closes, freeing the hall
    assert not state.meetings.pending
    assert reasons(call(engine, state)) == ["cooldown"]
    assert of(call(engine, state, actor="b"), "meeting_called")
    hold(engine, state, "meeting-2", tick=state.tick + NOTICE + 1)
    assert reasons(call(engine, state, actor="c")) == ["daily_limit"]
    state.tick = engine.config.calendar.ticks_per_day + 5  # the next day
    assert of(call(engine, state, actor="c"), "meeting_called")


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.req("REQ-SOC-006")
def test_meeting_passes_law_and_attendees_learn(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC2-AC3 / REQ-SOC-006 AC1: speeches and votes are events, a majority of
    attendees enacts the law as the villagers' own and each attendee learns it at once."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    speeches = (("b", "Good idea."), ("a", "Agreed."))
    events = hold(engine, state, speeches=speeches, votes=(*everyone(YES, "abc"), ("d", NO)))
    assert of(events, "meeting_speech") == [
        {"meeting": "meeting-1", "item": I1, "speaker": "b", "text": "Good idea.", "order": 0},
        {"meeting": "meeting-1", "item": I1, "speaker": "a", "text": "Agreed.", "order": 1},
    ]
    assert [d["voter"] for d in of(events, "meeting_vote")] == ["a", "b", "c", "d"]
    assert of(events, "meeting_result") == [
        {
            "meeting": "meeting-1",
            "item": I1,
            "passed": True,
            "yes": 3,
            "no": 1,
            "abstain": 0,
            "attendees": 4,
        }
    ]
    (enacted,) = of(events, "law_enacted")
    assert enacted["by"] == "villagers" and enacted["meeting"] == "meeting-1"
    assert enacted["law"]["id"] == "law-1" and enacted["law"]["author"] == "villagers"
    learned = of(events, "law_learned")
    assert [(d["villager"], d["how"]) for d in learned] == [(v, "meeting") for v in "abcd"]
    assert state.law_knowledge["a"] == {"law-1": 1} and "f" not in state.law_knowledge
    assert not state.meetings.pending


@pytest.mark.req("REQ-SOC-006")
def test_meeting_amends_and_repeals(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a passed amend or repeal changes the law as the villagers; amending teaches the
    attendees the new version."""
    state, engine = world(make_world), engine_for(registry)
    law = Law.from_dict({**LAW_DRAFT, "author": "villagers"})
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    amend_payload = {"op": "amend", "law_id": "law-1", "change": {"text": "Hands off."}}
    call(engine, state, payload=amend_payload)
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "law_amended")[0]["law"]["version"] == 2
    assert state.law_knowledge["b"] == {"law-1": 2}
    call(engine, state, payload={"op": "repeal", "law_id": "law-1"}, actor="b")
    events = hold(engine, state, "meeting-2", votes=everyone(YES))
    assert of(events, "law_repealed")[0]["by"] == "villagers" and not state.laws


@pytest.mark.req("REQ-SOC-006")
@pytest.mark.req("REQ-SOC-007")
def test_meeting_repeal_is_heard_by_attendees_only(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-006 AC1 / REQ-SOC-007 AC2: the attendees of a passed repeal stop knowing the law
    (law_forgotten, how meeting); a villager who was not there still knows it."""
    state, engine = world(make_world), engine_for(registry)
    law = Law.from_dict({**LAW_DRAFT, "author": "villagers"})
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    for vid in "abcdf":
        learn(state, vid, "law-1", 1, "board", EventSink(0))
    call(engine, state, payload={"op": "repeal", "law_id": "law-1"})
    events = hold(engine, state, votes=everyone(YES))
    assert [(d["villager"], d["how"]) for d in of(events, "law_forgotten")] == [
        (v, "meeting") for v in "abcd"
    ]
    assert all("law-1" not in state.law_knowledge[v] for v in "abcd")
    assert state.law_knowledge["f"] == {"law-1": 1}


@pytest.mark.req("REQ-SOC-005")
def test_tie_fails(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a tie is not a majority, so the law does not pass."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    events = hold(engine, state, votes=everyone(YES, "ab") + everyone(NO, "cd"))
    (result,) = of(events, "meeting_result")
    assert result["passed"] is False and result["yes"] == 2 and result["no"] == 2
    assert not of(events, "law_enacted") and not state.laws


@pytest.mark.req("REQ-SOC-005")
def test_abstain_counts_as_not_yes(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: abstentions and missing votes never help a motion: 2 yes of 4 attendees fails, and
    3 yes with one abstaining passes."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    votes = (*everyone(YES, "ab"), ("c", ABSTAIN))  # d does not vote
    (result,) = of(hold(engine, state, votes=votes), "meeting_result")
    assert result == {
        "meeting": "meeting-1",
        "item": I1,
        "passed": False,
        "yes": 2,
        "no": 0,
        "abstain": 2,
        "attendees": 4,
    }
    call(engine, state, actor="b")
    votes = (*everyone(YES, "abc"), ("d", ABSTAIN))
    (result,) = of(hold(engine, state, "meeting-2", votes=votes), "meeting_result")
    assert result["passed"] is True and result["abstain"] == 1


@pytest.mark.req("REQ-SOC-005")
def test_no_quorum(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: fewer attendees than `meeting_quorum` closes the meeting with no result and no
    speeches or votes, and the law is not enacted."""
    state = world(make_world)
    engine = engine_for(registry, EngineConfig(**CFG, meeting_quorum=5))
    call(engine, state)
    events = hold(engine, state, speeches=(("a", "Hi"),), votes=everyone(YES))
    assert of(events, "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "no_quorum", "attendees": ["a", "b", "c", "d"]}
    ]
    assert not of(events, "meeting_result") and not of(events, "meeting_speech")
    assert not state.laws and not state.meetings.pending


@pytest.mark.req("REQ-SOC-005")
def test_scripted_never_invited_or_counted(registry: Registry, make_world: MakeWorld) -> None:
    """AC2/AC4 (M3c note): Note: a scripted adult is not invited, does not attend, does not count
    towards quorum and
    its votes and speeches are ignored."""
    state, engine = world(make_world), engine_for(registry)
    for vid in "cd":
        state.villagers[vid].model = None  # only a and b are model villagers near the hall
    events = call(engine, state)
    assert of(events, "meeting_called")[0]["invited"] == ["a", "b", "f"]
    events = hold(engine, state, speeches=(("s", "Hello"),), votes=everyone(YES, "abcds"))
    assert of(events, "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "no_quorum", "attendees": ["a", "b"]}
    ]
    state.villagers["c"].model = "m"  # quorum 3 is now met by a, b, c; s still does not count
    call(engine, state, actor="b")
    events = hold(
        engine,
        state,
        "meeting-2",
        speeches=(("s", "Hello"), ("a", "Hi")),
        votes=everyone(YES, "sabc"),
    )
    assert [d["speaker"] for d in of(events, "meeting_speech")] == ["a"]
    assert [d["voter"] for d in of(events, "meeting_vote")] == ["a", "b", "c"]
    assert of(events, "meeting_result")[0]["attendees"] == 3


@pytest.mark.req("REQ-SOC-005")
def test_only_attendees_speak_and_speeches_are_capped(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a speech or vote from someone who did not attend (far away, or not invited) is
    dropped; at most `max_meeting_speeches` speeches are kept, in the order given."""
    config = EngineConfig(**CFG, max_meeting_speeches=2)
    state, engine = world(make_world), engine_for(registry, config)
    call(engine, state)
    speeches = (("f", "I am far"), ("d", "one"), ("c", "two"), ("b", "three"))
    events = hold(engine, state, speeches=speeches, votes=everyone(YES, "abcdf"))
    assert [(d["speaker"], d["order"]) for d in of(events, "meeting_speech")] == [
        ("d", 0),
        ("c", 1),
    ]
    assert "f" not in [d["voter"] for d in of(events, "meeting_vote")]
    assert of(events, "meeting_result")[0]["attendees"] == 4


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.req("REQ-SOC-006")
def test_trial_fines_the_accused(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC5 / REQ-SOC-006 AC4: the accused is invited and may speak; a passed
    sanction applies the penalty with the cause `trial`."""
    state, engine = world(make_world), engine_for(registry)
    events = call(engine, state, "sanction", sanction())
    assert "d" in of(events, "meeting_called")[0]["invited"]
    events = hold(engine, state, speeches=(("d", "I was hungry"),), votes=everyone(YES, "abc"))
    assert of(events, "meeting_speech")[0]["speaker"] == "d"
    (applied,) = of(events, "penalty_applied")
    assert applied["target"] == "d" and applied["cause"] == "trial"
    assert applied["applied"] == {"wood": 2} and applied["beneficiary"] == "victim"
    assert state.villagers["d"].inventory.count("wood") == 3
    assert state.villagers["b"].inventory.count("wood") == 3
    state.tick = 0
    call(engine, state, "sanction", sanction(accused="c"), actor="c")  # the accused may call it too
    events = hold(engine, state, "meeting-2", votes=everyone(NO))
    assert not of(events, "penalty_applied")


@pytest.mark.req("REQ-SOC-005")
def test_scripted_accused_not_invited(registry: Registry, make_world: MakeWorld) -> None:
    """AC5 (M3c note): Note: a scripted accused is not invited and has no defence turn, but the
    trial still
    runs and can pass."""
    state, engine = world(make_world), engine_for(registry)
    state.villagers["s"].inventory = Inventory({"wood": 4})
    events = call(engine, state, "sanction", sanction(accused="s"))
    assert "s" not in of(events, "meeting_called")[0]["invited"]
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "meeting_result")[0]["passed"] is True
    assert of(events, "penalty_applied")[0]["target"] == "s"
    assert state.villagers["s"].inventory.count("wood") == 2


@pytest.mark.req("REQ-SOC-006")
def test_trial_for_breaking_a_law_names_it(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a `broke_law` sanction needs the law id and the penalty is recorded against it."""
    state, engine = world(make_world), engine_for(registry)
    law = Law.from_dict({**LAW_DRAFT, "author": "villagers"})
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    events = call(engine, state, "sanction", sanction(act="broke_law", law_id=None))
    assert reasons(events)[0].startswith("bad_payload")
    call(engine, state, "sanction", sanction(act="broke_law", law_id="law-1"))
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "penalty_applied")[0]["law_id"] == "law-1"


@pytest.mark.req("REQ-SOC-005")
def test_meeting_failures_close_cleanly(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: the caller dying, the hall vanishing, attendees sleeping or walking off, and nobody
    sending a HoldMeeting each close the meeting with a reason and never crash."""
    # the caller dies before the start
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    engine.kill(state, "a", "illness", EventSink(0))
    state.tick = NOTICE
    events = engine.step(state, [])[1]
    assert of(events, "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "caller_dead", "attendees": []}
    ]
    assert not state.meetings.pending
    # the hall is gone
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    del state.buildings["h0"]
    assert of(hold(engine, state), "meeting_failed")[0]["reason"] == "town_hall_gone"
    # the hall was never finished
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    state.buildings["h0"].complete = False
    assert of(hold(engine, state), "meeting_failed")[0]["reason"] == "town_hall_gone"
    # attendees fall asleep or walk off: quorum is lost
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    state.villagers["b"].activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    state.villagers["c"].pos = FAR
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "meeting_failed")[0]["reason"] == "no_quorum"
    # nobody holds it: closed at the end of the start tick (not_held; quorum was there)
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    state.tick = NOTICE - 1
    assert not of(engine.step(state, [])[1], "meeting_failed")
    assert of(engine.step(state, [])[1], "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "not_held", "attendees": []}
    ]
    assert not state.meetings.pending
    # a hold before the start is rejected and leaves the meeting pending
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    events = engine.step(state, [HoldMeeting("a", "meeting-1", (), ())])[1]
    assert reasons(events) == ["not_due"] and "meeting-1" in state.meetings.pending
    events = engine.step(state, [HoldMeeting("a", "meeting-9", (), ())])[1]
    assert reasons(events) == ["unknown_meeting"]


@pytest.mark.req("REQ-SOC-005")
def test_meeting_on_repealed_law_fails(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: A meeting about a law that was repealed (or a sanction citing one) between the call and
    the
    start fails with `law_gone` and changes nothing."""
    state, engine = world(make_world), engine_for(registry)
    law = Law.from_dict({**LAW_DRAFT, "author": "villagers"})
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    call(engine, state, payload={"op": "amend", "law_id": "law-1", "change": {"text": "New."}})
    del state.laws["law-1"]
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "law_gone", "attendees": []}
    ]
    assert not of(events, "meeting_result")
    assert enact(engine.context, state, law, "villagers", None, EventSink(0)) is None
    call(engine, state, "sanction", sanction(act="broke_law", law_id="law-2"), actor="b")
    del state.laws["law-2"]
    events = hold(engine, state, "meeting-2", votes=everyone(YES))
    assert of(events, "meeting_failed")[0]["reason"] == "law_gone"
    assert not of(events, "penalty_applied")


@pytest.mark.req("REQ-SOC-005")
def test_payload_problem_is_the_validator(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: `payload_problem` accepts well-formed payloads and names the first fault otherwise."""
    state, engine = world(make_world), engine_for(registry)
    ctx: Context = engine.context
    law = Law.from_dict({**LAW_DRAFT, "author": "villagers"})
    assert enact(ctx, state, law, "villagers", None, EventSink(0)) is None
    ok = meetings.payload_problem
    assert ok(ctx, state, "law", ENACT) is None
    assert ok(ctx, state, "law", {"op": "repeal", "law_id": "law-1"}) is None
    amend_mode = {"op": "amend", "law_id": "law-1", "change": {"mode": "certain"}}
    assert ok(ctx, state, "law", amend_mode) is None
    assert ok(ctx, state, "sanction", sanction()) is None
    assert ok(ctx, state, "sanction", sanction(act="broke_law", law_id="law-1")) is None
    bad_laws: list[tuple[str, dict[str, Any]]] = [
        ("law", {"op": "enact", "law": {**LAW_DRAFT, "mode": "block"}}),
        ("law", {"op": "enact", "law": {**LAW_DRAFT, "rule": {"hook": "tax", "action": "take"}}}),
        ("law", {"op": "enact", "law": {"text": "x"}}),
        ("law", {"op": "enact", "law": {**LAW_DRAFT, "extra": 1}}),
        ("law", {"op": "enact", "law": "no"}),
        ("law", {"op": "enact", "law": {**LAW_DRAFT, "penalty": {"kind": "fine"}}}),
        ("law", {"op": "enact", "law": LAW_DRAFT, "law_id": "law-1"}),
        ("law", {"op": "amend", "law_id": "law-1", "change": {}}),
        ("law", {"op": "amend", "law_id": "law-1", "change": {"text": ""}}),
        ("law", {"op": "amend", "law_id": "law-1", "change": {"id": "x"}}),
        ("law", {"op": "repeal"}),
        ("law", {}),
        ("sanction", sanction(act="stole")),
        ("sanction", sanction(victim="nobody")),
        ("sanction", sanction(law_id="law-1")),
        ("sanction", sanction(act="broke_law", law_id="law-7")),
        ("sanction", sanction(penalty={**FINE, "beneficiary": "authority"})),
        ("sanction", sanction(penalty={**FINE, "kind": "flog"})),
        ("sanction", sanction(penalty={**FINE, "items": {"wood": 0}})),
        ("sanction", sanction(penalty={**FINE, "items": {"unobtainium": 1}})),
        ("sanction", sanction(penalty=None)),
        ("sanction", {**sanction(), "extra": 1}),
        ("election", {}),
        ("chat", {}),
    ]
    for topic, payload in bad_laws:
        assert ok(ctx, state, topic, payload), (topic, payload)
    assert (
        ok(
            ctx,
            state,
            "sanction",
            sanction(victim=None, penalty={**FINE, "beneficiary": "village"}),
        )
        is None
    )


@pytest.mark.req("REQ-SOC-005")
def test_meeting_state_round_trips_and_old_snapshots_load(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2/AC4: A pending meeting, the cooldowns and the counter survive to_dict/from_dict; a
    snapshot
    from before meetings loads with none."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    again = WorldState.from_dict(state.to_dict())
    assert again.meetings == state.meetings and again.digest() == state.digest()
    assert again.meetings.pending["meeting-1"].payload == ENACT
    data = world(make_world).to_dict()
    del data["meetings"]
    old = WorldState.from_dict(data)
    assert old.meetings.pending == {} and old.meetings.next_meeting == 0


def test_meeting_settings_validated() -> None:
    """The meeting settings have the plan's defaults and are checked."""
    c = EngineConfig()
    assert (c.town_hall_building, c.meeting_reach, c.meeting_notice_hours) == ("", 3, 2.0)
    assert (c.meeting_cooldown_hours, c.max_meetings_per_day, c.meeting_quorum) == (12.0, 2, 3)
    assert (c.max_meeting_speeches, c.voting_rule) == (6, "majority_of_attendees")
    for bad in (
        {"meeting_reach": 0},
        {"meeting_notice_hours": 0.0},
        {"meeting_cooldown_hours": -1.0},
        {"max_meetings_per_day": 0},
        {"meeting_quorum": 0},
        {"max_meeting_speeches": 0},
        {"voting_rule": "dictator"},
    ):
        with pytest.raises(ValueError, match=next(iter(bad))):
            EngineConfig(**bad)


@pytest.mark.req("REQ-SOC-005")
def test_sleeping_holder_not_counted(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: sending the HoldMeeting does not wake or count its sleeping sender: with the caller
    asleep and a quorum of 4, the meeting fails for no quorum and nobody's work is interrupted."""
    config = EngineConfig(**CFG, meeting_quorum=4)
    state, engine = world(make_world), engine_for(registry, config)
    call(engine, state)
    state.villagers["a"].activity = Activity(SLEEP, SLEEP, None, 0.0, 0.0, 0.0)
    events = hold(engine, state, votes=everyone(YES))
    assert of(events, "meeting_failed") == [
        {"meeting": "meeting-1", "reason": "no_quorum", "attendees": ["b", "c", "d"]}
    ]
    assert not of(events, "work_interrupted")


@pytest.mark.req("REQ-SOC-005")
def test_holder_keeps_own_intent(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: holding a meeting is not the sender's turn: their own intent that tick still runs
    and is not rejected as a duplicate."""
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    state.tick = state.meetings.pending["meeting-1"].at_tick
    hold_intent = HoldMeeting("a", "meeting-1", (), everyone(YES))
    events = engine.step(state, [hold_intent, Wait("a")])[1]
    assert "duplicate_intent" not in reasons(events)
    assert of(events, "meeting_result")[0]["passed"] is True


@pytest.mark.req("REQ-SOC-006")
def test_learned_law_is_the_enacted_one(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: attendees learn the id and version the enactment actually produced."""
    state, engine = world(make_world), engine_for(registry)
    state.next_law = 6
    call(engine, state)
    events = hold(engine, state, votes=everyone(YES))
    (enacted,) = of(events, "law_enacted")
    assert {(d["law_id"], d["version"]) for d in of(events, "law_learned")} == {
        (enacted["law"]["id"], 1)
    }


@pytest.mark.req("REQ-SOC-005")
def test_failed_meeting_names_who_came(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: meeting_failed lists the sorted ids present, judged as for a held meeting: the two
    that are present when quorum is lost, nobody when the meeting never got to attendance."""
    state = world(make_world)
    engine = engine_for(registry, EngineConfig(**CFG, meeting_quorum=5))
    call(engine, state)
    present = present_at(engine.context, state, state.meetings.pending["meeting-1"])
    assert present and present == sorted(present)
    (failed,) = of(hold(engine, state), "meeting_failed")
    assert failed == {"meeting": "meeting-1", "reason": "no_quorum", "attendees": present}
    state, engine = world(make_world), engine_for(registry)
    call(engine, state)
    del state.buildings["h0"]
    (failed,) = of(hold(engine, state), "meeting_failed")
    assert failed == {"meeting": "meeting-1", "reason": "town_hall_gone", "attendees": []}
    state = world(make_world)
    engine = engine_for(registry, EngineConfig(**CFG, meeting_quorum=5))
    call(engine, state)
    state.tick = NOTICE
    (failed,) = of(engine.step(state, [])[1], "meeting_failed")
    assert failed["reason"] == "no_quorum" and failed["attendees"] == present
