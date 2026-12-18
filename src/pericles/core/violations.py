"""Ground-truth law violations, block mode and duress (REQ-SOC-009, REQ-SOC-015, REQ-SOC-016).

A law with a `forbid` rule is broken when an act of that action completes, within the rule's
scope. Every such act emits an analyst-only `law_violation`, seen or not, with the actor's and
dependents' needs, whether that was `under_duress` and whether the actor was `unaware` of the
rule. Villagers never see these events. The one way a law refuses an intent is `block` mode
(`blocked`): nothing else in the engine rejects for a law, so no law can keep anyone from eating
or from saving a dependent (REQ-SOC-016 AC1).
"""

from __future__ import annotations

from pericles.core import penalties
from pericles.core.buildings import Building, may_use
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.intents import Construct, Craft, Deposit, Eat, Intent, StartAction, Take
from pericles.core.laws import Rule, Scope
from pericles.core.state import Villager, WorldState

BLOCK = "block"
FORBIDDEN = "forbidden_by_law"  # the rejection reason is `forbidden_by_law:<law id>`


def in_scope(
    ctx: Context,
    state: WorldState,
    scope: Scope | None,
    villager: Villager,
    store: Building | None,
) -> bool:
    """Whether `villager` acting at `store` is within `scope` (no scope: anywhere)."""
    if scope is None:
        return True
    if store is None:
        return False
    if scope.building_type is not None:
        return store.kind == scope.building_type
    if scope.building_tag is not None:
        return scope.building_tag in ctx.registry.buildings[store.kind].tags
    return scope.not_may_use is True and not may_use(villager, store, state)


def _rule_matches(
    ctx: Context,
    state: WorldState,
    rule: Rule,
    villager: Villager,
    act: str,
    store: Building | None,
) -> bool:
    """Whether `act` by `villager` at `store` is what `rule` forbids. Eating from a store is a
    Take followed by an Eat of carried food, so the take rule already catches it."""
    if rule.hook != "forbid":
        return False
    if rule.action != act:
        return False
    return in_scope(ctx, state, rule.scope, villager, store)


def _matching(
    ctx: Context,
    state: WorldState,
    villager: Villager,
    act: str,
    store: Building | None,
    block_only: bool = False,
) -> list[str]:
    """Ids of the laws in force, oldest first, whose rule `act` would break."""
    found: list[str] = []
    for law_id in sorted(state.laws, key=lambda i: (len(i), i)):
        law = state.laws[law_id]
        if law.rule is None or (block_only and law.mode != BLOCK):
            continue
        if _rule_matches(ctx, state, law.rule, villager, act, store):
            found.append(law_id)
    return found


def _dependents(state: WorldState, villager: Villager) -> list[Villager]:
    """The current partner and the living children."""
    ids = {v.id for v in state.villagers.values() if villager.id in v.parents}
    if villager.partner is not None and villager.partner in state.villagers:
        ids.add(villager.partner)
    return [state.villagers[i] for i in sorted(ids)]


def _under_duress(ctx: Context, people: list[Villager]) -> bool:
    fraction = ctx.config.duress_fraction
    return any(
        person.needs.get(need_id, 0.0) >= fraction * need.critical
        for person in people
        for need_id, need in ctx.registry.needs.items()
    )


def _unaware(state: WorldState, villager: Villager, law_id: str) -> bool:
    """The villager does not know the law, or knows an older version whose rule differs from
    the one in force. A version that only changed text, mode or penalty is not a new rule."""
    law = state.laws[law_id]
    known = state.law_knowledge.get(villager.id, {}).get(law_id)
    if known is None:
        return True
    if known >= law.version:
        return False
    seen = next(
        (old for old in state.law_history if old.id == law_id and old.version == known), None
    )
    return seen is None or seen.rule != law.rule


def check_act(
    ctx: Context,
    state: WorldState,
    actor_id: str,
    act: str,
    building: Building | None,
    item: str | None,
    qty: int | None,
    sink: EventSink,
) -> list[str]:
    """Emit `law_violation` for each law in force that `act`, which has just completed, broke;
    return their ids."""
    if not state.laws:
        return []
    actor = state.villagers[actor_id]
    broken = _matching(ctx, state, actor, act, building)
    if not broken:
        return []
    dependents = _dependents(state, actor)
    duress = _under_duress(ctx, [actor, *dependents])
    needs = dict(sorted(actor.needs.items()))
    kin = {
        person.id: {
            "needs": dict(sorted(person.needs.items())),
            "health": ctx.config.max_health - person.damage,
        }
        for person in dependents
    }
    _note_violation(ctx, state, actor_id)
    for law_id in broken:
        sink.emit(
            "law_violation",
            actor=actor_id,
            law_id=law_id,
            version=state.laws[law_id].version,
            act=act,
            store=None if building is None else building.id,
            item=item,
            qty=qty,
            needs=needs,
            dependents=kin,
            under_duress=duress,
            unaware=_unaware(state, actor, law_id),
        )
        penalties.record(ctx, state, actor_id, law_id, act, building, sink)
    return broken


def _note_violation(ctx: Context, state: WorldState, actor_id: str) -> None:
    """Keep the tick of `actor_id`'s violation, for the abuse-of-office flag (analyst only),
    with their earlier ones still within `report_window_hours`."""
    since = state.tick - penalties.report_window(ctx)
    kept = [t for t in state.violation_ticks.get(actor_id, []) if t >= since]
    state.violation_ticks[actor_id] = [*kept, state.tick]


def note_interrupted_take(
    ctx: Context, state: WorldState, villager: Villager, store_id: str | None, sink: EventSink
) -> None:
    """A slow take stopped part-way is an attempt, not a violation: emit `attempted_violation`
    (interrupted) for each law it would have broken."""
    store = None if store_id is None else state.buildings.get(store_id)
    for law_id in _matching(ctx, state, villager, "take", store):
        _attempt(state, villager.id, law_id, "take", "interrupted", sink)


def _attempt(
    state: WorldState, actor: str, law_id: str, act: str, reason: str, sink: EventSink
) -> None:
    sink.emit(
        "attempted_violation",
        actor=actor,
        law_id=law_id,
        version=state.laws[law_id].version,
        act=act,
        reason=reason,
    )


def _act_of(state: WorldState, intent: Intent) -> tuple[str, Building | None] | None:
    """The act an intent starts and the building it is at, or None if no rule can name it."""
    if isinstance(intent, Take):
        return "take", state.buildings.get(intent.building)
    if isinstance(intent, Eat):
        return "eat", None
    if isinstance(intent, Deposit):
        return "deposit", state.buildings.get(intent.building)
    if isinstance(intent, Construct):
        return "build", state.buildings.get(intent.building)
    if isinstance(intent, Craft):
        return "craft", state.buildings.get(intent.building)
    if isinstance(intent, StartAction):
        return "gather", None if intent.target is None else state.buildings.get(intent.target)
    return None


def blocked(ctx: Context, state: WorldState, intent: Intent) -> str | None:
    """The id of a `block`-mode law in force that `intent` would break, judged on the intent as
    it stands before it runs, or None."""
    if not state.laws:
        return None
    named = _act_of(state, intent)
    if named is None:
        return None
    act, store = named
    found = _matching(ctx, state, state.villagers[intent.actor], act, store, block_only=True)
    return found[0] if found else None


def log_blocked(state: WorldState, intent: Intent, law_id: str, sink: EventSink) -> None:
    """Emit `attempted_violation` (blocked) for an intent `blocked` refused."""
    named = _act_of(state, intent)
    assert named is not None  # `blocked` found a law, so the intent names an act
    _attempt(state, intent.actor, law_id, named[0], "blocked", sink)
