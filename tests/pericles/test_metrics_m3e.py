"""M3e metrics per model group: who decided, intentions by kind, failures (REQ-EXP-006)."""

import json
from pathlib import Path
from typing import Any

import pytest

from pericles.analysis.intent_vocab import INTENT_KINDS
from pericles.analysis.metrics import VILLAGE
from pericles.analysis.metrics_m3e import M3E, METRICS, m3e_metrics
from pericles.core.events import Event

PER_DAY = 48
GROUPS = {"ada": "llama", "bram": "llama", "cora": "mistral"}
PLAN_RUN = Path(__file__).parent / "fixtures" / "plan_mode_events.json"


def at(tick: int, event_kind: str, /, **data: Any) -> Event:
    return Event(tick, 0, event_kind, data)


def chosen(tick: int, actor: str, kind: str, by: str) -> Event:
    return at(tick, "intent_chosen", actor=actor, kind=kind, fields={}, reason="r",
              decided_by=by, why="w", triggers=[], model="m")  # fmt: skip


def rows(events: list[Event]) -> dict[str, float]:
    found = m3e_metrics(events, GROUPS, per_day=PER_DAY)
    assert len({r.metric for r in found}) == len(found)
    assert {r.day for r in found} == {max(e.tick for e in events) // PER_DAY}
    return {r.metric: r.value for r in found}


def of(found: dict[str, float], group: str) -> dict[str, float]:
    head = f"{M3E}.{group}."
    return {k.removeprefix(head): v for k, v in found.items() if k.startswith(head) and v}


@pytest.mark.req("REQ-EXP-006")
def test_m3e_metrics_rows() -> None:
    """AC4 (partial): per model group, decisions by who decided, intentions by kind, planner
    failures, mechanical rejections with their denominator, and the social share."""
    events = [
        chosen(1, "ada", "eat", "llm"),
        chosen(2, "ada", "propose_law", "llm"),
        chosen(3, "ada", "talk", "llm"),
        chosen(4, "ada", "carry_on", "llm"),
        chosen(5, "ada", "eat", "scorer"),
        chosen(6, "cora", "work", "llm"),
        at(7, "intent_expanded", actor="ada", kind="eat", steps=[], model="m"),
        at(8, "intent_failed", actor="ada", kind="talk", fields={}, reason="x", model="m"),
        at(9, "plan_invalid", actor="ada", attempt=0, error="bad", model="m"),
        at(10, "plan_invalid", actor="cora", attempt=0, error="bad", model="m"),
        at(11, "plan_step", actor="ada", status="failed", reason="too far", index=0),
        at(12, "plan_step", actor="ada", status="done", index=1),
        at(13, "mind_fallback", actor="bram", reason="r", flagged=False, mode="intent"),
        at(100, "moved", actor="ada"),
    ]
    found = rows(events)
    assert of(found, "llama") == {
        "decisions.llm": 4, "decisions.scorer": 1,
        "intents.eat": 2, "intents.propose_law": 1, "intents.talk": 1, "intents.carry_on": 1,
        "planner_failures": 1, "mechanical_rejections": 2, "decision_calls": 5,
        "social_share": 0.5,
    }  # fmt: skip
    assert of(found, "mistral") == {
        "decisions.llm": 1, "intents.work": 1, "mechanical_rejections": 1,
        "decision_calls": 2,
    }  # fmt: skip
    assert of(found, VILLAGE) == {}
    assert found[f"{M3E}.llama.intents.eat"] == 2
    assert set(INTENT_KINDS) <= {m.removeprefix("intents.") for m in METRICS}


@pytest.mark.req("REQ-EXP-006")
def test_social_share_is_zero_without_llm_intents() -> None:
    """AC4 (partial): a group with scorer choices only has social share 0, not a division error."""
    found = rows([chosen(1, "ada", "talk", "scorer")])
    assert of(found, "llama") == {"decisions.scorer": 1, "intents.talk": 1}
    assert found[f"{M3E}.llama.social_share"] == 0.0


@pytest.mark.req("REQ-EXP-006")
def test_metrics_of_a_plan_mode_run_have_zero_intent_rows() -> None:
    """AC4 (partial): events of a real plan-mode run (the plan golden's invalid answer, failed
    steps and plans) give every M3e row 0, a plan-mode `plan_invalid` is not a rejection."""
    raw = json.loads(PLAN_RUN.read_text(encoding="utf-8"))
    events = [Event(tick, seq, kind, data) for tick, seq, kind, data in raw]
    kinds = {e.kind for e in events}
    assert {"plan_invalid", "plan_step", "plan_made"} <= kinds
    assert any(e.data.get("status") == "failed" for e in events)
    found = m3e_metrics(events, GROUPS, per_day=PER_DAY)
    assert found and {r.metric.split(".")[0] for r in found} == {M3E}
    assert [r for r in found if r.value] == []
    assert {r.metric for r in found} >= {f"{M3E}.llama.{name}" for name in METRICS}


@pytest.mark.req("REQ-EXP-006")
def test_m3e_rows_cover_unknown_groups_and_empty_logs() -> None:
    """AC4 (partial): an actor outside `groups` gets its own group; no events, no rows' day."""
    found = m3e_metrics([chosen(60, "zed", "eat", "llm")], GROUPS, per_day=PER_DAY)
    assert {r.day for r in found} == {1}
    assert {r.metric: r.value for r in found}[f"{M3E}.unassigned.decisions.llm"] == 1
    assert {r.day for r in m3e_metrics([], GROUPS, per_day=PER_DAY)} == {0}


@pytest.mark.req("REQ-EXP-006")
def test_rejections_and_failures_accumulate_and_only_failed_steps_count() -> None:
    """AC4 (partial): repeated failures add up; done steps and other statuses are no rejection;
    any intent event, or an intent-mode fallback alone, makes a run intent mode."""
    events = [
        at(1, "intent_failed", actor="ada", kind="eat", fields={}, reason="x", model="m"),
        at(2, "intent_failed", actor="ada", kind="eat", fields={}, reason="x", model="m"),
        at(3, "plan_step", actor="ada", status="failed", reason="r", index=0),
        at(4, "plan_step", actor="ada", status="failed", reason="r", index=0),
        at(5, "plan_step", actor="ada", status="done", index=0),
        at(6, "plan_step", actor="ada", status="done", index=1),
        at(7, "plan_step", actor="ada", status="done", index=2),
    ]
    assert of(rows(events), "llama") == {"planner_failures": 2, "mechanical_rejections": 2}
    fell = at(1, "mind_fallback", actor="ada", reason="r", flagged=False, mode="intent")
    bad = at(2, "plan_invalid", actor="ada", attempt=0, error="e", model="m")
    assert of(rows([fell, bad]), "llama") == {"mechanical_rejections": 1, "decision_calls": 1}
    scripted = at(1, "mind_fallback", actor="ada", reason="r", flagged=False)
    assert of(rows([scripted, bad]), "llama") == {}  # plan mode: not a rejection
    expanded = at(1, "intent_expanded", actor="ada", kind="eat", steps=[], model="m")
    assert of(rows([expanded, bad]), "llama") == {"mechanical_rejections": 1, "decision_calls": 1}
