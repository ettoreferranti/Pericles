"""The plan.v8 intent prompt: the menu, the social state first, the last failed intention
(REQ-AGT-002, REQ-AGT-010, REQ-AGT-013)."""

import math
from collections.abc import Callable
from dataclasses import replace

import pytest

from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.intent_prompt import _ordered, intent_messages, menu_lines
from pericles.agents.intents import Menu, Option, menu_for
from pericles.agents.intents_base import Field
from pericles.agents.memories import MemoryItem
from pericles.agents.opinions import Opinion
from pericles.agents.plan import catalog_for
from pericles.agents.prompt import Recall, Section, Situation, Template, load_template
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.laws import Law
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.types import Message

MakeWorld = Callable[..., WorldState]
IDLE = Situation(("idle",), None, 0, None)


def setting(
    registry: Registry, make_world: MakeWorld, *, core: bool = False, **config: object
) -> tuple[View, Villager, Menu]:
    ada = Villager(
        "ada",
        "Ada",
        Coord(5, 5),
        sex="female",
        traits=("greedy",),
        needs={"hunger": 90.0},
        inventory=Inventory({"wood": 3}),
    )
    bram = Villager("bram", "Bram", Coord(8, 5), sex="male")
    cora = Villager("cora", "Cora", Coord(6, 7), sex="female")
    state = make_world(
        ["." * 40] * 40, [ada, bram, cora], nodes=[Node("n0", "berry_bush", Coord(6, 6), 5)]
    )
    state.buildings["h1"] = Building(
        "h1", "house", Coord(9, 9), Ownership("communal"), complete=True
    )
    agents = AgentConfig(**config)  # type: ignore[arg-type]
    state.laws["law-1"] = Law("law-1", 1, "No taking.", "villagers", 0, "by_villagers")
    state.law_knowledge["ada"] = {"law-1": 1}
    engine = replace(default_config(), assembly_enabled=core)
    ctx = Context.build(registry, engine)
    view = View(ctx, state, agents, NodeIndex(state.nodes.values(), agents.index_cell), {})
    menu = menu_for(view, ada, catalog_for(view, ada), carry_on=True, config=agents)
    return view, ada, menu


def messages(
    view: View,
    villager: Villager,
    menu: Menu,
    *,
    situation: Situation = IDLE,
    failed: str | None = None,
    template: Template | None = None,
) -> tuple[Message, Message]:
    template = template or load_template(view.config.intent_template)
    return intent_messages(view, villager, situation, menu, failed, template)


@pytest.mark.req("REQ-AGT-002")
def test_menu_replaces_action_list(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the user message lists the menu, not the plan actions, after the social state."""
    view, ada, menu = setting(registry, make_world)
    system, user = messages(view, ada, menu)
    assert system.role == "system" and user.role == "user"
    assert "Actions you can use" not in user.content
    lines = menu_lines(menu)
    assert lines and all(line in user.content for line in lines)
    assert any(o.kind == "work" for o in menu.options)
    assert "eat" in menu.unavailable  # no food within reach: shown with the reason
    text = user.content
    assert text.index("## Needs") < text.index("## Nearby") < text.index("## What you can do")
    assert text.rstrip().endswith("What do you do next?")
    assert text.index("## What you can do") > text.index("## Stores you can see")


@pytest.mark.req("REQ-AGT-002")
def test_social_state_comes_before_memories_and_menu(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: needs, people near, laws, offices and meetings, then memories and opinions, then
    the menu."""
    view, ada, menu = setting(registry, make_world)
    memory = MemoryItem(0, "Bram waved.", 3, ("bram",), "witnessed")
    recall = Recall(
        goals=("keep fed",),
        memories=(memory,),
        opinions=(("bram", "Bram", Opinion(0.5, "friendly")),),
    )
    situation = Situation(("idle",), None, 0, None, recall)
    user = messages(view, ada, menu, situation=situation)[1].content
    order = [
        "## Needs",
        "## Nearby",
        "## What you remember",
        "## What you think of others",
        "## What you can do",
    ]
    assert [user.index(title) for title in order] == sorted(user.index(t) for t in order)


@pytest.mark.req("REQ-AGT-013")
def test_failed_intent_is_stated_first(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a failed intention opens the user message as a plain fact; none, no line."""
    view, ada, menu = setting(registry, make_world)
    user = messages(view, ada, menu, failed="take: the barn was empty")[1].content
    assert user.startswith("You could not take: the barn was empty.\n")
    assert "You could not" not in messages(view, ada, menu)[1].content
    quiet = messages(view, ada, menu)[1].content
    assert quiet.startswith("## You\n")
    ended = messages(view, ada, menu, failed="take: the store is XX.")[1].content
    assert ended.startswith("You could not take: the store is XX.\n\n## ")
    dotted = messages(view, ada, menu, failed="take: it was empty.")[1].content
    assert dotted.startswith("You could not take: it was empty.\n\n## ")


@pytest.mark.req("REQ-AGT-010")
def test_v8_has_no_steering_phrases(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: neither the v8 files nor a rendered intent prompt hold a steering phrase."""
    view, ada, menu = setting(registry, make_world)
    system, user = messages(view, ada, menu, failed="take: it was empty")
    text = (system.content + "\n" + user.content).lower()
    assert [p for p in STEERING if p in text] == []
    template = load_template("plan.v8")
    for part in (template.system, template.user, template.retry):
        assert [p for p in STEERING if p in part.template.lower()] == []
    assert [p for p in AgentConfig().steering_phrases if p in text] == []


@pytest.mark.req("REQ-AGT-002")
def test_intent_prompt_is_deterministic(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: equal inputs give equal prompts."""
    first = messages(*setting(registry, make_world))
    second = messages(*setting(registry, make_world))
    assert first == second


@pytest.mark.req("REQ-AGT-002")
def test_prompt_fits_budget_keeping_menu(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: at 2800 tokens memories are trimmed, never the menu."""
    view, ada, menu = setting(registry, make_world, prompt_budget_tokens=2800)
    many = tuple(
        MemoryItem(n, f"Memory number {n} " + "x" * 150, 3, (), "witnessed") for n in range(200)
    )
    situation = Situation(("idle",), None, 0, None, Recall(memories=many))
    user = messages(view, ada, menu, situation=situation)[1]
    shown = user.content.count("Memory number")
    assert 0 < shown < 200
    assert all(line in user.content for line in menu_lines(menu))
    tiny = setting(registry, make_world, prompt_budget_tokens=50)[0]
    squeezed = messages(tiny, ada, menu, situation=situation)[1].content
    assert "Memory number" not in squeezed
    assert all(line in squeezed for line in menu_lines(menu))


@pytest.mark.req("REQ-AGT-010")
def test_system_text_is_short_and_says_a_reason_is_public(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the system text explains the institutions in at most about 2,000 characters and
    says, neutrally, that the reason of a proposal, accusation or office act is heard."""
    view, ada, menu = setting(registry, make_world)
    system = messages(view, ada, menu)[0].content
    assert len(system) <= 2000
    assert system.startswith("You are Ada")
    assert "your reason is what others hear or read" in system
    assert "the text field is what they read" in system
    assert str(view.config.intent_reason_max_chars) in system
    assert "$" not in system


@pytest.mark.req("REQ-AGT-002")
def test_retry_template_names_the_error() -> None:
    """AC2: the retry message states the error and asks for one menu option."""
    retry = load_template("plan.v8").retry.substitute(error="kind: 'x' is not one of eat")
    assert retry.rstrip() == (
        "Your answer was not valid: kind: 'x' is not one of eat. Choose one option from the menu."
    )


@pytest.mark.req("REQ-AGT-002")
def test_menu_lines_format() -> None:
    """AC2: one line per option with compact fields, then the unavailable kinds' reasons."""
    nine = tuple(str(n) for n in range(1, 10))
    menu = Menu(
        (
            Option("eat", "eat: eat food", ()),
            Option(
                "give",
                "give: hand items over",
                (
                    Field("person", ("bram", "cora"), None),
                    Field("qty", nine, None),
                    Field("pair", ("1", "2"), None),
                    Field("one", ("1",), None),
                    Field("gap", ("1", "3"), None),
                    Field("powers", ("fine", "detain"), None, many=True),
                    Field("about", None, 40),
                ),
            ),
        ),
        {
            "fine": "fine is not possible now: you hold no office",
            "post": "post is not possible now: there is no board",
            "detain": "detain is not possible now: you hold no office",
            "accuse": "accuse is not possible now: there is no board",
            "resign": "resign is not possible now: you hold no seat",
        },
    )
    assert menu_lines(menu) == [
        "- eat: eat food",
        "- give: hand items over — person: bram, cora; qty: 1-9; pair: 1-2; one: 1; gap: 1, 3; "
        "powers: any of fine, detain; about: text (up to 40 characters)",
        "- fine, detain are not possible now: you hold no office",
        "- post, accuse are not possible now: there is no board",
        "- resign is not possible now: you hold no seat",
    ]
    assert menu_lines(Menu((Option("eat", "eat: eat food", ()),), {})) == ["- eat: eat food"]


@pytest.mark.req("REQ-AGT-002")
def test_prompt_never_exceeds_the_estimated_budget(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: whatever the budget, the estimated tokens of both messages fit it exactly (the
    joining newline and the failed line count), while memories remain to be trimmed."""
    short = tuple(MemoryItem(n, f"Memory number {n}.", 3, (), "witnessed") for n in range(150))
    situation = Situation(("idle",), None, 0, None, Recall(memories=short))
    for failed in (None, "take: the barn was empty"):
        for budget in range(1500, 1560):
            view, ada, menu = setting(registry, make_world, prompt_budget_tokens=budget)
            system, user = messages(view, ada, menu, situation=situation, failed=failed)
            assert 0 < user.content.count("Memory number") < 150
            size = math.ceil(
                (len(system.content) + 1 + len(user.content)) / view.config.chars_per_token
            )
            assert size <= budget


@pytest.mark.req("REQ-AGT-002")
def test_laws_and_assembly_are_shown(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the known laws (with their penalty) and the assembly line are part of the state."""
    view, ada, menu = setting(registry, make_world, core=True)
    user = messages(view, ada, menu)[1].content
    assert "- law-1 (v1, by the villagers): No taking." in user
    assert user.index("## Laws you know") < user.index("## Village assembly")


@pytest.mark.req("REQ-AGT-002")
def test_unknown_sections_follow_the_known_ones() -> None:
    """AC4: section order is fixed, so equal inputs give equal bytes: a section with no
    place in the order goes after the known ones, in its own order."""
    parts = [Section("Odd", ("a",), 1), Section("Needs", ("b",), 1), Section("Other", ("c",), 1)]
    assert [s.title for s in _ordered(parts)] == ["Needs", "Odd", "Other"]
