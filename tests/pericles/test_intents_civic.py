from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from pericles.agents import intents
from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.intents import (
    NONE_VALUE,
    Field,
    Intent,
    Menu,
    branch_schema,
    menu_for,
    menu_schema,
    parse_intent,
)
from pericles.agents.intents_civic import CIVIC_KINDS, TOPIC_OF
from pericles.agents.plan import ACTIONS, NO_OFFICE, TOPIC_NAMES, Catalog, catalog_for
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.laws import RULE_ACTIONS
from pericles.core.offices import Office, Seat
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

CONFIG = AgentConfig()
# distinct core limits, so a field cannot take one for another
CORE = default_config(
    proposal_text_max_chars=111,
    law_text_max_chars=122,
    office_name_max_chars=13,
    office_duties_max_chars=44,
    max_contract_period_days=4,
)
VIEW: Any = SimpleNamespace(ctx=SimpleNamespace(config=CORE))


@pytest.fixture(autouse=True)
def vocabulary_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the vocabulary, on a view holding only core's config: what the
    step planner can expand is tested with a whole world (test_intent_hazards)."""
    monkeypatch.setattr(intents, "_possible", lambda *args: (args[-1], None))
    monkeypatch.setattr(intents, "_with_call_refused", lambda view, villager, catalog: catalog)
    stocked = intents._stocked
    monkeypatch.setattr(intents, "_stocked", lambda catalog, view: stocked(catalog, None))
    monkeypatch.setattr(intents, "_sites", lambda view, villager: ())


HOURS = tuple(str(h) for h in range(1, 9))
QTY = tuple(str(q) for q in range(1, 11))


def catalog(targets: dict[str, tuple[str, ...]] | None = None, **kw: Any) -> Catalog:
    full: dict[str, tuple[str, ...]] = {a: () for a in ACTIONS}
    full |= targets or {}
    return Catalog(full, **kw)


def menu_of(cat: Catalog, *, config: AgentConfig = CONFIG, **kw: Any) -> Menu:
    ada = Villager("ada", "Ada", Coord(1, 1))
    return menu_for(VIEW, ada, cat, carry_on=False, config=config, **kw)


def fields_of(menu: Menu, kind: str) -> dict[str, Field]:
    option = menu.option(kind)
    assert option is not None, kind
    return {f.name: f for f in option.fields}


CIVIC = catalog(
    targets={
        "call_meeting": ("hall",),
        "attend": ("meeting-1",),
        "build": ("house", "hall"),
        "fine": ("bram",),
        "confiscate": ("bram",),
        "detain": ("bram",),
        "release": ("bram",),
        "spend_communal": ("bram", "site-1"),
    },
    items=("berries", "wood"),
    villagers=("bram", "cora"),
    victims=("ada", "bram", "cora"),
    laws=("law-1",),
    seats=("office-1",),
    contracts=("contract-1",),
    places=("barn", "hall"),
    offices=("office-1", "office-2"),
    candidates=("bram", "dora"),
    holders=("bram",),
    store_kinds=("storehouse",),
)


@pytest.mark.req("REQ-AGT-013")
def test_every_civic_kind_has_exactly_these_fields() -> None:
    """AC1: each civic kind's fields and values come from the catalog and core's constants."""
    menu = menu_of(CIVIC)
    got = {
        k: [(f.name, f.values, f.max_chars, f.many) for f in menu.option(k).fields]  # type: ignore[union-attr]
        for k in CIVIC_KINDS
    }
    where = ("meeting", "assembly")
    pen = ("fine", "confiscate")
    items = ("berries", "wood")
    proposal = ("text", None, 111, False)
    law_text = ("text", None, 122, False)
    pay_days = tuple(str(d) for d in range(1, 8))
    assert got == {
        "attend": [("meeting", ("meeting-1",), None, False)],
        "propose_resolution": [("where", where, None, False), proposal],
        "propose_law": [
            ("where", where, None, False),
            law_text,
            ("forbid", (*RULE_ACTIONS, NONE_VALUE), None, False),
            ("mode", ("by_villagers", "on_detection", "certain"), None, False),
            ("penalty", (*pen, NONE_VALUE), None, False),
            ("penalty_item", (*items, NONE_VALUE), None, False),
            ("penalty_qty", QTY, None, False),
            ("beneficiary", ("victim", "village"), None, False),
        ],
        "propose_tax": [
            ("where", where, None, False),
            law_text,
            ("source", ("gather", "craft"), None, False),
            ("item", (*items, NONE_VALUE), None, False),
            ("pct", ("5", "10", "20"), None, False),
            ("beneficiary", ("village", "office"), None, False),
            ("office", ("office-1", "office-2", NONE_VALUE), None, False),
        ],
        "propose_quota": [
            ("where", where, None, False),
            law_text,
            ("item", items, None, False),
            ("per_day", ("2", "5", "10"), None, False),
            ("store", ("storehouse", NONE_VALUE), None, False),
            ("mode", ("by_villagers", "on_detection", "certain"), None, False),
            ("penalty", (*pen, NONE_VALUE), None, False),
            ("penalty_item", (*items, NONE_VALUE), None, False),
            ("penalty_qty", QTY, None, False),
            ("beneficiary", ("victim", "village"), None, False),
        ],
        "amend_law": [("where", where, None, False), ("law", ("law-1",), None, False), law_text],
        "repeal_law": [("where", where, None, False), ("law", ("law-1",), None, False)],
        "propose_office": [
            ("where", where, None, False),
            ("name", None, 13, False),
            ("duties", None, 44, False),
            ("seats", ("1", "2", "3"), None, False),
            ("pay_item", (*items, NONE_VALUE), None, False),
            ("pay_qty", QTY, None, False),
            ("pay_every_days", pay_days, None, False),
            ("permissions", ("fine", "confiscate", "detain", "spend_communal"), None, True),
            ("spend_item", (*items, NONE_VALUE), None, False),
        ],
        "elect": [
            ("where", where, None, False),
            ("office", ("office-1", "office-2"), None, False),
            ("person", ("bram", "dora"), None, False),
            ("replaces", ("bram", NONE_VALUE), None, False),
        ],
        "propose_project": [
            ("where", where, None, False),
            ("building", ("house", "hall"), None, False),
            proposal,
        ],
        "propose_sanction": [
            ("where", where, None, False),
            ("person", ("bram", "cora"), None, False),
            ("act", ("took_from", "broke_promise", "broke_law", "other"), None, False),
            ("victim", ("ada", "bram", "cora", NONE_VALUE), None, False),
            ("law", ("law-1", NONE_VALUE), None, False),
            ("penalty", pen, None, False),
            ("penalty_item", items, None, False),
            ("penalty_qty", QTY, None, False),
            ("beneficiary", ("victim", "village"), None, False),
        ],
        "propose_contract": [
            ("where", where, None, False),
            ("give_item", (*items, NONE_VALUE), None, False),
            ("give_qty", QTY, None, False),
            ("get_item", (*items, NONE_VALUE), None, False),
            ("get_qty", QTY, None, False),
            ("every_days", ("1", "2", "3", "4"), None, False),
        ],
        "fine": [
            ("person", ("bram",), None, False),
            ("item", items, None, False),
            ("qty", QTY, None, False),
        ],
        "confiscate": [
            ("person", ("bram",), None, False),
            ("item", items, None, False),
            ("qty", QTY, None, False),
        ],
        "detain": [
            ("person", ("bram",), None, False),
            ("place", ("barn", "hall"), None, False),
            ("hours", HOURS, None, False),
        ],
        "release": [("person", ("bram",), None, False)],
        "spend_communal": [
            ("target", ("bram", "site-1"), None, False),
            ("item", items, None, False),
            ("qty", QTY, None, False),
        ],
        "resign": [("office", ("office-1",), None, False)],
        "terminate_contract": [("contract", ("contract-1",), None, False)],
    }


@pytest.mark.req("REQ-AGT-013")
def test_civic_kinds_come_after_the_social_kinds_in_order() -> None:
    """AC1: the menu lists the civic kinds last, in the brief's order."""
    names = [o.kind for o in menu_of(CIVIC).options]
    assert names[-len(CIVIC_KINDS) :] == list(CIVIC_KINDS)
    assert CIVIC_KINDS[:3] == ("attend", "propose_resolution", "propose_law")


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize("kind", ["fine", "confiscate", "detain", "release", "spend_communal"])
def test_office_powers_only_with_permission(kind: str) -> None:
    """AC1: an office power is on the menu only while the villager holds the permission."""
    assert kind in [o.kind for o in menu_of(CIVIC).options]
    held = catalog(
        {**CIVIC.targets},
        unavailable={kind: NO_OFFICE},
        items=CIVIC.items,
        places=CIVIC.places,
    )
    menu = menu_of(held)
    assert kind not in [o.kind for o in menu.options]
    assert menu.unavailable[kind] == f"{kind} is not possible now: {NO_OFFICE}"


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize("kind", ["resign", "terminate_contract"])
def test_resign_and_terminate_follow_their_actions(kind: str) -> None:
    """AC1: resign needs a seat and terminate_contract a contract; the reason is the catalog's."""
    cat = catalog(unavailable={kind: "you hold nothing"})
    assert menu_of(cat).unavailable[kind] == f"{kind} is not possible now: you hold nothing"


@pytest.mark.req("REQ-AGT-013")
def test_where_assembly_only_when_enabled() -> None:
    """AC1: assembly is a venue only when propose_topic is possible; meeting only with a hall."""
    both = fields_of(menu_of(CIVIC), "propose_resolution")["where"]
    assert both.values == ("meeting", "assembly")
    no_assembly = catalog(
        {**CIVIC.targets}, unavailable={"propose_topic": "there is no village assembly"}
    )
    assert fields_of(menu_of(no_assembly), "propose_resolution")["where"].values == ("meeting",)
    no_hall = catalog({**CIVIC.targets, "call_meeting": ()})
    assert fields_of(menu_of(no_hall), "propose_resolution")["where"].values == ("assembly",)


@pytest.mark.req("REQ-AGT-013")
def test_kind_with_no_venue_is_left_out_with_the_reason() -> None:
    """AC1: with neither a hall nor an assembly the venue kinds are unavailable."""
    cat = catalog(
        unavailable={
            "call_meeting": "there is no town hall yet",
            "propose_topic": "there is no village assembly",
        },
        villagers=("bram",),
        laws=("law-1",),
    )
    menu = menu_of(cat)
    for kind in CIVIC_KINDS:
        if TOPIC_OF.get(kind):
            assert menu.option(kind) is None
            assert (
                menu.unavailable[kind] == f"{kind} is not possible now: there is no town hall yet"
            )


@pytest.mark.req("REQ-AGT-013")
def test_a_topic_the_template_lacks_is_left_out() -> None:
    """AC1: a catalog of plan.v6 (laws and sanctions only) offers no office or contract kind."""
    cat = CIVIC.for_template("plan.v6")
    got = [o.kind for o in menu_of(cat).options]
    assert "propose_law" in got and "propose_sanction" in got
    assert "propose_office" not in got and "propose_contract" not in got
    assert "propose_resolution" not in got
    assert fields_of(menu_of(cat), "propose_law")["where"].values == ("meeting",)  # no assembly


@pytest.mark.req("REQ-AGT-013")
def test_no_known_law_leaves_out_amend_and_repeal_and_broke_law() -> None:
    """AC1: amend_law and repeal_law need a known law; a sanction then lacks broke_law."""
    cat = catalog({**CIVIC.targets}, villagers=("bram",), victims=("bram",), items=("wood",))
    menu = menu_of(cat)
    got = [o.kind for o in menu.options]
    assert "amend_law" not in got and "repeal_law" not in got
    acts = fields_of(menu, "propose_sanction")["act"].values or ()
    assert "broke_law" not in acts


@pytest.mark.req("REQ-AGT-013")
def test_propose_office_fields_are_flat() -> None:
    """AC2: no field of any civic branch is an object, and an array holds plain strings."""
    menu = menu_of(CIVIC)
    for option in menu.options:
        if option.kind not in CIVIC_KINDS:
            continue
        schema = branch_schema(option, 64, config=CONFIG)
        for name, prop in schema["properties"].items():
            assert prop.get("type") != "object", (option.kind, name)
            assert prop.get("items", {}).get("type", "string") == "string", (option.kind, name)
    office = fields_of(menu, "propose_office")
    assert office["permissions"].many


@pytest.mark.req("REQ-AGT-013")
def test_every_topic_type_has_an_intention() -> None:
    """AC1: the civic kinds cover each of TOPIC_NAMES, and the menu offers each of them."""
    assert set(TOPIC_OF.values()) == set(TOPIC_NAMES)
    assert all(kind in CIVIC_KINDS for kind in TOPIC_OF)
    offered = {TOPIC_OF[o.kind] for o in menu_of(CIVIC).options if o.kind in TOPIC_OF}
    assert offered == set(TOPIC_NAMES)


@pytest.mark.req("REQ-AGT-013")
def test_no_steering_in_civic_options() -> None:
    """AC3: option texts and field values state facts and contain no steering phrase."""
    menu = menu_of(CIVIC)
    text = " ".join(o.text for o in menu.options if o.kind in CIVIC_KINDS).lower()
    for phrase in STEERING:
        assert phrase not in text
    assert text.count("allowed") == 0 and text.count("illegal") == 0
    assert text.count("should") == 0 and text.count("must") == 0


@pytest.mark.req("REQ-AGT-013")
def test_limits_follow_the_config() -> None:
    """AC1: seats, pay period, qty and hours come from the AgentConfig."""
    cfg = AgentConfig(
        intent_office_max_seats=2,
        intent_office_pay_max_days=3,
        intent_give_max_qty=4,
        intent_watch_max_hours=2.0,
    )
    menu = menu_of(CIVIC, config=cfg)
    office = fields_of(menu, "propose_office")
    assert office["seats"].values == ("1", "2")
    assert office["pay_every_days"].values == ("1", "2", "3")
    assert office["pay_qty"].values == ("1", "2", "3", "4")
    assert fields_of(menu, "detain")["hours"].values == ("1", "2")
    short = menu_of(CIVIC, config=AgentConfig(intent_watch_max_hours=0.5))
    assert fields_of(short, "detain")["hours"].values == ("1",)


@pytest.mark.req("REQ-AGT-013")
def test_text_and_period_limits_come_from_core_through_the_view() -> None:
    """AC1: a civic text is cut at core's cap for its topic, not at intent_text_max_chars."""
    cfg = AgentConfig(intent_text_max_chars=7)
    menu = menu_of(CIVIC, config=cfg)
    for kind, cap in (
        ("propose_resolution", 111),
        ("propose_project", 111),
        ("propose_law", 122),
        ("amend_law", 122),
    ):
        assert fields_of(menu, kind)["text"].max_chars == cap, kind
    office = fields_of(menu, "propose_office")
    assert (office["name"].max_chars, office["duties"].max_chars) == (13, 44)
    assert fields_of(menu, "propose_contract")["every_days"].values == ("1", "2", "3", "4")


@pytest.mark.req("REQ-AGT-013")
def test_without_a_view_there_is_no_core_config_and_no_civic_kind() -> None:
    """AC1: civic limits are core's, so a menu built with no view offers no civic kind."""
    ada = Villager("ada", "Ada", Coord(1, 1))
    menu = menu_for(None, ada, CIVIC, carry_on=False, config=CONFIG)  # type: ignore[arg-type]
    assert not [o for o in menu.options if o.kind in CIVIC_KINDS]


@pytest.mark.req("REQ-AGT-013")
def test_a_contract_needs_no_other_villager() -> None:
    """AC1: the party is the proposer, so propose_contract has no person and needs no one else."""
    alone = catalog({**CIVIC.targets}, items=("wood",))
    menu = menu_of(alone)
    option = menu.option("propose_contract")
    assert option is not None
    assert "person" not in [f.name for f in option.fields]


@pytest.mark.req("REQ-AGT-013")
def test_none_sentinel_is_last_and_survives_the_cap() -> None:
    """AC1: optional enums end in none, and a cap cuts real values only."""
    menu = menu_of(CIVIC, max_values=1)
    law = fields_of(menu, "propose_law")
    assert law["forbid"].values == (RULE_ACTIONS[0], NONE_VALUE)
    assert law["penalty_item"].values == ("berries", NONE_VALUE)
    assert fields_of(menu, "propose_sanction")["victim"].values == ("ada", NONE_VALUE)


@pytest.mark.req("REQ-AGT-013")
def test_parse_civic_intents() -> None:
    """AC2: a well-formed civic intention parses; an unknown permission or a string does not."""
    menu = menu_of(CIVIC)
    office = {
        "kind": "propose_office",
        "where": "assembly",
        "name": "Warden",
        "duties": "keep order",
        "seats": "2",
        "pay_item": NONE_VALUE,
        "pay_qty": "1",
        "pay_every_days": "1",
        "permissions": ["fine", "detain"],
        "spend_item": NONE_VALUE,
    }
    parsed = parse_intent(office, menu)
    assert isinstance(parsed, Intent) and parsed.fields["permissions"] == ["fine", "detain"]
    assert isinstance(parse_intent({**office, "permissions": ["rule"]}, menu), str)
    assert parse_intent({**office, "permissions": "fine"}, menu) == "permissions: must be a list"
    assert isinstance(parse_intent({**office, "seats": "4"}, menu), str)
    assert isinstance(parse_intent({**office, "where": "street"}, menu), str)
    schema = menu_schema(menu, 64, config=CONFIG)
    assert len(schema["oneOf"]) == len(menu.options)


@pytest.mark.req("REQ-AGT-013")
def test_elect_lists_the_offices_the_villager_knows(
    registry: Registry, make_world: Callable[..., WorldState]
) -> None:
    """AC1: catalog_for lists known offices in order, and the menu offers them to elect."""
    ada = Villager("ada", "Ada", Coord(1, 1), model="m")
    bram = Villager("bram", "Bram", Coord(3, 1), model="m")
    state = make_world(["." * 12] * 12, [ada, bram])
    state.buildings["t1"] = Building(
        "t1", "town_hall", Coord(8, 0), Ownership("communal"), complete=True
    )
    state.villagers["cora"] = Villager("cora", "Cora", Coord(5, 1), model=None)
    state.villagers["dan"] = Villager("dan", "Dan", Coord(6, 1), model="m", adult=False)
    state.offices["office-2"] = Office(
        "office-2", "Guard", "watch", holders=(Seat("bram", 0, None),)
    )
    state.offices["office-10"] = Office("office-10", "Cook", "cook")
    state.offices["office-3"] = Office("office-3", "Unknown", "unseen")
    state.office_knowledge["ada"] = ["office-10", "office-2"]
    ctx = Context.build(registry, default_config(town_hall_building="town_hall"))
    view = View(ctx, state, CONFIG, NodeIndex(state.nodes.values(), CONFIG.index_cell), {})
    cat = catalog_for(view, ada)
    assert cat.offices == ("office-2", "office-10")
    assert cat.holders == ("bram",)
    assert cat.candidates == ("ada", "bram")  # adults with a model: not the child, not cora
    menu = menu_for(view, ada, cat, carry_on=False, config=CONFIG)
    elect = menu.option("elect")
    assert elect is not None and elect.fields[1].values == ("office-2", "office-10")
