"""Tax and quota rule formats and their validation (M3f; REQ-SOC-008 AC1, AC4)."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry, base_pack_path, load_registry
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.laws import (
    HOOKS,
    TAX_BENEFICIARIES,
    TAX_SOURCES,
    Law,
    Rule,
    Scope,
    amend,
    enact,
    law_problem,
    state_problem,
)
from pericles.core.offices import Office
from pericles.core.state import Villager, WorldState

MakeWorld = Callable[..., WorldState]


def ctx_for(registry: Registry, **settings: object) -> Context:
    return Context.build(registry, EngineConfig(**settings))  # type: ignore[arg-type]


def law(rule: Rule | None, mode: str = "by_villagers", author: str = "villagers") -> Law:
    return Law("", 1, "A rule for all.", author, 0, mode, None, rule)


def tax(**fields: Any) -> Rule:
    base: dict[str, Any] = {"hook": "tax", "action": "gather", "pct": 10, "beneficiary": "village"}
    base.update(fields)
    return Rule(**base)


def quota(**fields: Any) -> Rule:
    base: dict[str, Any] = {"hook": "quota", "action": "take", "item": "wood", "per_day": 3}
    base.update(fields)
    return Rule(**base)


@pytest.mark.req("REQ-SOC-008")
def test_vocabularies() -> None:
    """AC1: the hook vocabulary has forbid, tax and quota."""
    assert HOOKS == ("forbid", "tax", "quota")
    assert TAX_SOURCES == ("gather", "craft")
    assert TAX_BENEFICIARIES == ("village", "office")


@pytest.mark.req("REQ-SOC-008")
def test_tax_and_quota_rules_round_trip() -> None:
    """AC1: a tax with every key and a quota survive to_dict/from_dict; forbid is unchanged."""
    full = Rule("tax", "craft", Scope(building_type="bakery"), "bread", 20, "office", "o-1")
    assert Rule.from_dict(full.to_dict()) == full
    assert full.to_dict() == {
        "hook": "tax",
        "action": "craft",
        "scope": {"building_type": "bakery"},
        "item": "bread",
        "pct": 20,
        "beneficiary": "office",
        "office": "o-1",
    }
    q = quota(scope=Scope(not_may_use=True))
    assert Rule.from_dict(q.to_dict()) == q
    assert q.to_dict()["per_day"] == 3
    assert Rule("forbid", "take").to_dict() == {"hook": "forbid", "action": "take", "scope": None}


@pytest.mark.req("REQ-SOC-008")
def test_pre_m3f_law_dict_loads_unchanged() -> None:
    """AC1: a stored forbid law from an M3e snapshot loads and re-serialises identically."""
    stored = {
        "id": "law-1",
        "version": 2,
        "text": "No taking.",
        "author": "villagers",
        "enacted_tick": 5,
        "mode": "by_villagers",
        "penalty": None,
        "rule": {"hook": "forbid", "action": "take", "scope": {"building_type": "storehouse"}},
    }
    assert Law.from_dict(stored).to_dict() == stored


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.parametrize(
    ("rule", "mode", "reason"),
    [
        (tax(action="take"), "by_villagers", "unknown action"),
        (tax(pct=0), "by_villagers", "pct"),
        (tax(pct=51), "by_villagers", "pct"),
        (tax(pct=None), "by_villagers", "pct"),
        (tax(beneficiary="victim"), "by_villagers", "beneficiary"),
        (tax(beneficiary=None), "by_villagers", "beneficiary"),
        (tax(beneficiary="office"), "by_villagers", "office"),
        (tax(office="o-1"), "by_villagers", "office"),
        (tax(item="unobtainium"), "by_villagers", "unknown item"),
        (tax(per_day=3), "by_villagers", "per_day"),
        (
            tax(scope=Scope(building_type="storehouse")),
            "by_villagers",
            "a gather tax cannot have a scope",
        ),
        (tax(), "block", "block"),
    ],
)
def test_tax_rule_problems(rule: Rule, mode: str, reason: str) -> None:
    """AC1, AC4: each malformed tax is rejected with a reason."""
    registry = _registry()
    problem = law_problem(ctx_for(registry), law(rule, mode, "authority"))
    assert problem is not None
    assert reason in problem


@pytest.mark.req("REQ-SOC-008")
def test_max_tax_pct_bounds_the_rate() -> None:
    """AC1: the top rate is allowed, one above it is not; the setting moves the bound."""
    registry = _registry()
    assert law_problem(ctx_for(registry), law(tax(pct=50))) is None
    assert law_problem(ctx_for(registry), law(tax(pct=1))) is None
    assert law_problem(ctx_for(registry, max_tax_pct=60), law(tax(pct=60))) is None
    assert law_problem(ctx_for(registry, max_tax_pct=60), law(tax(pct=61))) is not None


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.parametrize(
    "rule",
    [
        quota(action="eat"),
        quota(item=None),
        quota(item="unobtainium"),
        quota(per_day=0),
        quota(per_day=None),
        quota(pct=10),
        quota(beneficiary="village"),
        quota(office="o-1"),
    ],
)
def test_quota_rule_problems(rule: Rule) -> None:
    """AC1, AC4: each malformed quota is rejected."""
    assert law_problem(ctx_for(_registry()), law(rule)) is not None


@pytest.mark.req("REQ-SOC-008")
def test_valid_quota_and_scoped_quota_pass() -> None:
    """AC1: a quota, scoped or not, is valid."""
    ctx = ctx_for(_registry())
    assert law_problem(ctx, law(quota())) is None
    assert law_problem(ctx, law(quota(scope=Scope(building_type="storehouse")))) is None


@pytest.mark.req("REQ-SOC-008")
def test_forbid_with_tax_fields_is_rejected() -> None:
    """AC4: fields that belong to another hook are a problem on a forbid."""
    ctx = ctx_for(_registry())
    for extra in (
        {"item": "wood"},
        {"pct": 5},
        {"per_day": 2},
        {"office": "o"},
        {"beneficiary": "village"},
    ):
        rule = Rule("forbid", "take", **extra)
        assert law_problem(ctx, law(rule)) is not None


@pytest.mark.req("REQ-SOC-008")
def test_craft_tax_may_be_scoped() -> None:
    """AC1: a craft tax may name a workplace."""
    rule = tax(action="craft", scope=Scope(building_type="storehouse"))
    assert law_problem(ctx_for(_registry()), law(rule)) is None
    assert law_problem(ctx_for(_registry()), law(tax(action="craft", item="wood"))) is None
    assert law_problem(ctx_for(_registry()), law(tax(item="wood"))) is None


@pytest.mark.req("REQ-SOC-008")
def test_office_tax_with_office_is_valid() -> None:
    """AC1: an office tax names its office."""
    rule = tax(beneficiary="office", office="o-1")
    assert law_problem(ctx_for(_registry()), law(rule)) is None


@pytest.mark.req("REQ-SOC-008")
def test_unknown_hook_still_rejected() -> None:
    """AC4: an unknown hook is rejected."""
    problem = law_problem(ctx_for(_registry()), law(Rule("levy", "gather")))
    assert problem == "unknown hook 'levy'"


def _registry() -> Registry:
    return load_registry([base_pack_path()])


def _state(make_world: MakeWorld, store: bool) -> WorldState:
    state = make_world(("....", "...."), [Villager("a", "Ana", Coord(0, 0))])
    if store:
        state.buildings["s0"] = Building(
            "s0", "storehouse", Coord(0, 0), Ownership("communal"), complete=True
        )
    return state


@pytest.mark.req("REQ-SOC-008")
def test_village_tax_without_a_village_store_is_rejected(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC4: enact refuses a village tax with no village store, and enacts with one."""
    ctx = ctx_for(registry, village_store_building="storehouse")
    bare = _state(make_world, store=False)
    sink = EventSink(0)
    reason = enact(ctx, bare, law(tax()), "villagers", None, sink)
    assert reason is not None
    assert "village store" in reason
    assert not bare.laws
    assert not sink.events
    stocked = _state(make_world, store=True)
    assert enact(ctx, stocked, law(tax()), "villagers", None, EventSink(0)) is None
    assert "law-1" in stocked.laws


@pytest.mark.req("REQ-SOC-008")
def test_office_tax_naming_an_unknown_office_is_rejected(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC4: an office tax must name an office in force."""
    ctx = ctx_for(registry)
    state = _state(make_world, store=False)
    rule = tax(beneficiary="office", office="o-9")
    assert state_problem(ctx, state, law(rule)) == "unknown office 'o-9'"
    assert enact(ctx, state, law(rule), "villagers", None, EventSink(0)) is not None
    state.offices["o-9"] = Office("o-9", "Steward", "Keeps accounts.")
    assert state_problem(ctx, state, law(rule)) is None
    assert enact(ctx, state, law(rule), "villagers", None, EventSink(0)) is None


@pytest.mark.req("REQ-SOC-008")
def test_state_problem_ignores_other_laws(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: forbid, quota and no-rule laws need nothing from the world."""
    ctx = ctx_for(registry)
    state = _state(make_world, store=False)
    for rule in (None, Rule("forbid", "take"), quota()):
        assert state_problem(ctx, state, law(rule)) is None
    assert state_problem(ctx, state, law(tax())) == "a village tax needs a village store"


@pytest.mark.req("REQ-SOC-008")
def test_amend_into_a_bad_tax_is_rejected(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: amending a rule into a tax with no village store is refused, and the law is kept."""
    ctx = ctx_for(registry, village_store_building="storehouse")
    state = _state(make_world, store=False)
    assert enact(ctx, state, law(Rule("forbid", "take")), "villagers", None, EventSink(0)) is None
    change = {"rule": tax().to_dict()}
    assert amend(ctx, state, "law-1", change, "villagers", None, EventSink(0)) is not None
    assert state.laws["law-1"].version == 1
    bad = {"rule": tax(pct=99).to_dict()}
    assert amend(ctx, state, "law-1", bad, "villagers", None, EventSink(0)) is not None


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.parametrize("value", [0, 101])
def test_max_tax_pct_is_validated(value: int) -> None:
    """AC1: max_tax_pct must be in 1..100."""
    with pytest.raises(ValueError, match="max_tax_pct"):
        EngineConfig(max_tax_pct=value)
    assert EngineConfig(max_tax_pct=100).max_tax_pct == 100
    assert EngineConfig(max_tax_pct=1).max_tax_pct == 1


@pytest.mark.req("REQ-SOC-008")
def test_rule_problem_reasons_and_boundaries() -> None:
    """AC1, AC4: reasons say what is wrong; a quota of 1 a day is valid."""
    ctx = ctx_for(_registry())
    assert law_problem(ctx, law(quota(per_day=1))) is None
    reasons = {
        "a gather tax cannot have a scope": tax(scope=Scope(building_type="storehouse")),
        "an office tax needs an office": tax(beneficiary="office"),
        "a village tax cannot name an office": tax(office="o-1"),
        "a quota needs an item": quota(item=None),
        "quota per_day must be at least 1": quota(per_day=0),
        "tax pct must be in 1..50": tax(pct=51),
        "a quota rule cannot have pct": quota(pct=10),
        "a forbid rule cannot have item": Rule("forbid", "take", item="wood"),
    }
    for reason, rule in reasons.items():
        assert law_problem(ctx, law(rule)) == reason


@pytest.mark.req("REQ-SOC-008")
@pytest.mark.parametrize(
    ("rule", "reason"),
    [
        (tax(item=["berries"]), "tax item must be text"),
        (quota(item={"a": 1}), "quota item must be text"),
        (tax(beneficiary="office", office=["o"]), "tax office must be text"),
        (tax(beneficiary=["village"]), "tax beneficiary must be text"),
        (tax(pct=True), "tax pct must be a whole number"),
        (quota(per_day=True), "quota per_day must be a whole number"),
    ],
)
def test_wrongly_typed_hook_fields_are_a_problem_not_a_crash(rule: Rule, reason: str) -> None:
    """AC1: each hook has a defined schema; model-written fields of the wrong type are
    rejected with a reason, never an exception."""
    assert law_problem(ctx_for(_registry()), law(rule)) == reason
