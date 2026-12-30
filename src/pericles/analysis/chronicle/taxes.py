"""Story lines of tax and quota laws and the daily tax line (M3f) (REQ-SOC-008, ADR-0022)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from pericles.analysis.chronicle.common import StoryLine, _Ctx, _int, _text
from pericles.core.events import Event

PAST: Mapping[str, str] = {"gather": "gathered", "craft": "crafted"}
GERUND: Mapping[str, str] = {"gather": "gathering", "craft": "crafting"}
VILLAGE_STORE = "the village storehouse"
OFFICE = "office"


def _store(scope: object) -> str:
    """The stores a quota covers, as words ("" for every store)."""
    if not isinstance(scope, Mapping):
        return ""
    if _text(scope, "building_type"):
        return f" from {_text(scope, 'building_type')}"
    if _text(scope, "building_tag"):
        return f" from buildings tagged {_text(scope, 'building_tag')}"
    return " from stores the villager may not use"


def _terms(rule: Mapping[str, Any], names: Mapping[str, str]) -> str | None:
    """A tax or quota rule in plain words; None for any other rule. `names` maps an office id
    to its name, where one is known."""
    hook, item = _text(rule, "hook"), _text(rule, "item")
    if hook == "quota":
        taken = f"{_int(rule, 'per_day')} {item} taken a day{_store(rule.get('scope'))}"
        return f"sets a quota: no more than {taken}."
    if hook != "tax":
        return None
    action = _text(rule, "action")
    past = PAST.get(action, action)
    office = names.get(_text(rule, OFFICE), _text(rule, OFFICE))
    dest = f"the {office}" if office else f"the {OFFICE}"
    if _text(rule, "beneficiary") != OFFICE:
        dest = VILLAGE_STORE
    share = (
        f"{_int(rule, 'pct')}% of {item} {past} go"
        if item
        else f"{_int(rule, 'pct')}% of what is {past} goes"
    )
    return f"taxes {GERUND.get(action, action)}: {share} to {dest}."


def _rule(law: Any) -> Mapping[str, Any]:
    rule = law.get("rule") if isinstance(law, Mapping) else None
    return rule if isinstance(rule, Mapping) else {}


def tax_lines(ctx: _Ctx, ordered: Sequence[Event]) -> list[tuple[int, StoryLine]]:
    """One line per enacted tax or quota law, in its terms, and one line a day per receiver of
    tax ("The village store received 3 items in tax."); no `tax_collected` is a line of its
    own, and a collection of nothing is not counted."""
    out: list[tuple[int, StoryLine]] = []
    offices: dict[str, str] = {}  # law id -> the office its tax pays, by name
    names: dict[str, str] = {}  # office id -> its name, as last recorded
    received: dict[tuple[int, str, str], list[int]] = defaultdict(
        lambda: [0, 0, 0]
    )  # qty, tick, pos
    for pos, event in enumerate(ordered):
        data = event.data
        if event.kind in ("office_created", "office_amended"):
            office = data.get("office")
            if isinstance(office, Mapping) and _text(office, "id"):
                names[_text(office, "id")] = _text(office, "name") or _text(office, "id")
        elif event.kind == "law_enacted":
            law = data.get("law")
            terms = _terms(_rule(law), names)
            ident = _text(law, "id") if isinstance(law, Mapping) else ""
            if terms is not None:
                holder = _text(_rule(law), OFFICE)
                offices[ident] = names.get(holder, holder)
                text = f"{ident or 'A law'} {terms}"
                out.append(
                    (pos, StoryLine(ctx.calendar.day(event.tick), event.tick, "law", (), text, ()))
                )
        elif event.kind == "tax_collected" and (_int(data, "qty") or 0) > 0:
            beneficiary = _text(data, "beneficiary")
            who = offices.get(_text(data, "law_id"), "") if beneficiary == OFFICE else ""
            entry = received[ctx.calendar.day(event.tick), beneficiary, who]
            entry[:] = [entry[0] + (_int(data, "qty") or 0), event.tick, pos]
    for (day, beneficiary, who), (qty, tick, pos) in sorted(received.items()):
        if beneficiary != OFFICE:
            receiver = "The village store"
        else:
            receiver = f"The {who}'s office" if who else "An office"
        text = f"{receiver} received {qty} item{'' if qty == 1 else 's'} in tax."
        out.append((pos, StoryLine(day, tick, "law", (), text, ())))
    return out
