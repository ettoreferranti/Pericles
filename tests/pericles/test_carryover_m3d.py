"""M3c carry-overs closed in M3d: universal learning at coming of age, unheld meetings,
`outcome_rejected`, the required `authority`, and remembered fines and refused trades."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.social import Social
from pericles.core import lifecycle
from pericles.core.calendar import Calendar, Season
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CallMeeting, ClaimOutcome, Converse, GiftOutcome
from pericles.core.inventory import Inventory
from pericles.core.laws import Law
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.experiment.runner import run

MakeWorld = Callable[..., WorldState]
DAYS = Calendar(seasons=(Season("year", 100),), day_minutes=4, sunrise_minute=0, sunset_minute=2)
LAW = Law("law-1", 1, "Leave other people's stores alone.", "villagers", 0, "by_villagers", None)


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [dict(e.data) for e in events if e.kind == kind]


@pytest.mark.req("REQ-SOC-017")
def test_new_adult_learns_laws_under_universal(life: Registry, make_world: MakeWorld) -> None:
    """AC2: under `law_awareness: universal` a villager who comes of age learns every law in
    force at once (`how: universal`); under `known` they learn nothing."""
    for awareness, expected in (("universal", {"law-1": 1}), ("known", {})):
        config = EngineConfig(
            calendar=DAYS, adult_age_days=1, old_age_days=50, law_awareness=awareness
        )
        kid = Villager("k", "K", Coord(0, 0), adult=False, parents=("a", "b"), born_tick=-4)
        state = make_world(["...."], [Villager("a", "A", Coord(0, 0)), kid])
        state.laws["law-1"] = LAW
        sink = EventSink(0)
        lifecycle.come_of_age(Engine(life, config).context, state, sink)
        assert state.villagers["k"].adult
        assert state.law_knowledge.get("k", {}) == expected
        learned = of(sink.events, "law_learned")
        if awareness == "universal":
            assert learned == [
                {"villager": "k", "law_id": "law-1", "version": 1, "how": "universal"}
            ]
        else:
            assert not learned


HALL_ROWS = ("............", "............", "............")
CALL_CFG: dict[str, Any] = {"town_hall_building": "town_hall"}


def hall_world(make_world: MakeWorld, here: str) -> WorldState:
    from pericles.core.buildings import Building, Ownership

    people = [Villager(v, v.upper(), Coord(3, 1), model="m") for v in here]
    people += [Villager(v, v.upper(), Coord(11, 2), model="m") for v in "abcd" if v not in here]
    state = make_world(HALL_ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.next_building = 1
    return state


def unheld(registry: Registry, make_world: MakeWorld, here: str) -> list[dict[str, Any]]:
    state = hall_world(make_world, here)
    engine = Engine(registry, EngineConfig(**CALL_CFG, meeting_quorum=3))
    law = {"text": "Be kind.", "mode": "by_villagers", "penalty": None, "rule": None}
    called = engine.step(state, [CallMeeting("a", "law", "Rule.", {"op": "enact", "law": law})])[1]
    (meeting,) = of(called, "meeting_called")
    state.tick = int(meeting["at_tick"])
    events = engine.step(state, [])[1]  # nobody sends a HoldMeeting
    assert not state.meetings.pending
    return of(events, "meeting_failed")


@pytest.mark.req("REQ-SOC-005")
def test_unheld_meeting_not_held(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: a meeting nobody holds is closed at the end of its start tick as `not_held` when
    a quorum is present."""
    failed = unheld(registry, make_world, "abc")
    assert failed == [{"meeting": "meeting-1", "reason": "not_held", "attendees": []}]


@pytest.mark.req("REQ-SOC-005")
def test_unheld_meeting_without_quorum(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: the same, with fewer than the quorum present, is `no_quorum` and names who came."""
    failed = unheld(registry, make_world, "ab")
    assert failed == [{"meeting": "meeting-1", "reason": "no_quorum", "attendees": ["a", "b"]}]


@pytest.mark.req("REQ-EXP-003")
def test_run_requires_authority() -> None:
    """The `authority` argument of `run` has no default: leaving it out is a TypeError."""
    with pytest.raises(TypeError, match="authority"):
        run(None, None, None, None, 1, 1)  # type: ignore[call-arg, arg-type]


@pytest.mark.req("REQ-SOC-012")
def test_bad_speaker_drops_only_that_outcome(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: an outcome naming a speaker outside the conversation is dropped alone with
    `outcome_rejected`; a gift in the same Converse still happens."""
    state = make_world(
        ["...."],
        [
            Villager("a", "A", Coord(0, 0), model="m", inventory=Inventory({"berries": 2})),
            Villager("b", "B", Coord(1, 0), model="m"),
            Villager("c", "C", Coord(2, 0), model="m"),
        ],
    )
    talk = Converse(
        "a",
        "b",
        "t1",
        (ClaimOutcome("c", "other", speaker="c"), GiftOutcome("a", (("berries", 1),))),
    )
    events = Engine(registry, default_config()).step(state, [talk])[1]
    assert of(events, "outcome_rejected") == [
        {"dialogue": "t1", "outcome": "claim", "reason": "bad_speaker"}
    ]
    assert not of(events, "intent_rejected") and not of(events, "claim_made")
    assert [g["items"] for g in of(events, "gift")] == [{"berries": 1}]
    assert state.villagers["b"].inventory.count("berries") == 1


def observed(
    make_world: MakeWorld, event: Event, config: AgentConfig | None = None
) -> dict[str, list[Any]]:
    state = make_world(
        ["......"],
        [
            Villager("a", "Ada", Coord(0, 0), model="m"),
            Villager("b", "Bram", Coord(1, 0), model="m"),
            Villager("z", "Zed", Coord(5, 0), model="m"),
        ],
    )
    social = Social()
    social.observe(state, [event], config or AgentConfig(), calendar=default_config().calendar)
    return {vid: social.memories.of(vid) for vid in ("a", "b", "z")}


def fine(cause: str, **extra: Any) -> Event:
    data = {
        "target": "a",
        "law_id": "law-2",
        "kind": "fine",
        "items": {"berries": 3},
        "applied": {"berries": 2},
        "shortfall": {"berries": 1},
        "beneficiary": "village",
        "cause": cause,
        "law_violation": True,
    }
    return Event(7, 0, "penalty_applied", {**data, **extra})


@pytest.mark.req("REQ-SOC-014")
def test_fined_villager_remembers(make_world: MakeWorld) -> None:
    """AC2: the penalised villager, and only they, remember it, with what, under which law,
    verdict or office, and how much was short; ground truth is not in the memory."""
    got = observed(make_world, fine("seen"))
    assert [m.text for m in got["a"]] == [
        "You were fined 3 berries under law-2 (1 berries short)."
    ]
    assert got["a"][0].importance == 7 and got["a"][0].about == ("a",)
    assert not got["b"] and not got["z"]
    assert "law_violation" not in repr(got["a"][0].to_dict())
    two = fine(
        "seen",
        items={"berries": 2, "wood": 2},
        applied={"berries": 1, "wood": 1},
        shortfall={"berries": 1, "wood": 1},
    )
    assert observed(make_world, two)["a"][0].text == (
        "You were fined 2 berries and 2 wood under law-2 (1 berries and 1 wood short)."
    )
    whole = fine("seen", shortfall={}, applied={"berries": 3})
    assert observed(make_world, whole)["a"][0].text == "You were fined 3 berries under law-2."
    trial = fine("trial", law_id=None, shortfall={})
    assert observed(make_world, trial)["a"][0].text == (
        "You were fined 3 berries by the meeting's verdict."
    )
    seized = fine("seen", kind="confiscate", shortfall={})
    assert observed(make_world, seized)["a"][0].text == (
        "You had 3 berries confiscated under law-2."
    )
    office = fine(
        "office", law_id=None, shortfall={}, office="office-1", holder="b", office_name="Guard"
    )
    assert observed(make_world, office)["a"][0].text == (
        "You were fined 3 berries by Bram as Guard."
    )


@pytest.mark.req("REQ-SOC-014")
def test_refused_trade_remembered(make_world: MakeWorld) -> None:
    """AC1: the party whose trade offer was refused remembers who refused and why; the refuser
    and onlookers do not get that memory."""
    note = Event(9, 0, "trade_refused", {"actor": "b", "target": "a", "reason": "Too dear."})
    got = observed(make_world, note)
    assert [m.text for m in got["a"]] == ["Bram refused to trade with you: Too dear."]
    assert got["a"][0].importance == 4 and got["a"][0].about == ("a", "b")
    assert not got["b"] and not got["z"]
