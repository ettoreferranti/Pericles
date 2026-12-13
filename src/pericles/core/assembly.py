"""The standing assembly (REQ-SOC-024): when and where the village meets, its agenda and its
report.

With `assembly_enabled`, the village (caller `village`) calls an assembly at the first complete
town hall, `meeting_notice_hours` before `assembly_hour` on day indexes `d` with
`d % assembly_every_days == assembly_every_days - 1`, inviting every living adult with a model.
Any such adult may queue one topic for it (`propose_topic`) from anywhere. The assembly is a
meeting (`pericles.core.meetings`) held by one of its attendees; at the opening its agenda is
drawn up here: the queued topics in order, then the topics raised from the floor, at most
`assembly_max_topics`, the rest lapsing with a reason; then the village report is read. It
counts towards no cooldown or daily cap.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pericles.core import board
from pericles.core.buildings import village_store
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.intents import HoldMeeting, Intent, ProposeTopic, Raised
from pericles.core.meetings import (
    AgendaItem,
    Losses,
    Meeting,
    lapse,
    model_adults,
    notice_ticks,
    payload_problem,
    plain,
    text_problem,
    topic_problem,
)
from pericles.core.offices import VILLAGE
from pericles.core.penalties import MINUTES_PER_HOUR
from pericles.core.state import WorldState

EAT = "eat"


def _numbered(ident: str) -> tuple[int, str]:
    """`law-2` before `law-10`."""
    return (len(ident), ident)


def _offset(ctx: Context) -> int:
    """The assembly's start, in ticks into its day."""
    return ctx.config.assembly_hour * MINUTES_PER_HOUR // ctx.config.calendar.tick_minutes


def _starts_at(ctx: Context, tick: int) -> bool:
    """Whether an assembly is due to start at `tick`."""
    every = ctx.config.assembly_every_days
    day, into = divmod(tick, ctx.config.calendar.ticks_per_day)
    return day % every == every - 1 and into == _offset(ctx)


def next_tick(ctx: Context, state: WorldState) -> int | None:
    """The start tick of the next assembly (now or later), or None when none is coming: the
    assembly is disabled or there is no complete town hall."""
    if not ctx.config.assembly_enabled or hall(ctx, state) is None:
        return None
    every, per_day = ctx.config.assembly_every_days, ctx.config.calendar.ticks_per_day
    today = state.tick // per_day
    tick = (today + (every - 1 - today) % every) * per_day + _offset(ctx)
    return tick if tick >= state.tick else tick + every * per_day


def hall(ctx: Context, state: WorldState) -> str | None:
    """The id of the hall the assembly meets at: the first complete town hall by id."""
    kind = ctx.config.town_hall_building
    return min(
        (b.id for b in state.buildings.values() if b.kind == kind and b.complete), default=None
    )


def schedule(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Call the assembly that starts `meeting_notice_hours` from now, if one does: a
    `meeting_called` by the village and a board notice; with no complete town hall, an
    `assembly_skipped` instead."""
    if not ctx.config.assembly_enabled:
        return
    at_tick = state.tick + notice_ticks(ctx)
    if not _starts_at(ctx, at_tick):
        return
    day = at_tick // ctx.config.calendar.ticks_per_day
    where = hall(ctx, state)
    if where is None:
        sink.emit("assembly_skipped", day=day, reason="no_town_hall")
        return
    meetings = state.meetings
    meetings.next_meeting += 1
    invited = [v.id for v in model_adults(state)]
    meeting = Meeting(
        f"meeting-{meetings.next_meeting}", VILLAGE, at_tick, where, invited, [], True
    )
    meetings.pending[meeting.id] = meeting
    calendar = ctx.config.calendar
    year = calendar.time_of(at_tick).year
    # named as the villager's calendar line names a day: 1-based within a 1-based year (R27)
    text = (
        f"The village assembly meets at the town hall {where} on day "
        f"{day % calendar.days_per_year + 1} of year {year + 1}, "
        f"hour {ctx.config.assembly_hour}."
    )
    sink.emit(
        "meeting_called",
        meeting=meeting.id,
        caller=VILLAGE,
        topic=None,
        text=text,
        payload={},
        at_tick=at_tick,
        town_hall=where,
        invited=invited,
        assembly=True,
    )
    board.pin(ctx, state, sink, VILLAGE, text)


# --- topics ---------------------------------------------------------------------------------


def _propose_problem(ctx: Context, state: WorldState, intent: ProposeTopic) -> str | None:
    if state.villagers[intent.actor].model is None:
        return "no_model"
    if not ctx.config.assembly_enabled:
        return "no_assembly"
    if any(item.proposer == intent.actor for item in state.meetings.queue):
        return "topic_queued"
    problem = topic_problem(intent.topic)
    if problem:
        return problem
    problem = payload_problem(ctx, state, intent.topic, intent.payload, intent.actor)
    if problem:
        return f"bad_payload:{problem}"
    return text_problem(ctx, intent.topic, intent.text)


def propose(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    """Queue the actor's topic for the next assembly as `topic-<n>`."""
    assert isinstance(intent, ProposeTopic)
    problem = _propose_problem(ctx, state, intent)
    if problem:
        return reject(sink, intent, problem)
    meetings = state.meetings
    meetings.next_topic += 1
    item = AgendaItem(
        f"topic-{meetings.next_topic}",
        intent.actor,
        intent.topic,
        intent.text.strip(),
        plain(intent.payload),
    )
    meetings.queue.append(item)
    sink.emit(
        "topic_proposed",
        actor=item.proposer,
        item=item.id,
        topic=item.topic,
        text=item.text,
        payload=item.payload,
    )
    return None


# --- the opening ----------------------------------------------------------------------------


def _queued_problem(ctx: Context, state: WorldState, item: AgendaItem) -> str | None:
    """Why queued `item` cannot be heard now, or None."""
    if item.proposer not in state.villagers:
        return "proposer_dead"
    problem = payload_problem(ctx, state, item.topic, item.payload, item.proposer)
    return None if problem is None else f"invalid_payload:{problem}"


def raised_problem(ctx: Context, state: WorldState, raised: Raised) -> str | None:
    """Why floor topic `raised` cannot be heard (its topic, payload or text), or None."""
    problem = topic_problem(raised.topic)
    if problem:
        return problem
    problem = payload_problem(ctx, state, raised.topic, raised.payload, raised.proposer)
    if problem:
        return f"invalid_payload:{problem}"
    return text_problem(ctx, raised.topic, raised.text)


def agenda(
    ctx: Context,
    state: WorldState,
    meeting: str,
    queue: Sequence[AgendaItem],
    raised: Sequence[Raised],
    attendees: Sequence[str],
) -> tuple[list[AgendaItem], list[tuple[str, str]]]:
    """The agenda assembly `meeting` would draw up now (pure): the valid `queue` items in
    order, then the topics `raised` by `attendees` with no queued topic (one each), numbered
    `<meeting>/<n>` in the order raised, at most `assembly_max_topics` in all; and the items
    that lapse, as (item id, reason), in order. The agents layer uses it to hear exactly the
    items core will."""
    heard: list[AgendaItem] = []
    lapsed: list[tuple[str, str]] = []

    def take(item: AgendaItem, problem: str | None) -> None:
        if problem is None and len(heard) >= ctx.config.assembly_max_topics:
            problem = "max_topics"
        if problem is None:
            heard.append(item)
        else:
            lapsed.append((item.id, problem))

    for item in queue:
        take(item, _queued_problem(ctx, state, item))
    queued = {item.proposer for item in queue}
    spoke: set[str] = set()
    floor = [r for r in raised if r.proposer in attendees]
    for n, one in enumerate(floor, start=1):
        payload = plain(one.payload) if isinstance(one.payload, Mapping) else {}
        item = AgendaItem(
            f"{meeting}/{n}", one.proposer, one.topic, one.text.strip(), payload, True
        )
        if one.proposer in queued:
            problem: str | None = "topic_queued"
        elif one.proposer in spoke:
            problem = "already_raised"
        else:
            problem = raised_problem(ctx, state, one)
        spoke.add(one.proposer)
        take(item, problem)
    return heard, lapsed


def open_sitting(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    intent: HoldMeeting,
    attendees: Sequence[str],
    sink: EventSink,
) -> list[AgendaItem]:
    """Open assembly `meeting` with `attendees`: drain the queue, take the floor topics raised
    by attendees with no queued topic (one each), lapse the invalid ones and those beyond
    `assembly_max_topics` (see `agenda`), then read the report (resetting the losses). The
    agenda, in order."""
    queue, state.meetings.queue = state.meetings.queue, []
    heard, lapsed = agenda(ctx, state, meeting.id, queue, intent.raised, attendees)
    for item_id, reason in lapsed:
        lapse(meeting.id, item_id, reason, sink)
    sink.emit(
        "assembly_report", meeting=meeting.id, attendees=sorted(attendees), **report(ctx, state)
    )
    state.meetings.losses_since = Losses()
    return heard


def report(ctx: Context, state: WorldState) -> dict[str, Any]:
    """The village report as the assembly reads it now (pure): the village store's contents
    (None without a store); how many living adults are hungry (the eating need at least
    `report_hunger_fraction` of its critical level), out of how many; the losses discovered
    since the last assembly, without culprits; the offices with their holders; the laws in
    force with their authors."""
    store = village_store(ctx, state)
    eating = [n for n in ctx.registry.needs.values() if n.relief == EAT]
    adults = [v for v in state.villagers.values() if v.adult]
    fraction = ctx.config.report_hunger_fraction
    hungry = sum(
        1 for v in adults if any(v.needs.get(n.id, 0.0) >= fraction * n.critical for n in eating)
    )
    return {
        "store": None
        if store is None
        else {
            "building": store.id,
            "items": {k: q for k, q in sorted(store.storage.totals().items()) if q > 0},
        },
        "hungry": hungry,
        "adults": len(adults),
        "losses": state.meetings.losses_since.to_dict(),
        "offices": [
            {"id": o.id, "name": o.name, "holders": o.holder_ids()}
            for o in (state.offices[k] for k in sorted(state.offices, key=_numbered))
        ],
        "laws": [
            {"id": law.id, "version": law.version, "text": law.text, "author": law.author}
            for law in (state.laws[k] for k in sorted(state.laws, key=_numbered))
        ],
    }
