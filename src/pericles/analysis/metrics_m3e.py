"""M3e metrics per model group: who decided, what was intended, what failed (REQ-EXP-006)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence

from pericles.analysis.intent_vocab import INTENT_KINDS, INTENT_MODE, LLM, SELF_INTENTS
from pericles.analysis.metrics import VILLAGE, Row, _group_of
from pericles.core.events import Event

M3E = "m3e"
INTENT_EVENTS = frozenset({"intent_chosen", "intent_expanded", "intent_failed"})
METRICS = (
    "decisions.llm",
    "decisions.scorer",
    *(f"intents.{kind}" for kind in INTENT_KINDS),
    "mechanical_rejections",
    "decision_calls",
    "planner_failures",
    "social_share",
)


def _intent_mode(events: Sequence[Event]) -> bool:
    """Whether the run decided by intentions: plan mode emits none of these events."""
    return any(
        e.kind in INTENT_EVENTS or (e.kind == "mind_fallback" and e.data.get("mode") == INTENT_MODE)
        for e in events
    )


def m3e_metrics(events: Sequence[Event], groups: Mapping[str, str], *, per_day: int) -> list[Row]:
    """The M3e metrics for the whole run so far, per model group, as rows of the run's last day
    named `m3e.<group>.<metric>` (every group and metric present, zero when nothing happened).
    `groups` maps a villager id to its group; `per_day` is ticks per day. By the group of the
    villager who acted:
    - `decisions.llm` and `decisions.scorer`: `intent_chosen` by `decided_by`;
    - `intents.<kind>`: every `intent_chosen` by kind, whoever decided;
    - `planner_failures`: `intent_failed`;
    - `mechanical_rejections`: `plan_invalid` (an invalid model answer) plus every failed
      `plan_step` (an engine rejection of a step of an intention's plan), in an intent-mode run;
    - `decision_calls`: its denominator, the model's answers, valid (`decisions.llm`) or not
      (`plan_invalid`), so `mechanical_rejections / decision_calls` is the rate;
    - `social_share`: LLM intentions outside SELF_INTENTS over LLM intentions (0 when none)."""
    day = max((e.tick for e in events), default=0) // per_day
    intent_mode = _intent_mode(events)
    value: defaultdict[tuple[str, str], float] = defaultdict(float)
    social: defaultdict[str, int] = defaultdict(int)
    for event in events:
        d, kind = event.data, event.kind
        group = _group_of(groups, d.get("actor"))
        if kind == "intent_chosen":
            by_llm = d.get("decided_by") == LLM
            value[group, "decisions.llm" if by_llm else "decisions.scorer"] += 1
            value[group, f"intents.{d['kind']}"] += 1
            if by_llm:
                value[group, "decision_calls"] += 1
                social[group] += d["kind"] not in SELF_INTENTS
        elif kind == "intent_failed":
            value[group, "planner_failures"] += 1
        elif intent_mode and kind == "plan_invalid":
            value[group, "mechanical_rejections"] += 1
            value[group, "decision_calls"] += 1
        elif intent_mode and kind == "plan_step" and d.get("status") == "failed":
            value[group, "mechanical_rejections"] += 1
    for group in {g for g, _ in value}:
        llm = value[group, "decisions.llm"]
        value[group, "social_share"] = social[group] / llm if llm else 0.0
    rows: list[Row] = []
    for group in sorted(set(groups.values()) | {g for g, _ in value} | {VILLAGE}):
        rows.extend(
            Row(day, f"{M3E}.{group}.{name}", float(value[group, name])) for name in METRICS
        )
    return rows
