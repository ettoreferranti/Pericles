"""The intention vocabulary, the menu of what is possible now and its schema (REQ-AGT-013).

A villager picks one intention from the menu. Every value on the menu comes from the plan
`Catalog`, so the menu agrees with `check_plan`. Wording is neutral (REQ-AGT-010): each line
states what an act is, never whether it is allowed.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from pericles.agents.config import AgentConfig
from pericles.agents.expand import Unexpandable, expand, project_sites
from pericles.agents.intents_base import CARRY_ON as CARRY_ON
from pericles.agents.intents_base import NONE_VALUE as NONE_VALUE
from pericles.agents.intents_base import Field as Field
from pericles.agents.intents_base import Intent as Intent
from pericles.agents.intents_base import count_values, hour_values
from pericles.agents.intents_base import enum_field as _enum
from pericles.agents.intents_civic import (
    CIVIC_ACTIONS,
    CIVIC_KINDS,
    CIVIC_TEXT,
    VENUE_ACTIONS,
    civic_fields,
    topic_missing,
)
from pericles.agents.meeting_call import hall_to_call
from pericles.agents.plan import CLAIM_ACTS, Catalog, Plan
from pericles.agents.view import View
from pericles.core.state import Villager
from pericles.llm.config import LLMConfig

SELF_INTENTS = frozenset(
    {"eat", "sleep", "shelter", "go_home", "work", "build_my_house", "store", CARRY_ON}
)
# Fields whose first value asks least of the planner (one item, one hour): the menu's check
# that a kind can be done tries only it
LEAST_FIELDS = ("qty", "hours")
TEXT_PROBE = "?"  # the stand-in text the menu's check gives a free-text field
# the kinds of this module, in menu order
INTENT_KINDS: tuple[str, ...] = (
    "eat",
    "sleep",
    "shelter",
    "go_home",
    "work",
    "build_my_house",
    "work_on_project",
    "store",
    CARRY_ON,
    "talk",
    "give",
    "court",
    "take",
    "inspect",
    "guard",
    "patrol",
    "follow",
    "keep_watch",
    "intervene",
    "post",
    "accuse",
    *CIVIC_KINDS,
)
TEXT = {
    "eat": "eat food you carry or have in a store you may use",
    "sleep": "go home if you have one, and sleep until rested",
    "shelter": "take a bed in a house with room",
    "go_home": "walk home",
    "work": "do a job: gather an item from the land or craft a recipe",
    "build_my_house": "start or continue building your own house",
    "work_on_project": "bring materials to a village building site and work on it",
    "store": "put items you carry into a store you may use",
    CARRY_ON: "carry on with what you were doing",
    "talk": "walk up to a villager and talk about something",
    "give": "hand items over to a villager",
    "court": "ask a villager to become partners, or accept their proposal",
    "take": "take an item from a store you can see",
    "inspect": "go to one of your own stores and look at what it holds",
    "guard": "stand at a building and watch; you see acts from farther away",
    "patrol": "walk around a building and watch; you see acts from farther away",
    "follow": "stay close to a villager and watch",
    "keep_watch": "stay awake where you are and watch",
    "intervene": "walk up to a villager and stop what they are doing",
    "post": "pin a short notice on the town-square board",
    "accuse": "pin a notice on the town-square board saying a villager did something",
    **CIVIC_TEXT,
}
# The plan actions a kind expands to: it is possible if any is, and the first one's reason is
# given otherwise. Kinds not listed use their own name. `shelter` is the relief of being at home.
ACTIONS_OF = {
    "accuse": ("post",),
    "work": ("gather", "craft"),
    "shelter": ("go_home",),
    "build_my_house": ("build",),
    "work_on_project": ("build",),
    **CIVIC_ACTIONS,
}


@dataclass(frozen=True)
class Option:
    kind: str
    text: str
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Menu:
    options: tuple[Option, ...]
    unavailable: Mapping[str, str]  # kind -> why it is not possible now

    def option(self, kind: str) -> Option | None:
        return next((o for o in self.options if o.kind == kind), None)


def _fields_of(
    kind: str, catalog: Catalog, config: AgentConfig, view: View | None, villager: Villager
) -> tuple[Field, ...]:
    """The fields `kind` takes, each with its valid values from `catalog`. Give's items are
    the ones `villager` carries (a gift is of what one has); its quantities are not filtered.
    Take's stores are the visible ones holding an item (`_stocked`), its items what they
    hold; a store and an item it does not hold may still be paired, and the planner says so."""
    t = catalog.targets
    carried = tuple(i for i in catalog.items if villager.inventory.count(i) > 0)
    stocked = _stocked(catalog, view)
    held = {item for contents in stocked.values() for item in contents}
    hours = _enum("hours", hour_values(config))
    text = config.intent_text_max_chars
    qty = count_values(config.intent_give_max_qty)
    acts = tuple(a for a in CLAIM_ACTS if a != "broke_law" or catalog.laws)
    by_kind: dict[str, tuple[Field, ...]] = {
        "work": (_enum("job", (*t["gather"], *t["craft"])),),
        "work_on_project": (_enum("site", _sites(view, villager)),),
        "talk": (_enum("person", t["talk"]), Field("about", None, text)),
        "give": (_enum("person", t["give"]), _enum("item", carried), _enum("qty", qty)),
        "court": (_enum("person", t["court"]),),
        "take": (
            _enum("store", tuple(stocked)),
            _enum("item", tuple(i for i in catalog.items if i in held)),
        ),
        "inspect": (_enum("store", t["inspect"]),),
        "guard": (_enum("building", t["guard"]), hours),
        "patrol": (_enum("building", t["patrol"]), hours),
        "follow": (_enum("person", t["follow"]), hours),
        "keep_watch": (hours,),
        "intervene": (_enum("person", t["intervene"]),),
        "post": (Field("text", None, text),),
        "accuse": (
            _enum("person", catalog.villagers),
            _enum("act", acts),
            _enum("victim", (*catalog.victims, NONE_VALUE)),
            _enum("law", (*catalog.laws, NONE_VALUE)),
        ),
    }
    if view is not None and kind in CIVIC_KINDS:
        return civic_fields(kind, catalog, config, view.ctx.config)
    return by_kind.get(kind, ())


def _sites(view: View | None, villager: Villager) -> tuple[str, ...]:
    """The village sites `villager` may work on; without a view (the vocabulary's own tests)
    none is known."""
    return () if view is None else project_sites(view, villager)


def _stocked(catalog: Catalog, view: View | None) -> dict[str, frozenset[str]]:
    """The visible stores (`catalog.stores`, in order) that hold an item, with the items each
    holds, as the planner and executor count a store's contents (`View.held`). Without a view
    (the vocabulary's own tests) nothing is known of their contents: every store, every item."""
    if view is None:
        return {store: frozenset(catalog.items) for store in catalog.stores}
    buildings = view.state.buildings
    found = {}
    for store in catalog.stores:
        contents = frozenset(i for i, n in view.held(buildings[store]).items() if n > 0)
        if contents:
            found[store] = contents
    return found


def _capped(field: Field, limit: int) -> Field:
    """`field` with at most `limit` real values; the `none` sentinel is never cut."""
    if field.values is None or len(field.values) <= limit:
        return field
    real = [v for v in field.values if v != NONE_VALUE][:limit]
    return replace(field, values=tuple(real + [v for v in field.values if v == NONE_VALUE]))


def _expands(
    view: View,
    villager: Villager,
    kind: str,
    fields: Mapping[str, Any],
    catalog: Catalog,
    config: AgentConfig,
) -> Plan | Unexpandable:
    return expand(view, villager, Intent(kind=kind, fields=dict(fields)), catalog, config)


def _probes(field: Field) -> tuple[Any, ...]:
    """The values of `field` the menu tries: a free-text field one stand-in text, a list
    field each value alone, a `LEAST_FIELDS` field only its first (least) value."""
    if field.values is None:
        return (TEXT_PROBE,)
    if field.name in LEAST_FIELDS:
        return field.values[:1]
    return tuple([v] for v in field.values) if field.many else field.values


def _possible(
    view: View,
    villager: Villager,
    kind: str,
    catalog: Catalog,
    config: AgentConfig,
    fields: tuple[Field, ...],
) -> tuple[tuple[Field, ...] | None, str | None]:
    """`fields` as far as the step planner can expand `kind` now (None: leave it out), or
    why it cannot. The planner is the one judge, so the menu, the scorer and the plan
    cannot disagree.

    - A kind with no field must expand; else its reason is given.
    - A kind with one enum field keeps the values that expand.
    - Any other kind is listed only if one combination of its values expands (`_probes`).
      This check filters no value: `give` and `take` values are filtered before it, from
      what is carried and what visible stores hold (`_fields_of`); a pairing the planner
      cannot expand is left to it. The search stops at the first that does, and after
      `intent_menu_max_checks` tries, past which the kind is listed and left to the planner:
      the menu's cost per kind is bounded."""
    if not fields:
        found = _expands(view, villager, kind, {}, catalog, config)
        return fields, found.reason if isinstance(found, Unexpandable) else None
    field = fields[0]
    if len(fields) == 1 and field.values is not None and not field.many:
        kept = tuple(
            value
            for value in field.values
            if isinstance(
                _expands(view, villager, kind, {field.name: value}, catalog, config), Plan
            )
        )
        return (replace(field, values=kept),), None
    names = [f.name for f in fields]
    for tried, values in enumerate(itertools.product(*(_probes(f) for f in fields))):
        if tried >= config.intent_menu_max_checks:
            return fields, None
        found = _expands(
            view, villager, kind, dict(zip(names, values, strict=True)), catalog, config
        )
        if isinstance(found, Plan):
            return fields, None
    return None, None


def _with_call_refused(view: View, villager: Villager, catalog: Catalog) -> Catalog:
    """`catalog` with `call_meeting` unavailable, for the engine's reason, when no town hall
    would take `villager`'s call now (`meeting_call`): a meeting is then no venue."""
    meeting = VENUE_ACTIONS[0]
    halls = catalog.targets.get(meeting)
    if not halls:  # no town hall: the catalog already says why
        return catalog
    hall = hall_to_call(view, villager, halls)
    if not isinstance(hall, Unexpandable):
        return catalog
    return replace(catalog, unavailable={**catalog.unavailable, meeting: hall.reason})


def menu_for(
    view: View,
    villager: Villager,
    catalog: Catalog,
    *,
    carry_on: bool,
    config: AgentConfig,
    max_values: int = LLMConfig.max_enum_values,
) -> Menu:
    """What `villager` may choose now. Fields list only values in `catalog` that the step
    planner can expand (`_possible`); a kind with a required field that has none is left
    out, and a kind whose catalog action is unavailable, or that has no field and cannot be
    expanded, goes to `Menu.unavailable` with the reason. The menu reads only the catalog
    (built from `view` and `villager`), so it agrees with `check_plan`. A field lists at most
    `max_values` values, so the menu, its schema and the parser share one list. A meeting is
    a venue only while the engine would take the call now (`_with_call_refused`)."""
    if max_values < 1:
        raise ValueError("max_values must be at least 1")
    if view is not None:
        catalog = _with_call_refused(view, villager, catalog)
    options: list[Option] = []
    unavailable: dict[str, str] = {}
    for kind in INTENT_KINDS:
        if kind == CARRY_ON:
            if carry_on:
                options.append(Option(kind, f"{kind}: {TEXT[kind]}", ()))
            continue
        actions = ACTIONS_OF.get(kind, (kind,))
        reasons = [catalog.unavailable[a] for a in actions if a in catalog.unavailable]
        reason = reasons[0] if len(reasons) == len(actions) else None
        if reason is not None:
            unavailable[kind] = f"{kind} is not possible now: {reason}"
            continue
        if topic_missing(kind, catalog) or (kind in CIVIC_KINDS and view is None):
            continue  # a civic limit is core's, and without a view there is no core config
        fields = _fields_of(kind, catalog, config, view, villager)
        if view is not None:  # without a view (the vocabulary's own tests) nothing expands
            possible, reason = _possible(view, villager, kind, catalog, config, fields)
            if reason is not None:
                unavailable[kind] = f"{kind} is not possible now: {reason}"
                continue
            if possible is None:
                continue  # no combination of its values can be done now
            fields = possible
        fields = tuple(_capped(f, max_values) for f in fields)
        needs_build = kind == "build_my_house" and not catalog.targets["build"]
        if not needs_build and all(f.values is None or f.values for f in fields):
            options.append(Option(kind, f"{kind}: {TEXT[kind]}", fields))
    return Menu(tuple(options), unavailable)


def _field_schema(field: Field, max_enum: int) -> dict[str, Any]:
    if field.values is None:
        return {"type": "string", "maxLength": field.max_chars}
    if len(field.values) > max_enum:  # too long to list: plain text, the parser still checks it
        return {"type": "array", "items": {"type": "string"}} if field.many else {"type": "string"}
    item = {"type": "string", "enum": list(field.values)}
    return {"type": "array", "items": item} if field.many else item


def branch_schema(option: Option, max_enum: int, *, config: AgentConfig) -> dict[str, Any]:
    """The schema of one option: its kind, exactly its fields and a reason, all required."""
    props: dict[str, Any] = {"kind": {"const": option.kind}}
    props |= {f.name: _field_schema(f, max_enum) for f in option.fields}
    props["reason"] = {"type": "string", "maxLength": config.intent_reason_max_chars}
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def menu_schema(menu: Menu, max_enum: int, *, config: AgentConfig) -> dict[str, Any]:
    """A tagged union with one branch per option (`SHAPE = "one_call"`)."""
    return {"oneOf": [branch_schema(o, max_enum, config=config) for o in menu.options]}


def kind_schema(menu: Menu) -> dict[str, Any]:
    """The schema of the first call of `SHAPE = "two_call"`: which kind."""
    kinds = [o.kind for o in menu.options]
    return {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": kinds}},
        "required": ["kind"],
        "additionalProperties": False,
    }


def _value_problem(field: Field, value: Any) -> tuple[Any, str | None]:
    """`value` as the field's value, or why it is not one."""
    if field.values is None:
        if not isinstance(value, str):
            return None, f"{field.name}: must be text"
        return value[: field.max_chars], None
    if field.many:
        if not isinstance(value, list):
            return None, f"{field.name}: must be a list"
        for item in value:
            if item not in field.values:
                return None, f"{field.name}: {item!r} is not one of {', '.join(field.values)}"
        return list(value), None
    if value not in field.values:
        return None, f"{field.name}: {value!r} is not one of {', '.join(field.values)}"
    return value, None


def parse_intent(data: Mapping[str, Any], menu: Menu) -> Intent | str:
    """The intention `data` names, or why it is not on `menu`."""
    kind = data.get("kind")
    option = menu.option(kind) if isinstance(kind, str) else None
    if option is None:
        if isinstance(kind, str) and kind in menu.unavailable:
            return menu.unavailable[kind]
        return f"kind: {kind!r} is not one of {', '.join(o.kind for o in menu.options)}"
    names = {f.name for f in option.fields}
    for key in data:
        if key not in {"kind", "reason", *names}:
            return f"{key}: {option.kind} does not take {key}"
    values: dict[str, Any] = {}
    for field in option.fields:
        if field.name not in data:
            return f"{field.name}: {option.kind} needs {field.name}"
        value, problem = _value_problem(field, data[field.name])
        if problem is not None:
            return problem
        values[field.name] = value
    reason = data.get("reason", "")
    if not isinstance(reason, str):
        return "reason: must be text"
    return Intent(kind=option.kind, fields=values, reason=reason)
