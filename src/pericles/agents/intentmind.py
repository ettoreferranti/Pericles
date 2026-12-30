"""Intention minds: each decision goes to the scorer or the LLM, and the intention chosen is
expanded into the plan the executor runs (REQ-AGT-013, REQ-AGT-014; ADR-0026).

`IntentMind` keeps `PlanMind`'s triggers, executor and snapshots, and changes what a fired
decision does: the router (`router.route`) sends it to the scorer or to the LLM. A scorer
choice is expanded and adopted at once; the LLM path (`_plan`) sends one schema-constrained
request per villager, retries invalid output and, when no valid answer comes, rests the
villager (`rest_until`) with no LLM ask until the rest is over (M3e spec, Settled 2 and 3).

An LLM intention runs until its steps are done: the periodic re-plan waits for its end, and
only a need newly at `urgent_at` or an LLM trigger cuts in. An urgent need's relief is the
scorer's; the interrupted intention is then re-expanded if it still can be. A watch ends when
its hours are over (`until`), though its last watch step would run longer.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

from pericles.agents.config import RELIEFS, AgentConfig, ticks_for_hours
from pericles.agents.controller import Mind
from pericles.agents.expand import expand, house_need, still_possible
from pericles.agents.intent_prompt import intent_messages
from pericles.agents.intents import CARRY_ON, Intent, Menu, menu_for, menu_schema, parse_intent
from pericles.agents.memories import Embed
from pericles.agents.plan import AT_STORE, Catalog, Plan, Step, catalog_for, step_payload
from pericles.agents.planmind import (
    KIND,
    PERIODIC,
    STALLED,
    STEP_COMPLETED,
    STEP_FAILED,
    Complete,
    PlanMind,
    Record,
    seed_for,
)
from pericles.agents.prompt import Template, load_template
from pericles.agents.router import LLM, NO_RELIEF, SCORER, Route, involving, route
from pericles.agents.scorer import Failed, intent_key, relieves, scored
from pericles.agents.scripted import ScriptedMind
from pericles.agents.social import Social
from pericles.agents.view import Decision, View
from pericles.core.events import Event
from pericles.core.intents import Wait
from pericles.core.life import sleeping
from pericles.core.state import Villager, WorldState
from pericles.llm.config import LLMConfig
from pericles.llm.types import Request

ANY_STORE = "every store you may use"  # where an untargeted take or eat fetches from
MODE = "intent"  # the `mode` of an intention mind's `mind_fallback`; plan mode's has none
MEETING_CALL = "trigger:meeting_soon"  # the route's reason for a meeting call (router.route)
RESTING = "resting"  # why the scorer decides a no-relief moment: the LLM is resting
URGENT = "urgent"  # why a relief cuts an LLM intention short: a need newly at urgent_at
NOTHING = "the intention gave nothing to do"
BUILD = "build_my_house"  # the intention whose build step may need several loads
TALK = "talk"
ABOUT = "about"  # the field of a talk intention that says what it is about
HOURS = "hours"  # the field of a watch intention that says how long it lasts


def decoded(text: str, menu: Menu) -> Intent | str:
    """The intention a model's answer names, or why the answer is not one on `menu`."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return f"not valid JSON: {error}"
    if not isinstance(data, dict):
        return "the answer must be one JSON object"
    return parse_intent(data, menu)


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
        self._choices: dict[str, Intent | None] = {}  # the scorer's choice at each LLM ask
        self._urgent: dict[str, set[str]] = {}  # the needs newly at urgent_at now, by villager
        self._builds: dict[str, tuple[str, Plan]] = {}  # a build step just failed: why, plan
        # the intentions that failed, by villager: the scorer does not choose them again
        # with the same plan before `retry_after_hours` (saved with the records)
        self.failures: dict[str, dict[str, Failed]] = {}

    # -- Snapshots ---------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        failures = {
            vid: {
                key: {"tick": f.tick, "steps": [s.model_dump(mode="json") for s in f.steps]}
                for key, f in sorted(self.failures[vid].items())
            }
            for vid in sorted(self.failures)
        }
        return {**super().to_dict(), "failures": failures}

    def parse(self, data: Mapping[str, Any]) -> object:
        failures = {
            str(vid): {
                str(key): Failed(int(f["tick"]), tuple(Step.model_validate(s) for s in f["steps"]))
                for key, f in by_key.items()
            }
            for vid, by_key in data.get("failures", {}).items()  # absent before Task 14
        }
        return super().parse(data), failures

    def restore(self, parsed: object) -> None:
        records, failures = cast(tuple[object, dict[str, dict[str, Failed]]], parsed)
        super().restore(records)
        self.failures = failures

    # -- Routing -----------------------------------------------------------------------

    def decide(self, view: View, villager: Villager) -> Decision | None:
        """With no plan (resting after an LLM failure) the villager waits in place: the
        scripted mind, with its opportunist and couple rules, never drives it (Settled 3)."""
        record = self.records.get(villager.id)
        if record is None or record.plan is None:
            self._watch_step.discard(villager.id)
            return Decision(Wait(villager.id))
        return super().decide(view, villager)

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        """Note, too, an act of another that involves a villager: its next decision is the
        LLM's (REQ-AGT-014 AC1). A villager whose watch hours are over is asked at once."""
        super().observe(state, events)
        alive = state.villagers
        self.asked = {vid: r for vid, r in self.asked.items() if vid in alive}
        self.failures = {vid: f for vid, f in self.failures.items() if vid in alive}
        kinds = self.config.router.llm_on_events
        for vid, record in self.records.items():
            if involving(events, vid, kinds):
                record.involved = True
            if self._running(record) and record.until is not None and state.tick >= record.until:
                self._woken.add(vid)

    @staticmethod
    def _running(record: Record) -> bool:
        """Whether an LLM intention's plan is running."""
        return record.llm_intent and record.plan is not None

    def _fired(self, view: View, villager: Villager, record: Record) -> tuple[str, ...]:
        """PlanMind's triggers, less `periodic` while an LLM intention runs or waits for a
        relief to end; it notes a need newly at urgent_at."""
        before = set(record.urgent)
        fired = super()._fired(view, villager, record)
        self._urgent.pop(villager.id, None)
        if set(record.urgent) - before:
            self._urgent[villager.id] = set(record.urgent) - before
        if self._running(record) or record.interrupted is not None:
            return tuple(t for t in fired if t != PERIODIC)
        return fired

    def _stalled(self, view: View, record: Record) -> bool:
        """Never the scripted mind's: an LLM intention failing at once rests when it ends
        (`_ended`), and a scorer intention's failure goes to the router."""
        return False

    def _routine(
        self, view: View, villager: Villager, record: Record, fired: tuple[str, ...]
    ) -> bool:
        """Route the decision: adopt the scorer's choice, or leave it to the LLM (False).

        `unrelieved` are the needs at or above `act_at` with no relief the scorer may choose
        (`scorer.scored`); none count while the scorer's choice relieves an urgent need, which
        goes first. The periodic re-plan is due once `replan_hours` have passed since the
        last LLM decision (`planned_tick`). While an LLM intention runs only an LLM trigger or
        an urgent need is a decision. Inside a rest after an LLM failure the LLM is not asked:
        a no-relief decision the scorer can make falls to it (Settled 3), any other keeps
        the villager as it is."""
        config = self.config
        catalog = catalog_for(view, villager, self._started_today(view, record))
        found_choice = scored(view, villager, catalog, config, self._recent(view, villager.id))
        choice, unrelieved = found_choice.choice, found_choice.unrelieved
        urgent = [r for r in RELIEFS if view.level(villager, r) >= config.urgent_at[r]]
        if relieves(choice, (r for r in urgent if r not in unrelieved)):
            unrelieved = ()  # an urgent need the scorer relieves goes first
        cuts = False  # whether this decision interrupts a running LLM intention
        if self._running(record):
            found = self._mid_intention(villager, fired, choice, unrelieved)
            if found is None:
                return True  # the intention goes on
            routed, cuts = found
        else:
            replan = ticks_for_hours(view.ctx.config.calendar.tick_minutes, config.replan_hours)
            due = view.tick - record.planned_tick >= replan
            routed = route(fired, record.involved, due, choice, unrelieved, config.router)
        if routed.by == LLM and view.tick < record.rest_until:
            if routed.why == MEETING_CALL and not sleeping(villager):
                record.rest_until = view.tick  # a meeting call cuts the rest: the LLM is asked
            elif not (routed.why.startswith(NO_RELIEF) and choice is not None):
                self.asked.pop(villager.id, None)
                return True  # no ask: a running intention goes on uninterrupted
            else:
                routed = Route(SCORER, RESTING)  # the fallback is the scorer only
        if routed.by == LLM:
            if cuts:
                record.interrupted = record.intent
            self.asked[villager.id] = routed
            self._choices[villager.id] = choice
            return False
        assert choice is not None  # the router gives the scorer only a choice
        if cuts:
            record.interrupted = record.intent
        self.asked.pop(villager.id, None)
        self._by_scorer(view, villager, record, choice, catalog, routed, fired)
        return True

    def _mid_intention(
        self,
        villager: Villager,
        fired: tuple[str, ...],
        choice: Intent | None,
        unrelieved: tuple[str, ...],
    ) -> tuple[Route, bool] | None:
        """Who decides a moment that fires while an LLM intention runs, and whether it
        interrupts the intention; None lets it go on. A need newly at urgent_at interrupts
        it, routed on that need: the scorer's relief, else (that need has no relief the
        scorer may choose, or there is no choice at all) the LLM's answer."""
        router = self.config.router
        if any(t in router.llm_triggers for t in fired):
            return route(fired, False, False, choice, unrelieved, router), False
        newly = self._urgent.get(villager.id)
        if newly is None:
            return None
        bare = tuple(r for r in unrelieved if r in newly)
        if choice is None or bare:
            return route((), False, False, choice, bare, router), True
        return Route(SCORER, URGENT), True

    def _by_scorer(
        self,
        view: View,
        villager: Villager,
        record: Record,
        choice: Intent,
        catalog: Catalog,
        routed: Route,
        fired: tuple[str, ...],
    ) -> None:
        plan = expand(view, villager, choice, catalog, self.config)
        assert isinstance(plan, Plan), plan  # the scorer chose it because it expands now
        self._chosen(villager, choice, routed, fired)
        self._adopt(view, villager, record, choice, plan)

    # -- The LLM path ------------------------------------------------------------------

    def _plan(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> None:
        """One request per asking villager, its menu as the schema; invalid output is retried
        up to `max_retries`. A valid intention is expanded and adopted; else the villager
        rests (`_fall_back`)."""
        villagers, config = view.state.villagers, self.config
        situations = self._situations(view, asks)
        menus: dict[str, Menu] = {}
        batch: list[Request] = []
        for vid in sorted(asks):
            villager, record = villagers[vid], self.records[vid]
            catalog = catalog_for(view, villager, self._started_today(view, record))
            menu = menu_for(
                view, villager, catalog, carry_on=self._choices.get(vid) is not None,
                config=config, max_values=self.max_enum_values,
            )  # fmt: skip
            menus[vid] = menu
            failed = record.failed_intent
            messages = intent_messages(view, villager, situations[vid], menu, failed, self.template)
            batch.append(
                Request(
                    KIND,
                    vid,
                    view.tick,
                    self.model,
                    messages,
                    seed_for(self.seed, vid, view.tick),
                    template=self.template.version,
                    schema=menu_schema(menu, self.max_enum_values, config=config),
                )
            )
        chosen, dropped = self._ask(batch, menus)
        for vid in sorted(asks):
            villager, record = villagers[vid], self.records[vid]
            routed, choice = self.asked.pop(vid), self._choices.pop(vid)
            if vid in chosen:
                self._decided(view, villager, record, chosen[vid], choice, routed, asks[vid])
                continue
            reason, flagged = dropped[vid]
            record.pending = []
            self._fall_back(view, vid, record, reason, flagged=flagged)

    def _ask(
        self, batch: list[Request], menus: Mapping[str, Menu]
    ) -> tuple[dict[str, Intent], dict[str, tuple[str, bool]]]:
        """The valid intention of each villager, and why the others have none (and whether
        the backend failed)."""
        chosen: dict[str, Intent] = {}
        dropped: dict[str, tuple[str, bool]] = {}
        notes: list[tuple[str, dict[str, object]]] = []
        while batch:
            retry: list[Request] = []
            for result in self.complete(batch):
                request, vid = result.request, result.request.villager
                if result.backend_error is not None:
                    dropped[vid] = (f"backend: {result.backend_error}", True)
                    continue
                found = decoded(result.text, menus[vid])
                if isinstance(found, Intent):
                    chosen[vid] = found
                    continue
                attempt = request.attempt
                note = {"model": request.model, "actor": vid, "attempt": attempt, "error": found}
                notes.append(("plan_invalid", note))
                if attempt < self.config.max_retries:
                    retry.append(self._retry(request, result.text, found))
                else:
                    dropped[vid] = (f"invalid output after {attempt + 1} attempts: {found}", False)
            batch = retry
        self._events.extend(notes)
        return chosen, dropped

    def _decided(
        self,
        view: View,
        villager: Villager,
        record: Record,
        intent: Intent,
        choice: Intent | None,
        routed: Route,
        fired: tuple[str, ...],
    ) -> None:
        """Act on a valid answer: adopt its plan, hand carry_on to the scorer, or fail it and
        rest. The answer settles the involvement and the failure the prompt stated."""
        vid = villager.id
        record.involved, record.failed_intent, record.planned_tick = False, None, view.tick
        self._chosen(villager, intent, routed, fired)
        catalog = catalog_for(view, villager, self._started_today(view, record))
        found = expand(view, villager, intent, catalog, self.config)
        if isinstance(found, Plan):
            record.interrupted, record.until = None, self._deadline(view, intent)
            self._adopt(view, villager, record, intent, found, by_llm=True)
            if record.plan is not None:
                record.pending = []  # the model saw this tick: steps settled now ask nothing
            elif view.tick >= record.rest_until:  # it ended at once, and no rest began
                self._fall_back(view, vid, record, NOTHING, flagged=False)
            return
        if intent.kind == CARRY_ON:
            if self._running(record):  # an LLM intention runs: it goes on
                record.pending = []
            else:  # the scorer's moment, with every trigger that fired
                assert choice is not None  # carry_on is on the menu only with a choice
                self._by_scorer(
                    view, villager, record, choice, catalog, Route(SCORER, CARRY_ON), fired
                )
            return
        self._intent_failed(villager, record, intent, found.reason)
        self._fall_back(
            view, vid, record, f"could not {intent.kind}: {found.reason}", flagged=False
        )

    def _deadline(self, view: View, intent: Intent) -> int | None:
        """When a watch intention's hours, capped by intent_watch_max_hours, are over."""
        hours = intent.fields.get(HOURS)
        if hours is None:
            return None
        capped = min(float(hours), self.config.intent_watch_max_hours)
        return view.tick + ticks_for_hours(view.ctx.config.calendar.tick_minutes, capped)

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
        self,
        view: View,
        villager: Villager,
        record: Record,
        intent: Intent,
        plan: Plan,
        *,
        by_llm: bool = False,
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
        record.llm_intent = by_llm
        record.site_need = house_need(view, villager, self.config) if intent.kind == BUILD else None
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
        reason kept for the next prompt, and the rest of its plan dropped. A build step of
        build_my_house is judged once the plan ends (`_built`): it may have delivered."""
        intent, plan = record.intent, record.plan
        assert plan is not None  # a step failed: there is a plan
        step = plan.steps[record.index]
        super()._failed(tick, villager, record, reason)
        if intent is None:
            return
        record.index = len(plan.steps)
        if intent.kind == BUILD and step.action == "build":
            self._builds[villager.id] = (reason, plan)
            return
        self._intent_failed(villager, record, intent, reason)
        self._remember(tick, villager.id, intent, plan)

    def _remember(self, tick: int, vid: str, intent: Intent, plan: Plan) -> None:
        """Keep the failure of `intent` with `plan` for the scorer (`_recent` forgets it)."""
        self.failures.setdefault(vid, {})[intent_key(intent)] = Failed(tick, plan.steps)

    def _recent(self, view: View, vid: str) -> dict[str, Failed]:
        """The villager's failures the scorer still avoids: those older than
        `retry_after_hours` are forgotten."""
        wait = ticks_for_hours(
            view.ctx.config.calendar.tick_minutes, self.config.scorer.retry_after_hours
        )
        kept = {k: f for k, f in self.failures.pop(vid, {}).items() if view.tick - f.tick < wait}
        if kept:
            self.failures[vid] = kept
        return kept

    def _intent_failed(
        self, villager: Villager, record: Record, intent: Intent, reason: str
    ) -> None:
        self._note(
            "intent_failed",
            actor=villager.id,
            kind=intent.kind,
            fields=dict(intent.fields),
            reason=reason,
        )
        record.failed_intent = f"{intent.kind}: {reason}"
        record.intent = None

    def _run(self, view: View, villager: Villager, record: Record) -> None:
        """PlanMind's run; then an ended LLM intention sets `planned_tick`, an interrupted one
        is resumed, a house short of materials goes on, and a talk carries its topic."""
        vid = villager.id
        if self._running(record) and record.until is not None and view.tick >= record.until:
            assert record.plan is not None
            record.index = len(record.plan.steps)  # its watch hours are over
        super()._run(view, villager, record)
        built = self._builds.pop(vid, None)
        if built is not None:
            self._built(view, villager, record, *built)
        if record.plan is not None:
            self._topic(vid, record)
            return
        record.intent = None  # the intention ended with its plan
        if record.llm_intent:
            self._ended(view, vid, record)
        if record.interrupted is not None and view.tick >= record.rest_until:
            self._resume(view, villager, record)  # after any rest: the rest is in place

    def _built(
        self, view: View, villager: Villager, record: Record, reason: str, plan: Plan
    ) -> None:
        """A house takes several loads: a build step that failed short of materials after a
        delivery (the site's need went down) re-expands the intention; else it fails."""
        intent = record.intent
        assert intent is not None  # `_failed` kept it for this
        need = house_need(view, villager, self.config)
        if record.site_need is not None and need < record.site_need:
            catalog = catalog_for(view, villager, self._started_today(view, record))
            found = expand(view, villager, intent, catalog, self.config)
            if isinstance(found, Plan):
                self._adopt(view, villager, record, intent, found, by_llm=record.llm_intent)
                return
            reason = found.reason
        self._intent_failed(villager, record, intent, reason)
        self._remember(view.tick, villager.id, intent, plan)

    def _ended(self, view: View, vid: str, record: Record) -> None:
        """An LLM intention ended: the periodic re-plan counts from now. One that failed with
        no step done, within stall_hours of its decision, rests (as plan mode's stall)."""
        stall = ticks_for_hours(view.ctx.config.calendar.tick_minutes, self.config.stall_hours)
        stalled = (
            STEP_FAILED in record.pending
            and STEP_COMPLETED not in record.pending
            and view.tick - record.planned_tick < stall
        )
        record.planned_tick, record.llm_intent, record.until = view.tick, False, None
        record.interrupted = None  # it ran to its end: nothing of it waits
        if stalled:
            self._fall_back(view, vid, record, STALLED, flagged=False)

    def _resume(self, view: View, villager: Villager, record: Record) -> None:
        """The relief is over: re-expand the interrupted intention if it still can be, else
        fail it, so the next LLM prompt says why."""
        intent, record.interrupted = record.interrupted, None
        assert intent is not None
        if record.until is not None and view.tick >= record.until:
            record.planned_tick, record.until = view.tick, None  # its hours ran out meanwhile
            return
        catalog = catalog_for(view, villager, self._started_today(view, record))
        reason = still_possible(view, villager, intent, catalog)
        if reason is None:
            plan = expand(view, villager, intent, catalog, self.config)
            assert isinstance(plan, Plan), plan
            self._adopt(view, villager, record, intent, plan, by_llm=True)
            return
        self._intent_failed(villager, record, intent, reason)
        record.planned_tick, record.until = view.tick, None

    def _topic(self, vid: str, record: Record) -> None:
        """A talk intention's `about` is why its speaker came to talk (the dialogue's goal)."""
        talk, intent = self._talks.get(vid), record.intent
        about = None if intent is None or intent.kind != TALK else intent.fields.get(ABOUT)
        if talk is not None and about:
            self._talks[vid] = (talk[0], str(about))

    def _fall_back(
        self, view: View, vid: str, record: Record, reason: str, *, flagged: bool
    ) -> None:
        """Rest in place for router.fallback_rest_hours: no LLM ask before `rest_until`, the
        scorer still acts, and the scripted mind never does (Settled 3). An intention an
        urgent need interrupted waits out the rest with its watch deadline (`until`), and is
        resumed after it (Settled 2). The periodic re-plan counts from the rest's start."""
        self._note("mind_fallback", actor=vid, reason=reason, flagged=flagged, mode=MODE)
        self._talks.pop(vid, None)
        record.plan, record.decision, record.rejected = None, None, None
        record.intent, record.llm_intent, record.planned_tick = None, False, view.tick
        if record.interrupted is None:
            record.until = None
        hours = self.config.router.fallback_rest_hours
        record.rest_until = view.tick + ticks_for_hours(
            view.ctx.config.calendar.tick_minutes, hours
        )


def intent_minds(
    models: Iterable[str],
    complete: Complete,
    config: AgentConfig,
    seed: int,
    social: Social,
    embed: Embed | None,
    max_enum_values: int = LLMConfig.max_enum_values,
    roles: Mapping[str, str] | None = None,
) -> dict[str, IntentMind]:
    """One intent mind per model key (`mind_mode: intent`), sharing the gateway and the social
    state. The scripted mind only fills the fallback slot: an IntentMind never asks it."""
    template = load_template(config.intent_template)
    return {
        key: IntentMind(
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
