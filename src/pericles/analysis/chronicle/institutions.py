"""Story lines of the assembly, offices and contracts (M3d) (REQ-EXP-009, ADR-0022)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pericles.analysis.chronicle.common import (
    BUILDING,
    DAY_NUMBER_BASE,
    PENALTY_KIND,
    PLURAL_SUFFIX,
    SOMEONE,
    VERDICT_LABEL,
    StoryLine,
    _bundle,
    _clause,
    _Ctx,
    _int,
    _items,
    _quote,
    _text,
    _who,
)
from pericles.analysis.chronicle.laws import (
    COUNTED_FAILURES,
    DASH,
    FAILURES,
    _lapse_words,
    _shortfall,
)
from pericles.core.events import Event

# -- the assembly, offices and contracts (M3d) -------------------------------------------------

HALL = "the town hall"
FLOOR = " (from the floor)"
NO_STORE = "no village store"
EXPERIMENTER = "The experimenter"  # who made an office, goal or project with no meeting
VILLAGE_PARTY = "village"  # a contract party or an assembly's caller
THE_VILLAGE = "the village"
SKIPPED_REASONS: Mapping[str, str] = {"no_town_hall": "no town hall"}
VACATED: Mapping[str, str] = {
    "removed": "removed",
    "term_end": "term ended",
    "resigned": "resigned",
    "died": "died",
    "abolished": "office abolished",
}
RELEASED: Mapping[str, str] = {
    "time": "time served",
    "died": "died",
    "building_gone": "the building was gone",
}
RELEASE = "release"  # `released.reason` of a holder's release: told by its permission use
PUNITIVE = frozenset({"fine", "confiscate", "detain"})  # uses whose target's truth is shown
CONTRACT_DIED = "died"  # `contract_terminated.reason` when a party dies
DIALOGUE_MADE = "dialogue"  # `contract.made_by` of a contract made in dialogue


def _assemblies(ordered: Sequence[Event]) -> frozenset[str]:
    """The meeting ids of the standing assembly's sittings."""
    return frozenset(
        _text(e.data, "meeting")
        for e in ordered
        if e.kind == "meeting_called" and e.data.get("assembly") is True
    )


def _body(meeting: Any, assemblies: frozenset[str]) -> str:
    """Who decided something at `meeting`: the assembly, a meeting, or (none) the experimenter."""
    if isinstance(meeting, str) and meeting in assemblies:
        return "The assembly"
    return "A meeting" if isinstance(meeting, str) and meeting else EXPERIMENTER


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else PLURAL_SUFFIX)


def _report_detail(data: Mapping[str, Any]) -> str:
    """'Report: store 40 berries; 3 of 8 adults hungry; 2 losses (5 berries).'"""
    store = data.get("store")
    if isinstance(store, Mapping):
        held = _bundle(store.get("items"))
        where = f"store {_items(held)}" if held else "store empty"
    else:
        where = NO_STORE
    hungry = f"{_int(data, 'hungry') or 0} of {_int(data, 'adults') or 0} adults hungry"
    losses = data.get("losses")
    losses = losses if isinstance(losses, Mapping) else {}
    count = _int(losses, "count") or 0
    noun = "loss" if count == 1 else "losses"
    lost = f"{count} {noun} ({_items(losses.get('items'))})"
    return f"Report: {where}; {hungry}; {lost if count else 'no losses'}."


def _topic_head(ctx: _Ctx, data: Mapping[str, Any], proposer_key: str) -> str:
    """ "Ada's law: 'No taking.'" (with '(from the floor)' for a raised topic)."""
    topic = _text(data, "topic") or "topic"
    floor = FLOOR if data.get("raised") is True else ""
    return f"{ctx.name(_text(data, proposer_key))}'s {topic}{floor}: {_quote(_text(data, 'text'))}"


def _tally(data: Mapping[str, Any]) -> str:
    yes, no, abstained = _int(data, "yes") or 0, _int(data, "no") or 0, _int(data, "abstain") or 0
    outcome = "passed" if data.get("passed") is True else "did not pass"
    return f"{outcome} {yes}{DASH}{no}" + (f" ({abstained} abstained)" if abstained else "")


@dataclass
class _Sitting:
    report: tuple[int, Event] | None = None
    failed: tuple[int, Event] | None = None
    topics: list[Mapping[str, Any]] = field(default_factory=list)
    results: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    speeches: dict[str, list[tuple[int, str, str]]] = field(default_factory=dict)
    votes: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    lapses: list[Mapping[str, Any]] = field(default_factory=list)


def _assembly_lines(
    ctx: _Ctx, ordered: Sequence[Event], assemblies: frozenset[str]
) -> list[tuple[int, StoryLine]]:
    """One line per assembly that sat or failed: who came and how many topics; the report, each
    topic heard (its outcome, speeches and votes) and each lapse are details. A skipped assembly,
    and the goals, projects and resolutions a meeting passed, are lines of their own."""
    out: list[tuple[int, StoryLine]] = []
    sittings: dict[str, _Sitting] = {ident: _Sitting() for ident in sorted(assemblies)}
    proposed: dict[str, Mapping[str, Any]] = {}  # queued topic id -> its proposal
    n = ctx.name

    def add(
        pos: int,
        event: Event,
        kind: str,
        who: tuple[str, ...],
        text: str,
        *details: str,
        tags: tuple[str, ...] = (),
    ) -> None:
        line = StoryLine(
            ctx.calendar.day(event.tick), event.tick, kind, who, text, details, tags=tags
        )
        out.append((pos, line))

    for pos, event in enumerate(ordered):
        d, kind = event.data, event.kind
        sitting = sittings.get(_text(d, "meeting"))
        meeting = d.get("meeting")
        body = _body(meeting, assemblies)
        where = "assembly" if sitting is not None else "meeting"
        if kind == "topic_proposed":
            proposed[_text(d, "item")] = d
        elif kind == "assembly_skipped":
            day = _int(d, "day")
            reason = SKIPPED_REASONS.get(_text(d, "reason"), _text(d, "reason").replace("_", " "))
            when = f" on day {day + DAY_NUMBER_BASE}" if day is not None else ""
            add(pos, event, "assembly", (), f"No assembly{when}: {reason or 'no reason given'}.")
        elif kind == "goal_set":
            goal = d.get("goal")
            goal = goal if isinstance(goal, Mapping) else {}
            sitting = sittings.get(_text(goal, "meeting"))
            text = f"{_body(goal.get('meeting'), assemblies)} set a goal: "
            add(
                pos,
                event,
                "assembly" if sitting else "meeting",
                (),
                text + _quote(_text(goal, "text")),
            )
        elif kind == "project_placed":
            what = (_text(d, "kind") or BUILDING).replace("_", " ")
            text = f"{body} placed a communal {what} site."
            add(pos, event, where, (), text, tags=("building",))
        elif kind == "project_failed":
            text = f"{body}'s project failed: {_lapse_words(d)}."
            add(pos, event, where, (), text)
        elif kind == "resolution_passed":
            add(pos, event, where, (), f"{body} resolved: {_quote(_text(d, 'text'))}")
        elif sitting is None:
            continue
        elif kind == "assembly_report":
            sitting.report = (pos, event)
        elif kind == "meeting_failed":
            sitting.failed = (pos, event)
        elif kind == "meeting_topic":
            sitting.topics.append(d)
        elif kind == "meeting_result":
            sitting.results[_text(d, "item")] = d
        elif kind == "meeting_speech":
            said = (_int(d, "order") or 0, _text(d, "speaker"), _text(d, "text"))
            sitting.speeches.setdefault(_text(d, "item"), []).append(said)
        elif kind == "meeting_vote":
            sitting.votes.setdefault(_text(d, "item"), []).append(
                (_text(d, "voter"), _text(d, "vote"))
            )
        elif kind == "topic_lapsed":
            sitting.lapses.append(d)
    for sitting in sittings.values():
        lapses = []
        for lapse in sitting.lapses:
            about = proposed.get(_text(lapse, "item"))
            if about is None:
                about = next(
                    (t for t in sitting.topics if t.get("item") == lapse.get("item")), None
                )
            key = "actor" if about is not None and "actor" in about else "proposer"
            head = _topic_head(ctx, about, key) if about is not None else _text(lapse, "item")
            lapses.append(f"Lapsed: {head} ({_lapse_words(lapse)}).")
        if sitting.report is not None:
            pos, event = sitting.report
            came = [v for v in event.data.get("attendees") or [] if isinstance(v, str)]
            raised = sum(1 for t in sitting.topics if t.get("raised") is True)
            heard = len(sitting.topics)
            topics = _plural(heard, "topic") if heard else "no topics"
            floor = f" ({raised} raised from the floor)" if raised else ""
            details = [_report_detail(event.data)]
            for number, topic in enumerate(sitting.topics, DAY_NUMBER_BASE):
                item = _text(topic, "item")
                result = sitting.results.get(item)
                outcome = f"; {_tally(result)}" if result is not None else ""
                details.append(f"{number}. {_topic_head(ctx, topic, 'proposer')}{outcome}.")
                details += [
                    f"{n(w)} said: {say}" for _, w, say in sorted(sitting.speeches.get(item, []))
                ]
                cast = sitting.votes.get(item, [])
                if cast:
                    details.append(f"Votes: {', '.join(f'{n(v)} {x}' for v, x in cast)}")
            text = f"Assembly at {HALL}: {len(came)} came; {topics}{floor}."
            add(pos, event, "assembly", _who(*came), text, *details, *lapses)
        elif sitting.failed is not None:
            pos, event = sitting.failed
            reason = _text(event.data, "reason")
            why = FAILURES.get(reason, reason.replace("_", " ") or "not held")
            present = event.data.get("attendees")
            names = [v for v in present if isinstance(v, str)] if isinstance(present, list) else []
            if reason in COUNTED_FAILURES and isinstance(present, list):
                why = f"{len(names)} came; {why}"
            add(pos, event, "assembly", _who(*names), f"Assembly at {HALL}: {why}.", *lapses)
    return out


def _office_terms(office: Mapping[str, Any]) -> str:
    """'1 seat; pay 2 berries a day' or '2 seats; no pay'."""
    seats = _int(office, "seats") or 1
    pay = office.get("pay")
    paid = "no pay"
    if isinstance(pay, Mapping):
        every = _int(pay, "every_days") or 1
        per = "a day" if every == 1 else f"every {every} days"
        paid = f"pay {_int(pay, 'qty') or 0} {_text(pay, 'item') or 'goods'} {per}"
    return f"{_plural(seats, 'seat')}; {paid}"


def _permission_words(permission: Mapping[str, Any]) -> str:
    kind = _text(permission, "kind")
    hours = permission.get("max_hours")
    if kind == "detain" and isinstance(hours, int | float):
        return f"detain up to {hours:g} h"
    if kind == "spend_communal":
        every = _int(permission, "every_days") or 1
        per = "a day" if every == 1 else f"every {every} days"
        return f"spend {_int(permission, 'limit') or 0} {_text(permission, 'item')} {per}"
    return kind.replace("_", " ")


def _office_details(office: Mapping[str, Any]) -> list[str]:
    details = []
    if _text(office, "duties"):
        details.append(f"Duties: {_quote(_text(office, 'duties'))}")
    permissions = [p for p in office.get("permissions") or [] if isinstance(p, Mapping)]
    if permissions:
        details.append(f"Permissions: {', '.join(_permission_words(p) for p in permissions)}")
    term = _int(office, "term_days")
    if term:
        details.append(f"Term: {_plural(term, 'day')}")
    stores = [s for s in office.get("stores") or [] if isinstance(s, str)]
    if stores:
        details.append(f"Stores: {', '.join(stores)}")
    return details


def _said(reason: str) -> str:
    """A stated reason as the end of a sentence: ": 'took from the store'" or nothing."""
    return f": {_quote(_clause(reason))}" if _clause(reason) else ""


def _office_lines(
    ctx: _Ctx, ordered: Sequence[Event], assemblies: frozenset[str]
) -> list[tuple[int, StoryLine]]:
    """Offices created, amended and abolished; holders seated and leaving; pay that fell short;
    permission uses, with the penalty a fine or confiscation applied and the detention a
    `detain` began folded in, and whether the target had a violation only as an "analyst:"
    detail; releases at the end of a detention."""
    out: list[tuple[int, StoryLine]] = []
    names: dict[str, str] = {}  # office id -> its name, as last recorded
    n = ctx.name

    def add(pos: int, event: Event, who: tuple[str, ...], text: str, *details: str) -> None:
        line = StoryLine(ctx.calendar.day(event.tick), event.tick, "office", who, text, details)
        out.append((pos, line))

    def later(pos: int, kind: str, **match: str) -> Event | None:
        """The first event of `kind` in the same tick after `pos` whose fields match."""
        tick = ordered[pos].tick
        for event in ordered[pos + 1 :]:
            if event.tick != tick:
                return None
            if event.kind == kind and all(_text(event.data, k) == v for k, v in match.items()):
                return event
        return None

    for pos, event in enumerate(ordered):
        d, kind = event.data, event.kind
        office_id = _text(d, "office_id")
        if _text(d, "office_name"):
            names[office_id] = _text(d, "office_name")
        name = names.get(office_id, office_id or "an office")
        body = _body(d.get("meeting"), assemblies)
        if kind in ("office_created", "office_amended"):
            office = d.get("office")
            office = office if isinstance(office, Mapping) else {}
            office_id = _text(office, "id")
            names[office_id] = _text(office, "name") or office_id
            title = f"{office_id} {names[office_id]}"
            if kind == "office_created":
                text = f"{body} created {title} ({_office_terms(office)})."
                add(pos, event, (), text, *_office_details(office))
            else:
                change = d.get("change")
                keys = sorted(change) if isinstance(change, Mapping) else []
                detail = (f"Changed: {', '.join(keys)}",) if keys else ()
                add(pos, event, (), f"{body} amended {title}.", *detail)
        elif kind == "office_abolished":
            holders = [h for h in d.get("holders") or [] if isinstance(h, str)]
            add(pos, event, _who(*holders), f"{body} abolished {office_id} {name}.")
        elif kind == "office_seated":
            vid, replaces = _text(d, "villager"), _text(d, "replaces")
            verb = "was elected" if d.get("meeting") else "was appointed"
            text = f"{n(vid)} {verb} {name} ({office_id}), replacing "
            text += f"{n(replaces) if replaces else 'nobody'}."
            end = _int(d, "term_end_tick")
            detail = (f"Term ends on day {ctx.day_number(end)}",) if end is not None else ()
            add(pos, event, _who(vid, replaces), text, *detail)
        elif kind == "office_vacated":
            vid, reason = _text(d, "villager"), _text(d, "reason")
            why = VACATED.get(reason, reason.replace("_", " ") or "left")
            add(pos, event, _who(vid), f"{n(vid)} left {office_id} {name} ({why}).")
        elif kind == "office_pay_short":
            holder = _text(d, "holder")
            text = f"{n(holder)}'s pay as {name} fell short: got {_items(d.get('paid'))}, "
            text += f"owed {_items(d.get('owed'))}."
            detail = ("No store to pay from",) if d.get("source") is None else ()
            add(pos, event, _who(holder), text, *detail)
        elif kind == "permission_used":
            holder, target = _text(d, "holder"), _text(d, "target")
            permission, reason = _text(d, "permission"), _text(d, "reason")
            items, said = _items(d.get("items")), _said(reason)
            head = f"{n(holder)}, as {name},"
            details: list[str] = []
            who = _who(holder, target)
            if permission == "fine":
                text = f"{head} fined {n(target)} {items}{said}."
            elif permission == "confiscate":
                text = f"{head} confiscated {items} from {n(target)}{said}."
            elif permission == "detain":
                held = later(pos, "detained", target=target, by=holder)
                kind_of = _text(held.data, "building_kind") if held is not None else ""
                place = f" in the {kind_of.replace('_', ' ')}" if kind_of else ""
                hours = d.get("hours")
                span = f" for {hours:g} h" if isinstance(hours, int | float) else ""
                text = f"{head} detained {n(target)}{place}{span}."
                details += [f"Reason: {_quote(_clause(reason))}"] if _clause(reason) else []
            elif permission == RELEASE:
                text = f"{head} released {n(target)}{said}."
            elif permission == "spend_communal":
                to = _text(d, "to")
                who = _who(holder, to)
                text = f"{head} gave {n(to)} {items} from the village store{said}."
            else:
                on = f" on {n(target)}" if target else ""
                text = f"{head} used {permission.replace('_', ' ') or 'a permission'}{on}{said}."
            if permission in ("fine", "confiscate"):
                penalty = later(pos, PENALTY_KIND, target=target, holder=holder)
                applied = {} if penalty is None else penalty.data
                if _text(applied, "reason") == "dead":
                    details.append(f"{n(target)} had died; nothing was taken")
                elif _bundle(applied.get("shortfall")):
                    taken = _items(applied.get("applied"))
                    details.append(f"Only {taken} taken ({_shortfall(applied)})")
            had = d.get("target_had_violation")
            if permission in PUNITIVE and target and isinstance(had, bool):
                some = "a" if had else "no"
                details.append(f"{VERDICT_LABEL}: {n(target)} had {some} violation in the window")
            add(pos, event, who, text, *details)
        elif kind == "released" and _text(d, "reason") != RELEASE:
            target, reason = _text(d, "target"), _text(d, "reason")
            why = RELEASED.get(reason, reason.replace("_", " ") or "released")
            add(pos, event, _who(target), f"{n(target)} was released from detention ({why}).")
    return out


def _party(ctx: _Ctx, party: str) -> str:
    return THE_VILLAGE if party == VILLAGE_PARTY else ctx.name(party)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _people(parties: Any) -> tuple[str, ...]:
    """The villager parties of a contract (the village is no villager)."""
    found = parties if isinstance(parties, list) else []
    return _who(*(p for p in found if isinstance(p, str) and p != VILLAGE_PARTY))


def _contract_lines(ctx: _Ctx, ordered: Sequence[Event]) -> list[tuple[int, StoryLine]]:
    """Contracts made (terms as details), each period's judgement as one line naming who kept
    and who broke it, notices, early ends and terms run out. Payments are not told."""
    out: list[tuple[int, StoryLine]] = []
    judged: dict[tuple[str, Any, int], list[tuple[int, Event]]] = {}

    def add(pos: int, event: Event, who: tuple[str, ...], text: str, *details: str) -> None:
        line = StoryLine(ctx.calendar.day(event.tick), event.tick, "contract", who, text, details)
        out.append((pos, line))

    for pos, event in enumerate(ordered):
        d, kind = event.data, event.kind
        ident = _text(d, "contract_id")
        if kind == "contract_made":
            contract = d.get("contract")
            contract = contract if isinstance(contract, Mapping) else {}
            parties = [p for p in contract.get("parties") or [] if isinstance(p, str)]
            gives = contract.get("gives")
            gives = gives if isinstance(gives, Mapping) else {}
            every = _int(contract, "period_days") or 1
            terms = [f"{_party(ctx, p)} gives {_items(gives.get(p))}" for p in parties]
            terms.append("every day" if every == 1 else f"every {every} days")
            made = " and ".join(_party(ctx, p) for p in parties) or SOMEONE
            text = f"{_capital(made)} made {_text(contract, 'id') or 'a contract'}: "
            text += f"{', '.join(terms)}."
            end, notice = _int(contract, "end_tick"), _int(contract, "notice_days")
            details = ["Open-ended" if end is None else f"Until day {ctx.day_number(end)}"]
            details.append(
                "Either may end it at once"
                if notice is None
                else f"Notice: {_plural(notice, 'day')}"
            )
            if contract.get("auto_pay") is True:
                details.append("Paid automatically")
            by = _text(contract, "made_by")
            if by and by != DIALOGUE_MADE:
                details.append(f"Agreed at {by}")
            add(pos, event, _people(parties), text, *details)
        elif kind in ("contract_fulfilled", "contract_breached"):
            judged.setdefault((ident, d.get("period"), event.tick), []).append((pos, event))
        elif kind == "contract_terminated":
            by, reason = _text(d, "by"), _text(d, "reason")
            end = _int(d, "end_tick")
            if reason == CONTRACT_DIED:
                text = f"{_capital(ident)} ended: {_party(ctx, by)} died."
            elif end is not None and end > event.tick:
                text = f"{_capital(_party(ctx, by))} gave notice on {ident}{_said(reason)}; "
                text += f"it ends on day {ctx.day_number(end)}."
            else:
                early = " early" if d.get("early") is True else ""
                text = f"{_capital(_party(ctx, by))} ended {ident}{early}{_said(reason)}."
            add(pos, event, _people(d.get("parties")), text)
        elif kind == "contract_ended":
            add(pos, event, _people(d.get("parties")), f"{_capital(ident)} ran its term.")
    for (ident, _, _), group in judged.items():
        pos, first = group[0]
        parts = []
        for _, event in group:
            who = _party(ctx, _text(event.data, "party"))
            if event.kind == "contract_fulfilled":
                parts.append(f"{who} kept it")
            else:
                parts.append(f"{who} broke it ({_items(event.data.get('shortfall'))} short)")
        add(
            pos,
            first,
            _people(first.data.get("parties")),
            f"{_capital(ident)}: {'; '.join(parts)}.",
        )
    return out
