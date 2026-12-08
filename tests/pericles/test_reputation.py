"""Trust from what a villager saw and was told (M3b; REQ-SOC-013)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, ReputationConfig
from pericles.agents.memories import MemoryItem, recall
from pericles.agents.opinions import Opinion
from pericles.agents.plan import CLAIM_ACTS
from pericles.agents.prompt import involved
from pericles.agents.social import Post, Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
CALENDAR = default_config().calendar
ROWS = ("..............", "..............", "..............")
THEFT = {"actor": "hugo", "store": "b1", "item": "berries", "qty": 3, "owners": ["cora"]}


def people() -> list[Villager]:
    return [
        Villager("elin", "Elin", Coord(0, 0)),
        Villager("bram", "Bram", Coord(1, 0)),
        Villager("hugo", "Hugo", Coord(3, 0)),
        Villager("cora", "Cora", Coord(4, 0)),
        Villager("far", "Far", Coord(13, 2)),
    ]


@pytest.fixture
def world(make_world: MakeWorld) -> WorldState:
    state = make_world(ROWS, people())
    state.buildings["b1"] = Building(
        "b1", "house", Coord(5, 1), Ownership("personal", ("cora",)), complete=True
    )
    return state


def trust(social: Social, holder: str, other: str) -> float | None:
    opinion = social.opinions.get(holder, other)
    return None if opinion is None else opinion.trust


def observe(
    social: Social, state: WorldState, *events: Event, config: AgentConfig | None = None
) -> list[tuple[str, MemoryItem]]:
    return social.observe(state, list(events), config or AgentConfig(), calendar=CALENDAR)


def theft() -> Event:
    return Event(5, 0, "take_unowned", dict(THEFT))


@pytest.mark.req("REQ-SOC-013")
def test_witnessed_take_lowers_trust(world: WorldState) -> None:
    """AC1: a witness trusts the taker 0.2 less; the victim, if they saw it, 0.3 less; someone
    out of range, the taker themselves and a sleeper move nothing."""
    world.villagers["bram"].activity = Activity("sleep", "sleep", None, 1.0, 0.0, 1.0)
    social = Social()
    observe(social, world, theft())
    assert trust(social, "elin", "hugo") == pytest.approx(-0.2)
    assert trust(social, "bram", "hugo") is None  # asleep
    assert trust(social, "cora", "hugo") == pytest.approx(-0.3)
    note = social.opinions.get("elin", "hugo")
    assert note is not None and note.note == "saw Hugo take from Cora's house, day 1"
    assert trust(social, "far", "hugo") is None
    assert social.opinions.of("hugo") == {}
    # a victim out of range moves nothing
    world.villagers["cora"].pos = Coord(13, 0)
    other = Social()
    observe(other, world, theft())
    assert trust(other, "cora", "hugo") is None and trust(other, "elin", "hugo") == -0.2


@pytest.mark.req("REQ-SOC-013")
def test_witnessed_acts_by_kind(world: WorldState) -> None:
    """AC1: each act kind has its own weight: an owner who sees an intervention against a take
    from their store trusts the intervener 0.1 more, others do not; a witnessed gift moves +0.1
    towards the giver."""
    social = Social()
    stop = Event(
        5,
        0,
        "intervened",
        {"actor": "bram", "target": "hugo", "work": "take", "ident": "berries", "store": "b1"},
    )
    observe(social, world, stop)
    assert trust(social, "cora", "bram") == pytest.approx(0.1)
    assert trust(social, "elin", "bram") is None
    assert trust(social, "cora", "hugo") is None  # nothing about the one stopped
    elsewhere = Event(
        5,
        0,
        "intervened",
        {"actor": "bram", "target": "hugo", "work": "gather", "ident": "x", "store": None},
    )
    other = Social()
    observe(other, world, elsewhere)
    assert other.opinions.held == {}
    gift = Event(5, 0, "gift", {"giver": "hugo", "receiver": "cora", "items": {"berries": 2}})
    third = Social()
    observe(third, world, gift)
    assert trust(third, "elin", "hugo") == pytest.approx(0.1)
    assert trust(third, "hugo", "hugo") is None


@pytest.mark.req("REQ-SOC-013")
def test_loss_discovery_moves_no_trust(world: WorldState) -> None:
    """AC1: a discovered loss names no culprit, so it changes nobody's trust."""
    social = Social()
    lost = Event(
        9,
        0,
        "loss_discovered",
        {"owner": "cora", "store": "b1", "items": {"berries": 3}, "since_tick": 1, "until_tick": 9},
    )
    observe(social, world, lost)
    assert social.opinions.held == {}


def tell(social: Social, state: WorldState, source_trust: float | None, **kw: Any) -> None:
    """Elin tells Bram that Hugo took from Cora; Bram trusts Elin by `source_trust`."""
    if source_trust is not None:
        social.opinions.held.setdefault("bram", {})["elin"] = Opinion(source_trust, "")
    data = {
        "actor": "elin",
        "listener": "bram",
        "about": "hugo",
        "act": "took_from",
        "victim": "cora",
        "chain": [],
        "say": "I saw it",
    }
    data.update(kw)
    observe(social, state, Event(6, 0, "reported", data))


@pytest.mark.req("REQ-SOC-013")
@pytest.mark.parametrize(
    ("source_trust", "expected"), [(None, -0.15), (0.0, -0.15), (1.0, -0.3), (0.5, -0.225)]
)
def test_hearsay_weighted_by_credence(
    world: WorldState, source_trust: float | None, expected: float
) -> None:
    """AC1: hearsay moves trust by the claim's weight times (trust in the source + 1) / 2."""
    social = Social()
    tell(social, world, source_trust)
    assert trust(social, "bram", "hugo") == pytest.approx(expected)
    note = social.opinions.get("bram", "hugo")
    assert note is not None
    assert note.note == "heard from Elin that Hugo took something from Cora, day 1"


@pytest.mark.req("REQ-SOC-013")
def test_hearsay_key_includes_the_law(world: WorldState) -> None:
    """AC1 (M3c note): the claim is about act, victim and law, so being told that Hugo broke
    law-1 and then that he broke law-2 moves trust twice; the same claim again moves nothing,
    and the law survives a save of the memory."""
    social = Social()
    tell(social, world, 1.0, act="broke_law", victim=None, law_id="law-1")
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)
    tell(social, world, 1.0, act="broke_law", victim=None, law_id="law-1")
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)
    tell(social, world, 1.0, act="broke_law", victim=None, law_id="law-2")
    assert trust(social, "bram", "hugo") == pytest.approx(-0.6)
    note = social.opinions.get("bram", "hugo")
    assert note is not None and "law-2" in note.note
    item = social.memories.of("bram")[0]
    assert item.law_id == "law-1" and MemoryItem.from_dict(item.to_dict()) == item


@pytest.mark.req("REQ-SOC-013")
def test_distrusted_source_moves_nothing(world: WorldState) -> None:
    """AC1: a source trusted at -1 changes nothing and leaves no opinion note."""
    social = Social()
    tell(social, world, -1.0)
    assert social.opinions.get("bram", "hugo") is None
    assert len(social.memories.of("bram")) == 1  # the report is still remembered


@pytest.mark.req("REQ-SOC-013")
def test_hearsay_edge_cases(world: WorldState) -> None:
    """AC1: hearsay about the listener, an act weighing nothing, or one the listener passed on
    themselves moves no trust; the listener being the victim is ordinary hearsay."""
    social = Social()
    tell(social, world, 0.0, about="bram")
    tell(social, world, 0.0, act="other")
    tell(social, world, 0.0, chain=["bram"])  # Bram told Elin this in the first place
    assert social.opinions.get("bram", "bram") is None
    assert social.opinions.get("bram", "hugo") is None
    tell(social, world, 0.0, victim="bram")
    assert trust(social, "bram", "hugo") == pytest.approx(-0.15)
    broke = Social()
    tell(broke, world, 1.0, act="broke_promise")
    assert trust(broke, "bram", "hugo") == pytest.approx(-0.2)


@pytest.mark.req("REQ-SOC-013")
def test_board_accusation_moves_trust_once(world: WorldState, registry: Registry) -> None:
    """AC1: reading an accusation on the board counts the poster as the source, once."""
    world.buildings["sq"] = Building(
        "sq", "board", Coord(2, 1), Ownership("communal"), complete=True
    )
    social = Social()
    social.opinions.held["bram"] = {"elin": Opinion(1.0, "")}
    post = Event(
        4,
        0,
        "board_posted",
        {
            "actor": "elin",
            "post_id": "p0",
            "text": "Hugo took berries",
            "accusation": True,
            "about": "hugo",
            "act": "took_from",
            "victim": "cora",
        },
    )
    observe(social, world, post)
    assert trust(social, "bram", "hugo") is None
    ctx = Context.build(registry, default_config())
    world.tick = 5
    world.villagers["bram"].pos = Coord(2, 1)
    social.visit_square(world, ctx, AgentConfig(), None, calendar=CALENDAR)
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)
    social.visit_square(world, ctx, AgentConfig(), None, calendar=CALENDAR)
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)


def board_post(n: int, **kw: Any) -> Event:
    data = {
        "actor": "elin",
        "post_id": f"p{n}",
        "text": f"notice {n}",
        "accusation": True,
        "about": "hugo",
        "act": "took_from",
        "victim": "cora",
    }
    data.update(kw)
    return Event(4, n, "board_posted", data)


@pytest.mark.req("REQ-SOC-013")
def test_repeated_claim_moves_trust_once(world: WorldState, registry: Registry) -> None:
    """AC1: two board posts and a dialogue accusation with one claim, read by one holder, give
    one trust change; a claim with another victim moves trust again; the memory is kept and the
    set survives a save and an old snapshot without it."""
    world.buildings["sq"] = Building(
        "sq", "board", Coord(2, 1), Ownership("communal"), complete=True
    )
    social = Social()
    social.opinions.held["bram"] = {"elin": Opinion(1.0, "")}
    observe(social, world, board_post(0), board_post(1))
    world.tick = 5
    world.villagers["bram"].pos = Coord(2, 1)
    ctx = Context.build(registry, default_config())
    social.visit_square(world, ctx, AgentConfig(), None, calendar=CALENDAR)
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)
    assert len(social.memories.of("bram")) == 2  # both posts are remembered
    tell(social, world, 1.0)  # the same claim, said to Bram
    assert len(social.memories.of("bram")) == 3
    assert trust(social, "bram", "hugo") == pytest.approx(-0.3)
    assert (
        len([e for k, e in social.take_events() if k == "trust_changed" and e["holder"] == "bram"])
        == 1
    )
    saved = Social.from_dict(social.to_dict())
    tell(saved, world, 1.0)
    assert trust(saved, "bram", "hugo") == pytest.approx(-0.3)
    tell(social, world, 1.0, victim="dov")
    assert trust(social, "bram", "hugo") == pytest.approx(-0.6)
    old = social.to_dict()
    old.pop("claims_weighed", None)
    assert Social.from_dict(old).opinions.get("bram", "hugo") is not None


@pytest.mark.req("REQ-SOC-013")
def test_claims_weighed_saves_with_and_without_law_id() -> None:
    """AC1: weighed claims with a missing and a present law id (or victim) save in a fixed
    order whatever the insertion order, and load back to the same set."""
    claims = [
        ("bram", ("hugo", "took_from", "cora", None)),
        ("bram", ("hugo", "broke_law", None, "L1")),
        ("bram", ("hugo", "broke_law", None, None)),
        ("alma", ("hugo", "broke_law", "cora", "L2")),
    ]
    forward, backward = Social(), Social()
    forward.claims_weighed = set(claims)
    backward.claims_weighed = set()
    for claim in reversed(claims):
        backward.claims_weighed.add(claim)
    saved = forward.to_dict()
    assert saved["claims_weighed"] == backward.to_dict()["claims_weighed"]
    assert len(saved["claims_weighed"]) == 4
    assert Social.from_dict(saved).claims_weighed == set(claims)


@pytest.mark.req("REQ-SOC-013")
def test_reputation_weights_validated() -> None:
    """AC1: a weight times the victim factor above the opinion cap, or a hearsay weight above
    it, is rejected; so are unknown kinds and a victim factor below 1."""
    ok = ReputationConfig()
    assert AgentConfig(reputation=ok).reputation == ok
    cases = [
        replace(ok, witnessed={**ok.witnessed, "take_unowned": -0.25}),  # 0.25 * 1.5 > 0.3
        replace(ok, victim_factor=2.0),  # 0.2 * 2 > 0.3
        replace(ok, hearsay={**ok.hearsay, "took_from": -0.4}),
        replace(ok, hearsay={**ok.hearsay, "other": 0.4}),
        replace(ok, witnessed={**ok.witnessed, "bogus": 0.1}),
        replace(ok, hearsay={"took_from": -0.3}),
        replace(ok, victim_factor=0.5),
    ]
    for bad in cases:
        with pytest.raises(ValueError, match="reputation"):
            AgentConfig(reputation=bad)
    # a weight on a non-victim kind may use the whole cap
    fine = replace(ok, witnessed={**ok.witnessed, "gift": 0.3, "intervened": 0.3})
    AgentConfig(reputation=fine)
    assert tuple(ok.hearsay) == CLAIM_ACTS


@pytest.mark.req("REQ-SOC-013")
def test_reputation_memories_prioritised(world: WorldState) -> None:
    """AC2: in a recall for a dialogue with Hugo, a low-importance hearsay memory about Hugo
    outranks an unrelated one that scores higher without the boost (importance 9 against 5)."""
    config = AgentConfig()
    social = Social()
    told = MemoryItem(1, "Elin said Hugo took berries", 5, ("hugo",), "hearsay", ("elin",))
    other = MemoryItem(1, "Dov finished the well", 9, ("dov",), "witnessed")
    social.memories.add("bram", told, config.memory_max)
    social.memories.add("bram", other, config.memory_max)
    top = recall(social, "bram", 1, None, frozenset({"hugo"}), config, 6)
    assert top[0] is told
    plain = recall(social, "bram", 1, None, frozenset({"cora"}), config, 6)
    assert plain[0] is other


@pytest.mark.req("REQ-SOC-013")
def test_involved_includes_those_named_on_the_board(world: WorldState, registry: Registry) -> None:
    """AC2: the villagers a villager sees named in the board section (poster and accused) are
    among those whose memories are boosted; others on the board are not."""
    ctx = Context.build(registry, default_config())
    index = NodeIndex(world.nodes.values(), AgentConfig().index_cell)
    social = Social()
    social.board.append(Post("p0", 1, "far", "Hugo took berries", True, "dov", "took_from", None))
    social.square_visits["elin"] = 2
    world.tick = 3
    view = View(ctx, world, AgentConfig(), index, {}, social=social)
    elin = world.villagers["elin"]
    named = involved(view, elin, None, 1)
    assert "far" in named and "dov" not in named  # dov is not alive here; far is
    social.board.append(Post("p1", 1, "hugo", "x", True, "cora", "took_from", None))
    assert {"hugo", "cora"} <= involved(view, elin, None, 1)
    away = involved(view, world.villagers["bram"], None, 1)  # no square visit: no board
    assert "far" not in away


def trust_events(social: Social) -> list[dict[str, Any]]:
    return [d for kind, d in social.take_events() if kind == "trust_changed"]


@pytest.mark.req("REQ-SOC-013")
def test_trust_changes_are_logged_with_their_source(world: WorldState) -> None:
    """AC1: each witnessed change and each hearsay change is logged once, with holder, other,
    source, act and the effective delta; a distrusted source moves, and logs, nothing."""
    world.villagers["bram"].activity = Activity("sleep", "sleep", None, 1.0, 0.0, 1.0)
    social = Social()
    observe(social, world, theft())
    logged = trust_events(social)
    assert sorted((d["holder"], d["other"]) for d in logged) == [("cora", "hugo"), ("elin", "hugo")]
    by_holder = {d["holder"]: d for d in logged}
    assert by_holder["elin"]["source"] == "witnessed"
    assert by_holder["elin"]["act"] == "take_unowned"
    assert by_holder["elin"]["delta"] == pytest.approx(-0.2)
    assert by_holder["cora"]["delta"] == pytest.approx(-0.3)
    heard = Social()
    tell(heard, world, 1.0)
    (hearsay,) = trust_events(heard)
    assert hearsay == {
        "holder": "bram",
        "other": "hugo",
        "source": "hearsay",
        "act": "took_from",
        "delta": pytest.approx(-0.3),
    }
    silent = Social()
    tell(silent, world, -1.0)
    assert trust_events(silent) == []


@pytest.mark.req("REQ-SOC-013")
def test_logged_delta_is_the_effective_one(world: WorldState) -> None:
    """AC1: after the per-update cap and the clamp at -1, the event carries what really moved
    (and nothing is logged once trust cannot fall further)."""
    social = Social()
    social.opinions.held["elin"] = {"hugo": Opinion(-0.9, "")}
    observe(social, world, theft())
    delta = {d["holder"]: d["delta"] for d in trust_events(social)}
    assert delta["elin"] == pytest.approx(-0.1)
    social.opinions.held["elin"] = {"hugo": Opinion(-1.0, "")}
    observe(social, world, theft())
    assert "elin" not in {d["holder"] for d in trust_events(social)}


@pytest.mark.req("REQ-SOC-013")
def test_trust_changed_is_log_only(world: WorldState) -> None:
    """AC1: an agent event of this kind fed back as an event forms no memory and moves no trust."""
    social = Social()
    event = Event(
        5,
        0,
        "trust_changed",
        {
            "holder": "elin",
            "other": "hugo",
            "source": "witnessed",
            "act": "take_unowned",
            "delta": -0.2,
        },
    )
    assert observe(social, world, event) == []
    assert social.opinions.held == {}
