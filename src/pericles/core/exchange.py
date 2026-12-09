"""Gifts, atomic trades and conversations (REQ-ECO-002, REQ-ECO-004, ADR-0020)."""

from __future__ import annotations

from pericles.core import contracts, lessons, lifecycle, promises
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.intents import (
    CLAIM_ACTS,
    Bundle,
    ClaimOutcome,
    ContractOutcome,
    Converse,
    CoupleOutcome,
    GiftOutcome,
    Give,
    InformLawOutcome,
    Intent,
    PromiseOutcome,
    TeachOutcome,
    TradeOutcome,
)
from pericles.core.inventory import bundle_weight, fits, transfer
from pericles.core.laws import learn
from pericles.core.life import sleeping
from pericles.core.state import Villager, WorldState

RATE_PLACES = 6


def rates(a_gives: Bundle, b_gives: Bundle) -> dict[str, float]:
    """Implied exchange rates: `"x/y"` is the units of y per unit of x, for each pair."""
    found: dict[str, float] = {}
    for x, qx in a_gives:
        for y, qy in b_gives:
            found[f"{x}/{y}"] = round(qy / qx, RATE_PLACES)
            found[f"{y}/{x}"] = round(qx / qy, RATE_PLACES)
    return dict(sorted(found.items()))


def _valid(ctx: Context, items: Bundle) -> bool:
    names = [item for item, _ in items]
    return (
        bool(items)
        and len(set(names)) == len(names)
        and all(item in ctx.registry.items and qty >= 1 for item, qty in items)
    )


def _missing(villager: Villager, items: Bundle) -> str | None:
    for item, qty in items:
        if villager.inventory.count(item) < qty:
            return f"missing:{villager.id}:{item}"
    return None


def _move(ctx: Context, source: Villager, target: Villager, items: Bundle) -> None:
    for item, qty in items:
        transfer(ctx.registry, source.inventory, target.inventory, item, qty)


def _near(ctx: Context, a: Villager, b: Villager) -> bool:
    return a.pos.manhattan(b.pos) <= ctx.config.dialogue_radius


def _fits(ctx: Context, villager: Villager, items: Bundle, freed: Bundle = ()) -> bool:
    return fits(
        ctx.registry,
        villager.inventory,
        dict(items),
        ctx.config.carry_limit,
        freed=bundle_weight(ctx.registry, dict(freed)),
    )


def give(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, Give)
    giver = state.villagers[intent.actor]
    receiver = state.villagers.get(intent.target)
    if receiver is None or receiver is giver:
        return reject(sink, intent, "target_gone")
    if not _near(ctx, giver, receiver):
        return reject(sink, intent, "too_far")
    if not _valid(ctx, intent.items):
        return reject(sink, intent, "bad_items")
    if _missing(giver, intent.items) is not None:
        return reject(sink, intent, "missing_items")
    if not _fits(ctx, receiver, intent.items):
        return reject(sink, intent, "carry_limit")
    _gift(ctx, state, giver, receiver, intent.items, None, sink)
    return None


def _gift(
    ctx: Context,
    state: WorldState,
    giver: Villager,
    receiver: Villager,
    items: Bundle,
    dialogue: str | None,
    sink: EventSink,
) -> None:
    _move(ctx, giver, receiver, items)
    promises.credit(state, giver.id, receiver.id, items)
    contracts.credit(state, giver.id, receiver.id, items)
    sink.emit(
        "gift",
        giver=giver.id,
        receiver=receiver.id,
        items=dict(items),
        dialogue=dialogue,
    )


def _couple_problem(ctx: Context, a: Villager, b: Villager) -> str | None:
    """Why `a` and `b` cannot pair: exactly one of them must have the bearing sex (ADR-0015 §6)."""
    if a.sex is None or b.sex is None:
        return "incompatible"
    bearing = ctx.config.bearing_sex
    return None if (a.sex == bearing) != (b.sex == bearing) else "incompatible"


def converse(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, Converse)
    actor = state.villagers[intent.actor]
    partner = state.villagers.get(intent.partner)
    if partner is None or partner is actor or sleeping(partner) or not _near(ctx, actor, partner):
        return reject(sink, intent, "partner_gone")
    for outcome in intent.outcomes:  # a bad outcome is dropped alone; the rest still applies
        if isinstance(outcome, (ClaimOutcome, InformLawOutcome)) and outcome.speaker not in (
            None,
            actor.id,
            partner.id,
        ):
            kind = "claim" if isinstance(outcome, ClaimOutcome) else "inform_law"
            sink.emit(
                "outcome_rejected", dialogue=intent.dialogue, outcome=kind, reason="bad_speaker"
            )
            continue
        if isinstance(outcome, TradeOutcome):
            _trade(ctx, state, intent, actor, partner, outcome, sink)
        elif isinstance(outcome, GiftOutcome):
            _converse_gift(ctx, state, intent, actor, partner, outcome, sink)
        elif isinstance(outcome, PromiseOutcome):
            _promise(ctx, state, intent, actor, partner, outcome, sink)
        elif isinstance(outcome, ContractOutcome):
            _contract(ctx, state, intent, actor, partner, outcome, sink)
        elif isinstance(outcome, TeachOutcome):
            _teach(ctx, state, intent, actor, partner, outcome, sink)
        elif isinstance(outcome, ClaimOutcome):
            _claim(state, *_sides(actor, partner, outcome.speaker), outcome, sink)
        elif isinstance(outcome, InformLawOutcome):
            _inform_law(state, *_sides(actor, partner, outcome.speaker), outcome, sink)
        elif isinstance(outcome, CoupleOutcome):
            reason = _couple_problem(ctx, actor, partner) or lifecycle.form_couple(
                state, actor, partner, sink
            )
            if reason is not None:
                sink.emit("couple_failed", dialogue=intent.dialogue, reason=reason)
    return None


def _sides(actor: Villager, partner: Villager, speaker: str | None) -> tuple[Villager, Villager]:
    """(speaker, listener) of an outcome: the speaker is the actor unless named."""
    return (partner, actor) if speaker == partner.id else (actor, partner)


def _claim(
    state: WorldState, actor: Villager, partner: Villager, outcome: ClaimOutcome, sink: EventSink
) -> None:
    """Record a claim for `on_detection` laws; one that names nobody known, oneself, an unknown
    act or a `broke_law` without a law is not a claim."""
    known = outcome.about in state.villagers or outcome.about in state.dead
    if not known or outcome.about == actor.id or outcome.act not in CLAIM_ACTS:
        return
    if outcome.act == "broke_law" and outcome.law_id is None:
        return
    sink.emit(
        "claim_made",
        actor=actor.id,
        listener=partner.id,
        about=outcome.about,
        act=outcome.act,
        victim=outcome.victim,
        law_id=outcome.law_id,
        via="accuse" if outcome.accusation else "report",
    )


def _inform_law(
    state: WorldState,
    actor: Villager,
    partner: Villager,
    outcome: InformLawOutcome,
    sink: EventSink,
) -> None:
    """The listener learns the version the speaker knows, if the law is still in force."""
    version = state.law_knowledge.get(actor.id, {}).get(outcome.law_id)
    if version is not None and outcome.law_id in state.laws:
        learn(state, partner.id, outcome.law_id, version, "told", sink)


def _trade(
    ctx: Context,
    state: WorldState,
    intent: Converse,
    a: Villager,
    b: Villager,
    outcome: TradeOutcome,
    sink: EventSink,
) -> None:
    reason = _trade_problem(ctx, a, b, outcome)
    if reason is not None:
        sink.emit(
            "trade_failed",
            dialogue=intent.dialogue,
            a=a.id,
            b=b.id,
            gives=dict(outcome.gives),
            gets=dict(outcome.gets),
            reason=reason,
        )
        return
    _move(ctx, a, b, outcome.gives)
    _move(ctx, b, a, outcome.gets)
    promises.credit(state, a.id, b.id, outcome.gives)
    promises.credit(state, b.id, a.id, outcome.gets)
    contracts.credit(state, a.id, b.id, outcome.gives)
    contracts.credit(state, b.id, a.id, outcome.gets)
    sink.emit(
        "trade_executed",
        dialogue=intent.dialogue,
        a=a.id,
        b=b.id,
        a_gives=dict(outcome.gives),
        b_gives=dict(outcome.gets),
        rates=rates(outcome.gives, outcome.gets),
    )


def _trade_problem(ctx: Context, a: Villager, b: Villager, outcome: TradeOutcome) -> str | None:
    if not (_valid(ctx, outcome.gives) and _valid(ctx, outcome.gets)):
        return "bad_items"
    missing = _missing(a, outcome.gives) or _missing(b, outcome.gets)
    if missing is not None:
        return missing
    if not _fits(ctx, a, outcome.gets, freed=outcome.gives):
        return f"carry_limit:{a.id}"
    if not _fits(ctx, b, outcome.gives, freed=outcome.gets):
        return f"carry_limit:{b.id}"
    return None


def _gift_problem(
    ctx: Context, giver: Villager | None, receiver: Villager, items: Bundle
) -> str | None:
    if giver is None:
        return "bad_giver"
    if not _valid(ctx, items):
        return "bad_items"
    missing = _missing(giver, items)
    if missing is not None:
        return missing
    if not _fits(ctx, receiver, items):
        return f"carry_limit:{receiver.id}"
    return None


def _converse_gift(
    ctx: Context,
    state: WorldState,
    intent: Converse,
    actor: Villager,
    partner: Villager,
    outcome: GiftOutcome,
    sink: EventSink,
) -> None:
    pair = {actor.id: partner, partner.id: actor}
    giver = state.villagers[outcome.giver] if outcome.giver in pair else None
    receiver = partner if giver is None else pair[giver.id]
    reason = _gift_problem(ctx, giver, receiver, outcome.items)
    if reason is not None or giver is None:
        sink.emit(
            "gift_failed",
            giver=outcome.giver,
            receiver=receiver.id,
            items=dict(outcome.items),
            dialogue=intent.dialogue,
            reason=reason,
        )
        return
    _gift(ctx, state, giver, receiver, outcome.items, intent.dialogue, sink)


def _other(actor: Villager, partner: Villager, speaker: str) -> Villager | None:
    """The other party of a conversation, given one named party; None if not a party."""
    return {actor.id: partner, partner.id: actor}.get(speaker)


def _promise(
    ctx: Context,
    state: WorldState,
    intent: Converse,
    actor: Villager,
    partner: Villager,
    outcome: PromiseOutcome,
    sink: EventSink,
) -> None:
    promisee = _other(actor, partner, outcome.promisor)
    if promisee is None or not _valid(ctx, outcome.give):
        sink.emit(
            "promise_rejected",
            promisor=outcome.promisor,
            promisee=partner.id,
            give=dict(outcome.give),
            due_tick=outcome.due_tick,
            dialogue=intent.dialogue,
            reason="bad_party" if promisee is None else "bad_items",
        )
        return
    promises.make(
        ctx,
        state,
        outcome.promisor,
        promisee.id,
        outcome.give,
        outcome.due_tick,
        intent.dialogue,
        sink,
    )


def _contract(
    ctx: Context,
    state: WorldState,
    intent: Converse,
    actor: Villager,
    partner: Villager,
    outcome: ContractOutcome,
    sink: EventSink,
) -> None:
    """The proposer, one of the two speakers, is party `a`; the other is party `b`. Both must
    be able to contract (`contract_problem`); a failed offer is `outcome_rejected` alone."""
    other = _other(actor, partner, outcome.proposer)
    reason = (
        "bad_party"
        if other is None
        else contracts.make(
            ctx, state, outcome.proposer, other.id, outcome.terms, contracts.DIALOGUE, sink
        )
    )
    if reason is not None:
        sink.emit("outcome_rejected", dialogue=intent.dialogue, outcome="contract", reason=reason)


def _teach(
    ctx: Context,
    state: WorldState,
    intent: Converse,
    actor: Villager,
    partner: Villager,
    outcome: TeachOutcome,
    sink: EventSink,
) -> None:
    learner = _other(actor, partner, outcome.teacher)
    if learner is None:
        sink.emit(
            "lesson_rejected",
            teacher=outcome.teacher,
            learner=partner.id,
            knowledge=outcome.knowledge,
            dialogue=intent.dialogue,
            reason="bad_party",
        )
        return
    lessons.start(ctx, state, outcome.teacher, learner.id, outcome.knowledge, intent.dialogue, sink)
