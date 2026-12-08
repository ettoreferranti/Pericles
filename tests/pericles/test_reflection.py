import json
from collections.abc import Callable, Sequence

import pytest

from pericles.agents.config import AgentConfig, ReputationConfig, ticks_for_hours
from pericles.agents.controller import Controller
from pericles.agents.memories import MemoryItem
from pericles.agents.planmind import PlanMind, plan_minds, seed_for
from pericles.agents.prompt import PROMPTS, load_template
from pericles.agents.reflection import (
    REFLECT_KIND,
    REFLECT_PARTS,
    NewMemory,
    OpinionUpdate,
    Reflection,
    apply_reflection,
    check_reflection,
    reflection_messages,
)
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.state import Deceased, Villager, WorldState
from pericles.experiment.defaults import default_agent_config, default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import EmbedRequest, ModelSpec, Request, Result, Sampling, Vector

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 16] * 16
CALENDAR = default_config().calendar
TPD = CALENDAR.ticks_per_day
TPH = ticks_for_hours(CALENDAR.tick_minutes, 1.0)
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "tired"})
EMPTY = json.dumps({"memories": [], "opinion_updates": [], "goals": []})


def reply(
    memories: Sequence[tuple[str, int]] = (),
    updates: Sequence[tuple[str, float, str]] = (),
    goals: Sequence[str] = (),
) -> str:
    return json.dumps(
        {
            "memories": [{"text": t, "importance": i} for t, i in memories],
            "opinion_updates": [
                {"villager": v, "trust_delta": d, "note": n} for v, d, n in updates
            ],
            "goals": list(goals),
        }
    )


class Recorder:
    """Wraps `complete_all`, keeping each batch's requests."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self.batches: list[list[Request]] = []

    def __call__(self, requests: Sequence[Request]) -> list[Result]:
        self.batches.append(list(requests))
        return self.gateway.complete_all(requests)

    def reflections(self) -> list[list[Request]]:
        return [b for b in self.batches if b and b[0].kind == REFLECT_KIND]


def gateway_for(rules: Sequence[FakeRule]) -> tuple[Gateway, FakeBackend]:
    backend = FakeBackend(list(rules))
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )
    return gateway, backend


def village(make_world: MakeWorld) -> WorldState:
    people = [
        Villager("ada", "Ada", Coord(2, 2), sex="female", model="m"),
        Villager("bram", "Bram", Coord(3, 2), sex="male", model="m"),
        Villager("kid", "Kid", Coord(2, 3), sex="male", adult=False, parents=("ada",), model="m"),
    ]
    return make_world(ROWS, people)


def controlled(
    registry: Registry, replies: Sequence[str], social: Social, **config: object
) -> tuple[Controller, Recorder, FakeBackend]:
    agents = AgentConfig(**config)  # type: ignore[arg-type]
    rules = [FakeRule(tuple(replies), kind=REFLECT_KIND), FakeRule((REST,), kind="plan")]
    gateway, backend = gateway_for(rules)
    recorder = Recorder(gateway)
    minds = plan_minds(["m"], recorder, agents, 7, social, None)
    controller = scripted_controller(Engine(registry, default_config()).context, agents, minds)
    return controller, recorder, backend


def run(controller: Controller, state: WorldState, ticks: Sequence[int]) -> list[str]:
    """Decide at each of `ticks` (no engine); returns the agent event kinds."""
    kinds: list[str] = []
    for t in ticks:
        state.tick = t
        controller.intents(state)
        controller.observe(state, [])
        kinds += [k for k, _ in controller.events()]
    return kinds


def around_reflection(days: int, hour: int) -> list[int]:
    """Every hour of `days` days, and the ticks either side of each reflection tick."""
    ticks = set(range(0, days * TPD, TPH))
    for day in range(days):
        at = day * TPD + hour * TPH
        ticks |= {at - 1, at, at + 1}
    return sorted(ticks)


def mind(registry: Registry, social: Social, replies: Sequence[str], **config: object) -> PlanMind:
    agents = AgentConfig(**config)  # type: ignore[arg-type]
    gateway, _ = gateway_for([FakeRule(tuple(replies), kind=REFLECT_KIND)])
    return plan_minds(["m"], gateway.complete_all, agents, 7, social, None)["m"]


def view_of(registry: Registry, state: WorldState, config: AgentConfig) -> View:
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def seeded(config: AgentConfig) -> Social:
    social = Social()
    social.memories.add(
        "ada", MemoryItem(5, "Bram asked Ada to be partners.", 5, ("bram",), "witnessed"), 10
    )
    social.opinions.adjust("ada", "bram", 0.2, "kind", config)
    social.goals["ada"] = ("find food",)
    return social


@pytest.mark.req("REQ-AGT-007")
def test_each_adult_reflects_once_a_day_at_the_reflection_hour(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: once per in-game day, at `reflection_hour`, each adult (not the child) makes one
    reflection call; all of a model's adults go in one batch."""
    state = village(make_world)
    controller, recorder, backend = controlled(registry, [EMPTY], Social(), reflection_hour=20)
    kinds = run(controller, state, around_reflection(2, 20))
    batches = recorder.reflections()
    assert [[r.villager for r in b] for b in batches] == [["ada", "bram"], ["ada", "bram"]]
    assert [b[0].tick for b in batches] == [20 * TPH, TPD + 20 * TPH]
    first = batches[0][0]
    assert first.output is Reflection and first.template == "reflect.v1"
    assert first.seed == seed_for(7, "ada", 20 * TPH) and first.attempt == 0
    assert len([c for c in backend.calls if c.kind == REFLECT_KIND]) == 4
    assert kinds.count("reflected") == 4


@pytest.mark.req("REQ-AGT-007")
@pytest.mark.req("REQ-SOC-010")
def test_valid_reflection_is_applied_atomically(registry: Registry, make_world: MakeWorld) -> None:
    """AGT-007 AC2 / SOC-010 AC2: a valid reflection adds its memories, updates opinions and
    replaces the goals, all at once; the `reflected` event carries the counts."""
    config = AgentConfig()
    social = seeded(config)
    answer = reply(
        [("Bram is kind to me.", 6), ("Winter is coming.", 4)],
        [("bram", 0.3, "helped me"), ("kid", -0.1, "noisy")],
        ["build a house", "court Bram", "build a house"],
    )
    planner = mind(registry, social, [answer])
    state = village(make_world)
    state.tick = 21 * TPH
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    texts = [(m.text, m.importance, m.source, m.about, m.tick) for m in social.memories.of("ada")]
    assert texts == [
        ("Bram asked Ada to be partners.", 5, "witnessed", ("bram",), 5),
        ("Bram is kind to me.", 6, "reflection", (), 21 * TPH),
        ("Winter is coming.", 4, "reflection", (), 21 * TPH),
    ]
    bram = social.opinions.get("ada", "bram")
    kid = social.opinions.get("ada", "kid")
    assert bram is not None and bram.trust == pytest.approx(0.5) and bram.note == "helped me"
    assert kid is not None and kid.trust == pytest.approx(-0.1) and kid.note == "noisy"
    assert social.goals["ada"] == ("build a house", "court Bram")
    assert planner.take_events() == [
        (
            "reflected",
            {
                "model": "m",
                "actor": "ada",
                "memories": 2,
                "opinion_updates": 2,
                "goals": ["build a house", "court Bram"],
            },
        )
    ]


@pytest.mark.req("REQ-AGT-007")
def test_a_failing_embedder_applies_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: the new memories are embedded first; if that fails, nothing is applied."""
    config = AgentConfig()
    social = seeded(config)
    before = social.to_dict()
    state = village(make_world)
    value = Reflection(
        memories=(NewMemory(text="A thought.", importance=3),),
        opinion_updates=(OpinionUpdate(villager="bram", trust_delta=0.3, note="x"),),
        goals=("rest",),
    )

    def broken(requests: Sequence[EmbedRequest]) -> list[Vector]:
        raise RuntimeError("embedder down")

    with pytest.raises(RuntimeError, match="embedder down"):
        apply_reflection(value, "ada", 9, social, state, config, broken)
    assert social.to_dict() == before

    def embed(requests: Sequence[EmbedRequest]) -> list[Vector]:
        return [(1.0, 0.0) for _ in requests]

    apply_reflection(value, "ada", 9, social, state, config, embed)
    assert social.vectors["A thought."] == (1.0, 0.0)
    assert social.goals["ada"] == ("rest",)


@pytest.mark.req("REQ-AGT-007")
def test_a_reflection_batch_embeds_once_and_applies_all_or_nothing(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: every valid reflection's memories are embedded in one call before any is
    applied, so a failing embedder leaves the whole batch unapplied."""
    config = AgentConfig()
    answers = {
        "ada": reply([("Ada thinks.", 3)], goals=["rest"]),
        "bram": reply([("Bram thinks.", 3), ("Bram again.", 2)], goals=["farm"]),
    }
    rules = [FakeRule((answers[v],), kind=REFLECT_KIND, villager=v) for v in answers]
    calls: list[list[str]] = []
    down = {"Bram thinks."}  # the embedder fails on Bram's memories, once

    def embed(requests: Sequence[EmbedRequest]) -> list[Vector]:
        texts = [r.text for r in requests]
        if down.intersection(texts):
            down.clear()
            raise RuntimeError("embedder down")
        calls.append(texts)
        return [(1.0, 0.0) for _ in requests]

    state = village(make_world)
    adults = [state.villagers["ada"], state.villagers["bram"]]
    social = Social()
    gateway, _ = gateway_for(rules)
    planner = plan_minds(["m"], gateway.complete_all, config, 7, social, embed)["m"]
    with pytest.raises(RuntimeError, match="embedder down"):
        planner.reflect(view_of(registry, state, config), adults)
    assert social.to_dict() == Social().to_dict() and planner.take_events() == []
    gateway, _ = gateway_for(rules)
    planner = plan_minds(["m"], gateway.complete_all, config, 7, social, embed)["m"]
    planner.reflect(view_of(registry, state, config), adults)
    assert calls == [["Ada thinks.", "Bram again.", "Bram thinks."]]
    assert social.goals == {"ada": ("rest",), "bram": ("farm",)}
    assert [k for k, _ in planner.take_events()] == ["reflected", "reflected"]


@pytest.mark.req("REQ-AGT-007")
@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (reply(updates=[("nobody", 0.1, "who")]), "nobody"),
        (reply(updates=[("ada", 0.1, "me")]), "ada"),
        (reply(goals=["a", "b", "c", "d"]), "goals"),
        (reply(memories=[("m1", 1), ("m2", 2), ("m3", 3), ("m4", 4)]), "memories"),
        (reply(memories=[("m1", 11)]), "importance"),
        ("not json", "json"),
    ],
)
def test_invalid_reflection_is_skipped_and_logged(
    registry: Registry, make_world: MakeWorld, answer: str, error: str
) -> None:
    """AC2: an invalid reflection changes nothing and is logged as `reflection_invalid`."""
    config = AgentConfig()
    social = seeded(config)
    before = social.to_dict()
    planner = mind(registry, social, [answer])
    state = village(make_world)
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    assert social.to_dict() == before
    ((kind, data),) = planner.take_events()
    assert (kind, data["actor"], data["model"]) == ("reflection_invalid", "ada", "m")
    assert error in data["error"].lower()


def test_check_reflection_names_the_first_problem(make_world: MakeWorld) -> None:
    config = AgentConfig(reflection_max_memories=1, reflection_max_goals=1)
    state = village(make_world)
    ada = state.villagers["ada"]

    def check(memories: int = 0, goals: int = 0, *about: str) -> str | None:
        value = Reflection(
            memories=tuple(NewMemory(text=f"m{i}", importance=1) for i in range(memories)),
            opinion_updates=tuple(
                OpinionUpdate(villager=v, trust_delta=0.0, note="") for v in about
            ),
            goals=tuple(f"g{i}" for i in range(goals)),
        )
        return check_reflection(value, ada, state, config)

    assert check(1, 1, "bram") is None
    assert check(2) == "2 memories; at most 1 allowed"
    assert check(0, 2) == "2 goals; at most 1 allowed"
    assert check(0, 0, "ada") == "an opinion update about yourself (ada)"
    assert check(0, 0, "zed") == "an opinion update about unknown villager 'zed'"
    state.dead["zed"] = Deceased("zed", "Zed", "male", 0, 3, "old_age", (), None)
    assert check(0, 0, "zed") is None


@pytest.mark.req("REQ-SOC-010")
def test_a_second_opinion_update_about_one_villager_is_rejected(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: repeated updates about one villager cannot add up past `opinion_max_delta`;
    the reflection is invalid and trust is unchanged."""
    config = AgentConfig(opinion_max_delta=0.3)
    social = Social()
    answer = reply(updates=[("bram", 1.0, "kind")] * 5)
    planner = mind(registry, social, [answer], opinion_max_delta=0.3)
    state = village(make_world)
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    assert social.opinions.get("ada", "bram") is None
    ((kind, data),) = planner.take_events()
    assert (kind, data["error"]) == ("reflection_invalid", "a second opinion update about 'bram'")


@pytest.mark.req("REQ-AGT-007")
def test_blank_goals_and_memory_texts_are_rejected(make_world: MakeWorld) -> None:
    """AC2: a blank or whitespace-only goal or memory text makes the reflection invalid."""
    config = AgentConfig()
    state = village(make_world)
    ada = state.villagers["ada"]

    def check(memories: Sequence[str] = (), goals: Sequence[str] = ()) -> str | None:
        value = Reflection(
            memories=tuple(NewMemory(text=t, importance=1) for t in memories),
            opinion_updates=(),
            goals=tuple(goals),
        )
        return check_reflection(value, ada, state, config)

    assert check(["A thought."], ["rest"]) is None
    assert check(goals=["rest", ""]) == "a blank goal"
    assert check(goals=[" \t\n"]) == "a blank goal"
    assert check(memories=["   "]) == "a blank memory text"


@pytest.mark.req("REQ-AGT-007")
def test_goals_are_cut_to_reflection_goal_chars(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: each goal is cut to `reflection_goal_chars` when applied; duplicates after
    cutting are kept once."""
    config = AgentConfig(reflection_goal_chars=5)
    social = Social()
    planner = mind(
        registry, social, [reply(goals=["harvest", "harvesting", "rest"])], reflection_goal_chars=5
    )
    state = village(make_world)
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    assert social.goals["ada"] == ("harve", "rest")


@pytest.mark.req("REQ-SOC-010")
def test_reflection_about_the_dead_drops_that_update(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: an update about a dead villager is dropped; the rest of the reflection applies."""
    config = AgentConfig()
    social = Social()
    state = village(make_world)
    state.dead["cora"] = Deceased("cora", "Cora", "female", 0, 3, "old_age", (), None)
    answer = reply(
        [("Cora is gone.", 7)], [("cora", -0.5, "left us"), ("bram", 0.1, "")], ["mourn"]
    )
    planner = mind(registry, social, [answer])
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    assert social.opinions.get("ada", "cora") is None
    bram = social.opinions.get("ada", "bram")
    assert bram is not None and bram.trust == pytest.approx(0.1)
    assert [m.text for m in social.memories.of("ada")] == ["Cora is gone."]
    assert social.goals["ada"] == ("mourn",)
    ((kind, data),) = planner.take_events()
    assert kind == "reflected" and data["opinion_updates"] == 1


@pytest.mark.req("REQ-SOC-010")
def test_trust_delta_beyond_the_cap_is_clamped(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a reflection's trust change is capped at `opinion_max_delta`."""
    # a lower cap needs reputation weights that fit under it (REQ-SOC-013)
    small = ReputationConfig(
        witnessed={"take_unowned": -0.1, "intervened": 0.1, "gift": 0.1},
        hearsay={"took_from": -0.2, "broke_promise": -0.2, "broke_law": -0.2, "other": 0.0},
    )
    config = AgentConfig(opinion_max_delta=0.25, reputation=small)
    social = Social()
    planner = mind(
        registry,
        social,
        [reply(updates=[("bram", 5.0, "a hero"), ("kid", -5.0, "a menace")])],
        opinion_max_delta=0.25,
        reputation=small,
    )
    state = village(make_world)
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    bram, kid = social.opinions.get("ada", "bram"), social.opinions.get("ada", "kid")
    assert bram is not None and bram.trust == pytest.approx(0.25)
    assert kid is not None and kid.trust == pytest.approx(-0.25)


@pytest.mark.req("REQ-AGT-007")
def test_child_memories_survive_coming_of_age_and_it_reflects(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a child does not reflect; once it comes of age it does, and its reflection sees
    the memories it formed as a child."""
    social = Social()
    social.memories.add(
        "kid", MemoryItem(30, "Ada sang by the fire.", 5, ("ada",), "witnessed"), 10
    )
    state = village(make_world)
    controller, recorder, backend = controlled(registry, [EMPTY], social)
    run(controller, state, [21 * TPH])
    state.villagers["kid"].adult = True
    run(controller, state, [TPD + 21 * TPH])
    assert [[r.villager for r in b] for b in recorder.reflections()] == [
        ["ada", "bram"],
        ["ada", "bram", "kid"],
    ]
    prompt = next(c for c in backend.calls if c.kind == REFLECT_KIND and c.villager == "kid")
    assert "Ada sang by the fire." in prompt.messages[-1].content
    assert [m.text for m in social.memories.of("kid")] == ["Ada sang by the fire."]


@pytest.mark.req("REQ-AGT-007")
def test_reflection_prompt_shows_recent_memories_opinions_and_goals(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the prompt shows the villager, the most recent memories oldest first, every
    opinion held, and the current goals; the system message states the limits."""
    config = AgentConfig(reflection_recent=2, reflection_max_memories=2, reflection_max_goals=4)
    social = seeded(config)
    for tick, text in ((TPD + 1, "Second."), (TPD + 2, "Third.")):
        social.memories.add("ada", MemoryItem(tick, text, 5, (), "witnessed"), 10)
    social.opinions.adjust("ada", "zed", -0.3, "far away", config)
    gateway, backend = gateway_for([FakeRule((EMPTY,), kind=REFLECT_KIND)])
    planner = plan_minds(["m"], gateway.complete_all, config, 7, social, None)["m"]
    state = village(make_world)
    state.villagers["zed"] = Villager("zed", "Zed", Coord(14, 14))
    state.tick = TPD + 21 * TPH
    planner.reflect(view_of(registry, state, config), [state.villagers["ada"]])
    (call,) = backend.calls
    system, user = (m.content for m in call.messages)
    assert "at most 2 memories" in system and "at most 4 goals" in system and "Ada" in system
    assert "## You\nYou are Ada (ada)" in user
    assert (
        "## Since your last reflection\n- today, hour 0: Second.\n- today, hour 0: Third." in user
    )
    assert "Bram asked Ada" not in user
    others = "## What you think of others\n- Bram (bram): trust +0.2; kind\n"
    assert others + "- Zed (zed): trust -0.3; far away" in user
    assert "## Your goals\n- find food" in user
    assert user.index("## Needs") < user.index("## Since your last") < user.index("## What you")
    assert user.index("## What you") < user.index("## Your goals")


@pytest.mark.req("REQ-AGT-007")
def test_reflection_prompt_lists_the_villagers_it_knows_of_with_their_ids(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the prompt lists, as `Name (id)` sorted by id, everyone named in the recent
    memories, everyone it holds an opinion of, its family and those in sight; the system
    message says an opinion update names the id in parentheses."""
    config = AgentConfig()
    social = Social()
    social.memories.add("ada", MemoryItem(5, "Cora sang.", 5, ("cora", "ada"), "witnessed"), 10)
    social.opinions.adjust("ada", "zed", -0.3, "far away", config)
    state = village(make_world)
    state.villagers["zed"] = Villager("zed", "Zed", Coord(14, 14))
    state.villagers["dan"] = Villager("dan", "Dan", Coord(15, 15))  # unknown to Ada
    state.villagers["mum"] = Villager("mum", "Mum", Coord(15, 14))
    state.villagers["ada"].parents = ("mum",)
    state.dead["cora"] = Deceased("cora", "Cora", "female", 0, 3, "old_age", (), None)
    template = load_template(config.reflection_template, REFLECT_PARTS)
    view = view_of(registry, state, config)
    system, user = reflection_messages(view, state.villagers["ada"], social, template)
    known = "## Villagers you know of\n- Bram (bram)\n- Cora (cora)\n- Kid (kid)\n- Mum (mum)\n"
    assert known + "- Zed (zed)\n" in user.content
    assert "(dan)" not in user.content and "- Ada (ada)" not in user.content
    assert "the id shown in parentheses" in system.content


@pytest.mark.req("REQ-AGT-007")
def test_a_trimmed_reflection_prompt_keeps_the_newest_memories(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: when the recent memories overflow the budget, the oldest are dropped first."""
    config = AgentConfig(reflection_recent=200)
    social = Social()
    for i in range(200):
        item = MemoryItem(i * 7, f"Thing {i:03d} happened by the river.", 5, (), "witnessed")
        social.memories.add("ada", item, config.memory_max)
    state = village(make_world)
    state.tick = 200 * 7
    template = load_template(config.reflection_template, REFLECT_PARTS)
    view = view_of(registry, state, config)
    _, user = reflection_messages(view, state.villagers["ada"], social, template)
    shown = [i for i in range(200) if f"Thing {i:03d} happened" in user.content]
    assert 0 < len(shown) < 200 and shown == list(range(200 - len(shown), 200))


@pytest.mark.req("REQ-AGT-010")
def test_reflect_templates_contain_no_steering_phrases() -> None:
    """AC3: the reflection templates contain none of the configured steering phrases."""
    phrases = default_agent_config().steering_phrases
    paths = sorted(PROMPTS.glob("reflect.*.txt"))
    assert [p.name for p in paths] == ["reflect.v1.system.txt", "reflect.v1.user.txt"]
    for path in paths:
        text = path.read_text(encoding="utf-8").lower()
        assert [p for p in phrases if p.lower() in text] == [], path.name
