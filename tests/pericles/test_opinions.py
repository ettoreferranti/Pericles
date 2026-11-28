from collections.abc import Callable

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.opinions import Opinion, Opinions
from pericles.agents.social import Social
from pericles.core.calendar import Calendar, Season
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 10] * 4
CALENDAR = Calendar((Season("spring", 2),), tick_minutes=30)  # 48 ticks a day, 2 days a year
TICKS_PER_DAY = CALENDAR.ticks_per_day


def world(make_world: MakeWorld) -> WorldState:
    return make_world(ROWS, [Villager("a", "Ana", Coord(0, 0)), Villager("b", "Bo", Coord(1, 0))])


@pytest.mark.req("REQ-SOC-010")
def test_trust_is_clamped_to_the_unit_interval_and_deltas_to_the_cap() -> None:
    """AC1: trust stays in [-1, 1]; one update moves it by at most opinion_max_delta."""
    config = AgentConfig(opinion_max_delta=0.3)
    opinions = Opinions()
    opinions.adjust("a", "b", 5.0, None, config)
    assert opinions.get("a", "b") == Opinion(0.3, "")
    for _ in range(10):
        opinions.adjust("a", "b", 0.3, None, config)
    assert opinions.get("a", "b") is not None and opinions.get("a", "b").trust == 1.0  # type: ignore[union-attr]
    for _ in range(10):
        opinions.adjust("a", "b", -0.3, None, config)
    assert opinions.get("a", "b").trust == -1.0  # type: ignore[union-attr]
    opinions.adjust("a", "c", -9.0, None, config)
    assert opinions.get("a", "c").trust == -0.3  # type: ignore[union-attr]


@pytest.mark.req("REQ-SOC-010")
def test_notes_are_short_and_kept_when_not_given() -> None:
    """AC1: each opinion carries a short note; no note leaves the old one in place."""
    config = AgentConfig(opinion_note_chars=5)
    opinions = Opinions()
    opinions.adjust("a", "b", 0.1, "abcdefghij", config)
    assert opinions.get("a", "b") == Opinion(0.1, "abcde")
    opinions.adjust("a", "b", 0.1, None, config)
    assert opinions.get("a", "b").note == "abcde"  # type: ignore[union-attr]
    opinions.adjust("a", "b", 0.1, "new", config)
    assert opinions.get("a", "b").note == "new"  # type: ignore[union-attr]
    assert opinions.get("b", "a") is None
    assert set(opinions.of("a")) == {"b"}
    assert opinions.of("zz") == {}


@pytest.mark.req("REQ-SOC-010")
def test_couple_formed_raises_mutual_trust(make_world: MakeWorld) -> None:
    """AC2: a built-in event rule raises both partners' trust and notes since when
    (absolute day 3 of a 2-day year is day 2 of year 2)."""
    social = Social()
    config = AgentConfig()
    event = Event(TICKS_PER_DAY * 3 + 5, 0, "couple_formed", {"villagers": ["a", "b"]})
    state = world(make_world)
    social.observe(state, [event], config, calendar=CALENDAR)
    expected = Opinion(config.opinion_rules["couple_formed"], "partners since day 2 of year 2")
    assert social.opinions.get("a", "b") == expected
    assert social.opinions.get("b", "a") == expected


@pytest.mark.req("REQ-SOC-010")
def test_ignored_proposal_lowers_the_proposers_trust_only(make_world: MakeWorld) -> None:
    """AC2: an expired proposal lowers the proposer's trust in the target, not vice versa."""
    social = Social()
    config = AgentConfig()
    event = Event(1, 0, "couple_proposal_expired", {"actor": "a", "target": "b"})
    social.observe(world(make_world), [event], config, calendar=CALENDAR)
    assert social.opinions.get("a", "b") == Opinion(
        config.opinion_rules["couple_proposal_expired"], "ignored my proposal"
    )
    assert social.opinions.get("b", "a") is None


@pytest.mark.req("REQ-SOC-010")
def test_rules_come_from_config(make_world: MakeWorld) -> None:
    """AC2: with no rules configured, events change no opinion."""
    social = Social()
    events = [
        Event(1, 0, "couple_formed", {"villagers": ["a", "b"]}),
        Event(1, 1, "couple_proposal_expired", {"actor": "a", "target": "b"}),
    ]
    social.observe(
        world(make_world),
        events,
        AgentConfig(opinion_rules={}),
        calendar=CALENDAR,
    )
    assert social.opinions.to_dict() == {}


@pytest.mark.req("REQ-SOC-010")
def test_failing_embed_leaves_opinions_unchanged(make_world: MakeWorld) -> None:
    """AC2: the embed step runs before any mutation, so its failure changes nothing."""
    social = Social()
    event = Event(1, 0, "couple_formed", {"villagers": ["a", "b"]})

    def boom(requests: object) -> list[list[float]]:
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        social.observe(world(make_world), [event], AgentConfig(), boom, calendar=CALENDAR)  # type: ignore[arg-type]
    assert social.opinions.to_dict() == {}


@pytest.mark.req("REQ-SOC-010")
def test_opinions_round_trip_and_holders_are_pruned_on_death(make_world: MakeWorld) -> None:
    """AC1: opinions survive a save; the dead stop holding opinions but are still judged."""
    config = AgentConfig()
    opinions = Opinions()
    opinions.adjust("a", "b", 0.2, "friend", config)
    opinions.adjust("b", "a", -0.1, "rival", config)
    again = Opinions.from_dict(opinions.to_dict())
    assert again.to_dict() == opinions.to_dict()
    assert again.get("b", "a") == Opinion(-0.1, "rival")
    again.prune(["a"])
    assert again.get("b", "a") is None
    assert again.get("a", "b") == Opinion(0.2, "friend")

    social = Social()
    social.opinions.adjust("a", "b", 0.2, "x", config)
    social.opinions.adjust("b", "a", 0.2, "y", config)
    state = world(make_world)
    del state.villagers["b"]
    social.observe(state, [], config, calendar=CALENDAR)
    assert set(social.opinions.of("b")) == set()
    assert social.opinions.get("a", "b") is not None
    loaded = Social.from_dict(social.to_dict())
    assert loaded.opinions.to_dict() == social.opinions.to_dict()
    assert Social.from_dict({}).opinions.to_dict() == {}
