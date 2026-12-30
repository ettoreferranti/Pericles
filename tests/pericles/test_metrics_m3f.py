"""M3f metrics per run: tax and quota laws, collections, project work, attendance."""

from typing import Any

import pytest

from pericles.analysis.metrics_m3f import M3F, m3f_metrics
from pericles.core.events import Event

PER_DAY = 48
SITES = frozenset({"b9"})
TAX = {"hook": "tax", "action": "gather", "item": "berries", "pct": 10, "beneficiary": "village"}
QUOTA = {"hook": "quota", "action": "take", "item": "berries", "per_day": 2, "scope": None}
FORBID = {"hook": "forbid", "action": "take", "scope": None}


def at(tick: int, kind: str, /, **data: Any) -> Event:
    return Event(tick, 0, kind, data)


def enacted(
    tick: int, law_id: str, rule: dict[str, Any] | None, meeting: str = "meeting-1"
) -> Event:
    law = {"id": law_id, "version": 1, "text": "t", "author": "villagers", "mode": "report",
           "penalty": None, "rule": rule}  # fmt: skip
    return at(tick, "law_enacted", law=law, by="villagers", meeting=meeting)


def proposed(tick: int, rule: dict[str, Any] | None, op: str = "enact") -> Event:
    payload = {"op": op, "law": {"text": "t", "rule": rule}}
    return at(tick, "topic_proposed", actor="ada", item="topic-1", topic="law", text="t",
              payload=payload)  # fmt: skip


def taxed(tick: int, law_id: str, item: str, qty: int, short: int = 0) -> Event:
    return at(
        tick, "tax_collected", law_id=law_id, version=1, payer="ada", item=item, qty=qty,
        beneficiary="village", to="b1" if qty else None, carry=0, shortfall=short,
    )  # fmt: skip


def rows(events: list[Event], sites: frozenset[str] = SITES) -> dict[str, float]:
    found = m3f_metrics(events, per_day=PER_DAY, sites=sites)
    assert len({r.metric for r in found}) == len(found)
    assert {r.day for r in found} == {max(e.tick for e in events) // PER_DAY}
    assert all(r.metric.startswith(f"{M3F}.") for r in found)
    return {r.metric.removeprefix(f"{M3F}."): r.value for r in found}


@pytest.mark.req("REQ-SOC-008")
def test_tax_law_rows() -> None:
    """AC4 (analysis): tax laws proposed, enacted and repealed are counted by law rule, and
    the goods collected per law and item add up, with the shortfall."""
    events = [
        proposed(1, TAX),
        proposed(2, QUOTA),
        proposed(3, None, op="repeal"),
        proposed(4, TAX),
        enacted(5, "law-1", TAX),
        enacted(6, "law-2", FORBID),
        enacted(7, "law-3", QUOTA),
        taxed(8, "law-1", "berries", 2, short=1),
        taxed(9, "law-1", "berries", 1),
        taxed(10, "law-1", "wood", 0, short=2),
        at(11, "law_repealed", law_id="law-2", version=1, by="villagers", meeting="meeting-2"),
        at(12, "law_repealed", law_id="law-1", version=1, by="villagers", meeting="meeting-2"),
    ]
    found = rows(events)
    assert found["tax_laws_proposed"] == 2
    assert found["tax_laws_enacted"] == 1
    assert found["tax_laws_repealed"] == 1
    assert found["tax_collected.law-1.berries"] == 3
    assert found["tax_collected.law-1.wood"] == 0
    assert found["tax_shortfall"] == 3
    assert found["tax_laws_collecting"] == 1


@pytest.mark.req("REQ-SOC-008")
def test_tax_law_collecting_needs_a_collection() -> None:
    """AC4 (analysis): a tax law that collected nothing is not counted as collecting."""
    found = rows([enacted(1, "law-1", TAX), taxed(2, "law-1", "berries", 0, short=1)])
    assert found["tax_laws_enacted"] == 1
    assert found["tax_laws_collecting"] == 0


@pytest.mark.req("REQ-EXP-006")
def test_quota_rows() -> None:
    """AC4 (partial): quota laws enacted, and violations of those laws only."""
    violation = {"actor": "ada", "version": 1, "act": "take", "store": "b1", "item": "berries",
                 "qty": 1}  # fmt: skip
    events = [
        enacted(1, "law-1", QUOTA),
        enacted(2, "law-2", FORBID),
        at(3, "law_violation", law_id="law-1", **violation),
        at(4, "law_violation", law_id="law-1", **violation),
        at(5, "law_violation", law_id="law-2", **violation),
    ]
    found = rows(events)
    assert found["quota_laws_enacted"] == 1
    assert found["quota_violations"] == 2


@pytest.mark.req("REQ-EXP-006")
def test_project_rows() -> None:
    """AC4 (partial): deliveries to the communal site by villager, and whether it completed."""
    events = [
        at(1, "delivered", actor="ada", building="b9", item="wood", qty=4),
        at(2, "delivered", actor="ada", building="b9", item="stone", qty=2),
        at(3, "delivered", actor="bram", building="b9", item="wood", qty=1),
        at(4, "delivered", actor="bram", building="b3", item="wood", qty=7),
    ]
    found = rows(events)
    assert found["project_contributions.ada"] == 6
    assert found["project_contributions.bram"] == 1
    assert found["project_complete"] == 0
    events.append(at(5, "building_completed", building="b3", kind="house", destroyed={}))
    assert rows(events)["project_complete"] == 0
    events.append(at(6, "building_completed", building="b9", kind="mill", destroyed={}))
    assert rows(events)["project_complete"] == 1


@pytest.mark.req("REQ-EXP-006")
def test_project_site_placed_by_a_meeting_counts() -> None:
    """AC4 (partial): a site a meeting placed counts as the village project too."""
    events = [
        at(1, "project_placed", meeting="meeting-1", item="t", building="b12", kind="mill",
           origin=[1, 1]),
        at(2, "delivered", actor="ada", building="b12", item="wood", qty=3),
    ]  # fmt: skip
    assert rows(events, frozenset())["project_contributions.ada"] == 3


@pytest.mark.req("REQ-EXP-006")
def test_assembly_attendance_rows() -> None:
    """AC4 (partial): adults who sat, per meeting, from results, reports and no-quorum failures."""
    events = [
        at(1, "meeting_result", meeting="meeting-1", item="t1", passed=True, yes=3, no=0,
           abstain=0, attendees=3),
        at(1, "meeting_result", meeting="meeting-1", item="t2", passed=True, yes=3, no=0,
           abstain=0, attendees=3),
        at(2, "assembly_report", meeting="meeting-2", attendees=["a", "b", "c", "d"]),
        at(3, "meeting_failed", meeting="meeting-3", reason="no_quorum", attendees=["a"]),
        at(4, "meeting_failed", meeting="meeting-4", reason="not_held", attendees=[]),
    ]  # fmt: skip
    found = rows(events)
    assert found["assembly_attendance.meeting-1"] == 3
    assert found["assembly_attendance.meeting-2"] == 4
    assert found["assembly_attendance.meeting-3"] == 1
    assert found["assembly_attendance.meeting-4"] == 0


@pytest.mark.req("REQ-EXP-006")
def test_fixed_rows_present_when_nothing_happened() -> None:
    """AC4 (partial): the fixed rows are there, zero, in a run with no tax or project."""
    found = rows([at(3, "ate", actor="ada")])
    for name in ("tax_laws_proposed", "tax_laws_enacted", "tax_laws_repealed", "tax_shortfall",
                 "tax_laws_collecting", "quota_laws_enacted", "quota_violations",
                 "project_complete"):  # fmt: skip
        assert found[name] == 0
