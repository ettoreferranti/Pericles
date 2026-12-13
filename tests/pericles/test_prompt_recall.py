import dataclasses
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, ticks_for_hours
from pericles.agents.memories import MemoryItem, recall
from pericles.agents.opinions import Opinion
from pericles.agents.plan import Plan, Step, catalog_for
from pericles.agents.planmind import plan_minds
from pericles.agents.prompt import (
    Recall,
    Situation,
    estimate_tokens,
    involved,
    load_template,
    plan_messages,
    query_text,
)
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.config import load_experiment
from pericles.experiment.defaults import default_config
from pericles.experiment.launch import start
from pericles.llm.cache import ResponseCache
from pericles.llm.config import EmbedderSpec, LLMConfig
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 40] * 40
CALENDAR = default_config().calendar
TPH = ticks_for_hours(CALENDAR.tick_minutes, 1.0)
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "tired"})


def view_of(registry: Registry, state: WorldState, **config: object) -> View:
    agents = AgentConfig(**config)  # type: ignore[arg-type]
    ctx = Context.build(registry, default_config())
    return View(ctx, state, agents, NodeIndex(state.nodes.values(), agents.index_cell), {})


def prompt(
    registry: Registry, state: WorldState, memory: Recall, vid: str = "ada", **config: object
) -> str:
    view = view_of(registry, state, **config)
    villager = state.villagers[vid]
    situation = Situation(("idle",), None, 0, None, memory)
    template = load_template(view.config.plan_template)
    system, user = plan_messages(view, villager, situation, catalog_for(view, villager), template)
    return system.content + "\n" + user.content


def village(make_world: MakeWorld) -> WorldState:
    ada = Villager("ada", "Ada", Coord(5, 5), sex="female")
    bram = Villager("bram", "Bram", Coord(8, 5), sex="male")
    zed = Villager("zed", "Zed", Coord(35, 35), sex="male")
    return make_world(ROWS, [ada, bram, zed])


def at(day: int, hour: int) -> int:
    return day * CALENDAR.ticks_per_day + hour * TPH


def mem(tick: int, text: str, source: str = "witnessed", about: tuple[str, ...] = ()) -> MemoryItem:
    return MemoryItem(tick, text, 5, about, source)


@pytest.mark.req("REQ-AGT-002")
def test_prompt_shows_goals_memories_and_opinions(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: current goals, retrieved memories (hearsay marked) and opinions are in the prompt,
    in the documented section order. Memories are dated relative to today."""
    state = village(make_world)
    state.tick = at(2, 20)
    memory = Recall(
        goals=("build a house",),
        memories=(
            mem(at(2, 14), "Bram and Cara became partners.", about=("bram", "cara")),
            mem(at(0, 9), "Zed took the last bread.", "hearsay", ("zed",)),
            mem(at(1, 21), "The winter will be hard.", "reflection"),
        ),
        opinions=(("bram", "Bram", Opinion(0.3, "partners since day 3 of year 1")),),
    )
    text = prompt(registry, state, memory)
    assert "## Your goals\n- build a house\n" in text
    assert (
        "## What you remember\n"
        "- today, hour 14: Bram and Cara became partners.\n"
        "- 2 days ago, hour 9: Zed took the last bread. (heard)\n"
        "- yesterday, hour 21: The winter will be hard. (your thought)\n"
    ) in text
    assert (
        "## What you think of others\n- Bram (bram): trust +0.3; partners since day 3 of year 1\n"
        in text
    )
    order = [
        "## You\n",
        "## Traits",
        "## Needs",
        "## Your goals",
        "## Your plan",
        "## What you remember",
        "## What you think of others",
        "## Belongings",
        "## Family",
        "## Nearby",
        "## Stores you may use",
        "## Recipes and costs",
        "## Actions you can use",
    ]
    assert [text.index(title) for title in order] == sorted(text.index(t) for t in order)
    bare = prompt(registry, state, Recall())
    for title in ("## Your goals", "## What you remember", "## What you think of others"):
        assert title not in bare
    noteless = Recall(opinions=(("bram", "Bram", Opinion(-0.2, "")),))
    assert "- Bram (bram): trust -0.2\n" in prompt(registry, state, noteless)


@pytest.mark.req("REQ-AGT-002")
def test_memories_are_trimmed_lowest_scored_first(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: memories are trimmed after recipes and nearby, before opinions and stores, and
    the lowest-scored (last listed) memory goes first."""
    state = village(make_world)
    memories = tuple(
        mem(at(1, i), f"Memory number {i} of a long day in the village.") for i in range(12)
    )
    opinions = (("bram", "Bram", Opinion(0.1, "a neighbour")),)
    memory = Recall(memories=memories, opinions=opinions)
    full = prompt(registry, state, memory, prompt_budget_tokens=100_000)
    seen_partial = False
    for budget in range(estimate_tokens(full, 4.0), 200, -10):
        text = prompt(registry, state, memory, prompt_budget_tokens=budget)
        shown = [i for i, m in enumerate(memories) if m.text in text]
        assert shown == list(range(len(shown))), budget  # always a prefix, in score order
        if len(shown) < len(memories):
            assert "## Recipes and costs" not in text and "## Nearby" not in text
            if shown:
                seen_partial = True
                assert "- Bram (bram): trust +0.1; a neighbour" in text
                assert "## Stores you may use" in text
    assert seen_partial


@pytest.mark.req("REQ-AGT-002")
def test_involved_villagers_are_in_sight_family_or_plan_targets(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the villagers involved, whose memories and opinions are recalled, are those in
    perception, the family, and the villagers the current plan names."""
    state = village(make_world)
    ada = state.villagers["ada"]
    ada.partner, ada.parents = "pat", ("mom", "gran")  # gran is dead
    far = [
        Villager("pat", "Pat", Coord(30, 5), sex="male", partner="ada"),
        Villager("mom", "Mom", Coord(5, 30), sex="female"),
        Villager("kid", "Kid", Coord(30, 30), sex="male", parents=("ada",)),
        Villager("cara", "Cara", Coord(20, 30), sex="female"),
    ]
    for other in far:
        state.villagers[other.id] = other
    view = view_of(registry, state)
    radius = view.config.perception_radius
    plan = Plan(goal="partner", steps=(Step(action="court", target="cara"),), reason="lonely")
    family = {"pat", "mom", "kid"}
    assert involved(view, ada, plan, radius) == frozenset({"bram", "cara", *family})
    assert involved(view, ada, None, radius) == frozenset({"bram", *family})
    assert involved(view, ada, None, 0) == frozenset(family)
    assert involved(view, ada, None, 3) == frozenset({"bram", *family})  # bram is 3 away
    assert involved(view, state.villagers["bram"], None, radius) == frozenset({"ada"})


def test_query_text_is_goal_triggers_and_involved_names() -> None:
    plan = Plan(goal="find food", steps=(Step(action="eat"),), reason="hungry")
    situation = Situation(("need", "periodic"), plan, 0, None)
    assert query_text(situation, ["Bram", "Cara"]) == "find food. need, periodic. Bram, Cara"
    assert query_text(Situation(("idle",), None, 0, None), []) == "idle"


class CountingFake(FakeBackend):
    def __init__(self, rules: Sequence[FakeRule]) -> None:
        super().__init__(list(rules))
        self.embed_calls: list[tuple[str, ...]] = []

    def embed(self, model: str, texts: Any) -> Any:
        self.embed_calls.append(tuple(texts))
        return super().embed(model, texts)


@pytest.mark.req("REQ-AGT-002")
def test_plan_mind_embeds_queries_and_memories_in_one_call(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: three asking villagers' queries and memories are embedded in one backend call,
    and each prompt shows the villager's goals, memories and opinions."""
    agents = AgentConfig(memory_top_k=1)
    backend = CountingFake([FakeRule((REST,), kind="plan")])
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        embedder=EmbedderSpec("f", "fake-embed"),
        sleep=lambda s: None,
    )
    social = Social()
    people = [
        Villager(vid, vid.title(), Coord(2 + i, 2), model="m")
        for i, vid in enumerate(("ada", "bram", "cara"))
    ]
    for person in people:
        social.memories.add(person.id, mem(0, f"{person.name} found a berry bush."), 10)
    social.goals["ada"] = ("build a house",)
    for text in ("A river rose high.", "Zed waved at Bram and Cara."):  # same score but relevance
        social.memories.add("ada", mem(0, text), 10)
    social.opinions.adjust("ada", "bram", 0.2, "kind", agents)
    social.opinions.adjust("ada", "dan", -0.5, "rude", agents)  # dan is alive but not involved
    minds = plan_minds(["m"], gateway.complete_all, agents, 7, social, gateway.embed_all)
    controller = scripted_controller(Engine(registry, default_config()).context, agents, minds)
    dan = Villager("dan", "Dan", Coord(15, 15))  # out of everyone's sight, and no relative
    controller.intents(make_world(["." * 16] * 16, [*people, dan]))
    assert len(backend.embed_calls) == 1
    (texts,) = backend.embed_calls
    assert {f"{p.name} found a berry bush." for p in people} < set(texts)
    assert "idle. Bram, Cara" in texts and len(texts) == 8
    prompts = {c.villager: c.messages[-1].content for c in backend.calls}
    assert sorted(prompts) == ["ada", "bram", "cara"]
    assert "## Your goals\n- build a house" in prompts["ada"]
    assert "- Bram (bram): trust +0.2; kind" in prompts["ada"]
    assert ": Cara found a berry bush.\n" in prompts["cara"]
    assert "## Your goals" not in prompts["bram"]
    assert ": Zed waved at Bram and Cara.\n" in prompts["ada"]  # the query is about Bram, Cara
    assert "A river rose high." not in prompts["ada"] and "(dan)" not in prompts["ada"]


@pytest.mark.req("REQ-AGT-002")
def test_many_memories_and_opinions_fit_the_budget_deterministically(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3/AC4 (Review Focus 5): with 200 memories and 30 opinions the prompt fits the budget,
    drops the lowest-scored memories first, and is the same bytes twice and after a reload."""
    crowd = [Villager(f"v{i:02d}", f"V{i:02d}", Coord(6 + i % 6, 6 + i // 6)) for i in range(30)]
    state = make_world(ROWS, [Villager("ada", "Ada", Coord(5, 5), sex="female"), *crowd])
    agents = AgentConfig(memory_top_k=200)
    social = Social()
    for i in range(200):
        about = (f"v{i % 30:02d}",)
        item = MemoryItem(
            i * 7, f"V{i % 30:02d} did thing {i} by the river.", 1 + i % 10, about, "witnessed"
        )
        social.memories.add("ada", item, agents.memory_max)
    for v in crowd:
        social.opinions.adjust("ada", v.id, 0.1, f"{v.name} shared some berries", agents)

    def build(s: Social) -> tuple[str, list[MemoryItem]]:
        view = view_of(registry, state, memory_top_k=200)
        ada = state.villagers["ada"]
        who = involved(view, ada, None, view.config.perception_radius)
        recalled = recall(s, "ada", state.tick + 2000, None, who, agents, TPH)
        opinions = tuple(
            (oid, state.villagers[oid].name, op) for oid, op in sorted(s.opinions.of("ada").items())
        )
        situation = Situation(
            ("idle",), None, 0, None, Recall(("live well",), tuple(recalled), opinions)
        )
        template = load_template(view.config.plan_template)
        system, user = plan_messages(view, ada, situation, catalog_for(view, ada), template)
        return system.content + "\n" + user.content, recalled

    text, recalled = build(social)
    assert len(recalled) == 200
    assert estimate_tokens(text, 4.0) <= agents.prompt_budget_tokens
    shown = [i for i, m in enumerate(recalled) if f": {m.text}\n" in text]
    assert 0 < len(shown) < len(recalled) and shown == list(range(len(shown)))
    assert build(social)[0] == text
    assert build(Social.from_dict(social.to_dict()))[0] == text


@pytest.mark.req("REQ-AGT-002")
def test_v7_prompt_of_eight_villagers_keeps_every_memory_and_opinion_at_the_default_budget(
    tmp_path: Path,
) -> None:
    """AC3 (ADR-0025, R22): in the lean assembly village (eight adults) at tick 0, Ada's plan.v7
    prompt with six memories and four opinions keeps every memory and opinion line at the
    default budget; at the old 2000 tokens it lost nearly every memory (the live check lost
    about half)."""
    experiment = load_experiment(
        Path(__file__).parents[2] / "experiments/lean-village-assembly.yaml"
    )
    population = tuple(v.model_copy(update={"model": None}) for v in experiment.population)
    session = start(
        dataclasses.replace(experiment, population=population, llm=LLMConfig()), tmp_path / "run"
    )
    session.run_dir.close()  # only the world in memory is used
    state = session.state
    others = [v for vid, v in sorted(state.villagers.items()) if vid != "ada"]
    assert len(others) == 7
    memories = tuple(
        mem(0, f"{v.name} gathered berries by the river and took them to the store.")
        for v in others[:6]
    )
    opinions = tuple(
        (v.id, v.name, Opinion(0.1 * (i + 1), f"{v.name} shared food with me"))
        for i, v in enumerate(others[:4])
    )
    memory = Recall(("keep the village fed",), memories, opinions)

    def text(budget: int) -> str:
        config = dataclasses.replace(session.controller.config, prompt_budget_tokens=budget)
        view = View(session.controller.ctx, state, config, NodeIndex(state.nodes.values(), 8), {})
        ada = state.villagers["ada"]
        situation = Situation(("idle",), None, 0, None, memory)
        template = load_template(config.plan_template)
        system, user = plan_messages(view, ada, situation, catalog_for(view, ada), template)
        return system.content + "\n" + user.content

    default = AgentConfig()
    assert (default.plan_template, default.prompt_budget_tokens) == ("plan.v7", 2800)
    full = text(default.prompt_budget_tokens)
    assert estimate_tokens(full, default.chars_per_token) <= default.prompt_budget_tokens
    for m in memories:
        assert f": {m.text}\n" in full
    for oid, name, op in opinions:
        assert f"- {name} ({oid}): trust +{op.trust:.1f}; {op.note}\n" in full
    starved = text(2000)
    assert sum(f": {m.text}\n" in starved for m in memories) < len(memories)
