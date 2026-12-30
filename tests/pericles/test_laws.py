"""Laws, their versions and who knows them (M3c; REQ-SOC-007, REQ-SOC-008)."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.laws import (
    HOOKS,
    RULE_ACTIONS,
    Law,
    Penalty,
    Rule,
    Scope,
    amend,
    enact,
    law_at,
    law_problem,
    learn,
    repeal,
)
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]
ROWS = ("....", "....")


def world(make_world: MakeWorld) -> WorldState:
    people = [
        Villager("a", "Ana", Coord(0, 0)),
        Villager("b", "Bo", Coord(1, 0), model="m"),
        Villager("k", "Kit", Coord(2, 0), adult=False),
    ]
    return make_world(ROWS, people)


def ctx_for(registry: Registry, **settings: object) -> Context:
    return Context.build(registry, EngineConfig(**settings))  # type: ignore[arg-type]


def draft(**fields: object) -> Law:
    base: dict[str, object] = {
        "id": "",
        "version": 1,
        "text": "No taking from the storehouse.",
        "author": "villagers",
        "enacted_tick": 0,
        "mode": "by_villagers",
        "penalty": None,
        "rule": None,
    }
    base.update(fields)
    return Law.from_dict(base)


def kinds(sink: EventSink) -> list[str]:
    return [e.kind for e in sink.events]


@pytest.mark.req("REQ-SOC-007")
def test_enact_amend_repeal_events(registry: Registry, make_world: MakeWorld) -> None:
    """AC1/AC3: a law is versioned 1, then 2, then gone; each change emits its event and a
    law_posted notice, and law_at gives the version in force at a tick."""
    state, ctx = world(make_world), ctx_for(registry)
    state.tick = 5
    sink = EventSink(5)
    assert enact(ctx, state, draft(), "villagers", "m-1", sink) is None
    assert kinds(sink) == ["law_enacted", "law_posted"]
    assert sink.events[0].data["law"]["id"] == "law-1"
    assert sink.events[0].data["law"]["version"] == 1
    assert sink.events[0].data["meeting"] == "m-1"
    assert sink.events[1].data == {"law_id": "law-1", "version": 1, "change": "enacted"}

    state.tick = 9
    sink = EventSink(9)
    assert (
        amend(ctx, state, "law-1", {"text": "No taking at all."}, "villagers", None, sink) is None
    )
    assert kinds(sink) == ["law_amended", "law_posted"]
    assert state.laws["law-1"].version == 2 and state.laws["law-1"].text == "No taking at all."
    assert state.laws["law-1"].enacted_tick == 9

    state.tick = 12
    sink = EventSink(12)
    assert repeal(ctx, state, "law-1", "villagers", None, sink) is None
    assert kinds(sink) == ["law_repealed", "law_posted"]
    assert sink.events[0].data == {
        "law_id": "law-1",
        "version": 2,
        "by": "villagers",
        "meeting": None,
    }
    assert "law-1" not in state.laws

    assert law_at(state, "law-1", 4) is None
    one, two = law_at(state, "law-1", 8), law_at(state, "law-1", 10)
    assert one is not None and one.version == 1
    assert two is not None and two.version == 2
    assert law_at(state, "law-1", 12) is None
    assert law_at(state, "missing", 10) is None


@pytest.mark.req("REQ-SOC-007")
def test_ids_stay_unique_after_repeal_and_restore(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: ids are law-<n> in creation order, never reused, across repeal and snapshot restore."""
    state, ctx = world(make_world), ctx_for(registry)
    assert enact(ctx, state, draft(), "villagers", None, EventSink(0)) is None
    assert repeal(ctx, state, "law-1", "villagers", None, EventSink(0)) is None
    restored = WorldState.from_dict(state.to_dict())
    assert enact(ctx, restored, draft(), "villagers", None, EventSink(0)) is None
    assert list(restored.laws) == ["law-2"]
    assert restored.digest() != state.digest()


@pytest.mark.req("REQ-SOC-007")
def test_reasons_for_rejection(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a law needs text within the limit, known hook action, scope and penalty items."""
    state, ctx = world(make_world), ctx_for(registry, law_text_max_chars=10)
    sink = EventSink(0)
    rule = {"hook": "forbid", "action": "take", "scope": None}
    penalty = {"kind": "fine", "items": {"wood": 1}, "beneficiary": "victim"}
    cases: dict[str, dict[str, Any]] = {
        "empty text": {"text": "  "},
        "text too long": {"text": "x" * 11},
        "unknown action": {"rule": {**rule, "action": "fly"}},
        "unknown building type": {"rule": {**rule, "scope": {"building_type": "moon"}}},
        "unknown building tag": {"rule": {**rule, "scope": {"building_tag": "moon"}}},
        "unknown penalty item": {"penalty": {**penalty, "items": {"moon": 1}}},
        "must be at least 1": {"penalty": {**penalty, "items": {"wood": 0}}},
        "unknown mode": {"mode": "shrug"},
        "needs items": {"penalty": {**penalty, "items": {}}},
        "unknown penalty kind": {"penalty": {**penalty, "kind": "flog"}},
    }
    for reason, fields in cases.items():
        fields = {"text": "ok", **fields}
        problem = enact(ctx, state, draft(**fields), "villagers", None, sink)
        assert problem is not None and reason in problem, (reason, problem)
    assert not state.laws and not sink.events
    valid = {"rule": {**rule, "scope": {"building_tag": "store"}}, "penalty": penalty, "text": "ok"}
    assert enact(ctx, state, draft(**valid), "villagers", None, sink) is None
    assert (
        enact(
            ctx,
            state,
            draft(text="ok", rule={**rule, "scope": {"not_may_use": True}}),
            "villagers",
            None,
            sink,
        )
        is None
    )
    building = {"building_type": "storehouse"}
    assert law_problem(ctx, draft(text="ok", rule={**rule, "scope": building})) is None


@pytest.mark.req("REQ-SOC-008")
def test_unknown_hook_rejected(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: an unknown hook type is rejected when the law is created."""
    state, ctx = world(make_world), ctx_for(registry)
    sink = EventSink(0)
    levy = draft(rule={"hook": "levy", "action": "take", "scope": None})
    problem = enact(ctx, state, levy, "villagers", None, sink)
    assert problem is not None and "unknown hook" in problem
    assert not state.laws and not sink.events
    assert HOOKS == ("forbid", "tax", "quota") and "take" in RULE_ACTIONS


@pytest.mark.req("REQ-SOC-008")
def test_amend_cannot_introduce_unknown_hook(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: an amendment is checked like a new law and leaves the law untouched when refused."""
    state, ctx = world(make_world), ctx_for(registry)
    assert enact(ctx, state, draft(), "villagers", None, EventSink(0)) is None
    bad = {"rule": {"hook": "levy", "action": "take", "scope": None}}
    problem = amend(ctx, state, "law-1", bad, "villagers", None, EventSink(0))
    assert problem is not None and "unknown hook" in problem
    assert state.laws["law-1"].version == 1 and not state.law_history
    assert amend(ctx, state, "nope", {}, "villagers", None, EventSink(0)) == "unknown law"
    refused = amend(ctx, state, "law-1", {"id": "law-9"}, "villagers", None, EventSink(0))
    assert refused is not None and "unknown change" in refused
    assert repeal(ctx, state, "nope", "villagers", None, EventSink(0)) == "unknown law"


@pytest.mark.req("REQ-SOC-007")
@pytest.mark.req("REQ-SOC-015")
def test_villager_law_limits(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-007 AC1 / REQ-SOC-015 AC4:
    block and the beneficiary authority belong to an authority's laws only."""
    state, ctx = world(make_world), ctx_for(registry)
    sink = EventSink(0)
    to_authority = {"kind": "fine", "items": {"wood": 1}, "beneficiary": "authority"}
    for fields in ({"mode": "block"}, {"penalty": to_authority}):
        assert enact(ctx, state, draft(**fields), "villagers", None, sink) is not None
        assert (
            enact(ctx, state, draft(author="authority", **fields), "authority", None, sink) is None
        )
    assert sorted(law.mode for law in state.laws.values()) == ["block", "by_villagers"]
    assert amend(ctx, state, "law-2", {"mode": "block"}, "villagers", None, sink) is not None
    assert amend(ctx, state, "law-2", {"mode": "block"}, "authority", None, sink) is None
    assert state.laws["law-2"].author == "authority"


@pytest.mark.req("REQ-SOC-007")
def test_universal_awareness(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: with universal awareness every adult (scripted included) learns each version at
    once and children do not; with known awareness nobody does."""
    state, ctx = world(make_world), ctx_for(registry, law_awareness="universal")
    sink = EventSink(0)
    assert enact(ctx, state, draft(), "villagers", None, sink) is None
    learned = [e.data for e in sink.events if e.kind == "law_learned"]
    assert learned == [
        {"villager": v, "law_id": "law-1", "version": 1, "how": "universal"} for v in ("a", "b")
    ]
    assert state.law_knowledge == {"a": {"law-1": 1}, "b": {"law-1": 1}}
    sink = EventSink(1)
    assert amend(ctx, state, "law-1", {"text": "New."}, "villagers", None, sink) is None
    assert state.law_knowledge["a"]["law-1"] == 2
    quiet = world(make_world)
    assert enact(ctx_for(registry), quiet, draft(), "villagers", None, EventSink(0)) is None
    assert quiet.law_knowledge == {}


@pytest.mark.req("REQ-SOC-017")
def test_universal_awareness_covers_repeals(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: with universal awareness every adult hears of a repeal at once and stops knowing the
    law; with known awareness a repeal teaches nobody."""
    state, ctx = world(make_world), ctx_for(registry, law_awareness="universal")
    assert enact(ctx, state, draft(), "villagers", None, EventSink(0)) is None
    sink = EventSink(3)
    assert repeal(ctx, state, "law-1", "villagers", None, sink) is None
    forgotten = [e.data for e in sink.events if e.kind == "law_forgotten"]
    assert forgotten == [{"villager": v, "law_id": "law-1", "how": "universal"} for v in ("a", "b")]
    assert state.law_knowledge == {"a": {}, "b": {}}
    quiet, plain = world(make_world), ctx_for(registry)
    assert enact(plain, quiet, draft(), "villagers", None, EventSink(0)) is None
    learn(quiet, "a", "law-1", 1, "told", EventSink(0))
    assert repeal(plain, quiet, "law-1", "villagers", None, EventSink(3)) is None
    assert quiet.law_knowledge == {"a": {"law-1": 1}}


@pytest.mark.req("REQ-SOC-007")
def test_learn_keeps_highest_version(make_world: MakeWorld) -> None:
    """AC2: knowledge is the highest version seen; learning it again is a no-op."""
    state = world(make_world)
    sink = EventSink(0)
    learn(state, "a", "law-1", 2, "told", sink)
    learn(state, "a", "law-1", 2, "board", sink)
    learn(state, "a", "law-1", 1, "board", sink)
    assert state.law_knowledge == {"a": {"law-1": 2}}
    assert [e.data["how"] for e in sink.events] == ["told"]
    learn(state, "a", "law-1", 3, "meeting", sink)
    assert state.law_knowledge["a"]["law-1"] == 3 and len(sink.events) == 2


@pytest.mark.req("REQ-SOC-007")
def test_laws_round_trip_in_snapshots(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: laws, history, repeal ticks, knowledge and the id counter survive a snapshot."""
    state, ctx = world(make_world), ctx_for(registry)
    full = draft(
        rule={"hook": "forbid", "action": "take", "scope": {"building_tag": "store"}},
        penalty={"kind": "confiscate", "items": {"wood": 2, "stone": 1}, "beneficiary": "village"},
    )
    assert enact(ctx, state, full, "villagers", None, EventSink(0)) is None
    assert enact(ctx, state, draft(), "villagers", None, EventSink(0)) is None
    assert amend(ctx, state, "law-1", {"text": "Changed."}, "villagers", None, EventSink(1)) is None
    assert repeal(ctx, state, "law-2", "villagers", None, EventSink(2)) is None
    learn(state, "a", "law-1", 2, "board", EventSink(2))
    restored = WorldState.from_dict(state.to_dict())
    assert restored.to_dict() == state.to_dict()
    assert restored.digest() == state.digest()
    assert restored.laws["law-1"].rule == Rule("forbid", "take", Scope(building_tag="store"))
    assert restored.laws["law-1"].penalty == Penalty(
        "confiscate", (("stone", 1), ("wood", 2)), "village"
    )
    assert [law.version for law in restored.law_history] == [1, 1]


@pytest.mark.req("REQ-SOC-007")
def test_old_snapshot_without_laws_loads(make_world: MakeWorld) -> None:
    """AC1: a snapshot from before laws existed loads with no laws and a zero counter."""
    data = world(make_world).to_dict()
    for key in ("laws", "law_history", "law_repealed", "law_knowledge", "next_law"):
        del data[key]
    state = WorldState.from_dict(data)
    assert state.laws == {} and state.law_history == [] and state.law_knowledge == {}
    assert state.next_law == 0 and state.law_repealed == {}


def test_law_settings_validated() -> None:
    config = EngineConfig()
    assert config.law_text_max_chars == 200 and config.law_awareness == "known"
    with pytest.raises(ValueError, match="law_text_max_chars"):
        EngineConfig(law_text_max_chars=0)
    with pytest.raises(ValueError, match="law_awareness"):
        EngineConfig(law_awareness="telepathy")


@pytest.mark.req("REQ-SOC-007")
def test_scope_has_exactly_one_field(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a rule scope names exactly one of building_type, building_tag or not_may_use (true);
    anything else is rejected, and a scope round-trips through to_dict and from_dict."""
    ctx = ctx_for(registry)
    rule = {"hook": "forbid", "action": "take"}
    bad: dict[str, dict[str, Any]] = {
        "empty": {},
        "two fields": {"building_type": "storehouse", "building_tag": "store"},
        "false flag": {"not_may_use": False},
        "flag and type": {"not_may_use": True, "building_type": "storehouse"},
    }
    for label, scope in bad.items():
        problem = law_problem(ctx, draft(text="ok", rule={**rule, "scope": scope}))
        assert problem is not None and "scope" in problem, (label, problem)
    for scope in (
        {"building_type": "storehouse"},
        {"building_tag": "store"},
        {"not_may_use": True},
    ):
        assert Scope.from_dict(scope).to_dict() == scope
        assert law_problem(ctx, draft(text="ok", rule={**rule, "scope": scope})) is None
    for scope in bad.values():
        assert Scope.from_dict(scope).to_dict() == scope


@pytest.mark.req("REQ-SOC-007")
def test_empty_amend_rejected(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an amendment that changes nothing is rejected and makes no new version."""
    state, ctx = world(make_world), ctx_for(registry)
    assert enact(ctx, state, draft(), "villagers", None, EventSink(0)) is None
    sink = EventSink(1)
    assert amend(ctx, state, "law-1", {}, "villagers", None, sink) == "empty change"
    assert state.laws["law-1"].version == 1 and not state.law_history and not sink.events


@pytest.mark.req("REQ-SOC-007")
def test_scope_flag_must_be_boolean(registry: Registry) -> None:
    """AC1: a not_may_use that is not a bool is kept as given and rejected, not coerced to true."""
    ctx = ctx_for(registry)
    rule = {"hook": "forbid", "action": "take", "scope": {"not_may_use": "false"}}
    kept: object = Scope.from_dict({"not_may_use": "false"}).not_may_use
    assert kept == "false"
    problem = law_problem(ctx, draft(text="ok", rule=rule))
    assert problem is not None and "not_may_use" in problem


def test_duress_fraction_validated() -> None:
    assert EngineConfig().duress_fraction == 1.0
    EngineConfig(duress_fraction=0.5)
    for bad in (0.0, -1.0, 1.5):
        with pytest.raises(ValueError, match="duress_fraction"):
            EngineConfig(duress_fraction=bad)
