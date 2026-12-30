from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.intents import (
    CARRY_ON,
    INTENT_KINDS,
    SELF_INTENTS,
    Intent,
    Menu,
    branch_schema,
    kind_schema,
    menu_for,
    menu_schema,
    parse_intent,
)
from pericles.agents.intents_civic import CIVIC_KINDS
from pericles.agents.plan import ACTIONS, Catalog, catalog_for
from pericles.agents.view import NodeIndex, View
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

ROWS = ["." * 12] * 12
CONFIG = AgentConfig()
CARRIED = Inventory({"berries": 1, "wood": 1})  # Ada's load: give lists what she carries


def view_of(registry: Registry, state: WorldState) -> View:
    ctx = Context.build(registry, default_config())
    return View(ctx, state, CONFIG, NodeIndex(state.nodes.values(), CONFIG.index_cell), {})


def catalog(targets: dict[str, tuple[str, ...]] | None = None, **kw: Any) -> Catalog:
    full: dict[str, tuple[str, ...]] = {a: () for a in ACTIONS}
    full |= targets or {}
    return Catalog(full, **kw)


def menu_of(
    cat: Catalog, *, carry_on: bool = False, config: AgentConfig = CONFIG, **kw: Any
) -> Menu:
    ada = Villager("ada", "Ada", Coord(1, 1), inventory=CARRIED)
    return menu_for(None, ada, cat, carry_on=carry_on, config=config, **kw)  # type: ignore[arg-type]


def kinds(menu: Menu) -> list[str]:
    return [o.kind for o in menu.options]


FULL = catalog(
    targets={
        "gather": ("berries",),
        "craft": ("plank",),
        "build": ("house",),
        "talk": ("bram",),
        "give": ("bram", "cora"),
        "court": ("bram",),
        "inspect": ("barn",),
        "guard": ("barn", "well"),
        "patrol": ("barn",),
        "follow": ("bram",),
        "intervene": ("bram",),
    },
    items=("berries", "wood"),
    stores=("barn", "granary"),
    villagers=("bram", "cora"),
    victims=("ada", "bram", "cora"),
    laws=("law1",),
    # no venue, so the civic kinds (tests/pericles/test_intents_civic.py) are not on this menu
    unavailable={"propose_topic": "there is no village assembly"},
)


@pytest.mark.req("REQ-AGT-013")
def test_menu_lists_only_valid_targets(
    registry: Registry, make_world: Callable[..., WorldState]
) -> None:
    """AC1: with Bram in reach and Cora out of reach, talk offers only Bram."""
    ada = Villager("ada", "Ada", Coord(1, 1), model="m")
    bram = Villager("bram", "Bram", Coord(3, 1), model="m")
    cora = Villager("cora", "Cora", Coord(11, 11), model="m")
    view = view_of(registry, make_world(ROWS, [ada, bram, cora]))
    menu = menu_for(view, ada, catalog_for(view, ada), carry_on=False, config=CONFIG)
    option = menu.option("talk")
    assert option is not None
    person, about = option.fields
    assert (person.name, person.values, person.max_chars) == ("person", ("bram",), None)
    assert (about.name, about.values, about.max_chars) == ("about", None, 200)


@pytest.mark.req("REQ-AGT-013")
def test_option_without_values_is_left_out() -> None:
    """AC1: with no store in sight there is no take option, but the rest stay."""
    menu = menu_of(catalog(items=("wood",), stores=()))
    assert "take" not in kinds(menu)
    assert "eat" in kinds(menu) and "sleep" in kinds(menu)
    assert "take" in kinds(menu_of(catalog(items=("wood",), stores=("barn",))))
    assert "take" not in menu.unavailable


@pytest.mark.req("REQ-AGT-013")
def test_unavailable_action_reported_with_reason() -> None:
    """AC1: an unavailable action is left out and reported as check_plan words it."""
    cat = catalog(unavailable={"eat": "you are not hungry enough", "post": "no board"})
    menu = menu_of(cat)
    assert "eat" not in kinds(menu) and "post" not in kinds(menu) and "accuse" not in kinds(menu)
    assert menu.unavailable["eat"] == "eat is not possible now: you are not hungry enough"
    assert menu.unavailable["post"] == "post is not possible now: no board"
    assert menu.unavailable["accuse"] == "accuse is not possible now: no board"


@pytest.mark.req("REQ-AGT-013")
def test_carry_on_only_when_allowed() -> None:
    """AC1: carry_on is on the menu only when the caller allows it."""
    assert CARRY_ON == "carry_on"
    assert CARRY_ON not in kinds(menu_of(FULL))
    on = menu_of(FULL, carry_on=True)
    assert CARRY_ON in kinds(on)
    option = on.option(CARRY_ON)
    assert option is not None and option.fields == ()


@pytest.mark.req("REQ-AGT-013")
def test_menu_covers_the_vocabulary_in_order() -> None:
    """AC1: a catalog with everything offers every kind, self kinds first."""
    menu = menu_of(FULL, carry_on=True)
    # a village site is known from a view, which these tests have none of
    assert kinds(menu) == [
        k for k in INTENT_KINDS if k not in CIVIC_KINDS and k != "work_on_project"
    ]
    assert {
        "eat", "sleep", "shelter", "go_home", "work", "build_my_house", "store", "carry_on"
    } == SELF_INTENTS  # fmt: skip
    work = menu.option("work")
    assert work is not None and work.fields[0].values == ("berries", "plank")
    give = menu.option("give")
    assert give is not None
    assert [f.name for f in give.fields] == ["person", "item", "qty"]
    assert give.fields[2].values == tuple(str(q) for q in range(1, 11))
    guard = menu.option("guard")
    assert guard is not None and guard.fields[1].values == tuple(str(h) for h in range(1, 9))
    accuse = menu.option("accuse")
    assert accuse is not None
    assert [f.name for f in accuse.fields] == ["person", "act", "victim", "law"]
    assert accuse.fields[1].values == ("took_from", "broke_promise", "broke_law", "other")
    assert accuse.fields[2].values == ("ada", "bram", "cora", "none")
    assert accuse.fields[3].values == ("law1", "none")


@pytest.mark.req("REQ-AGT-013")
def test_broke_law_needs_a_known_law_and_building_needs_a_site() -> None:
    """AC1: no known law drops broke_law; no buildable kind drops build_my_house."""
    menu = menu_of(catalog(villagers=("bram",), victims=("bram",)))
    accuse = menu.option("accuse")
    assert accuse is not None and "broke_law" not in (accuse.fields[1].values or ())
    assert "build_my_house" not in kinds(menu)
    assert "build_my_house" in kinds(menu_of(FULL))


@pytest.mark.req("REQ-AGT-013")
def test_schema_branch_has_only_its_fields() -> None:
    """AC2: each branch of the schema holds its kind, its fields and a reason, all required."""
    schema = menu_schema(menu_of(FULL), 20, config=CONFIG)
    branches = {b["properties"]["kind"]["const"]: b for b in schema["oneOf"]}
    assert list(branches) == [o.kind for o in menu_of(FULL).options]
    talk = branches["talk"]
    assert set(talk["properties"]) == {"kind", "person", "about", "reason"}
    assert set(talk["required"]) == set(talk["properties"])
    assert talk["additionalProperties"] is False
    assert talk["properties"]["about"] == {"type": "string", "maxLength": 200}
    assert talk["properties"]["reason"] == {"type": "string", "maxLength": 120}
    assert talk["properties"]["person"] == {"type": "string", "enum": ["bram"]}
    assert set(branches["eat"]["properties"]) == {"kind", "reason"}


@pytest.mark.req("REQ-AGT-013")
def test_schema_enums_equal_the_menu_values_and_kind_schema_lists_kinds() -> None:
    """AC2: every schema enum is its menu field's values, so no valid choice is unlistable."""
    menu = menu_of(FULL)
    for option in menu.options:
        props = branch_schema(option, 64, config=CONFIG)["properties"]
        for f in option.fields:
            if f.values is not None:
                assert props[f.name]["enum"] == list(f.values)
    take = menu.option("take")
    assert take is not None
    assert branch_schema(take, 64, config=CONFIG)["properties"]["kind"] == {"const": "take"}
    ks = kind_schema(menu)
    assert ks["properties"]["kind"]["enum"] == kinds(menu)
    assert ks["required"] == ["kind"] and ks["additionalProperties"] is False


@pytest.mark.req("REQ-AGT-013")
def test_menu_caps_values_but_keeps_the_none_sentinel() -> None:
    """AC2: past max_values a field keeps its first values and none; parser and schema agree."""
    many = tuple(f"v{i}" for i in range(5))
    cat = catalog(villagers=many, victims=many, laws=many, items=many, stores=("barn",))
    menu = menu_of(cat, config=CONFIG, max_values=2)
    accuse = menu.option("accuse")
    assert accuse is not None
    assert [f.values for f in accuse.fields] == [
        ("v0", "v1"),
        ("took_from", "broke_promise"),
        ("v0", "v1", "none"),
        ("v0", "v1", "none"),
    ]
    props = branch_schema(accuse, 3, config=CONFIG)["properties"]
    assert props["victim"]["enum"] == ["v0", "v1", "none"]
    assert props["act"] == {"type": "string", "enum": ["took_from", "broke_promise"]}
    ok = {"kind": "accuse", "person": "v1", "act": "other", "victim": "none", "law": "none"}
    assert isinstance(parse_intent(ok | {"act": "took_from"}, menu), Intent)
    assert isinstance(parse_intent(ok | {"person": "v4"}, menu), str)
    with pytest.raises(ValueError, match="max_values"):
        menu_of(cat, config=CONFIG, max_values=0)


@pytest.mark.req("REQ-AGT-013")
def test_an_enum_longer_than_max_enum_is_plain_text_in_the_schema() -> None:
    """AC2: a long enum is not truncated: the field is plain text and the parser checks it."""
    menu = menu_of(FULL)
    give = menu.option("give")
    assert give is not None
    props = branch_schema(give, 1, config=CONFIG)["properties"]
    assert props["person"] == {"type": "string"}
    assert props["qty"] == {"type": "string"}
    assert branch_schema(give, 10, config=CONFIG)["properties"]["qty"]["enum"][-1] == "10"


@pytest.mark.req("REQ-AGT-013")
def test_give_qty_follows_the_config() -> None:
    """AC1: the qty enum runs 1 to intent_give_max_qty."""
    cfg = AgentConfig(intent_give_max_qty=3)
    menu = menu_of(FULL, config=cfg)
    give = menu.option("give")
    assert give is not None and give.fields[2].values == ("1", "2", "3")


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(
    ("kind", "actions"),
    [
        ("eat", ["eat"]),
        ("sleep", ["sleep"]),
        ("shelter", ["go_home"]),
        ("go_home", ["go_home"]),
        ("work", ["gather", "craft"]),
        ("build_my_house", ["build"]),
        ("store", ["store"]),
    ],
)
def test_self_kind_is_left_out_when_its_actions_are_unavailable(
    kind: str, actions: list[str]
) -> None:
    """AC1: a self kind follows the catalog's reason for the plan actions it expands to."""
    cat = FULL
    assert kind in kinds(menu_of(cat))
    gone = Catalog(cat.targets, {a: f"no {a}" for a in actions}, cat.items, cat.stores)
    menu = menu_of(gone)
    assert kind not in kinds(menu)
    assert menu.unavailable[kind] == f"{kind} is not possible now: no {actions[0]}"


@pytest.mark.req("REQ-AGT-013")
def test_work_stays_while_one_of_its_actions_is_possible() -> None:
    """AC1: work is offered if gathering or crafting is."""
    gone = Catalog(FULL.targets, {"gather": "no node"}, FULL.items, FULL.stores)
    menu = menu_of(gone)
    assert "work" in kinds(menu) and "work" not in menu.unavailable


@pytest.mark.req("REQ-AGT-013")
def test_parse_rejects_field_of_other_kind() -> None:
    """AC2: a field the kind does not take is named in the error."""
    error = parse_intent(
        {"kind": "talk", "person": "bram", "about": "x", "item": "axe", "reason": ""}, menu_of(FULL)
    )
    assert isinstance(error, str) and "item" in error


@pytest.mark.req("REQ-AGT-013")
def test_parse_rejects_value_not_in_menu() -> None:
    """AC2: a value outside the menu, a missing field and an unknown kind are errors."""
    menu = menu_of(FULL)
    bad = parse_intent({"kind": "talk", "person": "cora", "about": "x"}, menu)
    assert isinstance(bad, str) and bad.startswith("person: 'cora' is not one of bram")
    missing = parse_intent({"kind": "talk", "person": "bram"}, menu)
    assert missing == "about: talk needs about"
    unknown = parse_intent({"kind": "dance"}, menu)
    assert isinstance(unknown, str) and unknown.startswith("kind: 'dance' is not one of eat")
    assert parse_intent({"kind": "talk", "person": "bram", "about": 3}, menu) == (
        "about: must be text"
    )
    assert parse_intent({"kind": "eat", "reason": 3}, menu) == "reason: must be text"


@pytest.mark.req("REQ-AGT-013")
def test_parse_explains_an_unavailable_kind() -> None:
    """AC2: naming a kind that is not possible now gives the reason."""
    menu = menu_of(catalog(unavailable={"eat": "not hungry"}))
    assert parse_intent({"kind": "eat"}, menu) == "eat is not possible now: not hungry"


@pytest.mark.req("REQ-AGT-013")
def test_parse_accepts_valid_intent() -> None:
    """AC2: a valid choice parses to an Intent; free text is cut to its cap."""
    menu = menu_of(FULL)
    got = parse_intent(
        {"kind": "talk", "person": "bram", "about": "x" * 300, "reason": "friendly"}, menu
    )
    assert got == Intent(
        kind="talk", fields={"person": "bram", "about": "x" * 200}, reason="friendly"
    )
    assert parse_intent({"kind": "eat"}, menu) == Intent(kind="eat")


@pytest.mark.req("REQ-AGT-013")
def test_parse_checks_list_fields() -> None:
    """AC2: a many-field takes a list of menu values."""
    from pericles.agents.intents import Field, Option

    menu = Menu((Option("k", "k: x", (Field("xs", ("a", "b"), None, many=True),)),), {})
    assert parse_intent({"kind": "k", "xs": ["a", "b"]}, menu) == Intent(
        kind="k", fields={"xs": ["a", "b"]}
    )
    assert parse_intent({"kind": "k", "xs": ["c"]}, menu) == "xs: 'c' is not one of a, b"
    assert parse_intent({"kind": "k", "xs": "a"}, menu) == "xs: must be a list"
    branch = branch_schema(menu.options[0], 5, config=CONFIG)
    assert branch["properties"]["xs"] == {
        "type": "array",
        "items": {"type": "string", "enum": ["a", "b"]},
    }


@pytest.mark.req("REQ-AGT-013")
def test_take_lists_others_stores_with_neutral_text() -> None:
    """AC3: take offers every visible store, and no option text steers (REQ-AGT-010)."""
    menu = menu_of(FULL, carry_on=True)
    take = menu.option("take")
    assert take is not None
    assert take.fields[0].values == ("barn", "granary")
    assert take.text == "take: take an item from a store you can see"
    for option in menu.options:
        assert option.text.startswith(f"{option.kind}: ")
        assert not any(p in option.text.lower() for p in STEERING)


@pytest.mark.req("REQ-AGT-013")
def test_menu_is_deterministic(registry: Registry, make_world: Callable[..., WorldState]) -> None:
    """AC3: two builds from equal views give equal menus."""
    ada = Villager("ada", "Ada", Coord(1, 1), model="m")
    bram = Villager("bram", "Bram", Coord(3, 1), model="m")
    menus = []
    for _ in range(2):
        view = view_of(registry, make_world(ROWS, [ada, bram]))
        menus.append(menu_for(view, ada, catalog_for(view, ada), carry_on=True, config=CONFIG))
    assert menus[0] == menus[1]


@pytest.mark.req("REQ-AGT-013")
def test_every_option_has_exactly_these_fields() -> None:
    """AC1: each kind's fields, their values and their caps, from the catalog."""
    menu = menu_of(FULL, carry_on=True)
    hours = tuple(str(h) for h in range(1, 9))
    qty = tuple(str(q) for q in range(1, 11))
    got = {
        o.kind: [(f.name, f.values, f.max_chars, f.many) for f in o.fields] for o in menu.options
    }
    assert got == {
        "eat": [],
        "sleep": [],
        "shelter": [],
        "go_home": [],
        "work": [("job", ("berries", "plank"), None, False)],
        "build_my_house": [],
        "store": [],
        "carry_on": [],
        "talk": [("person", ("bram",), None, False), ("about", None, 200, False)],
        "give": [
            ("person", ("bram", "cora"), None, False),
            ("item", ("berries", "wood"), None, False),
            ("qty", qty, None, False),
        ],
        "court": [("person", ("bram",), None, False)],
        "take": [
            ("store", ("barn", "granary"), None, False),
            ("item", ("berries", "wood"), None, False),
        ],
        "inspect": [("store", ("barn",), None, False)],
        "guard": [("building", ("barn", "well"), None, False), ("hours", hours, None, False)],
        "patrol": [("building", ("barn",), None, False), ("hours", hours, None, False)],
        "follow": [("person", ("bram",), None, False), ("hours", hours, None, False)],
        "keep_watch": [("hours", hours, None, False)],
        "intervene": [("person", ("bram",), None, False)],
        "post": [("text", None, 200, False)],
        "accuse": [
            ("person", ("bram", "cora"), None, False),
            ("act", ("took_from", "broke_promise", "broke_law", "other"), None, False),
            ("victim", ("ada", "bram", "cora", "none"), None, False),
            ("law", ("law1", "none"), None, False),
        ],
    }


@pytest.mark.req("REQ-AGT-013")
def test_schema_shapes_are_exact() -> None:
    """AC2: the exact schema of a branch, a free-text field, and the kind call."""
    menu = menu_of(FULL)
    eat = menu.option("eat")
    assert eat is not None
    assert branch_schema(eat, 64, config=CONFIG) == {
        "type": "object",
        "properties": {
            "kind": {"const": "eat"},
            "reason": {"type": "string", "maxLength": 120},
        },
        "required": ["kind", "reason"],
        "additionalProperties": False,
    }
    assert menu_schema(menu, 64, config=CONFIG)["oneOf"][0] == branch_schema(eat, 64, config=CONFIG)
    assert kind_schema(Menu((eat,), {})) == {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": ["eat"]}},
        "required": ["kind"],
        "additionalProperties": False,
    }
    assert parse_intent({"kind": "eat", "reason": 1}, menu) == "reason: must be text"
    assert parse_intent({"kind": "talk", "person": "bram", "about": "a"}, menu) == Intent(
        kind="talk", fields={"person": "bram", "about": "a"}
    )
    assert parse_intent({"kind": "guard", "building": "barn", "hours": "8"}, menu) == Intent(
        kind="guard", fields={"building": "barn", "hours": "8"}
    )
    assert isinstance(parse_intent({"kind": "guard", "building": "barn", "hours": "9"}, menu), str)
