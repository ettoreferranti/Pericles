"""M3c metrics per model group, from the event log (REQ-EXP-006 AC3, REQ-EXP-001)."""

from itertools import count
from typing import Any

import pytest

from pericles.analysis.metrics import M3C, VILLAGE, m3c_metrics
from pericles.core.events import Event

PER_DAY = 48
TICK_MINUTES = 30
GROUPS = {"hugo": "llama", "cora": "llama", "elin": "mistral", "bram": "mistral", "dov": "scripted"}
SEQ = count()
TAKE_RULE = {"hook": "forbid", "action": "take", "scope": None}
FINE = {"kind": "fine", "items": {"berries": 1}, "beneficiary": "victim"}


def at(tick: int, event_kind: str, /, **data: Any) -> Event:
    return Event(tick, next(SEQ), event_kind, data)


def law(law_id: str, version: int, author: str, mode: str) -> dict[str, Any]:
    return {
        "id": law_id,
        "version": version,
        "text": "t",
        "author": author,
        "mode": mode,
        "penalty": FINE,
        "rule": TAKE_RULE,
    }


def called(tick: int, meeting: str, caller: str, topic: str, **payload: Any) -> Event:
    return at(
        tick,
        "meeting_called",
        meeting=meeting,
        caller=caller,
        topic=topic,
        text="x",
        payload=payload,
        at_tick=tick + 4,
        town_hall="h0",
        invited=[],
    )


def voted(tick: int, meeting: str, **votes: str) -> list[Event]:
    return [at(tick, "meeting_vote", meeting=meeting, voter=v, vote=x) for v, x in votes.items()]


def result(tick: int, meeting: str, passed: bool, yes: int, no: int, abstain: int) -> Event:
    n = yes + no + abstain
    return at(
        tick,
        "meeting_result",
        meeting=meeting,
        passed=passed,
        yes=yes,
        no=no,
        abstain=abstain,
        attendees=n,
    )


def broke(tick: int, actor: str, law_id: str, version: int, duress: bool, unaware: bool) -> Event:
    return at(
        tick,
        "law_violation",
        actor=actor,
        law_id=law_id,
        version=version,
        act="take",
        store="b1",
        item="berries",
        qty=1,
        needs={},
        dependents={},
        under_duress=duress,
        unaware=unaware,
    )


def penalty(
    tick: int, target: str, law_id: str, kind: str, cause: str, wanted: int, applied: int
) -> Event:
    item = "berries" if kind == "fine" else "wood"
    short = {item: wanted - applied} if wanted > applied else {}
    return at(
        tick,
        "penalty_applied",
        target=target,
        law_id=law_id,
        kind=kind,
        items={item: wanted},
        applied={item: applied},
        shortfall=short,
        beneficiary="village",
        cause=cause,
    )


def log() -> list[Event]:
    sanction = {"act": "took_from", "victim": "cora", "law_id": None, "penalty": FINE}
    events = [
        at(0, "law_enacted", law=law("law-1", 1, "villagers", "on_detection"), by="villagers"),
        called(2, "meeting-1", "elin", "law", op="enact"),
        *voted(6, "meeting-1", elin="yes", bram="yes", hugo="no", cora="abstain"),
        result(6, "meeting-1", True, 2, 1, 1),
        broke(10, "hugo", "law-1", 1, True, False),
        penalty(11, "hugo", "law-1", "fine", "seen", 1, 1),
        called(12, "meeting-2", "hugo", "law", op="repeal"),
        at(16, "meeting_failed", meeting="meeting-2", reason="no_quorum", attendees=[]),
        called(18, "meeting-3", "elin", "sanction", accused="hugo", **sanction),
        *voted(22, "meeting-3", elin="yes", bram="yes", cora="yes", hugo="no"),
        result(22, "meeting-3", True, 3, 1, 0),
        penalty(22, "hugo", "law-1", "fine", "trial", 3, 2),
        at(24, "law_enacted", law=law("law-2", 1, "authority", "certain"), by="authority"),
        called(26, "meeting-4", "bram", "sanction", accused="dov", **sanction),
        *voted(30, "meeting-4", elin="no", bram="no", hugo="yes"),
        result(30, "meeting-4", False, 1, 2, 0),
        broke(30, "dov", "law-2", 1, False, True),
        penalty(30, "dov", "law-2", "confiscate", "always", 2, 1),
        at(
            31,
            "attempted_violation",
            actor="elin",
            law_id="law-2",
            version=1,
            act="take",
            reason="blocked",
        ),
        called(32, "meeting-5", "cora", "sanction", accused="cora", **sanction),
        at(36, "meeting_failed", meeting="meeting-5", reason="caller_dead"),
        at(48, "law_amended", law=law("law-1", 2, "villagers", "on_detection"), by="villagers"),
        broke(50, "hugo", "law-1", 2, False, False),
        broke(60, "cora", "law-1", 2, False, False),
        at(
            62,
            "claim_made",
            actor="elin",
            listener="bram",
            about="cora",
            act="broke_law",
            victim=None,
            law_id="law-1",
            via="accuse",
        ),
        at(72, "law_repealed", law_id="law-2", version=1, by="villagers", meeting="meeting-9"),
        at(
            80,
            "attempted_violation",
            actor="hugo",
            law_id="law-1",
            version=2,
            act="take",
            reason="interrupted",
        ),
        at(90, "dialogue_declined", actor="elin", target="dov", reason="busy"),
        at(92, "help_refused", actor="bram", target="dov", reason="no"),
        at(96, "trade_refused", actor="hugo", target="dov", reason="no"),
    ]
    return sorted(events, key=lambda e: (e.tick, e.seq))


def metrics(events: list[Event]) -> dict[str, float]:
    rows = m3c_metrics(
        events, GROUPS, per_day=PER_DAY, tick_minutes=TICK_MINUTES, report_window_hours=24.0
    )
    assert len({r.metric for r in rows}) == len(rows)
    assert {r.day for r in rows} == {max(e.tick for e in events) // PER_DAY}
    return {r.metric: r.value for r in rows}


def of(rows: dict[str, float], group: str) -> dict[str, float]:
    prefix = f"{M3C}.{group}."
    return {k.removeprefix(prefix): v for k, v in rows.items() if k.startswith(prefix)}


@pytest.mark.req("REQ-EXP-006")
def test_m3c_metrics_rows() -> None:
    """AC3 (partial): per model group, meetings, votes, trials, violations by tag, mode and law,
    detected or not, penalties with their shortfall, attempts and refusals; per village, laws by
    author; and violations per law-day by author. Every group has every metric."""
    rows = metrics(log())
    llama, mistral, scripted = of(rows, "llama"), of(rows, "mistral"), of(rows, "scripted")
    assert set(llama) == set(mistral) == set(scripted) == set(of(rows, VILLAGE))
    assert len(llama) == 41
    assert {k: v for k, v in llama.items() if v} == {
        "meetings.called": 2.0,
        "meetings.failed": 2.0,
        "meetings.no_quorum": 1.0,
        "attendance": 5.0,
        "votes.yes": 2.0,
        "votes.no": 2.0,
        "votes.abstain": 1.0,
        "trials.guilty": 1.0,
        "trials.failed": 1.0,
        "violations": 3.0,
        "violations.under_duress": 1.0,
        "violations.mode.on_detection": 3.0,
        "violations.law.law-1": 3.0,
        "violations.detected": 2.0,
        "violations.undetected": 1.0,
        "penalties.fine": 2.0,
        "penalties.cause.seen": 1.0,
        "penalties.cause.trial": 1.0,
        "penalties.items": 3.0,
        "penalties.shortfall": 1.0,
        "attempts.interrupted": 1.0,
        "refusals": 1.0,
        "compliance.villagers": 1.5,
    }
    assert {k: v for k, v in mistral.items() if v} == {
        "meetings.called": 3.0,
        "meetings.held": 3.0,
        "attendance": 6.0,
        "votes.yes": 4.0,
        "votes.no": 2.0,
        "attempts.blocked": 1.0,
        "refusals": 2.0,
    }
    assert {k: v for k, v in scripted.items() if v} == {
        "trials.acquitted": 1.0,
        "violations": 1.0,
        "violations.unaware": 1.0,
        "violations.mode.certain": 1.0,
        "violations.law.law-2": 1.0,
        "violations.detected": 1.0,
        "penalties.confiscate": 1.0,
        "penalties.cause.always": 1.0,
        "penalties.items": 1.0,
        "penalties.shortfall": 1.0,
        "compliance.authority": 1.0,
    }
    assert {k: v for k, v in of(rows, VILLAGE).items() if v} == {
        "laws.enacted.villagers": 1.0,
        "laws.enacted.authority": 1.0,
        "laws.amended.villagers": 1.0,
        "laws.repealed.villagers": 1.0,
    }


@pytest.mark.req("REQ-EXP-006")
def test_m3c_metrics_of_a_run_without_laws_are_all_zero() -> None:
    """AC3: an M3b run has no meetings or laws; every row is there and zero, the compliance
    rates included (no law-days to divide by)."""
    events = [at(5, "ate", actor="hugo", nutrition=1.0)]
    rows = metrics(events)
    assert rows and not any(rows.values())
    assert f"{M3C}.llama.violations" in rows and f"{M3C}.village.laws.enacted.villagers" in rows
    assert not [k for k in rows if "violations.law." in k]


@pytest.mark.req("REQ-EXP-006")
def test_detection_by_penalty_claim_or_neither() -> None:
    """AC3: a violation counts as detected when a later penalty for it (seen, reported or always)
    or a later true claim of it exists; a false claim, a trial penalty or nothing leaves it
    undetected."""
    events = [
        at(0, "law_enacted", law=law("law-1", 1, "villagers", "on_detection"), by="villagers"),
        broke(5, "hugo", "law-1", 1, False, False),
        at(
            6,
            "claim_made",
            actor="elin",
            listener="bram",
            about="hugo",
            act="broke_law",
            victim=None,
            law_id="law-2",
            via="report",
        ),
        penalty(7, "hugo", "law-1", "fine", "trial", 1, 1),
        broke(8, "cora", "law-1", 1, False, False),
        at(
            9,
            "board_posted",
            actor="elin",
            post_id="p",
            text="t",
            accusation=True,
            about="cora",
            act="broke_law",
            victim=None,
            law_id="law-1",
        ),
        broke(10, "dov", "law-1", 1, False, False),
        penalty(11, "dov", "law-1", "fine", "seen", 1, 1),
    ]
    rows = metrics(events)
    assert of(rows, "llama")["violations.detected"] == 1.0  # cora, by the board accusation
    assert of(rows, "llama")["violations.undetected"] == 1.0  # hugo: false claim, trial penalty
    assert of(rows, "scripted")["violations.detected"] == 1.0  # dov, by the penalty
    assert of(rows, "llama")["compliance.villagers"] == pytest.approx(2 / (11 / PER_DAY))


@pytest.mark.req("REQ-EXP-006")
def test_failed_law_meeting_touches_no_trial_metric_and_no_extra_group() -> None:
    """AC3: a failed meeting that is not a trial adds nothing to trials.* and creates no
    group: the rows are exactly the villagers' groups and the village."""
    rows = metrics(log())
    groups = {k.split(".")[1] for k in rows}
    assert groups == {"llama", "mistral", "scripted", VILLAGE}
    events = [called(2, "meeting-1", "hugo", "law", op="repeal"), at(5, "meeting_failed",
              meeting="meeting-1", reason="no_quorum", attendees=[])]  # fmt: skip
    assert {k.split(".")[1] for k in metrics(events)} == {"llama", "mistral", "scripted", VILLAGE}


@pytest.mark.req("REQ-EXP-006")
def test_law_days_split_when_villagers_amend_an_authority_law() -> None:
    """AC3: the days of a law count for its author until an amendment hands it to the villagers:
    authority 1 day, villagers 1 day; each violation is held against the author of its time."""
    events = [
        at(0, "law_enacted", law=law("law-1", 1, "authority", "certain"), by="authority"),
        broke(10, "hugo", "law-1", 1, False, False),
        at(48, "law_amended", law=law("law-1", 2, "villagers", "certain"), by="villagers"),
        broke(60, "hugo", "law-1", 2, False, False),
        broke(61, "cora", "law-1", 2, False, False),
        at(96, "ate", actor="hugo", nutrition=1.0),
    ]
    llama = of(metrics(events), "llama")
    assert llama["compliance.authority"] == 1.0
    assert llama["compliance.villagers"] == 2.0
