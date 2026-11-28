import math
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.memories import MemoryItem, recall, score
from pericles.agents.social import Social
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.calls import CallLog
from pericles.llm.config import EmbedderSpec
from pericles.llm.fake import FakeBackend
from pericles.llm.gateway import BackendUnavailable, FailurePolicy, Gateway
from pericles.llm.types import EmbedRequest, ModelSpec, Sampling, Vector

MakeWorld = Callable[..., WorldState]
TPH = 60
CALENDAR = default_config().calendar
CONFIG = AgentConfig()


def gateway(tmp_path: Path) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-m", Sampling(0.7, 0.9, 64))},
        {"f": FakeBackend()},
        ResponseCache(tmp_path / "responses.sqlite", "record"),
        FailurePolicy("wait", 2.0, 3.0, 10.0, 4),
        CallLog(tmp_path / "calls.sqlite"),
        embedder=EmbedderSpec("f", "fake-embed"),
        sleep=lambda _s: None,
    )


def mem(tick: int, text: str, importance: int = 5, about: tuple[str, ...] = ()) -> MemoryItem:
    return MemoryItem(tick, text, importance, about, "witnessed")


def embed_one(g: Gateway, text: str) -> Vector:
    return g.embed_all([EmbedRequest("", 0, text)])[0]


def store(social: Social, vid: str, items: Sequence[MemoryItem]) -> None:
    for item in items:
        social.memories.add(vid, item, 100)


@pytest.mark.req("REQ-AGT-006")
def test_score_combines_recency_importance_and_relevance() -> None:
    """AC2: score is weighted recency + importance + relevance, to hand-computed values."""
    config = AgentConfig(
        memory_recency_decay_per_hour=0.5,
        memory_w_recency=2.0,
        memory_w_importance=3.0,
        memory_w_relevance=4.0,
        memory_reputation_boost=0.0,
    )
    query = (1.0, 0.0)
    # Two hours old, importance 10, same direction: 2*0.25 + 3*1.0 + 4*1.0
    assert score(mem(0, "x", 10), 2 * TPH, query, (1.0, 0.0), frozenset(), config, TPH) == (
        pytest.approx(7.5, abs=1e-9)
    )
    # Brand new, importance 5, orthogonal (cos 0 -> 0.5): 2*1 + 3*0.5 + 4*0.5
    assert score(mem(7, "y", 5), 7, query, (0.0, 1.0), frozenset(), config, TPH) == (
        pytest.approx(5.5, abs=1e-9)
    )
    # One hour old, importance 1, opposite (cos -1 -> 0): 2*0.5 + 3*0.1 + 0
    assert score(mem(0, "z", 1), TPH, query, (-1.0, 0.0), frozenset(), config, TPH) == (
        pytest.approx(1.3, abs=1e-9)
    )
    # Partial hours and a 45-degree angle: 2*0.5**0.5 + 3*0.5 + 4*(cos45+1)/2
    c = math.sqrt(0.5)
    expected = 2 * 0.5**0.5 + 1.5 + 4 * (c + 1) / 2
    got = score(mem(0, "w", 5), TPH // 2, query, (c, c), frozenset(), config, TPH)
    assert got == pytest.approx(expected, abs=1e-9)


@pytest.mark.req("REQ-AGT-006")
def test_recall_returns_top_k_by_score_with_deterministic_ties() -> None:
    """AC2: recall keeps the top memory_top_k; ties break by newer tick, then text."""
    config = AgentConfig(
        memory_top_k=3,
        memory_recency_decay_per_hour=1.0,
        memory_w_recency=0.0,
        memory_w_relevance=0.0,
    )
    social = Social()
    items = [
        mem(1, "b", 5),
        mem(1, "a", 5),
        mem(2, "z", 5),
        mem(0, "low", 1),
        mem(0, "high", 9),
        mem(3, "c", 5),
    ]
    store(social, "v", items)
    got = recall(social, "v", 10, None, frozenset(), config, TPH)
    assert [m.text for m in got] == ["high", "c", "z"]
    config2 = AgentConfig(**{**config.__dict__, "memory_top_k": 5})
    got2 = recall(social, "v", 10, None, frozenset(), config2, TPH)
    assert [m.text for m in got2] == ["high", "c", "z", "a", "b"]
    assert recall(social, "nobody", 10, None, frozenset(), config, TPH) == []


@pytest.mark.req("REQ-AGT-006")
def test_relevant_memories_win_with_the_fake_embedder(tmp_path: Path) -> None:
    """AC2: among equal-age, equal-importance memories the relevant one ranks first."""
    g = gateway(tmp_path)
    social = Social()
    texts = [
        "Ana died (old_age).",
        "Hugo baked bread at the bakery.",
        "Cy came of age.",
        "A house was finished.",
    ]
    store(social, "v", [mem(0, t) for t in texts])
    social.ensure_vectors(texts, 0, g.embed_all)
    query = embed_one(g, "bread bakery")
    got = recall(social, "v", 0, query, frozenset(), CONFIG, TPH)
    assert got[0].text == "Hugo baked bread at the bakery."


@pytest.mark.req("REQ-AGT-006")
def test_reputation_memories_about_involved_villagers_are_boosted() -> None:
    """AC3: a memory about an involved villager gets the reputation boost."""
    config = AgentConfig(memory_reputation_boost=0.5, memory_top_k=1)
    about = mem(0, "about", 5, ("a", "b"))
    other = mem(0, "other", 5, ("c",))
    plain = score(about, 0, None, None, frozenset(), config, TPH)
    boosted = score(about, 0, None, None, frozenset({"b", "z"}), config, TPH)
    assert boosted - plain == pytest.approx(0.5, abs=1e-9)
    assert score(other, 0, None, None, frozenset({"b"}), config, TPH) == plain
    social = Social()
    store(social, "v", [other, about])
    got = recall(social, "v", 0, None, frozenset({"a"}), config, TPH)
    assert got == [about]


@pytest.mark.req("REQ-AGT-006")
def test_without_an_embedder_relevance_is_zero(make_world: MakeWorld) -> None:
    """AC2: with no embedder (or no vectors) relevance contributes nothing."""
    item = mem(0, "x", 5)
    base = score(item, 0, None, None, frozenset(), CONFIG, TPH)
    assert base == pytest.approx(CONFIG.memory_w_recency + CONFIG.memory_w_importance * 0.5)
    assert score(item, 0, (1.0, 0.0), None, frozenset(), CONFIG, TPH) == base
    assert score(item, 0, None, (1.0, 0.0), frozenset(), CONFIG, TPH) == base
    assert score(item, 0, (0.0, 0.0), (1.0, 0.0), frozenset(), CONFIG, TPH) == base
    state = make_world(["." * 5] * 2, [Villager("a", "Ana", Coord(0, 0))])
    social = Social()
    ev = Event(0, 0, "died", {"villager": "a", "cause": "old_age"})
    social.observe(state, [ev], CONFIG, None, calendar=CALENDAR)
    assert social.vectors == {}
    assert len(social.memories.of("a")) == 1


@pytest.mark.req("REQ-AGT-006")
def test_observe_embeds_new_texts_in_one_call_and_ensure_fetches_only_missing(
    make_world: MakeWorld, tmp_path: Path
) -> None:
    """AC2: new memory texts are embedded together; vectors are never saved."""
    g = gateway(tmp_path)
    calls: list[list[EmbedRequest]] = []

    def embed(requests: Sequence[EmbedRequest]) -> list[Vector]:
        calls.append(list(requests))
        return g.embed_all(requests)

    state = make_world(
        ["." * 5] * 2, [Villager("a", "Ana", Coord(0, 0)), Villager("b", "Bo", Coord(1, 0))]
    )
    state.tick = 5
    social = Social()
    events = [
        Event(5, 0, "came_of_age", {"villager": "a"}),
        Event(5, 1, "came_of_age", {"villager": "b"}),
    ]
    added = social.observe(state, events, CONFIG, embed, calendar=CALENDAR)
    assert len(added) >= 2
    assert len(calls) == 1
    assert [r.text for r in calls[0]] == sorted({r.text for r in calls[0]})
    assert all(r.tick == 5 and r.villager == "" for r in calls[0])
    assert set(social.vectors) == {r.text for r in calls[0]}
    assert "vectors" not in social.to_dict()
    assert Social.from_dict(social.to_dict()).vectors == {}
    social.ensure_vectors(["Ana came of age.", "brand new"], 6, embed)
    assert len(calls) == 2
    assert [r.text for r in calls[1]] == ["brand new"]
    social.ensure_vectors(["brand new"], 7, embed)
    assert len(calls) == 2
    social.ensure_vectors(["x"], 8, None)
    assert "x" not in social.vectors


@pytest.mark.req("REQ-AGT-006")
def test_embed_failure_leaves_the_store_unchanged(make_world: MakeWorld) -> None:
    """AC2 (review focus 2): a failing embedder adds no memory and no vector."""

    def broken(requests: Sequence[EmbedRequest]) -> list[Vector]:
        raise BackendUnavailable("down")

    state = make_world(["." * 5] * 2, [Villager("a", "Ana", Coord(0, 0))])
    social = Social()
    store(social, "a", [mem(0, "old")])
    before = social.memories.to_dict()
    ev = Event(5, 0, "came_of_age", {"villager": "a"})
    with pytest.raises(BackendUnavailable):
        social.observe(state, [ev], CONFIG, broken, calendar=CALENDAR)
    assert social.memories.to_dict() == before
    assert social.vectors == {}
