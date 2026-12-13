"""Routine decisions: rule-made plans for obvious plan requests, with no LLM call
(REQ-AGT-012; ADR-0021 §1). `routine` returns None when the request goes to the LLM."""

from __future__ import annotations

from dataclasses import dataclass

from pericles.agents.config import PLAN_ACTIONS, RELIEFS
from pericles.agents.executor import EAT, FULL_CARRY, food_at_hand
from pericles.agents.plan import Catalog, Plan, Step
from pericles.agents.view import View
from pericles.core.state import Villager

# Never rule-made: a guard weighing a theft, a villager just stopped, or an invitee whose meeting
# is near (whether to attend is theirs to choose) is the LLM's to decide
ALWAYS_LLM = ("periodic", "dialogue", "saw_take", "interrupted", "meeting_soon")
STANDING_TRIGGERS = frozenset({"idle", "step_completed"})
REASON = "routine"


@dataclass(frozen=True)
class Routine:
    plan: Plan
    rule: str  # "need" | "standing_job" | "full_carry"


def routine(
    view: View,
    villager: Villager,
    triggers: tuple[str, ...],
    catalog: Catalog,
    last_llm_plan: Plan | None,
    failure: str | None,
    in_row: int,
) -> Routine | None:
    config = view.config.routine
    if not config.enabled or in_row >= config.max_in_row or any(t in ALWAYS_LLM for t in triggers):
        return None
    if "need" in triggers or "idle" in triggers:
        plan = _need_plan(view, villager, catalog)
        if plan is not None:
            return Routine(plan, "need")
    if "step_failed" in triggers and failure is not None and failure.startswith(FULL_CARRY):
        goal = last_llm_plan.goal if last_llm_plan is not None else "make room"
        return Routine(Plan(goal=goal, steps=(Step(action="store"),), reason=REASON), "full_carry")
    if triggers and set(triggers) <= STANDING_TRIGGERS:
        plan = _standing_job(view, catalog, last_llm_plan)
        if plan is not None:
            return Routine(plan, "standing_job")
    return None


def _need_plan(view: View, villager: Villager, catalog: Catalog) -> Plan | None:
    """A one-step plan for the routine need furthest past `act_at`, if its relief is possible."""
    config = view.config
    excess = {
        need: view.level(villager, need) - config.act_at[need]
        for need in RELIEFS  # RELIEFS order breaks ties: max keeps the first of equals
        if need in config.routine.needs and need in PLAN_ACTIONS
    }
    due = {need: over for need, over in excess.items() if over >= 0}
    if not due:
        return None
    need = max(due, key=lambda n: due[n])
    if need in catalog.unavailable:
        return None
    if need == EAT and not food_at_hand(view, villager):
        return None  # nothing to eat: the LLM decides where to find food
    return Plan(goal=f"relieve {need}", steps=(Step(action=need),), reason=REASON)


def _standing_job(view: View, catalog: Catalog, last_llm_plan: Plan | None) -> Plan | None:
    """The last LLM plan's final work step again, then a store of its output."""
    if last_llm_plan is None:
        return None
    last = last_llm_plan.steps[-1]
    if last.action not in view.config.routine.repeatable or last.action in catalog.unavailable:
        return None
    if last.target not in catalog.targets.get(last.action, ()):
        return None
    store = Step(action="store", target=_output(view, last))
    return Plan(goal=last_llm_plan.goal, steps=(last, store), reason=REASON)


def _output(view: View, step: Step) -> str | None:
    """The item `step` yields, or None when it is not one item."""
    if step.action == "gather":
        return step.target
    recipe = view.ctx.registry.recipes.get(str(step.target))
    if recipe is not None and len(recipe.outputs) == 1:
        return next(iter(recipe.outputs))
    return None
