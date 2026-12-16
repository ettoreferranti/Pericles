"""M3e metrics per model group: who decided, what was intended, what failed (REQ-EXP-006)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence

from pericles.analysis.intent_vocab import INTENT_KINDS, INTENT_MODE, LLM, SELF_INTENTS
from pericles.analysis.metrics import VILLAGE, Row, _group_of
from pericles.core.events import Event

M3E = "m3e"
SCORER = "scorer"
INTENT_EVENTS = frozenset({"intent_chosen", "intent_expanded", "intent_failed"})
METRICS = (
    "decisions.llm",
    "decisions.scorer",
    *(f"intents.{kind}" for kind in INTENT_KINDS),
    "mechanical_rejections",
    "decision_calls",
    "world_change_failures",
    "scorer_rejections",
    "planner_failures",
    "social_share",
)


# core's refusals the agents watch for. `work_interrupted` is not one: by ruling, a failure
# after it is counted as world change (another villager or the world stopped the work).
ENGINE_FAILURES = ("intent_rejected", "move_failed")


def _engine_reason(event: Event) -> str:
    """The reason a step fails with after the engine refused it: the agents record
    `<event kind>: <event reason>` (`PlanMind.observe`)."""
    return f"{event.kind}: {event.data.get('reason', event.kind)}"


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
    - `mechanical_rejections` (the <5% target's numerator): `plan_invalid` (an invalid model
      answer), the failed steps of LLM-decided intentions that the engine refused, and the
      `intent_failed` of an LLM-decided intention in the tick it was chosen (it was offered
      but impossible) that no such refusal already counted;
    - `decision_calls` (its denominator): the model's answers, valid (`decisions.llm`) or not
      (`plan_invalid`), so `mechanical_rejections / decision_calls` is the rate;
    - `world_change_failures`: `intent_failed` of LLM-decided intentions, after the tick they
      were chosen, that no engine refusal caused: the agent's own re-check (an emptied store,
      someone gone, a resume that became impossible), reported apart from the target;
    - `scorer_rejections`: failed steps of scorer-decided intentions that the engine refused.
    A step is an engine refusal when its failed `plan_step` reason equals the reason of an
    `intent_rejected` or `move_failed` event the engine emitted for the actor before it: the
    same string the agents build from that event, so no agent wording is parsed. The decider of
    a step is that of the actor's latest `intent_chosen` of the kind of its latest
    `intent_expanded` (a resumed intention keeps its first decider). The target's `plan_step`
    failures need an intent-mode run, as do `plan_invalid`.
    - `social_share`: LLM intentions outside SELF_INTENTS over LLM intentions (0 when none)."""
    day = max((e.tick for e in events), default=0) // per_day
    intent_mode = _intent_mode(events)
    value: defaultdict[tuple[str, str], float] = defaultdict(float)
    social: defaultdict[str, int] = defaultdict(int)
    refused: dict[str, str] = {}  # actor -> the reason of the engine's latest refusal
    caused: dict[
        str, str
    ] = {}  # actor -> the reason of an engine-refused step, until its intent fails
    decider: dict[tuple[str, str], str] = {}  # (actor, intent kind) -> decided_by
    chosen_at: dict[tuple[str, str], int] = {}  # (actor, intent kind) -> tick last chosen
    owner: dict[str, str] = {}  # actor -> decider of the intention being run
    for event in events:
        d, kind = event.data, event.kind
        actor = str(d.get("actor"))
        group = _group_of(groups, actor)
        if kind in ENGINE_FAILURES:
            refused[actor] = _engine_reason(event)
        if kind == "intent_chosen":
            by_llm = d.get("decided_by") == LLM
            decider[actor, str(d["kind"])] = str(d.get("decided_by"))
            chosen_at[actor, str(d["kind"])] = event.tick
            value[group, "decisions.llm" if by_llm else "decisions.scorer"] += 1
            value[group, f"intents.{d['kind']}"] += 1
            if by_llm:
                value[group, "decision_calls"] += 1
                social[group] += d["kind"] not in SELF_INTENTS
        elif kind == "intent_expanded":
            owner[actor] = decider.get((actor, str(d["kind"])), "")
        elif kind == "intent_failed":
            value[group, "planner_failures"] += 1
            key = (actor, str(d["kind"]))
            if decider.get(key) == LLM and caused.pop(actor, None) != d.get("reason"):
                offered = chosen_at.get(key) == event.tick  # offered, but impossible
                value[group, "mechanical_rejections" if offered else "world_change_failures"] += 1
        elif intent_mode and kind == "plan_invalid":
            value[group, "mechanical_rejections"] += 1
            value[group, "decision_calls"] += 1
        elif (
            intent_mode
            and kind == "plan_step"
            and d.get("status") == "failed"
            and refused.pop(actor, None) == d.get("reason")
        ):
            caused[actor] = str(d["reason"])
            if owner.get(actor) == LLM:
                value[group, "mechanical_rejections"] += 1
            elif owner.get(actor) == SCORER:
                value[group, "scorer_rejections"] += 1
    for group in {g for g, _ in value}:
        llm = value[group, "decisions.llm"]
        value[group, "social_share"] = social[group] / llm if llm else 0.0
    rows: list[Row] = []
    for group in sorted(set(groups.values()) | {g for g, _ in value} | {VILLAGE}):
        rows.extend(
            Row(day, f"{M3E}.{group}.{name}", float(value[group, name])) for name in METRICS
        )
    return rows
