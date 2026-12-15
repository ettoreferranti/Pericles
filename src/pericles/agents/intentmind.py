"""Intention minds: each decision goes to the scorer or the LLM, and the intention chosen is
expanded into the plan the executor runs (REQ-AGT-013, REQ-AGT-014; ADR-0026).

`IntentMind` keeps `PlanMind`'s triggers, executor and snapshots, and changes what a fired
decision does: the router (`router.route`) sends it to the scorer or to the LLM. A scorer
choice is expanded and adopted here; the LLM path is `_plan`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pericles.agents.config import RELIEFS, AgentConfig, ticks_for_hours
from pericles.agents.controller import Mind
from pericles.agents.expand import expand
from pericles.agents.intents import Intent
from pericles.agents.memories import Embed
from pericles.agents.plan import AT_STORE, Plan, Step, catalog_for, step_payload
from pericles.agents.planmind import Complete, PlanMind, Record
from pericles.agents.prompt import Template
from pericles.agents.router import LLM, Route, involving, route
from pericles.agents.scorer import score
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core.events import Event
from pericles.core.state import Villager, WorldState
from pericles.llm.config import LLMConfig

ANY_STORE = "every store you may use"  # where an untargeted take or eat fetches from


def emptied(view: View, villager: Villager, step: Step) -> str | None:
    """Why a take or eat step cannot fetch its item now: every store it fetches from holds
    none, since the plan was made. None when one holds some, when the step names no item or
    a store that is gone, or when an eat step's food is already carried; the executor judges
    those."""
    if step.action not in AT_STORE:
        return None
    if step.item is not None:  # it names its store in `target`
        store = view.state.buildings.get(str(step.target))
        if store is None:
            return None
        stores, item, where = [store], step.item, store.id
    elif step.target is not None:  # `target` is the item, fetched from any usable store
        stores, item, where = view.stores(villager), step.target, ANY_STORE
    else:
        return None
    if step.action == "eat" and villager.inventory.count(item) > 0:
        return None
    if any(view.held(b).get(item, 0) > 0 for b in stores):
        return None
    return f"{where} is now empty of {item}"


class IntentMind(PlanMind):
    """A plan mind whose decisions are intentions: its `template` is `intent_template`."""

    def __init__(
        self,
        model: str,
        complete: Complete,
        fallback: Mind,
        config: AgentConfig,
        seed: int,
        template: Template,
        social: Social,
        embed: Embed | None,
        max_enum_values: int = LLMConfig.max_enum_values,
        roles: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(
            model, complete, fallback, config, seed, template, social, embed, max_enum_values,
            roles,
        )  # fmt: skip
        # the decisions routed to the LLM, by villager: the route says why
        self.asked: dict[str, Route] = {}

    # -- Routing -----------------------------------------------------------------------

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        """Note, too, an act of another that involves a villager: its next decision is the
        LLM's (REQ-AGT-014 AC1)."""
        super().observe(state, events)
        kinds = self.config.router.llm_on_events
        for vid, record in self.records.items():
            if involving(events, vid, kinds):
                record.involved = True

    def _routine(
        self, view: View, villager: Villager, record: Record, fired: tuple[str, ...]
    ) -> bool:
        """Route the decision: adopt the scorer's choice, or leave it to the LLM (False).

        `pressing` is a need at or above `act_at`; the periodic re-plan is due once
        `replan_hours` have passed since the last LLM decision (`planned_tick`)."""
        config = self.config
        catalog = catalog_for(view, villager, self._started_today(view, record))
        choice = score(view, villager, catalog, config)
        pressing = any(view.level(villager, r) >= config.act_at[r] for r in RELIEFS)
        replan = ticks_for_hours(view.ctx.config.calendar.tick_minutes, config.replan_hours)
        due = view.tick - record.planned_tick >= replan
        routed = route(fired, record.involved, due, choice, pressing, config.router)
        if routed.by == LLM:
            self.asked[villager.id] = routed
            record.involved = False
            return False
        assert choice is not None  # the router gives the scorer only a choice
        self.asked.pop(villager.id, None)
        plan = expand(view, villager, choice, catalog, config)
        assert isinstance(plan, Plan), plan  # the scorer chose it because it expands now
        self._chosen(villager, choice, routed, fired)
        self._adopt(view, villager, record, choice, plan)
        return True

    def _plan(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> None:
        """The LLM path, not yet built: a decision routed to the LLM is not made, so the
        fallback mind drives the villager; `asked` keeps the router's reason for it."""

    # -- Intentions --------------------------------------------------------------------

    def _chosen(
        self, villager: Villager, intent: Intent, routed: Route, fired: tuple[str, ...]
    ) -> None:
        self._note(
            "intent_chosen",
            actor=villager.id,
            kind=intent.kind,
            fields=dict(intent.fields),
            reason=intent.reason,
            decided_by=routed.by,
            why=routed.why,
            triggers=list(fired),
        )

    def _adopt(
        self, view: View, villager: Villager, record: Record, intent: Intent, plan: Plan
    ) -> None:
        """Make `plan`, the expansion of `intent`, the villager's plan and run it to this
        tick's decision. `planned_tick` stays: it marks the last LLM decision."""
        self._note(
            "intent_expanded",
            actor=villager.id,
            kind=intent.kind,
            steps=[step_payload(s) for s in plan.steps],
        )
        record.intent, record.plan, record.index = intent, plan, 0
        record.pending, record.failure, record.decision = [], None, None
        self._start(view.tick, villager, record)
        self._run(view, villager, record)

    def _step_problem(
        self, view: View, villager: Villager, record: Record, step: Step
    ) -> str | None:
        """An intention's step re-checks, before it is issued, that the store it fetches
        from still holds its item (M3e spec, Settled 4)."""
        return None if record.intent is None else emptied(view, villager, step)

    def _failed(self, tick: int, villager: Villager, record: Record, reason: str) -> None:
        """A failed step of an intention's plan fails the intention: `intent_failed`, the
        reason kept for the next prompt, and the rest of its plan dropped."""
        intent = record.intent
        super()._failed(tick, villager, record, reason)
        if intent is None:
            return
        assert record.plan is not None  # a step failed: there is a plan
        self._note(
            "intent_failed",
            actor=villager.id,
            kind=intent.kind,
            fields=dict(intent.fields),
            reason=reason,
        )
        record.failed_intent = f"{intent.kind}: {reason}"
        record.intent = None
        record.index = len(record.plan.steps)

    def _run(self, view: View, villager: Villager, record: Record) -> None:
        super()._run(view, villager, record)
        if record.plan is None:
            record.intent = None  # the intention ended with its plan

    def _fall_back(
        self, view: View, vid: str, record: Record, reason: str, *, flagged: bool
    ) -> None:
        super()._fall_back(view, vid, record, reason, flagged=flagged)
        record.intent = None
