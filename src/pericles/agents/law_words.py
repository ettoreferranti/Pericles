"""What a law's rule says, in plain words, for the laws a villager knows and the laws put to a
meeting (REQ-SOC-005, REQ-SOC-007). Only a tax and a quota are described here: a forbidding
rule is told as each reader already tells it."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from pericles.agents.view import View
from pericles.core.laws import HOOKS

# a tax's source as the past tense a reader hears: "10% of berries gathered"
SOURCE_WORDS = {"gather": "gathered", "craft": "crafted"}
VILLAGE_STORE = "the village store"
ANY_STORE = "any store"
EVERYTHING = "everything"
_, TAX_HOOK, QUOTA_HOOK = HOOKS


def _store(scope: Mapping[str, Any] | None) -> str:
    """The stores a quota covers: one building kind, one tag, those the villager may not use."""
    if scope is None:
        return ANY_STORE
    if "building_type" in scope:
        return str(scope["building_type"])
    if "building_tag" in scope:
        return f"buildings tagged {scope['building_tag']}"
    return "stores the villager may not use"


def terms(rule: Mapping[str, Any] | None, office_name: Callable[[str], str]) -> str | None:
    """A tax or quota rule (as `Rule.to_dict` or a draft gives it) in words; None for no rule
    or a forbidding one. `office_name` names the office an office tax pays."""
    if rule is None:
        return None
    if rule["hook"] == TAX_HOOK:
        item = rule.get("item") or EVERYTHING
        office = rule.get("office")
        to = VILLAGE_STORE if office is None else office_name(str(office))
        where = rule.get("scope")
        in_store = "" if where is None else f" in {_store(where)}"
        return f"takes {rule['pct']}% of {item} {SOURCE_WORDS[rule['action']]}{in_store} for {to}"
    if rule["hook"] == QUOTA_HOOK:
        return f"at most {rule['per_day']} {rule['item']} a day from {_store(rule.get('scope'))}"
    return None


def office_name(view: View, office_id: str) -> str:
    """An office's name, or its id once it is gone."""
    office = view.state.offices.get(office_id)
    return office_id if office is None else office.name
