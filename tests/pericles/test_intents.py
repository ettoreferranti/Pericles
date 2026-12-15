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
from pericles.agents.plan import ACTIONS, Catalog, catalog_for
from pericles.agents.view import NodeIndex, View
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

ROWS = ["." * 12] * 12
CONFIG = AgentConfig()


def view_of(registry: Registry, state: WorldState) -> View:
    ctx = Context.build(registry, default_config())
    return View(ctx, state, CONFIG, NodeIndex(state.nodes.values(), CONFIG.index_cell), {})


def catalog(targets: dict[str, tuple[str, ...]] | None = None, **kw: Any) -> Catalog:
    full: dict[str, tuple[str, ...]] = {a: () for a in ACTIONS}
    full |= targets or {}
    return Catalog(full, **kw)


def menu_of(cat: Catalog, *, carry_on: bool = False) -> Menu:
    ada = Villager("ada", "Ada", Coord(1, 1))
    return menu_for(None, ada, cat, carry_on=carry_on, config=CONFIG)  # type: ignore[arg-type]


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
    assert kinds(menu) == list(INTENT_KINDS)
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
def test_schema_enums_are_capped_and_kind_schema_lists_kinds() -> None:
    """AC2: max_enum cuts an enum; kind_schema is the first call of the two-call shape."""
    menu = menu_of(FULL)
    take = menu.option("take")
    assert take is not None
    branch = branch_schema(take, 1, config=CONFIG)
    assert branch["properties"]["item"]["enum"] == ["berries"]
    assert branch["properties"]["kind"] == {"const": "take"}
    ks = kind_schema(menu)
    assert ks["properties"]["kind"]["enum"] == kinds(menu)
    assert ks["required"] == ["kind"] and ks["additionalProperties"] is False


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
