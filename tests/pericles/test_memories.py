from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.controller import Controller
from pericles.agents.memories import MemoryItem, MemoryStore, notable, recall
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Post, Social
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.backend import BackendError
from pericles.llm.cache import ResponseCache
from pericles.llm.config import EmbedderSpec
from pericles.llm.fake import FakeBackend
from pericles.llm.gateway import BackendUnavailable, FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 40] * 4
CALENDAR = default_config().calendar
NAMES = {"a": "Ana", "b": "Bo", "c": "Cy"}


def villager(vid: str, x: int, **kw: object) -> Villager:
    return Villager(vid, NAMES.get(vid, vid.upper()), Coord(x, 0), **kw)  # type: ignore[arg-type]


def event(kind: str, /, **data: object) -> Event:
    return Event(5, 0, kind, data)


def observe(
    social: Social, state: WorldState, *events: Event, config: AgentConfig | None = None
) -> list[tuple[str, MemoryItem]]:
    return social.observe(state, list(events), config or AgentConfig(), calendar=CALENDAR)


@pytest.mark.req("REQ-AGT-006")
def test_notable_events_become_memories_with_text_and_importance(make_world: MakeWorld) -> None:
    """AC1: notable events are remembered with their text and default importance."""
    names = {"a": "Ana", "b": "Bo", "c": "Cy"}
    cases: list[tuple[Event, str, int, tuple[str, ...]]] = [
        (event("died", villager="a", cause="old_age"), "Ana died (old_age).", 9, ("a",)),
        (
            event("born", child="c", mother="a", father="b"),
            "Cy was born to Ana and Bo.",
            7,
            ("a", "b", "c"),
        ),
        (
            event("couple_formed", villagers=["a", "b"]),
            "Ana and Bo became partners.",
            7,
            ("a", "b"),
        ),
        (event("building_completed", building="b0", kind="house"), "A house was finished.", 4, ()),
        (event("need_critical", actor="a", need="food"), "Ana's food became critical.", 6, ("a",)),
    ]
    state = make_world(ROWS, [villager("a", 0), villager("b", 1), villager("c", 2)])
    state.buildings["b0"] = Building("b0", "house", Coord(1, 1), Ownership("communal", ()))
    for ev, text, importance, about in cases:
        assert notable(ev, names) == (text, about)
        added = observe(Social(), state, ev)
        assert added, ev.kind
        assert {(item.text, item.importance, item.about, item.source) for _, item in added} == {
            (text, importance, about, "witnessed")
        }


@pytest.mark.req("REQ-AGT-006")
def test_every_other_notable_kind_has_its_text() -> None:
    """AC1: the remaining kinds read as sentences, falling back to ids for unknown names."""
    names = {"a": "Ana"}
    cases = [
        (event("couple_proposed", actor="a", target="b"), "Ana asked b to be partners."),
        (
            event("couple_proposal_expired", actor="a", target="b"),
            "b did not answer Ana's proposal.",
        ),
        (event("conceived", mother="a", father="b"), "Ana is expecting a child with b."),
        (
            event("pregnancy_lost", mother="a", father="b"),
            "Ana lost the child she was expecting with b.",
        ),
        (event("came_of_age", villager="a"), "Ana came of age."),
        (event("technology_learned", actor="a", technology="smelting"), "Ana learned smelting."),
        (event("moved_in", actor="a", building="b0"), "Ana moved into a house."),
        (
            event("inherited", **{"from": "b"}, to="a", item="axe", qty=2),
            "Ana inherited 2 axe from b.",
        ),
        (event("tool_broken", actor="a", item="axe"), "Ana's axe broke."),
    ]
    for ev, text in cases:
        found = notable(ev, names)
        assert found is not None and found[0] == text, ev.kind
        assert list(found[1]) == sorted(found[1])
    assert notable(event("work_started", actor="a"), names) is None


@pytest.mark.req("REQ-AGT-006")
def test_witnesses_are_the_involved_their_family_and_those_in_sight(make_world: MakeWorld) -> None:
    """AC1: the involved, kin and villagers within perception radius remember a death."""
    state = make_world(
        ROWS,
        [
            villager("dead", 20, partner="mate"),
            villager("mate", 39, partner="dead"),
            villager("near", 25),
            villager("far", 0),
            villager("heir", 1),
        ],
    )
    social = Social()
    social.see(state)
    del state.villagers["dead"]
    state.villagers["mate"].partner = None
    died = event("died", villager="dead", cause="old_age")
    inherited = event("inherited", **{"from": "dead"}, to="heir", item="axe", qty=1)
    added = observe(social, state, died, inherited)
    assert {vid for vid, item in added if item.text.endswith("(old_age).")} == {"mate", "near"}
    assert {vid for vid, item in added if "inherited" in item.text} == {
        "heir",
        "far",
        "mate",
        "near",
    }  # far is 1 tile from the heir
    assert [vid for vid, _ in added][:2] == ["mate", "near"]


@pytest.mark.req("REQ-AGT-006")
def test_parents_and_children_witness_each_other(make_world: MakeWorld) -> None:
    """AC1: a parent or child of someone involved remembers the event, wherever they are."""
    state = make_world(
        ROWS,
        [
            villager("mum", 0),
            villager("kid", 39, parents=("mum", "dad")),
            villager("dad", 15),
            villager("stranger", 25),
        ],
    )
    social = Social()
    social.see(state)
    got = {vid for vid, _ in observe(social, state, event("came_of_age", villager="mum"))}
    assert got == {"mum", "kid"}
    got = {vid for vid, _ in observe(social, state, event("came_of_age", villager="kid"))}
    assert got == {"kid", "mum", "dad"}


@pytest.mark.req("REQ-AGT-006")
def test_building_completed_is_witnessed_within_sight_of_its_tile(make_world: MakeWorld) -> None:
    """AC1: villagers within perception radius of the new building remember it."""
    state = make_world(ROWS, [villager("near", 12), villager("far", 30)])
    state.buildings["b0"] = Building("b0", "house", Coord(0, 0), Ownership("communal", ()))
    added = observe(Social(), state, event("building_completed", building="b0", kind="house"))
    assert [vid for vid, _ in added] == ["near"]


@pytest.mark.req("REQ-AGT-006")
def test_need_critical_is_only_remembered_by_its_actor(make_world: MakeWorld) -> None:
    """AC1: need_critical and tool_broken stay private to the villager they happen to."""
    state = make_world(ROWS, [villager("a", 0), villager("b", 1)])
    social = Social()
    added = observe(
        social,
        state,
        event("need_critical", actor="a", need="food"),
        event("tool_broken", actor="b", item="axe"),
    )
    assert [(vid, item.text) for vid, item in added] == [
        ("a", "Ana's food became critical."),
        ("b", "Bo's axe broke."),
    ]


@pytest.mark.req("REQ-AGT-006")
def test_children_form_memories(make_world: MakeWorld) -> None:
    """AC1: children remember too, so they arrive at adulthood with a past."""
    state = make_world(ROWS, [villager("kid", 0, adult=False)])
    social = Social()
    added = observe(social, state, event("need_critical", actor="kid", need="food"))
    assert [vid for vid, _ in added] == ["kid"]
    assert [m.text for m in social.memories.of("kid")] == ["KID's food became critical."]


@pytest.mark.req("REQ-AGT-006")
def test_memory_cap_drops_lowest_importance_then_oldest() -> None:
    """AC1: past memory_max the least important, then oldest, memory is forgotten."""
    store = MemoryStore()
    for tick, text, importance in ((1, "five", 5), (2, "three-old", 3), (3, "three-new", 3)):
        store.add("a", MemoryItem(tick, text, importance, (), "witnessed"), 3)
    store.add("a", MemoryItem(4, "nine", 9, (), "witnessed"), 3)
    assert [m.text for m in store.of("a")] == ["five", "three-new", "nine"]


@pytest.mark.req("REQ-AGT-006")
def test_memories_are_kept_in_a_fixed_order() -> None:
    """AC1: a villager's list is ordered by tick, ties by text, whatever order they arrived."""
    store = MemoryStore()
    for tick, text in ((3, "b"), (1, "z"), (3, "a")):
        store.add("a", MemoryItem(tick, text, 5, (), "witnessed"), 10)
    assert [m.text for m in store.of("a")] == ["z", "a", "b"]


@pytest.mark.req("REQ-AGT-006")
def test_dead_villagers_are_pruned_but_remembered(make_world: MakeWorld) -> None:
    """AC1: a dead villager's own memories and goals go, the living keep theirs of them."""
    state = make_world(ROWS, [villager("a", 0), villager("b", 1)])
    social = Social()
    social.goals = {"a": ("farm",), "b": ("wed",)}
    observe(social, state, event("couple_formed", villagers=["a", "b"]))
    assert social.memories.of("a") and social.memories.of("b")
    del state.villagers["a"]
    social.memories.prune(state.villagers)
    assert social.memories.of("a") == []
    assert [m.about for m in social.memories.of("b")] == [("a", "b")]
    observe(social, state, event("need_critical", actor="b", need="food"))
    assert "a" not in social.memories.items
    assert social.goals == {"b": ("wed",)}


@pytest.mark.req("REQ-AGT-006")
def test_social_round_trips_and_m2b_snapshots_load_empty(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: social state survives to_dict/load; a snapshot without it loads empty."""
    ctx = Context.build(registry, default_config())
    state = make_world(ROWS, [villager("a", 0, partner="b"), villager("b", 1, partner="a")])
    ctrl = scripted_controller(ctx, AgentConfig())
    ctrl.intents(state)
    ctrl.observe(state, [event("couple_formed", villagers=["a", "b"])])
    ctrl.social.goals["a"] = ("farm", "wed")
    snap = ctrl.to_dict()
    assert "social" in snap and snap["social"]["memories"]
    again = scripted_controller(ctx, AgentConfig())
    again.load(snap)
    assert again.to_dict() == snap
    assert again.social.positions == {"a": Coord(0, 0), "b": Coord(1, 0)}
    assert again.social.goals == {"a": ("farm", "wed")}
    legacy = {k: v for k, v in snap.items() if k != "social"}
    again.load(legacy)
    assert again.social.to_dict() == Social().to_dict()
    assert isinstance(again, Controller)


@pytest.mark.req("REQ-AGT-006")
def test_load_restores_social_in_place_so_plan_minds_keep_seeing_it(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: after load, the plan minds' Social is the controller's and holds the loaded
    memories; a blob that fails to parse leaves that Social untouched."""
    from pericles.agents.planmind import plan_minds

    ctx = Context.build(registry, default_config())
    state = make_world(ROWS, [villager("a", 0, partner="b"), villager("b", 1, partner="a")])
    source = scripted_controller(ctx, AgentConfig())
    source.intents(state)
    source.observe(state, [event("couple_formed", villagers=["a", "b"])])
    source.social.goals["a"] = ("farm",)
    source.social.board.append(Post("post-1-0", 1, "a", "hello", False, None, None, None))
    source.social.square_visits["a"] = 1
    blob = source.to_dict()

    social = Social()
    minds = plan_minds(["m"], lambda rs: [], AgentConfig(), 1, social, None)
    ctrl = scripted_controller(ctx, AgentConfig(), minds, social=social)
    assert ctrl.social is social
    social.vectors["stale"] = (1.0,)
    ctrl.load(blob)
    assert ctrl.social is social and minds["m"].social is social
    assert social.to_dict() == source.social.to_dict()
    assert all(social.to_dict().values())  # every part was loaded, none left empty
    assert social.vectors == {}  # vectors are rebuilt on demand, never carried over
    assert [m.text for m in social.memories.of("a")] == ["Ana and Bo became partners."]
    broken = {**blob, "social": {**blob["social"], "positions": {"a": "x"}}}
    with pytest.raises((ValueError, TypeError, IndexError)):
        ctrl.load(broken)
    assert social.to_dict() == source.social.to_dict()


class DownEmbedder(FakeBackend):
    def embed(self, model: str, texts: Any) -> Any:
        raise BackendError("down")


def down_gateway(mode: str) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-m", Sampling(0.7, 0.9, 64))},
        {"f": DownEmbedder()},
        ResponseCache(None, "off"),
        FailurePolicy(mode, 0.0, 2.0, 0.0, 2),
        embedder=EmbedderSpec("f", "fake-embed"),
        sleep=lambda _s: None,
    )


@pytest.mark.req("REQ-AGT-006")
def test_a_live_embedder_failure_stores_memories_without_vectors(make_world: MakeWorld) -> None:
    """AC1: in live mode a failing embedder leaves vectors absent, so relevance is 0,
    but the memories are stored and recall still ranks them."""
    state = make_world(ROWS, [villager("a", 0), villager("b", 1)])
    social = Social()
    config = AgentConfig()
    added = social.observe(
        state,
        [event("couple_formed", villagers=["a", "b"])],
        config,
        down_gateway("live").embed_all,
        calendar=CALENDAR,
    )
    assert added and social.vectors == {}
    assert [m.text for m in social.memories.of("a")] == ["Ana and Bo became partners."]
    social.ensure_vectors(["a query"], state.tick, down_gateway("live").embed_all)
    assert social.vectors == {}
    found = recall(social, "a", state.tick, social.vectors.get("a query"), frozenset(), config, 6)
    assert [m.text for m in found] == ["Ana and Bo became partners."]


@pytest.mark.req("REQ-AGT-006")
def test_a_wait_mode_embedder_failure_still_stops_the_run(make_world: MakeWorld) -> None:
    """AC1: in wait mode an unavailable embedder raises and nothing is stored."""
    state = make_world(ROWS, [villager("a", 0), villager("b", 1)])
    social = Social()
    with pytest.raises(BackendUnavailable, match="down"):
        social.observe(
            state,
            [event("couple_formed", villagers=["a", "b"])],
            AgentConfig(),
            down_gateway("wait").embed_all,
            calendar=CALENDAR,
        )
    assert social.memories.of("a") == []
