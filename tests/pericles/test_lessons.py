from collections.abc import Callable

import pytest

from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    Converse,
    CoupleOutcome,
    Intent,
    TeachOutcome,
)
from pericles.core.state import Proposal, Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......")
TEACH_TICKS = 240  # teach_hours 4.0 at one-minute ticks


def world(make_world: MakeWorld, **a_fields: object) -> WorldState:
    return make_world(
        ROWS,
        [
            Villager("a", "Ada", Coord(0, 0), **a_fields),  # type: ignore[arg-type]
            Villager("b", "Bo", Coord(1, 0)),
        ],
    )


def run(engine: Engine, state: WorldState, intents: list[Intent] | None = None) -> list[Event]:
    return engine.step(state, intents or [])[1]


def of(events: list[Event], kind: str) -> list[dict[str, object]]:
    return [dict(e.data) for e in events if e.kind == kind]


def teach(teacher: str, knowledge: str) -> Converse:
    return Converse("a", "b", "let me show you", (TeachOutcome(teacher, knowledge),))


@pytest.mark.req("REQ-SOC-003")
def test_teaching_takes_teach_hours_and_needs_the_teacher_to_know(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: after the teaching time the learner knows a recipe, building or tech taught in
    dialogue; AC2: a teacher cannot teach what they do not know."""
    engine = Engine(econ)
    state = world(make_world, knowledge={"saw"})
    events = run(engine, state, [teach("a", "saw")])
    assert of(events, "lesson_started") == [
        {
            "teacher": "a",
            "learner": "b",
            "knowledge": "saw",
            "done_tick": TEACH_TICKS,
            "dialogue": "let me show you",
        }
    ]
    assert "saw" not in state.villagers["b"].knowledge
    while state.tick < TEACH_TICKS:
        assert not of(run(engine, state), "taught")
    assert "saw" not in state.villagers["b"].knowledge
    events = run(engine, state)
    assert of(events, "taught") == [{"teacher": "a", "learner": "b", "knowledge": "saw"}]
    assert "saw" in state.villagers["b"].knowledge
    assert not state.lessons


@pytest.mark.req("REQ-SOC-003")
@pytest.mark.parametrize(
    ("knowledge", "a_knows", "b_knows", "reason"),
    [
        ("saw", set(), set(), "unknown_to_teacher"),
        ("saw", {"saw"}, {"saw"}, "already_known"),
        ("wood", {"wood"}, set(), "not_teachable"),
        ("commons", set(), set(), "village_knowledge"),
        ("lore", {"lore"}, set(), None),
        ("hut", {"hut"}, set(), None),
    ],
)
def test_lesson_rejections_and_teachable_kinds(
    econ: Registry,
    make_world: MakeWorld,
    knowledge: str,
    a_knows: set[str],
    b_knows: set[str],
    reason: str | None,
) -> None:
    """AC2: an unknown, already-known, non-teachable or village-wide id is rejected; recipes,
    buildings and technologies are teachable."""
    state = world(make_world, knowledge=set(a_knows))
    state.villagers["b"].knowledge = set(b_knows)
    state.village_knowledge.add("commons")
    events = run(Engine(econ), state, [teach("a", knowledge)])
    rejected = of(events, "lesson_rejected")
    if reason is None:
        assert not rejected
        assert of(events, "lesson_started")
    else:
        assert [r["reason"] for r in rejected] == [reason]
        assert rejected[0]["knowledge"] == knowledge
        assert not state.lessons


@pytest.mark.req("REQ-SOC-003")
def test_the_listener_can_teach_the_initiator_and_a_stranger_cannot_teach(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: either party may teach the other; AC2: a third party is not a teacher."""
    state = world(make_world)
    state.villagers["b"].knowledge = {"saw"}
    engine = Engine(econ)
    events = run(engine, state, [teach("b", "saw")])
    assert of(events, "lesson_started")[0]["learner"] == "a"
    events = run(engine, state, [Converse("b", "a", "x", (TeachOutcome("z", "saw"),))])
    assert [r["reason"] for r in of(events, "lesson_rejected")] == ["bad_party"]


@pytest.mark.req("REQ-SOC-003")
def test_a_pending_lesson_is_not_started_twice(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: the same lesson cannot be started again while it is pending."""
    state = world(make_world, knowledge={"saw"})
    engine = Engine(econ)
    run(engine, state, [teach("a", "saw")])
    events = run(engine, state, [teach("a", "saw")])
    assert [r["reason"] for r in of(events, "lesson_rejected")] == ["already_known"]
    assert len(state.lessons) == 1


@pytest.mark.req("REQ-SOC-003")
def test_dead_parties_void_lessons(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a lesson whose teacher or learner has died is void; nothing is learned."""
    engine = Engine(econ)
    state = world(make_world, knowledge={"saw"})
    state.villagers["c"] = Villager("c", "Cy", Coord(2, 0), knowledge={"saw"})
    run(engine, state, [teach("a", "saw")])
    engine.kill(state, "b", "test", EventSink(state.tick))
    events = run(engine, state)
    assert of(events, "lesson_void") == [
        {"teacher": "a", "learner": "b", "knowledge": "saw", "reason": "died:b"}
    ]
    assert not state.lessons
    assert not of(events, "taught")


@pytest.mark.req("REQ-SOC-003")
def test_lessons_round_trip_and_old_snapshots_load_empty(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: pending lessons survive a snapshot round trip; old snapshots load none."""
    state = world(make_world, knowledge={"saw"})
    run(Engine(econ), state, [teach("a", "saw")])
    data = state.to_dict()
    assert WorldState.from_dict(data).lessons == state.lessons
    assert state.lessons
    old = {k: v for k, v in data.items() if k not in ("promises", "lessons")}
    assert WorldState.from_dict(old).lessons == []


def couple(make_world: MakeWorld, **b_fields: object) -> tuple[WorldState, Converse]:
    state = make_world(
        ROWS,
        [
            Villager("a", "Ada", Coord(0, 0), sex="female"),
            Villager("b", "Bo", Coord(1, 0), sex="male", **b_fields),  # type: ignore[arg-type]
        ],
    )
    return state, Converse("a", "b", "be mine", (CoupleOutcome(),))


@pytest.mark.req("REQ-SOC-003")
def test_couple_by_agreement_uses_the_courting_rules(econ: Registry, make_world: MakeWorld) -> None:
    """The agreed pair is partnered with the same checks as accepting a proposal: adults only,
    neither already partnered, and any open proposals of the pair are cleared."""
    state, talk = couple(make_world)
    state.proposals = {"a": Proposal("b", 99), "b": Proposal("a", 99), "z": Proposal("a", 99)}
    events = run(Engine(econ), state, [talk])
    assert sorted(state.proposals) == ["z"]
    assert of(events, "couple_formed") == [{"villagers": ["a", "b"]}]
    assert (state.villagers["a"].partner, state.villagers["b"].partner) == ("b", "a")

    for fields, reason in (
        ({"adult": False}, "target_too_young"),
        ({"partner": "x"}, "target_partnered"),
    ):
        state, talk = couple(make_world, **fields)
        events = run(Engine(econ), state, [talk])
        assert of(events, "couple_failed") == [{"dialogue": "be mine", "reason": reason}]
        assert not of(events, "couple_formed")
    state, talk = couple(make_world)
    state.villagers["a"].partner = "y"
    assert of(run(Engine(econ), state, [talk]), "couple_failed")[0]["reason"] == "already_partnered"


@pytest.mark.req("REQ-SOC-003")
@pytest.mark.parametrize(("teach_hours", "ticks"), [(4.0, 4), (0.01, 1)])
def test_lesson_duration_follows_tick_minutes_with_a_one_tick_floor(
    econ: Registry, make_world: MakeWorld, teach_hours: float, ticks: int
) -> None:
    """AC1: teach_hours converts through tick_minutes, and a lesson takes at least one tick."""
    calendar = Calendar(seasons=(Season("year", 100),), tick_minutes=60)
    config = EngineConfig(calendar=calendar, teach_hours=teach_hours)
    state = world(make_world, knowledge={"saw"})
    events = run(Engine(econ, config), state, [teach("a", "saw")])
    assert of(events, "lesson_started")[0]["done_tick"] == ticks
