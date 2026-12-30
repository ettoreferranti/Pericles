"""Proposing taxes and quotas, laws in plain words, the scorer's quota check (M3f Task 4;
REQ-SOC-008, REQ-AGT-013, REQ-SOC-005, REQ-SOC-007, REQ-AGT-014, REQ-AGT-010)."""

import copy
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_expand import intent, payload_of, setting, view_of
from test_experiment_config import MINIMAL
from test_scorer import ACT, ana_in, choose, only

from pericles.agents import meetings, prompt
from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.expand import Unexpandable, expand
from pericles.agents.intents import NONE_VALUE, Field, menu_for
from pericles.agents.intents_civic import CIVIC_KINDS, CIVIC_TEXT
from pericles.agents.plan import Plan, Step
from pericles.analysis import intent_vocab
from pericles.core import laws
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.laws import TAX_BENEFICIARIES, TAX_SOURCES, Law, Rule
from pericles.core.state import WorldState
from pericles.experiment.config import ExperimentError, experiment_from_mapping
from pericles.experiment.defaults import default_agent_config

MakeWorld = Callable[..., WorldState]
CONFIG = AgentConfig()
TAX = {
    "where": "meeting",
    "text": "A share for the store.",
    "source": "gather",
    "item": "berries",
    "pct": "10",
    "beneficiary": "village",
    "office": NONE_VALUE,
}
QUOTA = {
    "where": "meeting",
    "text": "Two berries a day.",
    "item": "berries",
    "per_day": "2",
    "store": "storehouse",
    "mode": "on_detection",
    "penalty": "fine",
    "penalty_item": "wood",
    "penalty_qty": "1",
    "beneficiary": "village",
}
TAX_RULE = {
    "hook": "tax",
    "action": "gather",
    "item": "berries",
    "pct": 10,
    "beneficiary": "village",
    "office": None,
    "scope": None,
}


def fields_of(menu: Any, kind: str) -> dict[str, Field]:
    option = menu.option(kind)
    assert option is not None, kind
    return {f.name: f for f in option.fields}


def menu_in(registry: Registry, make_world: MakeWorld, **kw: Any) -> Any:
    view, ana, catalog = setting(registry, make_world)
    return menu_for(view, ana, replace(catalog, **kw), carry_on=False, config=CONFIG)


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_propose_tax_expands_to_a_law_topic_core_accepts(
    registry: Registry, make_world: MakeWorld
) -> None:
    """SOC-008 AC1; AGT-013: the payload passes core's check and holds the tax rule."""
    view, ana, catalog = setting(registry, make_world)
    plan = expand(view, ana, intent("propose_tax", **TAX), catalog, CONFIG)
    assert isinstance(plan, Plan)
    law = {"text": "A share for the store.", "mode": "by_villagers", "penalty": None}
    assert plan.steps == (
        Step(
            action="call_meeting",
            target="h0",
            topic="law",
            text="A share for the store.",
            payload={"op": "enact", "law": {**law, "rule": TAX_RULE}},
        ),
    )
    assert catalog.payload_check is not None
    assert catalog.payload_check(*payload_of(plan)) is None
    anything = {**TAX, "item": NONE_VALUE, "source": "craft", "where": "assembly"}
    plan = expand(view, ana, intent("propose_tax", **anything), catalog, CONFIG)
    assert isinstance(plan, Plan)
    assert plan.steps[0].action == "propose_topic"
    rule = payload_of(plan)[1]["law"]["rule"]
    assert rule == {**TAX_RULE, "action": "craft", "item": None}
    assert catalog.payload_check is not None
    assert catalog.payload_check(*payload_of(plan)) is None


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_propose_quota_expands_with_its_scope(registry: Registry, make_world: MakeWorld) -> None:
    """SOC-008 AC2: a quota's item, limit and store kind, its mode and penalty as propose_law."""
    view, ana, catalog = setting(registry, make_world)
    plan = expand(view, ana, intent("propose_quota", **QUOTA), catalog, CONFIG)
    assert isinstance(plan, Plan)
    topic, payload = payload_of(plan)
    assert topic == "law" and payload["op"] == "enact"
    assert payload["law"] == {
        "text": "Two berries a day.",
        "mode": "on_detection",
        "penalty": {"kind": "fine", "items": {"wood": 1}, "beneficiary": "village"},
        "rule": {
            "hook": "quota",
            "action": "take",
            "item": "berries",
            "per_day": 2,
            "scope": {"building_type": "storehouse"},
        },
    }
    assert catalog.payload_check is not None
    assert catalog.payload_check(topic, payload) is None
    anywhere = {**QUOTA, "store": NONE_VALUE, "penalty": NONE_VALUE}
    plan = expand(view, ana, intent("propose_quota", **anywhere), catalog, CONFIG)
    assert isinstance(plan, Plan)
    law = payload_of(plan)[1]["law"]
    assert law["rule"]["scope"] is None and law["penalty"] is None
    lacking = {**QUOTA, "penalty_item": NONE_VALUE}
    assert expand(view, ana, intent("propose_quota", **lacking), catalog, CONFIG) == Unexpandable(
        "a fine needs an item to pay it in"
    )


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_tax_office_needs_an_office(registry: Registry, make_world: MakeWorld) -> None:
    """SOC-008 AC1: an office tax names an office; a village tax names none; core's reasons."""
    view, ana, catalog = setting(registry, make_world)
    office = catalog.offices[0]
    bare = intent("propose_tax", **{**TAX, "beneficiary": "office"})
    found = expand(view, ana, bare, catalog, CONFIG)
    assert found == Unexpandable("an office tax needs an office")
    both = intent("propose_tax", **{**TAX, "office": office})
    assert expand(view, ana, both, catalog, CONFIG) == Unexpandable(
        "a village tax cannot name an office"
    )
    right = intent("propose_tax", **{**TAX, "beneficiary": "office", "office": office})
    plan = expand(view, ana, right, catalog, CONFIG)
    assert isinstance(plan, Plan)
    rule = payload_of(plan)[1]["law"]["rule"]
    assert (rule["beneficiary"], rule["office"]) == ("office", office)
    assert catalog.payload_check is not None
    assert catalog.payload_check(*payload_of(plan)) is None


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_tax_core_would_refuse_is_unexpandable_with_its_reason(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a gather tax with a scope cannot be drafted by the menu, a village tax with no
    village store is refused with core's reason (`state_problem`), a pct too high likewise."""
    view, ana, catalog = setting(registry, make_world)
    high = intent("propose_tax", **{**TAX, "pct": "60"})
    found = expand(view, ana, high, catalog, CONFIG)
    assert found == Unexpandable("tax pct must be in 1..50")
    state = view.state
    del state.buildings["s0"], state.buildings["h0"]
    state.buildings["h1"] = Building(
        "h1", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    view = view_of(registry, state, village_store_building="storehouse")
    found = expand(view, ana, intent("propose_tax", **TAX), catalog, CONFIG)
    draft = Law(
        "",
        1,
        "x",
        "villagers",
        0,
        "by_villagers",
        None,
        Rule("tax", "gather", None, "berries", 10, "village"),
    )
    reason = laws.state_problem(view.ctx, state, draft)
    assert reason == "a village tax needs a village store"
    assert found == Unexpandable(reason)


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_tax_menu_offers_only_configured_pcts(registry: Registry, make_world: MakeWorld) -> None:
    """AGT-013 AC1: the tax fields in order, pct from the settings, items plus none, sources
    and beneficiaries core's."""
    menu = menu_in(registry, make_world)
    tax = fields_of(menu, "propose_tax")
    assert list(tax) == ["where", "text", "source", "item", "pct", "beneficiary", "office"]
    assert tax["pct"].values == ("5", "10", "20")
    assert tax["source"].values == TAX_SOURCES
    assert tax["beneficiary"].values == TAX_BENEFICIARIES
    assert tax["item"].values is not None and tax["item"].values[-1] == NONE_VALUE
    assert tax["office"].values is not None and tax["office"].values[-1] == NONE_VALUE
    view, ana, catalog = setting(registry, make_world)
    cfg = AgentConfig(intent_tax_pcts=(7, 9))
    narrow = menu_for(view, ana, catalog, carry_on=False, config=cfg)
    assert fields_of(narrow, "propose_tax")["pct"].values == ("7", "9")


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_tax_menu_offers_office_only_when_one_exists(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AGT-013 AC1: with no office the beneficiary is the village and office offers only none."""
    _view, _ana, catalog = setting(registry, make_world)
    assert catalog.offices
    tax = fields_of(menu_in(registry, make_world), "propose_tax")
    assert tax["office"].values == (*catalog.offices, NONE_VALUE)
    bare = fields_of(menu_in(registry, make_world, offices=()), "propose_tax")
    assert bare["beneficiary"].values == ("village",)
    assert bare["office"].values == (NONE_VALUE,)


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_quota_menu_fields_and_per_day(registry: Registry, make_world: MakeWorld) -> None:
    """AGT-013 AC1: the quota fields in order; per_day from the settings; store kinds are the
    storing buildings of the content plus none."""
    view, ana, catalog = setting(registry, make_world)
    kinds = tuple(sorted(k for k, b in registry.buildings.items() if b.storage))
    assert kinds and catalog.store_kinds == kinds
    quota = fields_of(menu_in(registry, make_world), "propose_quota")
    assert list(quota) == [
        "where", "text", "item", "per_day", "store", "mode", "penalty", "penalty_item",
        "penalty_qty", "beneficiary",
    ]  # fmt: skip
    assert quota["per_day"].values == ("2", "5", "10")
    assert quota["store"].values == (*kinds, NONE_VALUE)
    assert quota["item"].values == catalog.items
    assert quota["mode"].values == ("by_villagers", "on_detection", "certain")
    assert quota["beneficiary"].values == ("victim", "village")
    cfg = AgentConfig(intent_quota_per_day=(3,))
    narrow = menu_for(view, ana, catalog, carry_on=False, config=cfg)
    assert fields_of(narrow, "propose_quota")["per_day"].values == ("3",)


@pytest.mark.req("REQ-AGT-013")
def test_menu_lists_tax_and_quota_only_where_a_law_topic_can_be_put(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: they follow the venues of any law topic, and the order puts them after propose_law."""
    menu = menu_in(registry, make_world)
    kinds = [o.kind for o in menu.options]
    assert kinds.index("propose_tax") == kinds.index("propose_law") + 1
    assert kinds.index("propose_quota") == kinds.index("propose_law") + 2
    assert CIVIC_KINDS[:4] == ("attend", "propose_resolution", "propose_law", "propose_tax")
    view, ana, catalog = setting(registry, make_world)
    no_venue = replace(
        catalog,
        unavailable={
            **catalog.unavailable,
            "call_meeting": "there is no town hall yet",
            "propose_topic": "there is no village assembly",
        },
    )
    menu = menu_for(view, ana, no_venue, carry_on=False, config=CONFIG)
    for kind in ("propose_tax", "propose_quota"):
        assert menu.option(kind) is None
        assert menu.unavailable[kind] == f"{kind} is not possible now: there is no town hall yet"


def _law(rule: Rule, text: str = "A share.") -> Law:
    return Law("law-1", 1, text, "villagers", 0, "by_villagers", None, rule)


@pytest.mark.req("REQ-SOC-007")
def test_law_line_states_tax_and_quota_terms(registry: Registry, make_world: MakeWorld) -> None:
    """SOC-007 AC2: a tax or quota law's line gives its terms after the text, in words."""
    view, _ana, catalog = setting(registry, make_world)
    office = catalog.offices[0]
    tail = " — no penalty (decided by the villagers)"
    head = "- law-1 (v1, by the villagers): "
    tax = _law(Rule("tax", "gather", None, "berries", 10, "village"))
    assert prompt._law_line(view, tax) == (
        f"{head}A share. (takes 10% of berries gathered for the village store){tail}"
    )
    crafted = _law(Rule("tax", "craft", None, None, 20, "office", office))
    assert prompt._law_line(view, crafted) == (
        f"{head}A share. (takes 20% of everything crafted for Guard){tail}"
    )
    quota = _law(Rule("quota", "take", None, "berries", None, None, None, 2), "Berries.")
    assert prompt._law_line(view, quota) == (
        f"{head}Berries. (at most 2 berries a day from any store){tail}"
    )
    from pericles.core.laws import Scope

    scoped = _law(Rule("quota", "take", Scope(building_type="storehouse"), "wood", per_day=5), "W.")
    assert prompt._law_line(view, scoped) == (
        f"{head}W. (at most 5 wood a day from storehouse){tail}"
    )
    tagged = _law(Rule("quota", "take", Scope(building_tag="store"), "wood", per_day=5), "W.")
    assert "(at most 5 wood a day from buildings tagged store)" in prompt._law_line(view, tagged)
    shut = _law(Rule("quota", "take", Scope(not_may_use=True), "wood", per_day=5), "W.")
    assert "from stores the villager may not use)" in prompt._law_line(view, shut)
    gone = _law(Rule("tax", "craft", None, None, 20, "office", "office-99"))
    assert "crafted for office-99)" in prompt._law_line(view, gone)
    forbid = _law(Rule("forbid", "take"), "No taking.")
    assert prompt._law_line(view, forbid) == f"{head}No taking.{tail}"


@pytest.mark.req("REQ-SOC-005")
def test_meeting_prompt_describes_a_tax_draft(registry: Registry, make_world: MakeWorld) -> None:
    """SOC-005 AC2: a law topic with a tax rule reads as what it takes, not as forbidding."""
    view, ana, catalog = setting(registry, make_world)
    plan = expand(view, ana, intent("propose_tax", **TAX), catalog, CONFIG)
    assert isinstance(plan, Plan)
    topic, payload = payload_of(plan)
    item = SimpleNamespace(topic=topic, payload=payload, text="x", id="topic-1", proposer="a")
    lines = meetings.proposal(view, item)  # type: ignore[arg-type]
    assert "Rule: takes 10% of berries gathered for the village store" in lines
    assert not any("forbids" in line for line in lines)
    quota = expand(view, ana, intent("propose_quota", **QUOTA), catalog, CONFIG)
    assert isinstance(quota, Plan)
    item = SimpleNamespace(
        topic="law", payload=payload_of(quota)[1], text="x", id="t", proposer="a"
    )
    lines = meetings.proposal(view, item)  # type: ignore[arg-type]
    assert "Rule: at most 2 berries a day from storehouse" in lines
    old = {
        "op": "enact",
        "law": {
            "text": "t",
            "mode": "by_villagers",
            "rule": {"hook": "forbid", "action": "take", "scope": None},
        },
    }
    item = SimpleNamespace(topic="law", payload=old, text="x", id="t", proposer="a")
    assert "Rule: forbids the act 'take'" in meetings.proposal(view, item)  # type: ignore[arg-type]


def _store(state: WorldState) -> None:
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(4, 4),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 9}),
    )


@pytest.mark.req("REQ-AGT-014")
def test_scorer_does_not_take_past_a_known_quota(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: with a known per_day 2 berries quota already reached, eating from that store is
    not chosen; an unknown quota, one not yet reached, or one for another item does not stop it."""
    state, ana = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    _store(state)
    law = _law(Rule("quota", "take", None, "berries", None, None, None, 2), "Two a day.")
    state.laws["law-1"] = law
    day = state.tick // choose(registry, state)[1].ctx.config.calendar.ticks_per_day
    state.quota_taken["a"] = {"law-1": [day, 2]}
    assert choose(registry, state)[0] == only("eat")  # not known
    state.law_knowledge["a"] = {"law-1": 1}
    assert choose(registry, state)[0] is None
    state.quota_taken["a"] = {"law-1": [day, 1]}  # one more is within two
    assert choose(registry, state)[0] == only("eat")
    state.quota_taken["a"] = {"law-1": [day - 1, 2]}  # yesterday's tally does not count
    assert choose(registry, state)[0] == only("eat")
    state.quota_taken["a"] = {"law-1": [day, 2]}
    state.laws["law-1"] = replace(
        law, rule=Rule("quota", "take", None, "fish", None, None, None, 2)
    )
    assert choose(registry, state)[0] == only("eat")
    scoped = Rule("quota", "take", laws.Scope(building_type="house"), "berries", per_day=2)
    state.laws["law-1"] = replace(law, rule=scoped)
    assert choose(registry, state)[0] == only("eat")
    ana.inventory.add(registry, "fish", 1)  # carried food is no take
    state.laws["law-1"] = law
    assert choose(registry, state)[0] == only("eat")


@pytest.mark.req("REQ-AGT-010")
def test_new_option_texts_are_neutral() -> None:
    """AC3: the texts of the new options hold no steering phrase and no instruction."""
    for kind in ("propose_tax", "propose_quota"):
        text = CIVIC_TEXT[kind].lower()
        assert [p for p in STEERING if p in text] == []
        assert "should" not in text and "must" not in text
    assert CIVIC_TEXT["propose_tax"] == (
        "put a law to a meeting or to the next assembly that takes a share of what villagers "
        "gather or craft for the village or an office"
    )
    assert CIVIC_TEXT["propose_quota"] == (
        "put a law to a meeting or to the next assembly that limits how much of an item each "
        "villager takes from a store each day"
    )
    for kind in ("propose_tax", "propose_quota"):
        assert kind in intent_vocab.KIND_WORDS


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
@pytest.mark.parametrize(
    "data",
    [
        {"intent_tax_pcts": ()},
        {"intent_tax_pcts": (10, 5)},
        {"intent_tax_pcts": (5, 5)},
        {"intent_tax_pcts": (0, 5)},
        {"intent_quota_per_day": ()},
        {"intent_quota_per_day": (0, 2)},
        {"intent_quota_per_day": (5, 2)},
        {"intent_quota_per_day": (2, 2)},
    ],
)
def test_settings_validated(data: dict[str, Any]) -> None:
    """The offered pcts and per_day values are non-empty, ascending, unique and at least 1."""
    (name,) = data
    with pytest.raises(ValueError, match=name):
        AgentConfig(**data)


@pytest.mark.req("REQ-SOC-008", "REQ-AGT-013")
def test_tax_pcts_may_not_pass_the_engine_maximum() -> None:
    """A pct above engine.max_tax_pct is refused when the experiment loads; the defaults load."""
    c = default_agent_config()
    assert (c.intent_tax_pcts, c.intent_quota_per_day) == ((5, 10, 20), (2, 5, 10))
    assert c == AgentConfig()
    assert experiment_from_mapping(copy.deepcopy(MINIMAL), Path(".")) is not None
    data = {**copy.deepcopy(MINIMAL), "agents": {"intent_tax_pcts": [5, 60]}}
    with pytest.raises(ExperimentError, match=r"agents\.intent_tax_pcts"):
        experiment_from_mapping(data, Path("."))
    ok = {
        **copy.deepcopy(MINIMAL),
        "engine": {"max_tax_pct": 60},
        "agents": {"intent_tax_pcts": [5, 60]},
    }
    assert experiment_from_mapping(ok, Path(".")) is not None
