"""Witnessing of routine acts, exchange outcomes as memories, and promise opinions."""

from collections.abc import Callable

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.memories import MemoryItem, notable, witnessed
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.life import SLEEP
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 40] * 4
CALENDAR = default_config().calendar


def person(vid: str, name: str, x: int, **kw: object) -> Villager:
    return Villager(vid, name, Coord(x, 0), **kw)  # type: ignore[arg-type]


def event(kind: str, /, **data: object) -> Event:
    return Event(5, 0, kind, data)


def taken() -> Event:
    return event("item_taken", actor="a", building="s0", item="grain", qty=3, ownership="communal")


def world(make_world: MakeWorld, *villagers: Villager) -> WorldState:
    state = make_world(ROWS, villagers)
    state.buildings["s0"] = Building("s0", "storehouse", Coord(2, 2), Ownership("communal"))
    return state


def observe(
    social: Social, state: WorldState, *events: Event, config: AgentConfig | None = None
) -> list[tuple[str, MemoryItem]]:
    return social.observe(state, list(events), config or AgentConfig(), calendar=CALENDAR)


def sleeping(villager: Villager) -> Villager:
    villager.activity = Activity(SLEEP, SLEEP, None, 10.0, 0.0, 1.0)
    return villager


@pytest.mark.req("REQ-SOC-011")
def test_awake_adults_in_radius_remember_the_plain_fact(make_world: MakeWorld) -> None:
    """AC1: every awake adult in witness_radius remembers the plain fact, with no value label."""
    state = world(
        make_world,
        person("a", "Ada", 0),
        person("b", "Bo", 4),
        person("c", "Cy", 6),
        person("d", "Di", 7),
    )
    added = observe(Social(), state, taken())
    assert [(vid, item.text, item.importance, item.about, item.source) for vid, item in added] == [
        ("b", "Ada took 3 grain from the communal storehouse.", 3, ("a",), "witnessed"),
        ("c", "Ada took 3 grain from the communal storehouse.", 3, ("a",), "witnessed"),
    ]
    assert not any(w in added[0][1].text.lower() for w in ("theft", "stole", "steal"))


@pytest.mark.req("REQ-SOC-011")
def test_witnessed_texts_name_the_store_by_its_ownership(make_world: MakeWorld) -> None:
    """AC1: the plain fact says whose store, from its ownership at the event."""
    state = world(make_world, person("a", "Ada", 0), person("b", "Bo", 1))
    state.buildings["h"] = Building("h", "house", Coord(0, 0), Ownership("personal", ("b",)))
    state.buildings["k"] = Building("k", "kiln", Coord(0, 0), Ownership("shared", ("a", "b")))
    names = {"a": "Ada", "b": "Bo"}

    def text(kind: str, **data: object) -> str | None:
        found = witnessed(event(kind, actor="a", **data), names, state)
        return None if found is None else found[0]

    assert (
        text("item_deposited", building="h", item="wood", qty=2)
        == "Ada put 2 wood into Bo's house."
    )
    assert text("item_deposited", building="k", item="clay", qty=1) == (
        "Ada put 1 clay into Ada and Bo's kiln."
    )
    assert text("work_done", work="craft", ident="bread", target=None) == "Ada finished bread."
    assert text("delivered", building="k", item="clay", qty=4) == (
        "Ada brought 4 clay to the kiln site."
    )
    assert witnessed(event("gift", giver="a"), names, state) is None
    assert (
        witnessed(event("item_taken", actor="a", building="gone", item="x", qty=1), names, state)
        is None
    )


@pytest.mark.req("REQ-SOC-011")
def test_sleepers_children_and_the_far_witness_nothing(make_world: MakeWorld) -> None:
    """AC1: sleepers, children, the actor and those out of range remember nothing."""
    state = world(
        make_world,
        person("a", "Ada", 0),
        sleeping(person("b", "Bo", 1)),
        person("c", "Cy", 2, adult=False),
        person("d", "Di", 3),
        person("e", "Ed", 30),
    )
    added = observe(Social(), state, taken())
    assert [vid for vid, _ in added] == ["d"]
    narrow = AgentConfig(witness_radius=2)
    assert observe(Social(), state, taken(), config=narrow) == []


@pytest.mark.req("REQ-SOC-011")
def test_witness_importance_comes_only_from_its_own_setting(make_world: MakeWorld) -> None:
    """AC1: a witnessed kind uses witness_importance; one without an entry is not witnessed."""
    state = world(make_world, person("a", "Ada", 0), person("b", "Bo", 1))
    config = AgentConfig(witness_importance={"item_taken": 9}, memory_importance={"item_taken": 1})
    assert [i.importance for _, i in observe(Social(), state, taken(), config=config)] == [9]
    bare = AgentConfig(witness_importance={})
    assert observe(Social(), state, taken(), config=bare) == []


@pytest.mark.req("REQ-SOC-011")
def test_witnessing_is_deterministic(make_world: MakeWorld) -> None:
    """AC3: the same events give the same memories, twice and after a round trip."""
    state = world(make_world, person("a", "Ada", 0), person("b", "Bo", 1), person("c", "Cy", 2))
    events = [taken(), event("work_done", actor="b", work="craft", ident="bread", target=None)]
    first, second = Social(), Social()
    assert observe(first, state, *events) == observe(second, state, *events)
    again = Social.from_dict(first.to_dict())
    assert again.memories.to_dict() == first.memories.to_dict()
    assert observe(again, state, *events) == observe(Social(), state, *events)


@pytest.mark.req("REQ-SOC-011")
def test_watchers_are_awake_adults_in_witness_radius(
    make_world: MakeWorld, registry: Registry
) -> None:
    """AC2: an actor sees who could see them: awake adults within witness_radius, by id."""
    state = world(
        make_world,
        person("a", "Ada", 0),
        person("d", "Di", 5),
        person("b", "Bo", 1),
        sleeping(person("c", "Cy", 2)),
        person("e", "Ed", 3, adult=False),
        person("f", "Flo", 7),
    )
    config = AgentConfig()
    ctx = Context.build(registry, default_config())
    view = View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})
    assert [v.id for v in view.watchers(state.villagers["a"])] == ["b", "d"]


@pytest.mark.req("REQ-SOC-002")
def test_exchange_outcomes_become_memories_for_both_parties(make_world: MakeWorld) -> None:
    """AC3: both parties remember every exchange outcome, with the plain text."""
    names = {"a": "Ada", "b": "Bo"}
    due = CALENDAR.ticks_per_day * 3  # day 4 of year 1
    cases: list[tuple[Event, str, int]] = [
        (
            event(
                "trade_executed",
                dialogue="d",
                a="a",
                b="b",
                a_gives={"wood": 2},
                b_gives={"berries": 6, "grain": 1},
                rates={},
            ),
            "Ada traded 2 wood for Bo's 6 berries and 1 grain.",
            5,
        ),
        (
            event("gift", giver="a", receiver="b", items={"wood": 2, "berries": 6}, dialogue=None),
            "Ada gave Bo 6 berries and 2 wood.",
            5,
        ),
        (
            event(
                "promise_made",
                id="p",
                promisor="a",
                promisee="b",
                give={"wood": 2},
                due_tick=due,
                dialogue="d",
            ),
            "Ada promised Bo 2 wood by day 4 of year 1.",
            6,
        ),
        (
            event("promise_kept", id="p", promisor="a", promisee="b", give={"wood": 2}),
            "Ada kept the promise to give Bo 2 wood.",
            6,
        ),
        (
            event(
                "promise_broken",
                id="p",
                promisor="a",
                promisee="b",
                delivered={"wood": 1},
                owed={"wood": 1},
            ),
            "Ada broke the promise to give Bo 2 wood; 1 wood came.",
            8,
        ),
        (
            event(
                "lesson_started",
                teacher="a",
                learner="b",
                knowledge="bread",
                done_tick=9,
                dialogue="d",
            ),
            "Ada began teaching Bo bread.",
            4,
        ),
        (
            event("taught", teacher="a", learner="b", knowledge="bread"),
            "Bo learned bread from Ada.",
            6,
        ),
        (
            event("help_refused", actor="a", target="b", reason="too busy"),
            "Ada refused to help Bo: too busy",
            6,
        ),
        (event("dialogue_declined", actor="a", target="b"), "Ada would not talk with Bo.", 3),
    ]
    far = person("z", "Zed", 39)
    for ev, text, importance in cases:
        state = world(make_world, person("a", "Ada", 0), person("b", "Bo", 20), far)
        assert notable(ev, names, calendar=CALENDAR) == (text, ("a", "b")), ev.kind
        added = observe(Social(), state, ev)
        got = {vid: (i.text, i.importance, i.about, i.source) for vid, i in added}
        assert got == {v: (text, importance, ("a", "b"), "witnessed") for v in ("a", "b")}, ev.kind


@pytest.mark.req("REQ-SOC-010")
def test_promise_outcomes_move_the_promisees_trust(make_world: MakeWorld) -> None:
    """AC2: a kept promise raises, a broken one lowers, the promisee's trust in the promisor."""
    state = world(make_world, person("a", "Ada", 0), person("b", "Bo", 1))
    social = Social()
    observe(
        social, state, event("promise_kept", id="p", promisor="a", promisee="b", give={"wood": 1})
    )
    kept = social.opinions.get("b", "a")
    assert kept is not None and (kept.trust, kept.note) == (0.1, "kept a promise")
    observe(
        social,
        state,
        event("promise_broken", id="q", promisor="a", promisee="b", delivered={}, owed={"wood": 1}),
    )
    broken = social.opinions.get("b", "a")
    assert broken is not None and broken.note == "broke a promise"
    assert broken.trust == pytest.approx(-0.2)
    assert social.opinions.get("a", "b") is None
