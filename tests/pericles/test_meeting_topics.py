"""Every meeting topic and its outcome (M3d; REQ-SOC-005, REQ-SOC-006)."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.core import assembly, meetings, offices
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.construction import free_origin_near
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CallMeeting, Hearing, HoldMeeting
from pericles.core.meetings import AgendaItem, Meeting
from pericles.core.offices import Office
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("............",) * 6
FAR = Coord(11, 5)
CFG: dict[str, Any] = {
    "town_hall_building": "town_hall",
    "debug_invariants": True,
    "meeting_cooldown_hours": 0.0,
    "max_meetings_per_day": 9,
}
CONFIG = EngineConfig(**CFG)
YES, NO = "yes", "no"
GUARD = {"name": "Guard", "duties": "Watch the stores at night."}
CREATE = {"op": "create", "office": GUARD}
CONTRACT: dict[str, Any] = {
    "party": "a",
    "party_gives": {"wood": 2},
    "village_gives": {"berries": 1},
    "period_days": 2,
    "duration_days": 10,
    "notice_days": None,
    "auto_pay": True,
}
SANCTION = {
    "accused": "d",
    "act": "took_from",
    "victim": "b",
    "law_id": None,
    "penalty": {"kind": "fine", "items": {"wood": 2}, "beneficiary": "victim"},
}
LAW = {"op": "enact", "law": {"text": "Leave other people's stores alone.", "mode": "certain"}}


def world(make_world: MakeWorld, rows: tuple[str, ...] = ROWS) -> WorldState:
    """A complete hall at (0,0)-(2,2). Models a, b, c, d stand beside it, scripted adult s too,
    Kit (a child) too, and model f is far away."""
    people = [
        Villager("a", "Ana", Coord(1, 3), model="m"),
        Villager("b", "Bo", Coord(0, 3), model="m"),
        Villager("c", "Cy", Coord(2, 3), model="m"),
        Villager("d", "Di", Coord(0, 4), model="m"),
        Villager("s", "Sol", Coord(1, 4)),
        Villager("k", "Kit", Coord(2, 4), adult=False),
        Villager("f", "Fay", FAR, model="m"),
    ]
    state = make_world(rows, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    return state


def with_guard(engine: Engine, state: WorldState, *holders: str, seats: int = 1) -> None:
    """office-1 Guard with `seats`, held by `holders`."""
    draft = Office("", "Guard", "Watch the stores at night.", seats=seats)
    assert offices.create(engine.context, state, draft, None, EventSink(0)) is None
    for who in holders:
        assert (
            offices.seat(engine.context, state, "office-1", who, None, None, EventSink(0)) is None
        )


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


def reasons(events: list[Event]) -> list[str]:
    return [str(d["reason"]) for d in of(events, "intent_rejected")]


def posts(events: list[Event]) -> list[tuple[str, str]]:
    return [(str(d["actor"]), str(d["text"])) for d in of(events, "board_posted")]


def call(
    engine: Engine,
    state: WorldState,
    topic: str,
    payload: dict[str, Any],
    actor: str = "a",
    text: str = "Let us decide.",
) -> list[Event]:
    return engine.step(state, [CallMeeting(actor, topic, text, payload)])[1]


def passes(
    engine: Engine,
    state: WorldState,
    topic: str,
    payload: dict[str, Any],
    actor: str = "a",
    text: str = "Let us decide.",
    vote: str = YES,
) -> list[Event]:
    """Call a meeting and hold it at its start tick with every attendee voting `vote`."""
    called = call(engine, state, topic, payload, actor, text)
    assert of(called, "meeting_called"), reasons(called)
    meeting = max(state.meetings.pending, key=lambda m: (len(m), m))
    state.tick = state.meetings.pending[meeting].at_tick
    votes = tuple((v, vote) for v in "abcdf")
    return engine.step(state, [HoldMeeting(actor, meeting, (), votes)])[1]


VALID: list[tuple[str, dict[str, Any]]] = [
    ("proposal", {}),
    ("law", LAW),
    ("office", CREATE),
    ("election", {"office_id": "office-1", "assign": "b", "replaces": None}),
    ("project", {"build": "storehouse"}),
    ("project", {"goal": "Fill the storehouse before winter."}),
    ("sanction", SANCTION),
    ("contract", CONTRACT),
]


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.parametrize(("topic", "payload"), VALID)
def test_every_topic_accepted(
    registry: Registry, make_world: MakeWorld, topic: str, payload: dict[str, Any]
) -> None:
    """AC1: a meeting may be called on every topic of REQ-SOC-005 with a valid payload; the
    meeting holds one agenda item, `meeting-1/1`, proposed by the caller."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    events = call(engine, state, topic, payload)
    assert reasons(events) == []
    (called,) = of(events, "meeting_called")
    assert (called["topic"], called["payload"], called["assembly"]) == (topic, payload, False)
    meeting = state.meetings.pending["meeting-1"]
    assert meeting.agenda == [
        AgendaItem("meeting-1/1", "a", topic, "Let us decide.", payload, False)
    ]
    assert (meeting.topic, meeting.text, meeting.payload) == (topic, "Let us decide.", payload)
    assert meetings.SUPPORTED_TOPICS == meetings.TOPICS


BAD: list[tuple[str, dict[str, Any], str, str]] = [
    ("proposal", {"text": "x"}, "a", "proposal takes no payload"),
    (
        "office",
        {"op": "fire", "office_id": "office-1"},
        "a",
        "op must be one of create, amend, abolish",
    ),
    ("office", {"op": "create", "office": {"name": "Guard"}}, "a", "office needs name and duties"),
    (
        "office",
        {"op": "create", "office": {**GUARD, "boss": "a"}},
        "a",
        "unknown office field 'boss'",
    ),
    ("office", {"op": "create", "office": {**GUARD, "seats": 0}}, "a", "seats must be at least 1"),
    (
        "office",
        {"op": "create", "office": {**GUARD, "seats": "2"}},
        "a",
        "seats must be a whole number",
    ),
    (
        "office",
        {"op": "amend", "office_id": "office-9", "change": {"name": "X"}},
        "a",
        "unknown office",
    ),
    (
        "office",
        {"op": "amend", "office_id": "office-1", "change": {"pay": {"item": "wood"}}},
        "a",
        "pay needs item, qty and every_days",
    ),
    (
        "office",
        {"op": "amend", "office_id": "office-1", "change": {"name": " "}},
        "a",
        "empty name",
    ),
    ("office", {"op": "abolish", "office_id": "office-9"}, "a", "unknown office"),
    ("office", {"op": "abolish"}, "a", "payload needs exactly op, office_id"),
    (
        "election",
        {"office_id": "office-1", "assign": "b", "replaces": None},
        "a",
        "office is full: replaces must name a holder",
    ),
    (
        "election",
        {"office_id": "office-1", "assign": "b", "replaces": "d"},
        "a",
        "replaces must name a holder",
    ),
    (
        "election",
        {"office_id": "office-1", "assign": "s", "replaces": "c"},
        "a",
        "candidate must be an adult with a model",
    ),
    (
        "election",
        {"office_id": "office-1", "assign": "k", "replaces": "c"},
        "a",
        "candidate must be an adult with a model",
    ),
    (
        "election",
        {"office_id": "office-1", "assign": "x", "replaces": "c"},
        "a",
        "candidate must be an adult with a model",
    ),
    ("election", {"office_id": "office-2", "assign": "b", "replaces": None}, "a", "unknown office"),
    ("election", {"office_id": "office-1", "remove": "b"}, "a", "remove must name a holder"),
    (
        "election",
        {"office_id": "office-1"},
        "a",
        "payload needs exactly office_id, assign, replaces or office_id, remove",
    ),
    ("project", {"build": "castle"}, "a", "unknown building"),
    ("project", {"build": "mint"}, "a", "building not available to the proposer"),
    ("project", {"goal": "  "}, "a", "empty goal"),
    ("project", {"goal": "x" * 201}, "a", "goal too long"),
    ("project", {"build": "farm", "goal": "x"}, "a", "payload needs exactly build or goal"),
    ("contract", CONTRACT, "b", "the proposer must be the party"),
    (
        "contract",
        {**CONTRACT, "party_gives": {"wood": "2"}},
        "a",
        "party_gives must map items to whole quantities",
    ),
    ("contract", {**CONTRACT, "auto_pay": "yes"}, "a", "auto_pay must be true or false"),
    ("contract", {**CONTRACT, "period_days": 0}, "a", "bad_period"),
    (
        "contract",
        {**CONTRACT, "duration_days": "ten"},
        "a",
        "duration_days must be a whole number or null",
    ),
    ("contract", {**CONTRACT, "party": "s"}, "s", "bad_party"),
]


@pytest.mark.req("REQ-SOC-005")
@pytest.mark.parametrize(("topic", "payload", "proposer", "reason"), BAD)
def test_payload_problems_per_topic(
    registry: Registry,
    make_world: MakeWorld,
    topic: str,
    payload: dict[str, Any],
    proposer: str,
    reason: str,
) -> None:
    """AC1: each topic's invalid payload is refused at proposal with its reason. office-1 has
    one seat, held by c; the mint is known to nobody."""
    state = world(make_world)
    engine = Engine(registry, CONFIG, restricted=frozenset({"mint"}))
    with_guard(engine, state, "c")
    ctx = engine.context
    assert meetings.payload_problem(ctx, state, topic, payload, proposer) == reason


MALFORMED: list[dict[str, Any]] = [
    {"op": "create", "office": None},
    {"op": "create", "office": []},
    {"op": "create", "office": {"name": 1, "duties": "d"}},
    {"op": "create", "office": {**GUARD, "seats": True}},
    {"op": "create", "office": {**GUARD, "term_days": 1.5}},
    {"op": "create", "office": {**GUARD, "pay": "wood"}},
    {"op": "create", "office": {**GUARD, "pay": {"item": 1, "qty": 1, "every_days": 1}}},
    {
        "op": "create",
        "office": {**GUARD, "pay": {"item": "wood", "qty": 1, "every_days": 1, "x": 1}},
    },
    {"op": "create", "office": {**GUARD, "permissions": "fine"}},
    {"op": "create", "office": {**GUARD, "permissions": [None]}},
    {"op": "create", "office": {**GUARD, "permissions": [{"kind": "detain", "max_hours": "x"}]}},
    {"op": "create", "office": {**GUARD, "permissions": [{"kind": "fine", "extra": 1}]}},
    {
        "op": "create",
        "office": {
            **GUARD,
            "permissions": [
                {"kind": "spend_communal", "item": "wood", "limit": "2", "every_days": 1}
            ],
        },
    },
    {"op": "create", "office": {**GUARD, "stores": "b1"}},
    {"op": "create", "office": {**GUARD, "stores": [1]}},
    {"op": "amend", "office_id": "office-1", "change": None},
    {"op": "amend", "office_id": "office-1", "change": []},
    {"op": "amend", "office_id": "office-1", "change": {"permissions": [None]}},
    {
        "op": "amend",
        "office_id": "office-1",
        "change": {"pay": {"item": "wood", "qty": "x", "every_days": 1}},
    },
    {"op": "amend", "office_id": "office-1", "change": {"stores": [3]}},
    {"op": "amend", "office_id": "office-1", "change": {"term_days": "60"}},
    {"op": "amend", "office_id": "office-1", "change": {"name": None}},
    {"op": "amend", "office_id": 7, "change": {"name": "X"}},
    {"op": "abolish", "office_id": ["office-1"]},
]


@pytest.mark.req("REQ-SOC-005")
def test_malformed_payloads_never_crash(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: whatever a villager writes into an office payload (or another topic's), validation
    returns a reason and never raises; `offices.amend` returns a reason for a malformed change."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    ctx = engine.context
    for payload in MALFORMED:
        assert isinstance(meetings.payload_problem(ctx, state, "office", payload, "a"), str), (
            payload
        )
    junk: list[tuple[str, Any]] = [
        ("election", {"office_id": 5, "assign": "b", "replaces": None}),
        ("election", {"office_id": "office-1", "assign": ["b"], "replaces": None}),
        ("election", {"office_id": "office-1", "assign": "b", "replaces": 3}),
        ("project", {"build": 3}),
        ("project", {"goal": 3}),
        ("contract", {**CONTRACT, "party": None}),
        ("contract", {**CONTRACT, "village_gives": [["berries", 1]]}),
        ("contract", {**CONTRACT, "party_gives": {"wood": True}}),
        ("contract", {**CONTRACT, "notice_days": 1.5}),
        ("contract", {**CONTRACT, "period_days": None}),
    ]
    for topic, payload in junk:
        assert isinstance(meetings.payload_problem(ctx, state, topic, payload, "a"), str), payload
    for change in ({"pay": {"item": "wood"}}, {"permissions": [None]}, {"seats": "2"}):
        assert isinstance(offices.amend(ctx, state, "office-1", change, None, EventSink(0)), str)
    assert state.offices["office-1"].seats == 1


@pytest.mark.req("REQ-SOC-005")
def test_meeting_events_name_the_item(registry: Registry, make_world: MakeWorld) -> None:
    """AC2/AC3: each speech, vote and result of an ad-hoc meeting names its one item."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    call(engine, state, "proposal", {}, text="We keep the well clean.")
    state.tick = state.meetings.pending["meeting-1"].at_tick
    held = HoldMeeting("a", "meeting-1", (("b", "Agreed."),), (("a", YES), ("b", NO)))
    events = engine.step(state, [held])[1]
    (speech,) = of(events, "meeting_speech")
    assert speech == {
        "meeting": "meeting-1",
        "item": "meeting-1/1",
        "speaker": "b",
        "text": "Agreed.",
        "order": 0,
    }
    assert [d["item"] for d in of(events, "meeting_vote")] == ["meeting-1/1"] * 2
    (result,) = of(events, "meeting_result")
    assert result["item"] == "meeting-1/1" and result["passed"] is False
    assert not of(events, "resolution_passed")


@pytest.mark.req("REQ-SOC-006")
def test_proposal_passes_as_a_resolution(registry: Registry, make_world: MakeWorld) -> None:
    """A passed proposal is recorded as a resolution, with no other effect."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = passes(engine, state, "proposal", {}, text="We keep the well clean.")
    assert of(events, "resolution_passed") == [
        {"meeting": "meeting-1", "item": "meeting-1/1", "text": "We keep the well clean."}
    ]


@pytest.mark.req("REQ-SOC-006")
def test_office_meeting_creates_and_attendees_learn(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a passed office topic creates, amends and abolishes an office; on each pass the
    attendees (not the absent Fay) learn it by `meeting`, and the village posts what changed."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = passes(engine, state, "office", CREATE)
    (created,) = of(events, "office_created")
    assert created["meeting"] == "meeting-1" and created["office"]["name"] == "Guard"
    learned = of(events, "office_learned")
    assert [(d["villager"], d["office_id"], d["how"]) for d in learned] == [
        (v, "office-1", "meeting") for v in "abcd"
    ]
    assert ("village", "The meeting created office-1 Guard.") in posts(events)
    assert "f" not in state.office_knowledge

    amend = {"op": "amend", "office_id": "office-1", "change": {"seats": 2}}
    events = passes(engine, state, "office", amend)
    (amended,) = of(events, "office_amended")
    assert amended["change"] == {"seats": 2} and amended["meeting"] == "meeting-2"
    assert state.offices["office-1"].seats == 2
    assert ("village", "The meeting amended office-1 Guard.") in posts(events)

    events = passes(engine, state, "office", {"op": "abolish", "office_id": "office-1"})
    assert of(events, "office_abolished")[0]["meeting"] == "meeting-3"
    assert "office-1" not in state.offices
    assert ("village", "The meeting abolished office-1 Guard.") in posts(events)
    assert not of(events, "office_learned")


@pytest.mark.req("REQ-SOC-006")
def test_failed_office_vote_changes_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: an office topic voted down creates nothing and posts nothing from the village."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = passes(engine, state, "office", CREATE, vote=NO)
    assert not state.offices and not of(events, "office_learned")
    assert [p for p in posts(events) if p[0] == "village"] == []


@pytest.mark.req("REQ-SOC-006")
def test_election_seats_and_replaces(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a passed election seats the candidate (term from now), then seats another in place
    of a holder (who is removed), then removes a holder; each with a post by the village."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    events = passes(
        engine, state, "election", {"office_id": "office-1", "assign": "b", "replaces": None}
    )
    (seated,) = of(events, "office_seated")
    assert seated == {
        "office_id": "office-1",
        "villager": "b",
        "term_end_tick": None,
        "replaces": None,
        "meeting": "meeting-1",
        "office_name": "Guard",
    }
    assert ("village", "Bo was elected to office-1 Guard.") in posts(events)
    assert [d["villager"] for d in of(events, "office_learned")] == ["a", "b", "c", "d"]

    replace = {"office_id": "office-1", "assign": "c", "replaces": "b"}
    events = passes(engine, state, "election", replace)
    (vacated,) = of(events, "office_vacated")
    assert (vacated["villager"], vacated["reason"]) == ("b", "removed")
    assert of(events, "office_seated")[0]["replaces"] == "b"
    assert state.offices["office-1"].holder_ids() == ["c"]
    assert ("village", "Cy was elected to office-1 Guard in place of Bo.") in posts(events)

    events = passes(engine, state, "election", {"office_id": "office-1", "remove": "c"})
    (vacated,) = of(events, "office_vacated")
    assert (vacated["villager"], vacated["reason"]) == ("c", "removed")
    assert state.offices["office-1"].holders == ()
    assert ("village", "Cy was removed from office-1 Guard.") in posts(events)


@pytest.mark.req("REQ-SOC-005")
def test_election_full_office_needs_replaces(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an election to a full office that names no holder to replace is refused at the call;
    with a free seat it needs none."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state, "c", seats=2)
    assign = {"office_id": "office-1", "assign": "b", "replaces": None}
    assert reasons(call(engine, state, "election", assign)) == []
    state.meetings.pending.clear()
    offices.seat(engine.context, state, "office-1", "d", None, None, EventSink(0))
    assert reasons(call(engine, state, "election", assign)) == [
        "bad_payload:office is full: replaces must name a holder"
    ]
    assert reasons(call(engine, state, "election", {**assign, "replaces": "d"})) == []


@pytest.mark.req("REQ-SOC-006")
def test_absent_candidate_lapses(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a candidate who does not attend the sitting cannot be seated: after the result the
    item lapses with `candidate_absent`, and nothing changes."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    events = passes(
        engine, state, "election", {"office_id": "office-1", "assign": "f", "replaces": None}
    )
    kinds = [e.kind for e in events]
    assert kinds.index("meeting_result") < kinds.index("topic_lapsed")
    assert of(events, "topic_lapsed") == [
        {"item": "meeting-1/1", "meeting": "meeting-1", "reason": "candidate_absent"}
    ]
    assert not of(events, "office_seated") and state.offices["office-1"].holders == ()
    assert [p for p in posts(events) if p[0] == "village"] == []


@pytest.mark.req("REQ-SOC-006")
def test_defeated_election_of_absent_candidate_does_not_lapse(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: an election that fails gives only its `meeting_result`: a defeated motion is not a
    lapse, even when its candidate is absent."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    events = passes(
        engine,
        state,
        "election",
        {"office_id": "office-1", "assign": "f", "replaces": None},
        vote=NO,
    )
    assert [r["passed"] for r in of(events, "meeting_result")] == [False]
    assert not of(events, "topic_lapsed") and not of(events, "office_seated")


@pytest.mark.req("REQ-SOC-006")
def test_project_places_communal_site(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a passed build project places a communal site of that kind at the first free origin
    near the hall (by Manhattan ring, then row, then column), placed by the proposer."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = passes(engine, state, "project", {"build": "storehouse"})
    (site,) = of(events, "site_placed")
    assert site == {
        "actor": "a",
        "building": "b1",
        "kind": "storehouse",
        "origin": [3, 0],
        "ownership": {"kind": "communal", "owners": []},
    }
    assert of(events, "project_placed") == [
        {
            "meeting": "meeting-1",
            "item": "meeting-1/1",
            "building": "b1",
            "kind": "storehouse",
            "origin": [3, 0],
        }
    ]
    building = state.buildings["b1"]
    assert building.ownership == Ownership("communal") and not building.complete
    # the next goes further out: in ring 3, (3,0) now holds the site and a farm at (2,1) or
    # (1,2) would overlap the hall, so it is (0,3), the ring's last by row
    assert free_origin_near(engine.context, state, "farm", Coord(0, 0)) == Coord(0, 3)


def test_free_origin_near_order(registry: Registry, make_world: MakeWorld) -> None:
    """The search takes the nearest ring first and, within a ring, the lowest row then column."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    ctx = engine.context
    assert free_origin_near(ctx, state, "palisade", Coord(5, 2)) == Coord(5, 2)
    state.buildings["p1"] = Building("p1", "palisade", Coord(5, 2), Ownership("communal"))
    assert free_origin_near(ctx, state, "palisade", Coord(5, 2)) == Coord(5, 1)
    state.buildings["p2"] = Building("p2", "palisade", Coord(5, 1), Ownership("communal"))
    assert free_origin_near(ctx, state, "palisade", Coord(5, 2)) == Coord(4, 2)
    for x, y in ((4, 2), (6, 2), (5, 3)):
        state.buildings[f"q{x}{y}"] = Building(
            f"q{x}{y}", "palisade", Coord(x, y), Ownership("communal")
        )
    assert free_origin_near(ctx, state, "palisade", Coord(5, 2)) == Coord(5, 0)


@pytest.mark.req("REQ-SOC-006")
def test_project_without_a_site_fails(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: with nowhere free near the hall, a passed build project fails with `no_site`."""
    rows = ("...~~~", "...~~~", "...~~~", "~~~~~~", "~~~~~~")
    state, engine = world(make_world, rows), Engine(registry, CONFIG)
    for vid, pos in zip("abcdsk", ((0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)), strict=True):
        state.villagers[vid].pos = Coord(*pos)
    state.villagers["f"].pos = Coord(5, 4)
    events = passes(engine, state, "project", {"build": "storehouse"})
    assert of(events, "project_failed") == [
        {"meeting": "meeting-1", "item": "meeting-1/1", "reason": "no_site"}
    ]
    assert not of(events, "site_placed") and set(state.buildings) == {"h0"}


@pytest.mark.req("REQ-SOC-006")
def test_project_goal_visible_to_all(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a passed goal is recorded in the world for everyone, posted by the village, and
    survives a snapshot."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    events = passes(engine, state, "project", {"goal": "  Fill the storehouse before winter. "})
    sat = state.tick - 1  # the sitting's tick
    goal = {
        "id": "goal-1",
        "text": "Fill the storehouse before winter.",
        "meeting": "meeting-1",
        "tick": sat,
    }
    assert of(events, "goal_set") == [{"goal": goal}]
    assert state.goals["goal-1"].to_dict() == goal and state.next_goal == 1
    assert ("village", "Goal: Fill the storehouse before winter.") in posts(events)
    again = WorldState.from_dict(state.to_dict())
    assert again.goals == state.goals and again.next_goal == 1
    data = state.to_dict()
    del data["goals"], data["next_goal"]
    old = WorldState.from_dict(data)
    assert old.goals == {} and old.next_goal == 0


@pytest.mark.req("REQ-SOC-006")
def test_contract_with_village_needs_party_as_proposer(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC5: only the villager party may propose a contract with the village; once passed, the
    contract binds that villager and the village, made by the meeting, posted by the village."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    assert reasons(call(engine, state, "contract", CONTRACT, actor="b")) == [
        "bad_payload:the proposer must be the party"
    ]
    events = passes(engine, state, "contract", CONTRACT)
    (made,) = of(events, "contract_made")
    contract = made["contract"]
    assert contract["parties"] == ["a", "village"] and contract["made_by"] == "meeting-1"
    assert contract["gives"] == {"a": {"wood": 2}, "village": {"berries": 1}}
    assert (contract["period_days"], contract["notice_days"], contract["auto_pay"]) == (
        2,
        None,
        True,
    )
    sat = state.tick - 1  # the sitting's tick
    assert contract["end_tick"] == sat + 10 * engine.config.calendar.ticks_per_day
    assert (
        "village",
        "contract-1 made with the village: Ana gives 2 wood and the village gives 1 berries "
        "every 2 days.",
    ) in posts(events)


@pytest.mark.req("REQ-SOC-006")
def test_items_carried_out_in_order(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: each passed item takes effect in agenda order, on the state the items before it
    left; an item no longer valid then lapses. Hearings give each item its own votes."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    with_guard(engine, state)
    items = [
        AgendaItem(
            "meeting-1/1",
            "a",
            "office",
            "End the guard.",
            {"op": "abolish", "office_id": "office-1"},
            False,
        ),
        AgendaItem(
            "meeting-1/2",
            "b",
            "election",
            "Bo as guard.",
            {"office_id": "office-1", "assign": "b", "replaces": None},
            False,
        ),
        AgendaItem("meeting-1/3", "c", "proposal", "Keep it.", {}, False),
    ]
    state.meetings.pending["meeting-1"] = Meeting(
        "meeting-1", "a", 5, "h0", ["a", "b", "c", "d"], items
    )
    state.tick = 5
    yes = tuple((v, YES) for v in "abcd")
    hearings = (
        Hearing("meeting-1/1", (("a", "It is not needed."),), yes),
        Hearing("meeting-1/2", (), yes),
        Hearing("meeting-1/3", (), tuple((v, NO) for v in "abcd")),
    )
    events = engine.step(state, [HoldMeeting("a", "meeting-1", hearings=hearings)])[1]
    assert [(d["item"], d["passed"]) for d in of(events, "meeting_result")] == [
        ("meeting-1/1", True),
        ("meeting-1/2", True),
        ("meeting-1/3", False),
    ]
    assert [d["item"] for d in of(events, "meeting_speech")] == ["meeting-1/1"]
    assert of(events, "topic_lapsed") == [
        {"item": "meeting-1/2", "meeting": "meeting-1", "reason": "invalid_payload:unknown office"}
    ]
    assert not of(events, "office_seated") and not of(events, "resolution_passed")


@pytest.mark.req("REQ-SOC-005")
def test_hall_busy(
    registry: Registry, make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: a call whose start would fall on the next assembly's tick at the same hall is refused
    with `hall_busy`; a start on another tick is not."""
    state, engine = world(make_world), Engine(registry, CONFIG)
    assert assembly.next_tick(engine.context, state) is None
    notice = 120  # meeting_notice_hours 2.0 at one minute a tick
    monkeypatch.setattr(assembly, "next_tick", lambda ctx, s: s.tick + notice)
    assert reasons(call(engine, state, "proposal", {})) == ["hall_busy"]
    monkeypatch.setattr(assembly, "hall", lambda ctx, s: "h9")
    assert reasons(call(engine, state, "proposal", {})) == []
    state.meetings.pending.clear()
    monkeypatch.setattr(assembly, "hall", lambda ctx, s: "h0")
    monkeypatch.setattr(assembly, "next_tick", lambda ctx, s: s.tick + notice + 1)
    assert reasons(call(engine, state, "proposal", {})) == []


@pytest.mark.req("REQ-SOC-005")
def test_old_meeting_snapshot_loads_as_agenda(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an M3c snapshot's meeting (topic, text and payload) loads as a one-item agenda with
    id `<meeting>/1` proposed by the caller; the new form round-trips."""
    old = {
        "id": "meeting-4",
        "caller": "b",
        "topic": "law",
        "text": "A rule.",
        "payload": LAW,
        "at_tick": 90,
        "hall": "h0",
        "invited": ["a", "b"],
    }
    meeting = Meeting.from_dict(old)
    assert meeting.agenda == [AgendaItem("meeting-4/1", "b", "law", "A rule.", LAW, False)]
    assert (meeting.topic, meeting.text, meeting.payload) == ("law", "A rule.", LAW)
    assert meeting.assembly is False and meeting.town_hall == "h0" and meeting.at_tick == 90
    data = meeting.to_dict()
    assert data["agenda"] == [
        {
            "id": "meeting-4/1",
            "proposer": "b",
            "topic": "law",
            "text": "A rule.",
            "payload": LAW,
            "raised": False,
        }
    ]
    assert data["assembly"] is False and "topic" not in data
    assert Meeting.from_dict(data) == meeting
