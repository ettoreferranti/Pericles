"""Chronicle lines of tax and quota laws and the daily tax line (M3f)."""

from typing import Any

import pytest

from pericles.analysis.chronicle import common
from pericles.analysis.chronicle.load import Calendar
from pericles.analysis.chronicle.story import narrate
from pericles.core.events import Event

CAL = Calendar(tick_minutes=30, ticks_per_day=48)
TAX = {"hook": "tax", "action": "gather", "item": "berries", "pct": 10, "beneficiary": "village",
       "scope": None}  # fmt: skip
OFFICE_TAX = {"hook": "tax", "action": "craft", "item": None, "pct": 20, "beneficiary": "office",
              "office": "steward", "scope": None}  # fmt: skip
QUOTA = {"hook": "quota", "action": "take", "item": "berries", "per_day": 2, "scope": None}


def name_of(vid: str) -> str:
    return vid.capitalize()


def enacted(tick: int, law_id: str, rule: dict[str, Any], author: str = "villagers") -> Event:
    law = {"id": law_id, "version": 1, "text": "t", "author": author, "mode": "report",
           "penalty": None, "rule": rule}  # fmt: skip
    return Event(tick, 0, "law_enacted", {"law": law, "by": author, "meeting": "meeting-1"})


def taxed(tick: int, qty: int, beneficiary: str = "village", item: str = "berries") -> Event:
    return Event(tick, 1, "tax_collected", {"law_id": "law-1", "version": 1, "payer": "ada",
                 "item": item, "qty": qty, "beneficiary": beneficiary,
                 "to": "b1" if qty else None, "carry": 0, "shortfall": 0})  # fmt: skip


def texts(events: list[Event]) -> list[str]:
    return [line.text for day in narrate(events, CAL, name_of) for line in day.lines]


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_tax_lines() -> None:
    """AC4 (analysis): an enacted tax or quota law reads as its terms in plain words, apart
    from the law's own line."""
    found = texts([enacted(1, "law-1", TAX), enacted(2, "law-2", QUOTA),
                   enacted(3, "law-3", OFFICE_TAX)])  # fmt: skip
    assert "law-1 taxes gathering: 10% of berries gathered go to the village storehouse." in found
    assert "law-2 sets a quota: no more than 2 berries taken a day." in found
    assert "law-3 taxes crafting: 20% of what is crafted goes to the steward." in found


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_forbid_law_has_no_terms_line() -> None:
    """AC4 (analysis): a forbid law gets no terms line."""
    forbid = {"hook": "forbid", "action": "take", "scope": None}
    assert not [t for t in texts([enacted(1, "law-1", forbid)]) if t.startswith("law-1 ")]


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_daily_tax_line() -> None:
    """AC4 (analysis): one line a day says what the village store received in tax; the
    collections are not one line each; a collection of nothing is not counted."""
    events = [taxed(2, 1), taxed(5, 2), taxed(6, 0), taxed(50, 1), taxed(51, 4, "office")]
    found = texts(events)
    assert "The village store received 3 items in tax." in found
    assert "The village store received 1 item in tax." in found
    assert "An office received 4 items in tax." in found
    assert sum("in tax" in t for t in found) == 3


@pytest.mark.req("REQ-EXP-009")
def test_tax_collected_has_one_place() -> None:
    """AC5: `tax_collected` is classified once, as a tax kind, not ignored."""
    assert "tax_collected" in common.TAX_KINDS
    assert "tax_collected" not in common.IGNORED_KINDS
    assert "tax_collected" in common.STORY_KINDS


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_daily_tax_line_names_the_office() -> None:
    """AC4 (analysis): an office's tax is told as that office receiving it, by the law's rule."""
    found = texts([enacted(1, "law-1", OFFICE_TAX), taxed(2, 4, "office")])
    assert "The steward's office received 4 items in tax." in found


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_quota_names_its_store_scope() -> None:
    """AC4 (analysis): a scoped quota says which stores it covers."""
    by_type = {**QUOTA, "scope": {"building_type": "storehouse"}}
    by_tag = {**QUOTA, "scope": {"building_tag": "communal"}}
    barred = {**QUOTA, "scope": {"not_may_use": True}}
    found = texts([enacted(1, "law-1", by_type), enacted(2, "law-2", by_tag),
                   enacted(3, "law-3", barred)])  # fmt: skip
    assert "law-1 sets a quota: no more than 2 berries taken a day from storehouse." in found
    assert (
        "law-2 sets a quota: no more than 2 berries taken a day from buildings tagged communal."
        in found
    )
    barred_text = "law-3 sets a quota: no more than 2 berries taken a day from stores the villager"
    assert f"{barred_text} may not use." in found


@pytest.mark.req("REQ-SOC-008")
def test_chronicle_office_tax_names_the_office_not_its_id() -> None:
    """AC4 (analysis): an office tax and its daily line use the office's name once an
    `office_created` event has given it."""
    created = Event(0, 0, "office_created", {"office": {"id": "office-1", "name": "Steward"},
                    "by": "villagers", "meeting": "meeting-1"})  # fmt: skip
    rule = {**OFFICE_TAX, "office": "office-1"}
    found = texts([created, enacted(1, "law-1", rule), taxed(2, 4, "office")])
    assert "law-1 taxes crafting: 20% of what is crafted goes to the Steward." in found
    assert "The Steward's office received 4 items in tax." in found
