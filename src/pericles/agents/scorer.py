"""The needs scorer: self-directed moments without the LLM (REQ-AGT-014; M3e spec §4).

A moment that involves no one else (a need with relief at hand, work, storing, building one's
own house) is decided by weights from `AgentConfig.scorer`, never by a model. The scorer picks
among the menu's self-directed intentions that expand today and break no law the villager
knows. It makes no social or moral choice: it never takes from a store the villager may not
use (the expansion fetches only from `View.stores`), never involves another villager, and
never ports the scripted mind's opportunist or couple rules.

An intention that failed is not chosen again while it would expand to the plan that failed,
until `retry_after_hours` have passed (`Failed`): the world it depends on has not changed, so
it would fail again.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pericles.agents import rules
from pericles.agents.config import RELIEFS, AgentConfig, ticks_for_hours
from pericles.agents.expand import Unexpandable, expand
from pericles.agents.intents import CARRY_ON, INTENT_KINDS, SELF_INTENTS, Intent, menu_for
from pericles.agents.plan import Catalog, Plan, Step
from pericles.agents.view import View
from pericles.core.content.schema import ActionDef
from pericles.core.life import MINUTES_PER_HOUR
from pericles.core.state import Villager
from pericles.core.violations import _rule_matches

SCORER_REASON = "scorer"  # the label of an intention the scorer chose, not a parameter
EAT, SLEEP, SHELTER = RELIEFS
# the intentions a need relieves; each scores by how far its need is past `act_at`
NEED_KINDS = {"eat": EAT, "sleep": SLEEP, "shelter": SHELTER}


@dataclass(frozen=True)
class Failed:
    """An intention that failed for a villager: when, and the steps of its plan then."""

    tick: int
    steps: tuple[Step, ...]


def intent_key(intent: Intent) -> str:
    """What makes two intentions the same: kind and fields, not who chose them or why."""
    return json.dumps([intent.kind, intent.fields], sort_keys=True)


def _retrying(
    view: View, intent: Intent, plan: Plan, failed: Mapping[str, Failed], config: AgentConfig
) -> bool:
    """Whether `intent` failed with this very plan less than `retry_after_hours` ago."""
    found = failed.get(intent_key(intent))
    if found is None or found.steps != plan.steps:
        return False
    wait = ticks_for_hours(view.ctx.config.calendar.tick_minutes, config.scorer.retry_after_hours)
    return view.tick - found.tick < wait


def _intent(kind: str, **fields: object) -> Intent:
    return Intent(kind=kind, fields=fields, reason=SCORER_REASON)


def _at_night(view: View, config: AgentConfig) -> bool:
    """Whether the hour of day is from `night_from` on or before `night_to` (the night may
    cross midnight)."""
    minute = view.ctx.config.calendar.time_of(view.tick).minute_of_day
    hour = minute // MINUTES_PER_HOUR
    start, end = config.scorer.night_from, config.scorer.night_to
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def _need_score(view: View, villager: Villager, relief: str, config: AgentConfig) -> float | None:
    """`w_need` times how far the relief's need is past `act_at`, None while it is not."""
    over = view.level(villager, relief) - config.act_at[relief]
    return None if over < 0 else config.scorer.w_need * over


def _job_score(view: View, villager: Villager, job: str, config: AgentConfig) -> float | None:
    """`w_stock * demand + w_skill * skill - w_distance * distance` of a gather or craft
    job; None where nothing is wanted or no node of it is in reach."""
    weights = config.scorer
    wants = rules.demands(view, villager)
    recipe = view.ctx.registry.recipes.get(job)
    if recipe is None:  # gathering an item: the best-skilled action producing it
        actions = sorted(
            rules.jobs(view, villager, [job]),
            key=lambda a: (-rules.skill_score(view, villager, a), a.id),
        )
        found = [
            (action, view.nearest_node(villager, action.location.node))
            for action in actions
            if action.location.node is not None
        ]
        reachable = [(action, node) for action, node in found if node is not None]
        if not reachable:
            return None
        action, node = reachable[0]
        demand = wants.get(job, 0.0) / (1 + view.workers(job, villager.id))
        skill = rules.skill_score(view, villager, action)
        distance = villager.pos.manhattan(node.pos)
    else:
        demand = max(
            wants.get(item, 0.0) / (1 + view.workers(item, villager.id)) for item in recipe.outputs
        )
        # a recipe names its skill like an action does, so it is scored as one
        skill = rules.skill_score(
            view, villager, ActionDef(id=recipe.id, duration_ticks=1, skill=recipe.skill)
        )
        places = [
            b.origin
            for b in view.state.buildings.values()
            if b.kind == recipe.building and b.complete
        ]
        if not places:
            return None
        distance = min(villager.pos.manhattan(p) for p in places)
    if demand <= 0:
        return None
    return weights.w_stock * demand + weights.w_skill * skill - weights.w_distance * distance


def _store_score(view: View, villager: Villager, config: AgentConfig) -> float | None:
    """`w_need` times the share of the carry limit loaded, once past `deposit_load` with
    something to spare, as the scripted mind's deposit rule decides."""
    limit = view.ctx.config.carry_limit
    load = villager.inventory.weight(view.ctx.registry)
    if load < view.config.deposit_load * limit or not rules.surplus(view, villager):
        return None
    return config.scorer.w_need * load / limit


def _candidates(
    view: View, villager: Villager, catalog: Catalog, config: AgentConfig
) -> Iterable[tuple[float, Intent]]:
    """Every self-directed intention on the menu now, with its score."""
    menu = menu_for(view, villager, catalog, carry_on=False, config=config)
    night = _at_night(view, config)
    for option in menu.options:
        kind = option.kind
        if kind not in SELF_INTENTS or kind == CARRY_ON:
            continue
        if kind in NEED_KINDS:
            value = _need_score(view, villager, NEED_KINDS[kind], config)
            if kind == SLEEP and night:
                value = (value or 0.0) + config.scorer.w_need
            if value is not None:
                yield value, _intent(kind)
        elif kind == "work":
            for job in option.fields[0].values or ():
                value = _job_score(view, villager, job, config)
                if value is not None:
                    yield value, _intent(kind, job=job)
        elif kind == "build_my_house":
            wanted = rules.wanted_building(view, villager) == config.house_building
            if view.home(villager) is None and wanted:
                yield config.scorer.w_build, _intent(kind)
        elif kind == "store":
            value = _store_score(view, villager, config)
            if value is not None:
                yield value, _intent(kind)


def _acts(view: View, villager: Villager, plan: Plan) -> Iterable[tuple[str, str | None]]:
    """The (core act, store id) each step of `plan` does, the store being the step's target.
    Eating from a store is a take first. A store step names no store, so it gives one act
    for every store it may use; acts at a node or a building the step does not name carry
    no store."""
    for step in plan.steps:
        if step.action == "eat" and step.target is not None:
            yield "take", step.target
        if step.action == "take":
            yield "take", step.target
        elif step.action == "store":
            # the step names no store: the executor picks one with room, so judge each
            rooms: list[str | None] = [b.id for b in view.stores(villager) if view.room(b) > 0]
            yield from (("deposit", room) for room in rooms or [None])
        else:
            yield step.action, None


def forbidden(view: View, villager: Villager, plan: Plan) -> bool:
    """Whether a step of `plan` is an act a law `villager` knows forbids, by core's own test
    of a rule against an act (so a scope is read as core reads it)."""
    rule_laws = [law.rule for law in view.known_laws(villager) if law.rule is not None]
    for act, store_id in _acts(view, villager, plan):
        store = view.state.buildings.get(store_id) if store_id is not None else None
        if any(_rule_matches(view.ctx, view.state, r, villager, act, store) for r in rule_laws):
            return True
    return False


@dataclass(frozen=True)
class Scored:
    """The scorer's choice, and the pressing needs (`RELIEFS` at or past `act_at`) with no
    relief it may choose: the router sends those decisions to the LLM (REQ-AGT-014 AC1)."""

    choice: Intent | None
    unrelieved: tuple[str, ...]


def scored(
    view: View,
    villager: Villager,
    catalog: Catalog,
    config: AgentConfig,
    failed: Mapping[str, Failed] | None = None,
) -> Scored:
    """The highest-scoring self-directed intention that expands today, breaks no known law
    and is not one that `failed` with the same plan within `retry_after_hours`; None when
    nothing qualifies. Ties go to the kind earlier in `INTENT_KINDS`, then to the field
    values. A pressing need is unrelieved when no intention relieving it qualifies."""
    best: tuple[tuple[float, int, str], Intent] | None = None
    allowed: set[str] = set()
    for value, intent in _candidates(view, villager, catalog, config):
        plan = expand(view, villager, intent, catalog, config)
        if isinstance(plan, Unexpandable) or forbidden(view, villager, plan):
            continue
        if _retrying(view, intent, plan, failed or {}, config):
            continue
        allowed.add(intent.kind)
        key = (-value, INTENT_KINDS.index(intent.kind), repr(sorted(intent.fields.items())))
        if best is None or key < best[0]:
            best = (key, intent)
    unrelieved = tuple(
        relief
        for kind, relief in NEED_KINDS.items()
        if view.level(villager, relief) >= config.act_at[relief] and kind not in allowed
    )
    return Scored(None if best is None else best[1], unrelieved)


def score(
    view: View,
    villager: Villager,
    catalog: Catalog,
    config: AgentConfig,
    failed: Mapping[str, Failed] | None = None,
) -> Intent | None:
    """The scorer's choice (`scored`), or None when nothing qualifies."""
    return scored(view, villager, catalog, config, failed).choice
