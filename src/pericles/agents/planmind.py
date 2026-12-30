"""LLM plan minds: triggers, prompts, retries, fallback, agent events (ADR-0018)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, cast

from pericles.agents.config import (
    RELIEFS,
    TRIGGERS,
    AgentConfig,
    ticks_for_hours,
    witness_range,
)
from pericles.agents.controller import WATCHED, Mind, failed_event
from pericles.agents.executor import Progress, advance, begin
from pericles.agents.intents import Intent
from pericles.agents.memories import Embed, recall
from pericles.agents.plan import (
    WATCH_ACTIONS,
    Catalog,
    Plan,
    Step,
    catalog_for,
    check_plan,
    normalised,
    plan_schema,
    resolved,
    step_payload,
    talk_limit,
    without_ignored_targets,
)
from pericles.agents.prompt import (
    Recall,
    Situation,
    Template,
    involved,
    load_template,
    plan_messages,
    query_text,
)
from pericles.agents.reflection import (
    REFLECT_KIND,
    REFLECT_PARTS,
    Reflection,
    apply_reflection,
    check_reflection,
    living_updates,
    reflection_messages,
)
from pericles.agents.routine import routine
from pericles.agents.scripted import ScriptedMind
from pericles.agents.social import Social
from pericles.agents.view import Decision, View
from pericles.core.events import Event
from pericles.core.life import sleeping
from pericles.core.state import Villager, WorldState
from pericles.core.watch import AT_BUILDING
from pericles.llm.config import LLMConfig
from pericles.llm.types import Message, Request, Result

Complete = Callable[[Sequence[Request]], list[Result]]
IDLE, STEP_COMPLETED, STEP_FAILED, NEED, PERIODIC, DIALOGUE, SAW_TAKE, INTERRUPTED, MEETING_SOON = (
    TRIGGERS
)
KIND = "plan"
REFLECTION_NOTES = ("reflected", "reflection_invalid")  # the notes a reflection call makes
STALLED = "the plan made no progress"
SEED_BYTES = 4  # request seeds are unsigned 32-bit integers
SEED_SPACE = 1 << (8 * SEED_BYTES)  # 8 bits a byte


def seed_for(run_seed: int, villager: str, tick: int) -> int:
    digest = hashlib.sha256(f"{run_seed}:{villager}:{tick}".encode()).digest()
    return int.from_bytes(digest[:SEED_BYTES], "big")


def _optional(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _dump(plan: Plan) -> dict[str, Any]:
    return {**plan.model_dump(mode="json"), "steps": [step_payload(s) for s in plan.steps]}


def _intent(data: Any) -> Intent | None:
    return None if data is None else Intent.model_validate(data)


def _dump_intent(intent: Intent | None) -> dict[str, Any] | None:
    return None if intent is None else intent.model_dump(mode="json")


@dataclass
class Record:
    """One villager's plan state; everything but `decision` is saved (ADR-0018 §7).

    `rejected` holds an engine failure seen since the step last ran; the step fails with it
    on its next run unless it turns out done (research someone else finished, say).
    `dialogues_today` counts the dialogues started on day `dialogue_day` (REQ-SOC-001 AC3);
    `dialogue_at` is when a dialogue that agreed or noted something fires `dialogue`.
    `last_llm_plan` is the plan the LLM last made (what a standing job repeats) and
    `routine_in_row` counts the routine plans since (REQ-AGT-012).
    `meetings_soon` holds the pending meetings `meeting_soon` has fired for (ADR-0025).
    Intent mode only (ADR-0026): `intent` is the intention the plan expands, `interrupted` one
    a need cut short, `failed_intent` the last that failed ('<kind>: <reason>', for the next
    prompt), `rest_until` the end of a rest after an LLM failure, and `involved` whether an
    act of another reached this villager since its last LLM decision. `llm_intent` says the
    plan running is an LLM intention's, `until` is when that intention's watch hours end, and
    `site_need` what the house of a build_my_house plan still needed when it was expanded.
    """

    plan: Plan | None = None
    index: int = 0
    progress: Progress = field(default_factory=Progress)
    planned_tick: int = 0
    pending: list[str] = field(default_factory=list)
    failure: str | None = None
    above: list[str] = field(default_factory=list)
    urgent: list[str] = field(default_factory=list)
    fallback_until: int = 0
    rejected: str | None = None
    dialogues_today: int = 0
    dialogue_day: int = 0
    dialogue_at: int | None = None
    last_llm_plan: Plan | None = None
    routine_in_row: int = 0
    meetings_soon: list[str] = field(default_factory=list)
    intent: Intent | None = None
    interrupted: Intent | None = None
    failed_intent: str | None = None
    rest_until: int = 0
    involved: bool = False
    llm_intent: bool = False
    until: int | None = None
    site_need: int | None = None
    decision: Decision | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": None if self.plan is None else _dump(self.plan),
            "index": self.index,
            "progress": self.progress.to_dict(),
            "planned_tick": self.planned_tick,
            "pending": list(self.pending),
            "failure": self.failure,
            "above": list(self.above),
            "urgent": list(self.urgent),
            "fallback_until": self.fallback_until,
            "rejected": self.rejected,
            "dialogues_today": self.dialogues_today,
            "dialogue_day": self.dialogue_day,
            "dialogue_at": self.dialogue_at,
            "last_llm_plan": None if self.last_llm_plan is None else _dump(self.last_llm_plan),
            "routine_in_row": self.routine_in_row,
            "meetings_soon": list(self.meetings_soon),
            "intent": _dump_intent(self.intent),
            "interrupted": _dump_intent(self.interrupted),
            "failed_intent": self.failed_intent,
            "rest_until": self.rest_until,
            "involved": self.involved,
            "llm_intent": self.llm_intent,
            "until": self.until,
            "site_need": self.site_need,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Record:
        plan, last = data["plan"], data.get("last_llm_plan")
        return cls(
            plan=None if plan is None else Plan.model_validate(plan),
            index=int(data["index"]),
            progress=Progress.from_dict(data["progress"]),
            planned_tick=int(data["planned_tick"]),
            pending=[str(t) for t in data["pending"]],
            failure=_optional(data["failure"]),
            above=[str(r) for r in data["above"]],
            urgent=[str(r) for r in data.get("urgent", [])],  # absent in M2b snapshots
            fallback_until=int(data["fallback_until"]),
            rejected=_optional(data["rejected"]),
            dialogues_today=int(data.get("dialogues_today", 0)),  # absent before M3a
            dialogue_day=int(data.get("dialogue_day", 0)),
            dialogue_at=_optional_int(data.get("dialogue_at")),
            last_llm_plan=None if last is None else Plan.model_validate(last),
            routine_in_row=int(data.get("routine_in_row", 0)),  # absent before M3b
            meetings_soon=[str(m) for m in data.get("meetings_soon", [])],  # absent before M3d
            intent=_intent(data.get("intent")),  # the intent fields are absent before M3e
            interrupted=_intent(data.get("interrupted")),
            failed_intent=_optional(data.get("failed_intent")),
            rest_until=int(data.get("rest_until", 0)),
            involved=bool(data.get("involved", False)),
            llm_intent=bool(data.get("llm_intent", False)),
            until=_optional_int(data.get("until")),
            site_need=_optional_int(data.get("site_need")),
        )


class PlanMind:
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
        self.max_enum_values = max_enum_values
        self.roles = dict(roles or {})  # call kind -> the model key serving it (REQ-LLM-010)
        self.model = model
        self.complete = complete
        self.fallback = fallback
        self.config = config
        self.seed = seed
        self.template = template
        self.social = social
        self.embed = embed
        self.reflect_template = load_template(config.reflection_template, REFLECT_PARTS)
        self.records: dict[str, Record] = {}
        self._events: list[tuple[str, dict[str, Any]]] = []
        self._watch_step: set[str] = set()  # villagers whose decided step is a watch step
        self._talks: dict[str, tuple[str, str]] = {}  # initiator -> (partner, plan goal), this tick
        self._woken: set[str] = set()  # villagers a trigger fired for in `observe`

    # -- Planner -----------------------------------------------------------------------

    def prepare(self, view: View, villagers: Sequence[Villager]) -> None:
        alive = view.state.villagers
        self.records = {vid: r for vid, r in self.records.items() if vid in alive}
        asks: dict[str, tuple[str, ...]] = {}
        for villager in villagers:
            record = self.records.setdefault(villager.id, Record())
            record.decision = None
            if record.dialogue_at is not None and view.tick >= record.dialogue_at:
                record.pending.append(DIALOGUE)
                record.dialogue_at = None
            if view.tick < record.fallback_until:
                continue
            had_plan = record.plan is not None
            self._run(view, villager, record)
            fired = self._fired(view, villager, record)
            if fired and had_plan and self._stalled(view, record):
                # Asking again would likely get the same plan and the same failure every
                # tick or two (ADR-0018 §5). `pending` keeps step_failed for the next ask.
                self._fall_back(view, villager.id, record, STALLED, flagged=False)
                continue
            if not fired:
                continue
            if self._routine(view, villager, record, fired):
                continue
            asks[villager.id] = fired
        if asks:
            self._plan(view, asks)

    def decide(self, view: View, villager: Villager) -> Decision | None:
        record = self.records.get(villager.id)
        self._watch_step.discard(villager.id)
        if record is None or record.plan is None or view.tick < record.fallback_until:
            return self.fallback.decide(view, villager)
        if record.plan.steps[record.index].action in WATCH_ACTIONS:
            self._watch_step.add(villager.id)
        return record.decision

    def on_watch_step(self, vid: str) -> bool:
        """Whether the plan step behind the last `decide` for `vid` is a watch step: a watch
        belongs to its step, so the controller ends it when this is False (REQ-SOC-021)."""
        return vid in self._watch_step

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        """Note engine failures; the step they hit is judged on its next run (`_run`).

        Records of the dead go here too, so a snapshot never carries one (Review Focus 3).
        """
        alive = state.villagers
        self.records = {vid: r for vid, r in self.records.items() if vid in alive}
        for event in events:
            if event.kind not in WATCHED or not failed_event(event):
                continue
            record = self.records.get(str(event.data.get("actor")))
            if record is None or record.plan is None or record.rejected is not None:
                continue
            reason = event.data.get("reason", event.kind)
            record.rejected = f"{event.kind}: {reason}"
            record.progress.issued = False  # what was sent did not happen; it is not done
        self._observe_acts(state, events)

    def _observe_acts(self, state: WorldState, events: Sequence[Event]) -> None:
        """Fire `interrupted` for a villager another stopped, and `saw_take` for each guard or
        patroller within `watch_radius` of a take that starts (REQ-SOC-022)."""
        for event in events:
            if event.kind == "work_interrupted" and event.data.get("cause") == "intervened":
                self._fire(str(event.data["actor"]), INTERRUPTED)
            elif event.kind == "take_started":
                taker = state.villagers.get(str(event.data["actor"]))
                if taker is None:
                    continue
                for vid in sorted(self.records):
                    watcher = state.villagers[vid]
                    guarding = watcher.watch is not None and watcher.watch.mode in AT_BUILDING
                    if (
                        vid != taker.id
                        and guarding
                        and not sleeping(watcher)
                        and watcher.pos.manhattan(taker.pos) <= witness_range(self.config, watcher)
                    ):
                        self._fire(vid, SAW_TAKE)

    def _fire(self, vid: str, trigger: str) -> None:
        record = self.records.get(vid)
        if record is not None and trigger not in record.pending:
            record.pending.append(trigger)
            self._woken.add(vid)

    def take_woken(self) -> set[str]:
        """The villagers `observe` fired a trigger for since the last call: the controller
        asks them again at once, not after their idle pause."""
        out, self._woken = self._woken, set()
        return out

    def take_events(self) -> list[tuple[str, dict[str, Any]]]:
        out, self._events = self._events, []
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"records": {vid: self.records[vid].to_dict() for vid in sorted(self.records)}}

    def parse(self, data: Mapping[str, Any]) -> object:
        return {str(vid): Record.from_dict(r) for vid, r in data["records"].items()}

    def restore(self, parsed: object) -> None:
        self.records = cast(dict[str, Record], parsed)

    # -- Dialogue ----------------------------------------------------------------------

    def take_talks(self) -> list[tuple[str, str, str]]:
        """This tick's `(initiator, partner, goal)` talk requests, by initiator; the goal is
        that of the plan holding the talk step."""
        out = [(vid, partner, goal) for vid, (partner, goal) in sorted(self._talks.items())]
        self._talks = {}
        return out

    def talk_failed(self, view: View, vid: str, reason: str) -> None:
        """The talk step `vid` asked for this tick cannot happen."""
        self._failed(view.tick, view.state.villagers[vid], self.records[vid], reason)

    def talked(self, view: View, vid: str, turns: int) -> None:
        """`vid` started a dialogue of `turns` turns now; its talk step waits them out."""
        record = self.records[vid]
        record.progress.issued, record.progress.count = True, turns
        record.progress.start = view.tick
        record.dialogues_today = self._started_today(view, record) + 1
        record.dialogue_day = self._day(view)

    def fire_dialogue(self, vid: str, at: int) -> None:
        """A dialogue `vid` took part in agreed or noted something: ask again at tick `at`,
        when the initiator's busy time is over."""
        self.records.setdefault(vid, Record()).dialogue_at = at

    @staticmethod
    def _day(view: View) -> int:
        return view.tick // view.ctx.config.calendar.ticks_per_day

    def _started_today(self, view: View, record: Record) -> int:
        return record.dialogues_today if record.dialogue_day == self._day(view) else 0

    # -- Reflection --------------------------------------------------------------------

    def reflect(self, view: View, villagers: Sequence[Villager]) -> None:
        """One reflection request per villager, in one batch and with no retries (REQ-AGT-007)."""
        if not villagers:
            return
        template, state = self.reflect_template, view.state
        batch = [
            Request(
                REFLECT_KIND,
                v.id,
                view.tick,
                self.model,
                reflection_messages(view, v, self.social, template),
                seed_for(self.seed, v.id, view.tick),
                output=Reflection,
                template=template.version,
            )
            for v in villagers
        ]
        by_id = {v.id: v for v in villagers}
        checked: list[tuple[str, Reflection | None, str | None]] = []
        for result in self.complete(batch):
            vid = result.request.villager
            value = cast(Reflection | None, result.value)
            if result.backend_error is not None:
                error: str | None = f"backend: {result.backend_error}"
            else:
                error = result.error
            if error is None and value is not None:
                error = check_reflection(value, by_id[vid], state, self.config)
            checked.append((vid, value, error))
        # One embed call for the batch, before anything is applied: all or nothing.
        texts = [
            m.text
            for _, value, error in checked
            if value is not None and error is None
            for m in value.memories
        ]
        self.social.ensure_vectors(texts, view.tick, self.embed)
        for vid, value, error in checked:
            if error is not None or value is None:
                self._note("reflection_invalid", actor=vid, error=error)
                continue
            # Already embedded above; None keeps a failed live embed from being retried.
            apply_reflection(value, vid, view.tick, self.social, state, self.config, None)
            self._note(
                "reflected",
                actor=vid,
                memories=len(value.memories),
                opinion_updates=len(living_updates(value, state)),
                goals=list(self.social.goals[vid]),
            )

    # -- Steps -------------------------------------------------------------------------

    def _note(self, kind: str, /, **data: Any) -> None:
        call_kind = REFLECT_KIND if kind in REFLECTION_NOTES else KIND
        model = self.roles.get(call_kind, self.model)
        self._events.append((kind, {"model": model, **data}))

    def _start(self, tick: int, villager: Villager, record: Record) -> None:
        assert record.plan is not None
        steps = record.plan.steps
        record.rejected = None
        if record.index < len(steps):
            record.progress = begin(tick, villager, steps[record.index])
        else:
            record.progress = Progress()

    def _failed(self, tick: int, villager: Villager, record: Record, reason: str) -> None:
        assert record.plan is not None
        step = record.plan.steps[record.index]
        self._note(
            "plan_step",
            actor=villager.id,
            index=record.index,
            action=step.action,
            target=step.target,
            item=step.item,
            status="failed",
            reason=reason,
        )
        record.failure = reason
        record.pending.append(STEP_FAILED)
        record.index += 1
        self._start(tick, villager, record)

    def _run(self, view: View, villager: Villager, record: Record) -> None:
        """Advance the plan past finished or failed steps to this tick's decision."""
        self._talks.pop(villager.id, None)
        while record.plan is not None:
            steps = record.plan.steps
            if record.index >= len(steps):
                record.plan = None
                record.pending.append(IDLE)
                return
            step = steps[record.index]
            outcome = advance(view, villager, step, record.progress)
            if outcome.done:
                self._note(
                    "plan_step",
                    actor=villager.id,
                    index=record.index,
                    action=step.action,
                    target=step.target,
                    item=step.item,
                    status="done",
                )
                record.pending.append(STEP_COMPLETED)
                record.index += 1
                self._start(view.tick, villager, record)
                continue
            failed = record.rejected
            if failed is None:
                failed = self._step_problem(view, villager, record, step)
            if failed is None:
                failed = outcome.failed
            limit, started = self.config.dialogues_per_day, self._started_today(view, record)
            if failed is None and outcome.talk is not None and started >= limit:
                failed = talk_limit(limit, started)
            if failed is not None:
                self._failed(view.tick, villager, record, failed)
                continue
            record.decision = outcome.decision
            if outcome.talk is not None:
                assert record.plan is not None  # the loop runs only while there is a plan
                self._talks[villager.id] = (outcome.talk, record.plan.goal)
            return

    def _step_problem(
        self, view: View, villager: Villager, record: Record, step: Step
    ) -> str | None:
        """Why the current, unfinished step cannot go on, found before it is issued; None to
        leave it to the executor. A plan mind finds nothing: an intention mind re-checks."""
        return None

    def _stalled(self, view: View, record: Record) -> bool:
        """A step failed, none completed, and the plan is younger than stall_hours."""
        stall = ticks_for_hours(view.ctx.config.calendar.tick_minutes, self.config.stall_hours)
        return (
            STEP_FAILED in record.pending
            and STEP_COMPLETED not in record.pending
            and view.tick - record.planned_tick < stall
        )

    def _fired(self, view: View, villager: Villager, record: Record) -> tuple[str, ...]:
        fired = set(record.pending)
        if record.plan is None:
            fired.add(IDLE)
        levels = {r: view.level(villager, r) for r in RELIEFS}
        now = [r for r in RELIEFS if levels[r] >= self.config.act_at[r]]
        urgent = [r for r in RELIEFS if levels[r] >= self.config.urgent_at[r]]
        if set(now) - set(record.above) or set(urgent) - set(record.urgent):
            fired.add(NEED)
        record.above, record.urgent = now, urgent
        replan = ticks_for_hours(view.ctx.config.calendar.tick_minutes, self.config.replan_hours)
        if record.plan is not None and view.tick - record.planned_tick >= replan:
            fired.add(PERIODIC)
        if self._meeting_soon(view, villager, record):
            fired.add(MEETING_SOON)
        elif MEETING_SOON not in record.pending:
            fired.discard(MEETING_SOON)  # it lapsed with its meetings
        return tuple(t for t in TRIGGERS if t in fired and t in self.config.triggers)

    def _meeting_soon(self, view: View, villager: Villager, record: Record) -> bool:
        """Fire `meeting_soon` for the meetings `_soon` finds, once each: their ids are kept,
        and the trigger goes to `pending`, so a stalled plan's fallback keeps it for the next
        ask. Meetings no longer pending are forgotten, and a kept trigger lapses with the last of
        them, so no ask gives it as a reason with no meeting near."""
        pending = view.state.meetings.pending
        record.meetings_soon = [m for m in record.meetings_soon if m in pending]
        if not record.meetings_soon and MEETING_SOON in record.pending:
            record.pending.remove(MEETING_SOON)
        due = self._soon(view, villager, record)
        if not due:
            return False
        record.meetings_soon += due
        if MEETING_SOON not in record.pending:
            record.pending.append(MEETING_SOON)
        return True

    def _soon(self, view: View, villager: Villager, record: Record) -> list[str]:
        """The meetings inviting an awake `villager` that start within `meeting_soon_hours`
        and have not fired `meeting_soon` for them yet (ADR-0025 decision 13)."""
        if MEETING_SOON not in self.config.triggers or sleeping(villager):
            return []
        soon = ticks_for_hours(
            view.ctx.config.calendar.tick_minutes, self.config.meeting_soon_hours
        )
        return [
            m.id
            for m in view.meetings_for(villager)
            if 0 < m.at_tick - view.tick <= soon and m.id not in record.meetings_soon
        ]

    def meeting_soon_due(self, view: View, villager: Villager) -> bool:
        """Whether `prepare` would fire `meeting_soon` for `villager` now: the controller makes
        a walking or working villager due for it (R23a). Not during a fallback window, when
        `prepare` asks nothing."""
        record = self.records.get(villager.id, Record())
        return view.tick >= record.fallback_until and bool(self._soon(view, villager, record))

    def step_due(self, view: View, villager: Villager) -> bool:
        """Whether the villager's step is a project's build whose hours are up while the work
        goes on: the controller makes a working villager due for it, as the plan then moves on."""
        record = self.records.get(villager.id)
        if record is None or record.plan is None or villager.activity is None:
            return False
        if view.tick < record.fallback_until or record.index >= len(record.plan.steps):
            return False
        step, progress = record.plan.steps[record.index], record.progress
        if step.action != "build" or step.hours is None or not progress.issued:
            return False
        hours = ticks_for_hours(view.ctx.config.calendar.tick_minutes, step.hours)
        return view.tick >= progress.base + hours

    # -- Planning ----------------------------------------------------------------------

    def _routine(
        self, view: View, villager: Villager, record: Record, fired: tuple[str, ...]
    ) -> bool:
        """Adopt a rule-made plan for an obvious decision; False sends the ask to the LLM.

        `planned_tick` stays: the periodic re-plan counts from the last LLM plan. A routine
        plan that ends at once leaves `pending` as `_run` set it; the chain of routine plans
        is bounded by `routine_in_row` (`max_in_row`) and by the periodic re-plan.
        """
        if not view.config.routine.enabled:
            return False
        replan = ticks_for_hours(view.ctx.config.calendar.tick_minutes, self.config.replan_hours)
        if record.last_llm_plan is not None and view.tick - record.planned_tick >= replan:
            return False  # the periodic re-plan is due: the LLM decides, not a standing job
        catalog = catalog_for(view, villager, self._started_today(view, record))
        found = routine(
            view, villager, fired, catalog, record.last_llm_plan, record.failure,
            record.routine_in_row,
        )  # fmt: skip
        if found is None:
            return False
        plan = found.plan
        self._note(
            "plan_routine",
            actor=villager.id,
            triggers=list(fired),
            rule=found.rule,
            goal=plan.goal,
            steps=[step_payload(s) for s in plan.steps],
        )
        record.plan, record.index = plan, 0
        record.pending, record.failure, record.decision = [], None, None
        record.routine_in_row += 1
        self._start(view.tick, villager, record)
        self._run(view, villager, record)
        return True

    def _situations(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> dict[str, Situation]:
        """Each asking villager's situation and recall; one embed call covers every query
        and every memory still without a vector."""
        villagers, social, config = view.state.villagers, self.social, self.config
        bare: dict[str, tuple[Situation, frozenset[str], str]] = {}
        for vid in sorted(asks):
            record = self.records[vid]
            situation = Situation(asks[vid], record.plan, record.index, record.failure)
            who = involved(view, villagers[vid], record.plan, config.perception_radius)
            query = query_text(situation, [villagers[o].name for o in sorted(who)])
            bare[vid] = (situation, who, query)
        texts = [q for _, _, q in bare.values()]
        texts += [m.text for vid in bare for m in social.memories.of(vid)]
        social.ensure_vectors(texts, view.tick, self.embed)
        per_hour = ticks_for_hours(view.ctx.config.calendar.tick_minutes, 1.0)
        out: dict[str, Situation] = {}
        for vid, (situation, who, query) in bare.items():
            vector = social.vectors.get(query)
            memories = recall(social, vid, view.tick, vector, who, config, per_hour)
            opinions = tuple(
                (other, villagers[other].name, opinion)
                for other, opinion in sorted(social.opinions.of(vid).items())
                if other in who
            )
            remembered = Recall(social.goals.get(vid, ()), tuple(memories), opinions)
            out[vid] = replace(situation, recall=remembered)
        return out

    def _plan(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> None:
        villagers = view.state.villagers
        catalogs: dict[str, Catalog] = {}
        names = {vid: v.name for vid, v in villagers.items()}
        batch: list[Request] = []
        situations = self._situations(view, asks)
        for vid in sorted(asks):
            villager = villagers[vid]
            catalogs[vid] = catalog_for(
                view, villager, self._started_today(view, self.records[vid])
            ).for_template(self.template.version)
            situation = situations[vid]
            messages = plan_messages(view, villager, situation, catalogs[vid], self.template)
            batch.append(
                Request(
                    KIND,
                    vid,
                    view.tick,
                    self.model,
                    messages,
                    seed_for(self.seed, vid, view.tick),
                    output=Plan,
                    template=self.template.version,
                    schema=plan_schema(catalogs[vid], self.max_enum_values),
                )
            )
        adopted: dict[str, tuple[Plan, int]] = {}
        dropped: dict[str, tuple[str, bool]] = {}
        notes: list[tuple[str, dict[str, Any]]] = []
        while batch:
            retry: list[Request] = []
            for result in self.complete(batch):
                request, vid = result.request, result.request.villager
                if result.backend_error is not None:
                    dropped[vid] = (f"backend: {result.backend_error}", True)
                    continue
                error = result.error
                plan = cast(Plan | None, result.value)
                if plan is not None:
                    plan = normalised(plan)
                    plan = resolved(plan, catalogs[vid], names)
                if error is None and plan is not None:
                    error = check_plan(plan, catalogs[vid], self.config.max_plan_steps)
                if error is None and plan is not None:
                    adopted[vid] = (without_ignored_targets(plan), request.attempt)
                    continue
                notes.append(
                    (
                        "plan_invalid",
                        {
                            "model": request.model,
                            "actor": vid,
                            "attempt": request.attempt,
                            "error": error,
                        },
                    )
                )
                if request.attempt < self.config.max_retries:
                    retry.append(self._retry(request, result.text, str(error)))
                else:
                    attempts = request.attempt + 1
                    dropped[vid] = (f"invalid output after {attempts} attempts: {error}", False)
            batch = retry
        self._events.extend(notes)
        for vid in sorted(asks):
            villager, record = villagers[vid], self.records[vid]
            if vid in adopted:
                plan, retries = adopted[vid]
                self._note(
                    "plan_made",
                    actor=vid,
                    triggers=list(asks[vid]),
                    goal=plan.goal,
                    steps=[step_payload(s) for s in plan.steps],
                    reason=plan.reason,
                    retries=retries,
                    template=self.template.version,
                )
                record.plan, record.index, record.planned_tick = plan, 0, view.tick
                record.last_llm_plan, record.routine_in_row = plan, 0
                record.pending, record.failure, record.decision = [], None, None
                self._start(view.tick, villager, record)
                self._run(view, villager, record)
                if record.plan is None:
                    # It ended or failed at once (Review Focus 1). `pending` keeps what the
                    # steps fired (step_failed), so the ask after the window says why.
                    self._fall_back(view, vid, record, "the plan gave nothing to do", flagged=False)
                else:
                    # The model already saw this tick; steps settled now must not ask again.
                    # `failure` stays so a later prompt can still mention it.
                    record.pending = []
                continue
            reason, flagged = dropped[vid]
            record.pending = []
            self._fall_back(view, vid, record, reason, flagged=flagged)

    def _fall_back(
        self, view: View, vid: str, record: Record, reason: str, *, flagged: bool
    ) -> None:
        """The scripted mind drives this villager for fallback_hours (REQ-AGT-005 AC2)."""
        hours = self.config.fallback_hours
        self._note("mind_fallback", actor=vid, reason=reason, flagged=flagged)
        self._talks.pop(vid, None)  # no plan, no talk step: the scripted mind decides
        record.plan, record.decision, record.rejected = None, None, None
        record.fallback_until = view.tick + ticks_for_hours(
            view.ctx.config.calendar.tick_minutes, hours
        )

    def _retry(self, request: Request, text: str, error: str) -> Request:
        follow = self.template.retry.substitute(error=error)
        messages = (*request.messages, Message("assistant", text), Message("user", follow))
        return replace(request, messages=messages, attempt=request.attempt + 1)


def plan_minds(
    models: Iterable[str],
    complete: Complete,
    config: AgentConfig,
    seed: int,
    social: Social,
    embed: Embed | None,
    max_enum_values: int = LLMConfig.max_enum_values,
    roles: Mapping[str, str] | None = None,
) -> dict[str, PlanMind]:
    """One plan mind per model key, sharing the gateway, the social state and the fallback."""
    template = load_template(config.plan_template)
    return {
        key: PlanMind(
            key,
            complete,
            ScriptedMind(),
            config,
            seed,
            template,
            social,
            embed,
            max_enum_values,
            roles,
        )
        for key in sorted(models)
    }
