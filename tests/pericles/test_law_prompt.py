"""What villagers perceive of laws, meetings and family; learning laws at the board (M3c;
REQ-SOC-007, REQ-SOC-016, REQ-SOC-017)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.plan import catalog_for
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.laws import Law, Penalty, amend, enact, learn, repeal
from pericles.core.life import SLEEP
from pericles.core.meetings import Meeting
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ("............", "............", "............", "............", "............")
CFG: dict[str, Any] = {
    "board_building": "board",
    "town_hall_building": "town_hall",
    "debug_invariants": True,
}
SITUATION = Situation(("idle",), None, 0, None)
FINE = Penalty("fine", (("wood", 3),), "victim")


def world(make_world: MakeWorld) -> WorldState:
    """A board at (0,0). Ana (model) stands on the square, Bo (model) is far off, Sol (scripted
    adult) is on the square, Kit is a child on the square."""
    people = [
        Villager("a", "Ana", Coord(2, 0), model="m"),
        Villager("b", "Bo", Coord(11, 4), model="m"),
        Villager("s", "Sol", Coord(1, 1)),
        Villager("k", "Kit", Coord(1, 0), adult=False),
    ]
    state = make_world(ROWS, people)
    state.buildings["b0"] = Building(
        "b0", "board", Coord(0, 0), Ownership("communal"), complete=True
    )
    return state


def ctx_of(registry: Registry) -> Context:
    return Context.build(registry, default_config(**CFG))


def view_of(registry: Registry, state: WorldState) -> View:
    config = AgentConfig()
    return View(
        ctx_of(registry), state, config, NodeIndex(state.nodes.values(), config.index_cell), {}
    )


def make_law(
    registry: Registry,
    state: WorldState,
    text: str = "Leave other people's stores alone.",
    by: str = "villagers",
    mode: str = "by_villagers",
    penalty: Penalty | None = FINE,
) -> str:
    law = Law("", 1, text, by, 0, mode, penalty, None)
    assert enact(ctx_of(registry), state, law, by, None, EventSink(state.tick)) is None
    return f"law-{state.next_law}"


def prompt(registry: Registry, state: WorldState, vid: str, version: str = "plan.v6") -> str:
    view = view_of(registry, state)
    catalog = catalog_for(view, state.villagers[vid])
    template = load_template(version)
    return plan_messages(view, state.villagers[vid], SITUATION, catalog, template)[1].content


def section(user: str, title: str) -> str:
    return user.split(f"## {title}\n", 1)[1].split("\n\n", 1)[0]


def learned(events: list[Event]) -> list[tuple[str, str, int, str]]:
    return [
        (str(e.data["villager"]), str(e.data["law_id"]), int(e.data["version"]), str(e.data["how"]))
        for e in events
        if e.kind == "law_learned"
    ]


@pytest.mark.req("REQ-SOC-007")
def test_prompt_lists_known_laws_only(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-007 AC2: 'Laws you know' lists the laws the villager has learned, with version,
    author, text, penalty and mode as plain facts; a law they do not know is absent; plan.v5
    keeps its pinned prompt."""
    state = world(make_world)
    mine = make_law(registry, state)
    other = make_law(
        registry, state, "Berries belong to the keeper.", "authority", "on_detection", None
    )
    third = make_law(
        registry, state, "No building by the river.", "villagers", "by_villagers", None
    )
    learn(state, "a", mine, 1, "meeting", EventSink(0))
    learn(state, "a", other, 1, "board", EventSink(0))
    laws = section(prompt(registry, state, "a"), "Laws you know")
    assert (
        f"- {mine} (v1, by the villagers): Leave other people's stores alone. "
        "— penalty: fine 3 wood (decided by the villagers)"
    ) in laws
    assert (
        f"- {other} (v1, by the authority): Berries belong to the keeper. "
        "— no penalty (applied automatically when seen or reported)"
    ) in laws
    assert third not in laws and "No building by the river" not in laws
    assert "Laws you know" not in prompt(registry, state, "b")  # knows none: no section
    assert "Laws you know" not in prompt(registry, state, "a", "plan.v5")


@pytest.mark.req("REQ-SOC-007")
def test_law_modes_read_as_plain_facts(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-007 AC2: each mode has its own plain-words rendering, and a confiscation names
    what is taken."""
    state = world(make_world)
    certain = make_law(registry, state, "Fires are banned.", "authority", "certain", FINE)
    block = make_law(registry, state, "The gate is shut.", "authority", "block", None)
    take = Penalty("confiscate", (("berries", 2), ("wood", 1)), "village")
    seized = make_law(registry, state, "No hoarding.", "villagers", "by_villagers", take)
    for law_id in (certain, block, seized):
        learn(state, "a", law_id, 1, "board", EventSink(0))
    laws = section(prompt(registry, state, "a"), "Laws you know")
    assert "penalty: fine 3 wood (always applied)" in laws
    assert "no penalty (the act is prevented)" in laws
    assert "penalty: confiscate 2 berries, 1 wood (decided by the villagers)" in laws


@pytest.mark.req("REQ-SOC-007")
def test_repeal_unknown_still_shown(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-007 AC2: a villager who learned version 1 still sees version 1
    after the law was amended and then repealed without their knowing (core knowledge joined
    with the law's history); they see what they know, not the new text."""
    state = world(make_world)
    ctx = ctx_of(registry)
    sink = EventSink(0)
    law_id = make_law(registry, state, "Old rule.")
    learn(state, "a", law_id, 1, "meeting", sink)
    state.tick = 5
    assert amend(ctx, state, law_id, {"text": "New rule."}, "villagers", None, sink) is None
    assert repeal(ctx, state, law_id, "villagers", None, sink) is None
    assert law_id not in state.laws
    laws = section(prompt(registry, state, "a"), "Laws you know")
    assert f"- {law_id} (v1, by the villagers): Old rule." in laws
    assert "New rule." not in laws
    assert [law.version for law in view_of(registry, state).known_laws(state.villagers["a"])] == [1]


@pytest.mark.req("REQ-SOC-017")
def test_board_teaches_law(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-017 AC1: an awake adult on the square learns every law in force (how: board),
    scripted adults too; a child, a sleeper and a villager off the square do not. An amended law
    is learned again at its new version; nothing is repeated while nothing changed."""
    state = world(make_world)
    state.villagers["b"].pos = Coord(3, 3)  # far from the board at (0,0): 6 > square_radius
    state.villagers["s"].pos = Coord(0, 1)
    state.villagers["s"].activity = None
    sleeper = Villager("z", "Zed", Coord(1, 2), model="m")
    sleeper.activity = Activity(SLEEP, SLEEP, None, 1e6, 0.0, 1.0)
    sleeper.needs["fatigue"] = 90.0  # still tired: stays asleep
    state.villagers["z"] = sleeper
    engine = Engine(registry, EngineConfig(**CFG))
    first = make_law(registry, state)
    second = make_law(registry, state, "Water is shared.", "authority", "certain", None)
    events = engine.step(state, [])[1]
    assert sorted(learned(events)) == [
        ("a", first, 1, "board"),
        ("a", second, 1, "board"),
        ("s", first, 1, "board"),
        ("s", second, 1, "board"),
    ]
    assert state.law_knowledge["a"] == {first: 1, second: 1}
    assert "k" not in state.law_knowledge and "z" not in state.law_knowledge
    assert "b" not in state.law_knowledge
    assert not learned(engine.step(state, [])[1])
    # a new version of the law is learned at the next look
    assert (
        amend(ctx_of(registry), state, first, {"text": "Stores are private."}, "villagers", None,
              EventSink(state.tick))
        is None
    )  # fmt: skip
    events = engine.step(state, [])[1]
    assert sorted(learned(events)) == [("a", first, 2, "board"), ("s", first, 2, "board")]
    # arriving later teaches the villager too
    state.villagers["b"].pos = Coord(1, 0)
    events = engine.step(state, [])[1]
    assert sorted(learned(events)) == [("b", first, 2, "board"), ("b", second, 1, "board")]


@pytest.mark.req("REQ-SOC-007")
@pytest.mark.req("REQ-SOC-017")
def test_repealed_law_is_forgotten_on_the_board(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-007 AC2 / REQ-SOC-017 AC1: a villager who reads the board after a repeal stops
    knowing the law, so it leaves their prompt and the law ids the plan may name; one who has
    not been to the board still knows it."""
    state = world(make_world)
    engine = Engine(registry, EngineConfig(**CFG))
    law_id = make_law(registry, state)
    engine.step(state, [])
    assert state.law_knowledge["a"] == {law_id: 1}
    learn(state, "b", law_id, 1, "told", EventSink(0))  # Bo is off the square
    state.tick = 3
    assert repeal(ctx_of(registry), state, law_id, "villagers", None, EventSink(3)) is None
    events = engine.step(state, [])[1]
    forgotten = [e.data for e in events if e.kind == "law_forgotten"]
    assert {(d["villager"], d["how"]) for d in forgotten} == {("a", "board"), ("s", "board")}
    view = view_of(registry, state)
    assert view.known_laws(state.villagers["a"]) == []
    assert catalog_for(view, state.villagers["a"]).laws == ()
    assert "Laws you know" not in prompt(registry, state, "a")
    assert [law.id for law in view.known_laws(state.villagers["b"])] == [law_id]
    assert catalog_for(view, state.villagers["b"]).laws == (law_id,)


@pytest.mark.req("REQ-SOC-017")
def test_board_learning_is_cheap_and_saved(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-017 AC1: the check is skipped for a villager who looked since the last change
    (`board_laws_since`), and that tick survives a snapshot; an old snapshot loads without it."""
    state = world(make_world)
    engine = Engine(registry, EngineConfig(**CFG))
    make_law(registry, state)
    engine.step(state, [])
    assert state.board_laws_since["a"] == 0
    engine.step(state, [])
    assert state.board_laws_since["a"] == 0  # nothing changed: not looked at again
    assert WorldState.from_dict(state.to_dict()).board_laws_since == state.board_laws_since
    old = state.to_dict()
    del old["board_laws_since"]
    assert WorldState.from_dict(old).board_laws_since == {}
    # no laws and no board: nothing to learn, nothing recorded
    bare = world(make_world)
    Engine(registry, EngineConfig(**CFG)).step(bare, [])
    assert bare.board_laws_since == {}


@pytest.mark.req("REQ-SOC-017")
def test_board_does_not_teach_without_a_board(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-017 AC1: with no complete board there is no square to learn on."""
    state = world(make_world)
    state.buildings["b0"].complete = False
    make_law(registry, state)
    events = Engine(registry, EngineConfig(**CFG)).step(state, [])[1]
    assert learned(events) == [] and state.law_knowledge == {}


@pytest.mark.req("REQ-SOC-016")
def test_family_critical_state_in_prompt(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-016 AC2: 'Your family' names the partner and children whose need is at or above
    the duress level, with that need and their health, when the villager sees them or shares
    their home; unseen kin, healthy kin and plan.v5 prompts show nothing."""
    state = world(make_world)
    ana, kit = state.villagers["a"], state.villagers["k"]
    ana.partner, state.villagers["s"].partner = "s", "a"
    kit.parents = ("a",)
    state.villagers["s"].needs["hunger"] = 100.0
    state.villagers["s"].damage = 20.0
    kit.needs["hunger"] = 40.0
    kit.needs["cold"] = 100.0
    lines = section(prompt(registry, state, "a"), "Your family").splitlines()
    assert lines == [
        "- Sol (s), your partner: hunger 100/100; health 80/100",
        "- Kit (k), your child: cold 100/100; health 100/100",
    ]
    assert "Your family" not in prompt(registry, state, "a", "plan.v5")
    kit.needs["cold"] = 99.0  # below the duress level (1.0 x critical 100): not shown
    assert "Kit" not in section(prompt(registry, state, "a"), "Your family")
    # out of sight and no shared home: not known
    state.villagers["s"].pos = Coord(11, 4)
    assert "Your family" not in prompt(registry, state, "a")
    # a shared home makes it known from afar
    state.villagers["s"].home = ana.home = "h1"
    assert "- Sol (s), your partner: hunger 100/100" in section(
        prompt(registry, state, "a"), "Your family"
    )
    # the duress level is a setting
    low = replace(default_config(**CFG), duress_fraction=0.4)
    view = View(Context.build(registry, low), state, AgentConfig(), NodeIndex([], 8), {})
    shown = {m.villager.id: m.needs for m in view.family_state(ana)}
    assert shown["k"] == {"hunger": 40.0, "cold": 99.0}


@pytest.mark.req("REQ-SOC-017")
def test_meetings_listed_for_the_invited(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-005 AC1 / REQ-SOC-017 AC1: 'Meetings you are invited to' lists the upcoming
    meetings that name the villager, with caller, place, topic, time and notice; others see
    none."""
    state = world(make_world)
    state.meetings.pending["meeting-1"] = Meeting.single(
        "meeting-1",
        "b",
        "law",
        "Let us agree a rule.",
        {"op": "repeal", "law_id": "law-1"},
        90,
        "h0",
        ["a", "b"],
    )
    state.meetings.pending["meeting-2"] = Meeting.single(
        "meeting-2", "b", "sanction", "A trial.", {}, 30, "h0", ["b"]
    )
    user = prompt(registry, state, "a")
    lines = section(user, "Meetings you are invited to").splitlines()
    assert lines == [
        "- meeting-1: Let us agree a rule. (called by Bo; topic law; at the town hall h0; "
        "today, hour 1)"
    ]
    assert "Meetings you are invited to" not in prompt(registry, state, "s")
    assert [m.id for m in view_of(registry, state).meetings_for(state.villagers["b"])] == [
        "meeting-2",
        "meeting-1",
    ]


@pytest.mark.req("REQ-SOC-016")
def test_no_steering_in_new_sections(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-016 AC4: the new sections and the new action lines hold no
    steering phrase and never tell a villager to meet, vote, obey, break or report."""
    state = world(make_world)
    law = make_law(registry, state)
    learn(state, "a", law, 1, "board", EventSink(0))
    state.villagers["k"].parents = ("a",)
    state.villagers["k"].needs["hunger"] = 100.0
    state.meetings.pending["meeting-1"] = Meeting.single(
        "meeting-1", "b", "law", "A rule.", {"op": "repeal", "law_id": law}, 90, "h0", ["a"]
    )
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(5, 4), Ownership("communal"), complete=True
    )
    user = prompt(registry, state, "a")
    new = "\n".join(
        [
            section(user, "Laws you know"),
            section(user, "Meetings you are invited to"),
            section(user, "Your family"),
            *(
                line
                for line in user.splitlines()
                if line.startswith(("- call_meeting", "- attend"))
            ),
        ]
    ).lower()
    assert "call_meeting" in new and "attend" in new
    assert not any(phrase in new for phrase in STEERING)
    for word in ("should", "must", "ought", "need to", "have to", "report", "obey", "vote for"):
        assert word not in new
