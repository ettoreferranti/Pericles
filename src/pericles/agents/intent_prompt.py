"""The plan.v8 prompt of an intention mind: the menu in place of the action list, the social
state first, the last failed intention stated (REQ-AGT-002, REQ-AGT-010, REQ-AGT-013).

It reuses the perception sections of `prompt.sections`, so the facts shown are those of plan
mode; only their order and the menu differ. Wording stays neutral: the menu says what each
intention is, never whether to choose it.
"""

from __future__ import annotations

from pericles.agents.intents import Menu
from pericles.agents.intents_base import Field
from pericles.agents.plan import catalog_for, uses_institutions
from pericles.agents.prompt import (
    ALWAYS,
    Section,
    Situation,
    Template,
    fit,
    names_accusations,
    render,
    sections,
)
from pericles.agents.view import View
from pericles.core.state import Villager
from pericles.llm.types import Message

MENU_TITLE = "What you can do"
DASH = "—"
# The sections, social state first, then what is remembered, then the rest, then the menu.
ORDER = (
    "You",
    "Traits",
    "Needs",
    "Your goals",
    "Nearby",
    "Who could see you",
    "Family",
    "Your family",
    "Laws you know",
    "Town-square board",
    "Offices you know",
    "Your office",
    "Meetings you are invited to",
    "Village assembly",
    "Village goals",
    "Last assembly report",
    "Your contracts",
    "Your promises",
    "What you remember",
    "What you think of others",
    "Your plan",
    "Belongings",
    "Stores you may use",
    "Stores you can see",
    "Recipes and costs",
)


def _values(field: Field) -> str:
    """A field and its allowed values in a compact form: 'person: bram, cora'; a run of whole
    numbers as 'qty: 1-9'; free text as 'text (up to 200 characters)'."""
    if field.values is None:
        return f"{field.name}: text (up to {field.max_chars} characters)"
    values = field.values
    if len(values) > 1 and all(v.isdigit() for v in values):
        numbers = [int(v) for v in values]
        if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
            return f"{field.name}: {values[0]}-{values[-1]}"
    listed = ", ".join(values)
    return f"{field.name}: any of {listed}" if field.many else f"{field.name}: {listed}"


def menu_lines(menu: Menu) -> list[str]:
    """One line per option (its text, then its fields and their values), then the reason of
    each kind that is not possible now."""
    lines = []
    for option in menu.options:
        fields = "; ".join(_values(f) for f in option.fields)
        lines.append(f"- {option.text} {DASH} {fields}" if fields else f"- {option.text}")
    return lines + _unavailable(menu)


def _unavailable(menu: Menu) -> list[str]:
    """The kinds not possible now: kinds with the same reason share one line, in the order of
    the first of them."""
    groups: dict[str, list[str]] = {}
    for kind, text in menu.unavailable.items():
        groups.setdefault(text.removeprefix(f"{kind} is not possible now: "), []).append(kind)
    lines = []
    for reason, kinds in groups.items():
        if len(kinds) == 1:
            lines.append(f"- {kinds[0]} is not possible now: {reason}")
        else:
            lines.append(f"- {', '.join(kinds)} are not possible now: {reason}")
    return lines


def _ordered(parts: list[Section]) -> list[Section]:
    rank = {title: n for n, title in enumerate(ORDER)}
    return sorted(parts, key=lambda s: rank.get(s.title, len(ORDER)))


def intent_messages(
    view: View,
    villager: Villager,
    situation: Situation,
    menu: Menu,
    failed: str | None,
    template: Template,
) -> tuple[Message, Message]:
    """The system and user messages of an intention decision. `failed` is the last intention
    that could not be done, as '<kind>: <reason>'; it opens the user message."""
    config = view.config
    system = template.system.substitute(
        name=villager.name,
        reason_max=config.intent_reason_max_chars,
    )
    head = "" if failed is None else f"You could not {failed.rstrip('.')}.\n\n"
    version = template.version
    found = sections(
        view,
        villager,
        situation,
        catalog_for(view, villager),
        accusers=names_accusations(version),
        institutions=uses_institutions(version),
    )
    found = [s for s in found if s.title != "Actions you can use"]
    found = [*_ordered(found), Section(MENU_TITLE, tuple(menu_lines(menu)), ALWAYS)]
    frame = template.user.substitute(sections="")
    fixed = (
        len(system) + 1 + len(head) + len(frame)
    )  # the joining newline as estimate_tokens counts it
    kept = fit(found, config.prompt_budget_tokens, config.chars_per_token, fixed)
    user = template.user.substitute(sections=head + render(kept))
    return Message("system", system), Message("user", user)
