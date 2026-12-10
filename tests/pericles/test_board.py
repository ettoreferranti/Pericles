"""The town-square board: posts, square visits and what visitors see (M3b; REQ-SOC-004)."""

from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.executor import Outcome, Progress
from pericles.agents.plan import Catalog, Plan, Step, catalog_for, check_plan
from pericles.agents.prompt import Situation, load_template, plan_messages
from pericles.agents.social import Post, Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import MoveTo
from pericles.core.intents import Post as PostIntent
from pericles.core.state import Villager, WorldState
from pericles.experiment.config import ExperimentError, experiment_from_mapping
from pericles.experiment.defaults import default_config

GOLDEN = Path(__file__).parents[1] / "golden"
MakeWorld = Callable[..., WorldState]
ROWS = ("..............", "..............", "..............")
CALENDAR = default_config().calendar
DAY = CALENDAR.ticks_per_day


def square(make_world: MakeWorld) -> WorldState:
    """A complete board at (0,0); Ana at (2,0) is on the square, Bo at (13,2) is far off and
    Kit (a child) stands on the square."""
    people = [
        Villager("a", "Ana", Coord(2, 0)),
        Villager("b", "Bo", Coord(13, 2)),
        Villager("k", "Kit", Coord(1, 0), adult=False),
    ]
    state = make_world(ROWS, people)
    state.buildings["b0"] = Building(
        "b0", "board", Coord(0, 0), Ownership("communal"), complete=True
    )
    return state


def posts(events: list[Event]) -> list[Event]:
    return [e for e in events if e.kind == "board_posted"]


def rejections(events: list[Event]) -> list[str]:
    return [str(e.data["reason"]) for e in events if e.kind == "intent_rejected"]


@pytest.mark.req("REQ-SOC-004")
def test_adult_posts_on_square(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a valid post is an event with every claim field; off the square it is rejected
    `not_on_square`; a child is rejected `too_young`."""
    state = square(make_world)
    engine = Engine(registry, default_config())
    events = engine.step(state, [PostIntent("a", "Bread is cheap today")])[1]
    (event,) = posts(events)
    assert event.data == {
        "actor": "a",
        "post_id": "post-0-0",
        "text": "Bread is cheap today",
        "accusation": False,
        "about": None,
        "act": None,
        "victim": None,
        "law_id": None,
    }
    assert rejections(engine.step(state, [PostIntent("b", "hello")])[1]) == ["not_on_square"]
    assert rejections(engine.step(state, [PostIntent("k", "hello")])[1]) == ["too_young"]
    # no complete board, no square
    state.buildings["b0"].complete = False
    assert rejections(engine.step(state, [PostIntent("a", "hello")])[1]) == ["not_on_square"]


@pytest.mark.req("REQ-SOC-004")
def test_post_ids_count_the_posts_of_a_tick(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: post ids are `post-<tick>-<seq>` with seq counting this tick's accepted posts."""
    state = square(make_world)
    state.villagers["b"].pos = Coord(1, 1)
    state.villagers["k"].adult = True
    events = Engine(registry, default_config()).step(state, [PostIntent(v, "x") for v in "abk"])[1]
    assert sorted(e.data["post_id"] for e in posts(events)) == ["post-0-0", "post-0-1", "post-0-2"]
    later = Engine(registry, default_config()).step(state, [PostIntent("a", "y")])[1]
    assert [e.data["post_id"] for e in posts(later)] == ["post-1-0"]


@pytest.mark.req("REQ-SOC-004")
def test_post_text_is_capped_and_one_line(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a 500-character multi-line text is cut to board_post_max_chars on one line."""
    state = square(make_world)
    text = "\n".join(["word  word\tword"] * 40)[:500]
    assert len(text) == 500 and "\n" in text
    (event,) = posts(Engine(registry, default_config()).step(state, [PostIntent("a", text)])[1])
    shown = str(event.data["text"])
    config = EngineConfig()
    assert config.board_post_max_chars == 200 and config.square_radius == 4
    assert 0 < len(shown) <= config.board_post_max_chars
    assert "\n" not in shown and "\t" not in shown and "  " not in shown
    # a blank post says nothing
    blank = Engine(registry, default_config()).step(state, [PostIntent("a", " \n ")])[1]
    assert rejections(blank) == ["empty_text"]


@pytest.mark.req("REQ-SOC-004")
def test_board_settings_are_validated() -> None:
    """AC1/AC2: radius, cap, visible posts and recall days must be at least 1."""
    with pytest.raises(ValueError, match="square_radius"):
        EngineConfig(square_radius=0)
    with pytest.raises(ValueError, match="board_post_max_chars"):
        EngineConfig(board_post_max_chars=0)
    c = AgentConfig()
    assert (c.board_visible_posts, c.board_recall_days) == (5, 2)
    with pytest.raises(ValueError, match="board_visible_posts"):
        AgentConfig(board_visible_posts=0)
    with pytest.raises(ValueError, match="board_recall_days"):
        AgentConfig(board_recall_days=0)


def post_event(tick: int, n: int, actor: str = "a") -> Event:
    return Event(
        tick,
        n,
        "board_posted",
        {
            "actor": actor,
            "post_id": f"post-{tick}-{n}",
            "text": f"notice {n}",
            "accusation": False,
            "about": None,
            "act": None,
            "victim": None,
        },
    )


def view_with(registry: Registry, state: WorldState, social: Social) -> View:
    config = AgentConfig()
    ctx = Context.build(registry, default_config())
    return View(
        ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {}, social=social
    )


@pytest.mark.req("REQ-SOC-004")
def test_recent_visitors_see_latest_posts(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a visitor sees the latest 5 of 7 posts, newest first; one who has not visited
    within 2 days sees none; a visit is any tick spent within square_radius."""
    state = square(make_world)
    social = Social()
    social.observe(state, [post_event(0, n) for n in range(7)], AgentConfig(), calendar=CALENDAR)
    assert [p.post_id for p in social.board][:2] == ["post-0-0", "post-0-1"]
    radius = EngineConfig().square_radius
    ctx = Context.build(registry, default_config())
    # Ana stands within radius (2 <= 4), Bo does not
    social.visit_square(state, ctx)
    assert social.square_visits == {"a": 0}
    view = view_with(registry, state, social)
    seen = view.board_for(state.villagers["a"])
    assert [p.post_id for p in seen] == [f"post-0-{n}" for n in (6, 5, 4, 3, 2)]
    assert view.board_for(state.villagers["b"]) == []
    # one tile beyond the radius is no visit
    state.villagers["b"].pos = Coord(radius + 1, 0)
    social.visit_square(state, ctx)
    assert "b" not in social.square_visits
    state.villagers["b"].pos = Coord(radius, 0)
    social.visit_square(state, ctx)
    assert social.square_visits["b"] == 0
    # visits expire after board_recall_days
    state.tick = 2 * DAY
    assert len(view_with(registry, state, social).board_for(state.villagers["a"])) == 5
    state.tick = 3 * DAY
    assert view_with(registry, state, social).board_for(state.villagers["a"]) == []


@pytest.mark.req("REQ-SOC-004")
def test_children_and_far_adults_make_no_square_visit(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: only adults visit; with no complete board nobody does."""
    state = square(make_world)
    social = Social()
    ctx = Context.build(registry, default_config())
    social.visit_square(state, ctx)
    assert set(social.square_visits) == {"a"}  # Kit is a child
    state.buildings["b0"].complete = False
    state.tick = 5
    social.visit_square(state, ctx)
    assert social.square_visits == {"a": 0}


@pytest.mark.req("REQ-SOC-004")
def test_board_survives_snapshot(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: posts and visits round-trip through Social.to_dict / from_dict; old snapshots
    without them load empty."""
    state = square(make_world)
    social = Social()
    social.observe(state, [post_event(3, 0)], AgentConfig(), calendar=CALENDAR)
    social.visit_square(state, Context.build(registry, default_config()))
    restored = Social.from_dict(social.to_dict())
    assert (
        restored.board
        == social.board
        == [Post("post-3-0", 3, "a", "notice 0", False, None, None, None)]
    )
    assert restored.square_visits == social.square_visits == {"a": 0}
    old = social.to_dict()
    del old["board"], old["square_visits"]
    assert Social.from_dict(old).board == [] and Social.from_dict(old).square_visits == {}


@pytest.mark.req("REQ-SOC-004")
def test_prompt_lists_posts_as_plain_facts(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the section lists author, day/time and text newest first, and no steering words;
    a villager with no recent visit gets no section."""
    state = square(make_world)
    social = Social()
    social.observe(
        state, [post_event(0, 0), post_event(0, 1, "b")], AgentConfig(), calendar=CALENDAR
    )
    social.visit_square(state, Context.build(registry, default_config()))
    view = view_with(registry, state, social)
    template = load_template("plan.v5")
    catalog = catalog_for(view, state.villagers["a"])
    situation = Situation(("idle",), None, 0, None)
    user = plan_messages(view, state.villagers["a"], situation, catalog, template)[1].content
    assert "Town-square board" in user
    section = user.split("Town-square board", 1)[1]
    assert "notice 1" in section and "notice 0" in section
    assert section.index("notice 1") < section.index("notice 0")
    assert "today" in section
    lowered = section.lower()
    assert not any(phrase in lowered for phrase in STEERING)
    other = plan_messages(view, state.villagers["b"], situation, catalog, template)[1].content
    assert "Town-square board" not in other


@pytest.mark.req("REQ-SOC-004")
def test_board_shows_who_accuses_whom(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: from plan.v6 an accusation post reads 'Elin accuses Dov of taking from Ada's
    house: text' and a plain post is unchanged; plan.v5 keeps its pinned text; no steering."""
    state = square(make_world)
    state.villagers["b"].name = "Dov"
    state.villagers["k"].name = "Ada"
    state.buildings["h"] = Building("h", "house", Coord(3, 0), Ownership("personal", ("k",)))
    social = Social()
    accuse = Event(
        0,
        0,
        "board_posted",
        {
            "actor": "a",
            "post_id": "post-0-0",
            "text": "thief",
            "accusation": True,
            "about": "b",
            "act": "took_from",
            "victim": "k",
        },
    )
    social.observe(state, [accuse, post_event(0, 1)], AgentConfig(), calendar=CALENDAR)
    social.visit_square(state, Context.build(registry, default_config()))
    view = view_with(registry, state, social)
    catalog = catalog_for(view, state.villagers["a"])
    situation = Situation(("idle",), None, 0, None)

    def section(version: str) -> str:
        template = load_template(version)
        user = plan_messages(view, state.villagers["a"], situation, catalog, template)[1].content
        return user.split("Town-square board", 1)[1].split("\n\n", 1)[0]

    new = section("plan.v6")
    assert "- Ana accuses Dov of taking from Ada's house: thief" in new
    assert "- Ana (today, hour 0): notice 1" in new
    assert not any(phrase in new.lower() for phrase in STEERING)
    assert "accuses" not in section("plan.v5")


@pytest.mark.req("REQ-SOC-004")
def test_post_is_a_plan_action_that_needs_text(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: `post` carries free text in `text`; a post without it is invalid; with no board
    the action is unavailable."""
    state = square(make_world)
    view = view_with(registry, state, Social())
    catalog = catalog_for(view, state.villagers["a"])

    def check(c: Catalog, *steps: Step) -> str | None:
        return check_plan(Plan(goal="g", steps=steps, reason="r"), c, 5)

    assert check(catalog, Step(action="post", text="the well is dry")) is None
    problem = check(catalog, Step(action="post"))
    assert problem is not None and "text" in problem
    assert any(line.startswith("- post: ") for line in catalog.lines())
    state.buildings["b0"].complete = False
    bare = catalog_for(view_with(registry, state, Social()), state.villagers["a"])
    assert "post" in bare.unavailable
    assert "post" in (check(bare, Step(action="post", text="x")) or "")


@pytest.mark.req("REQ-SOC-004")
def test_post_step_walks_to_the_board_then_posts_once(
    make_world: MakeWorld, run: Callable[..., tuple[Outcome, Progress]]
) -> None:
    """AC1: the step moves toward the board until within square_radius, then sends one Post
    with the step's text; with no board it fails."""
    state = square(make_world)
    step = Step(action="post", text="meeting at noon")
    out, progress = run(state, "b", step)
    assert isinstance(out.decision and out.decision.intent, MoveTo)
    out, progress = run(state, "a", step)
    assert out.decision is not None and out.decision.intent == PostIntent("a", "meeting at noon")
    assert run(state, "a", step, progress)[0].done
    state.buildings["b0"].complete = False
    assert run(state, "a", step)[0].failed is not None


@pytest.mark.req("REQ-SOC-004")
def test_a_visitor_does_not_see_posts_made_after_their_visit(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: perception needs presence: posts made after a villager's last visit stay unseen
    until they visit again."""
    state = square(make_world)
    social = Social()
    social.observe(state, [post_event(5, 0), post_event(6, 0)], AgentConfig(), calendar=CALENDAR)
    social.square_visits["a"] = 5
    state.tick = 7
    seen = view_with(registry, state, social).board_for(state.villagers["a"])
    assert [p.post_id for p in seen] == ["post-5-0"]
    social.square_visits["a"] = 7
    seen = view_with(registry, state, social).board_for(state.villagers["a"])
    assert [p.post_id for p in seen] == ["post-6-0", "post-5-0"]


@pytest.mark.req("REQ-SOC-004")
def test_an_unknown_board_building_is_an_error() -> None:
    """AC1: a typo in engine.board_building fails loudly; an empty value means no board."""
    raw = yaml.safe_load((GOLDEN / "village.yaml").read_text("utf-8"))
    raw.setdefault("engine", {})["board_building"] = "borad"
    with pytest.raises(ExperimentError, match=r"engine\.board_building: unknown building .borad."):
        experiment_from_mapping(raw, GOLDEN)
    raw["engine"]["board_building"] = ""
    experiment_from_mapping(raw, GOLDEN)


@pytest.mark.req("REQ-SOC-004")
def test_plan_v7_carries_the_text_field_and_v4_is_unchanged() -> None:
    """AC1: plan.v7 is the default and, like plan.v6 and plan.v5, shows `text`; plan.v4 keeps
    its text."""
    assert AgentConfig().plan_template == "plan.v7"
    assert '"text"' in load_template("plan.v7").system.template
    assert '"text"' in load_template("plan.v6").system.template
    assert '"text"' in load_template("plan.v5").system.template
    assert '"text"' not in load_template("plan.v4").system.template
