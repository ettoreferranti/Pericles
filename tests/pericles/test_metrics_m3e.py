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
        at(7, "intent_expanded", actor="ada", kind="talk", steps=[], model="m"),
        at(8, "intent_rejected", actor="ada", intent="talk", reason="too_far"),
        at(9, "plan_invalid", actor="ada", attempt=0, error="bad", model="m"),
        at(10, "plan_invalid", actor="cora", attempt=0, error="bad", model="m"),
        at(
            11,
            "plan_step",
            actor="ada",
            status="failed",
            reason="intent_rejected: too_far",
            index=0,
        ),
        at(12, "plan_step", actor="ada", status="done", index=1),
        at(
            12,
            "intent_failed",
            actor="ada",
            kind="talk",
            fields={},
            reason="intent_rejected: too_far",
            model="m",
        ),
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


def step(tick: int, actor: str, reason: str, status: str = "failed") -> Event:
    return at(tick, "plan_step", actor=actor, status=status, reason=reason, index=0)


def expanded(tick: int, actor: str, kind: str) -> Event:
    return at(tick, "intent_expanded", actor=actor, kind=kind, steps=[], model="m")


def failed(tick: int, actor: str, kind: str, reason: str) -> Event:
    return at(tick, "intent_failed", actor=actor, kind=kind, fields={}, reason=reason, model="m")


@pytest.mark.req("REQ-EXP-006")
def test_rejection_causes_are_told_apart() -> None:
    """AC4 (partial): an engine-refused step of an LLM intention is a mechanical rejection; an
    emptied store is a world-change failure; an engine-refused step of a scorer intention is a
    scorer rejection; an LLM intention that fails in the tick it was chosen (talk, 30) was
    offered but impossible, a mechanical rejection. The engine's refusal is matched by its
    reason, not by wording."""
    refusal = "intent_rejected: carry_limit"
    events = [
        chosen(1, "ada", "give", "llm"),
        expanded(1, "ada", "give"),
        at(2, "intent_rejected", actor="ada", intent="give", reason="carry_limit"),
        step(3, "ada", refusal),
        failed(3, "ada", "give", refusal),
        chosen(10, "ada", "eat", "llm"),
        expanded(10, "ada", "eat"),
        step(11, "ada", "store-1 is now empty of berries"),
        failed(11, "ada", "eat", "store-1 is now empty of berries"),
        chosen(20, "bram", "eat", "scorer"),
        expanded(20, "bram", "eat"),
        at(21, "move_failed", actor="bram", reason="blocked"),
        step(22, "bram", "move_failed: blocked"),
        failed(22, "bram", "eat", "move_failed: blocked"),
        chosen(30, "ada", "talk", "llm"),
        failed(30, "ada", "talk", "no one to talk to"),  # expansion failed: no step
    ]
    found = rows(events)
    assert of(found, "llama") == {
        "decisions.llm": 3, "decisions.scorer": 1, "decision_calls": 3,
        "intents.give": 1, "intents.eat": 2, "intents.talk": 1,
        "mechanical_rejections": 2, "world_change_failures": 1, "scorer_rejections": 1,
        "planner_failures": 4, "social_share": 2 / 3,
    }  # fmt: skip


@pytest.mark.req("REQ-EXP-006")
def test_a_resumed_intention_keeps_its_first_decider() -> None:
    """AC4 (partial): an LLM intention that the scorer interrupted and that resumes is still
    the model's: its refused step is mechanical, not a scorer rejection."""
    events = [
        chosen(1, "ada", "work", "llm"),
        chosen(2, "ada", "sleep", "scorer"),
        expanded(2, "ada", "sleep"),
        expanded(5, "ada", "work"),  # the resume
        at(6, "intent_rejected", actor="ada", intent="work", reason="x"),
        step(7, "ada", "intent_rejected: x"),
    ]
    assert of(rows(events), "llama")["mechanical_rejections"] == 1


@pytest.mark.req("REQ-EXP-006")
def test_rejections_and_failures_accumulate_and_only_failed_steps_count() -> None:
    """AC4 (partial): repeated failures add up; done steps and other statuses are no rejection;
    any intent event, or an intent-mode fallback alone, makes a run intent mode."""
    events = [
        chosen(0, "ada", "eat", "llm"),
        expanded(0, "ada", "eat"),
        failed(1, "ada", "eat", "x"),
        failed(2, "ada", "eat", "x"),
        at(2, "intent_rejected", actor="ada", intent="eat", reason="r"),
        at(3, "plan_step", actor="ada", status="failed", reason="intent_rejected: r", index=0),
        at(3, "intent_rejected", actor="ada", intent="eat", reason="r"),
        at(4, "plan_step", actor="ada", status="failed", reason="intent_rejected: r", index=0),
        at(5, "plan_step", actor="ada", status="done", index=0),
        at(6, "plan_step", actor="ada", status="done", index=1),
        at(7, "plan_step", actor="ada", status="done", index=2),
    ]
    assert of(rows(events), "llama") == {
        "decisions.llm": 1, "decision_calls": 1, "intents.eat": 1,
        "planner_failures": 2, "mechanical_rejections": 2, "world_change_failures": 2,
    }  # fmt: skip
    fell = at(1, "mind_fallback", actor="ada", reason="r", flagged=False, mode="intent")
    bad = at(2, "plan_invalid", actor="ada", attempt=0, error="e", model="m")
    assert of(rows([fell, bad]), "llama") == {"mechanical_rejections": 1, "decision_calls": 1}
    scripted = at(1, "mind_fallback", actor="ada", reason="r", flagged=False)
    assert of(rows([scripted, bad]), "llama") == {}  # plan mode: not a rejection
    assert of(rows([expanded(1, "ada", "eat"), bad]), "llama") == {
        "mechanical_rejections": 1,
        "decision_calls": 1,
    }


@pytest.mark.req("REQ-EXP-006")
def test_an_llm_intention_failing_in_the_tick_it_was_chosen_is_mechanical() -> None:
    """AC4 (partial): the live `work: berries` case. An LLM intention whose `intent_failed`
    comes in the tick of its `intent_chosen` was on the menu but impossible: mechanical, not a
    world change. A tick later it is a world change; a scorer's is neither; an engine refusal
    in the same tick is counted once; a later choice of the same kind starts a new tick."""
    out = "no berries source within reach"
    events = [
        chosen(5, "ada", "work", "llm"),
        failed(5, "ada", "work", out),
        chosen(8, "ada", "work", "llm"),
        expanded(8, "ada", "work"),
        failed(9, "ada", "work", out),
        chosen(12, "bram", "work", "scorer"),
        failed(12, "bram", "work", out),
        chosen(20, "ada", "propose_resolution", "llm"),
        expanded(20, "ada", "propose_resolution"),
        at(20, "intent_rejected", actor="ada", intent="call_meeting", reason="cooldown"),
        step(20, "ada", "intent_rejected: cooldown"),
        failed(20, "ada", "propose_resolution", "intent_rejected: cooldown"),
        chosen(30, "ada", "work", "scorer"),
        chosen(31, "ada", "talk", "llm"),
        failed(31, "ada", "work", out),  # the scorer's work, chosen at 30
    ]
    assert of(rows(events), "llama") == {
        "decisions.llm": 4, "decisions.scorer": 2, "decision_calls": 4,
        "intents.work": 4, "intents.propose_resolution": 1, "intents.talk": 1,
        "planner_failures": 5, "mechanical_rejections": 2, "world_change_failures": 1,
        "social_share": 0.5,
    }  # fmt: skip
