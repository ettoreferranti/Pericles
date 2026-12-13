"""Story lines of meetings, laws and penalties (M3c) (REQ-EXP-009, ADR-0022)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from pericles.analysis.chronicle.common import (
    HOUSE,
    LAW_KINDS,
    MEETING_KINDS,
    PENALTY_KIND,
    StoryLine,
    _bundle,
    _Ctx,
    _int,
    _items,
    _quote,
    _text,
    _victim,
    _who,
)
from pericles.core.events import Event

# -- meetings, laws and penalties (M3c) --------------------------------------------------------

FAILURES: Mapping[str, str] = {
    "no_quorum": "no quorum",
    "town_hall_gone": "not held, the town hall was gone",
    "caller_dead": "not held, the caller had died",
    "law_gone": "not held, the law was gone",
    "invalid_payload": "not held, the proposal was no longer valid",
    "not_held": "not held",
}
COUNTED_FAILURES = frozenset({"no_quorum", "not_held"})  # failures that say how many came
DASH = "\u2013"  # an en dash, as in a tally "4-1"
AUTHORITY = "authority"
TRIAL_CAUSE = "trial"
CAUSE_WORDS = frozenset({"seen", "reported", "always", TRIAL_CAUSE})  # `penalty_applied.cause`
OFFICE_CAUSE = "office"  # `penalty_applied.cause` of a holder's fine: told by `_office_lines`
SKIP_REASONS: Mapping[str, str] = {"unknown law": "law gone"}  # `authority_change_skipped`
VOWELS = frozenset("aeiou")
LAW_VERBS: Mapping[str, str] = {
    "law_enacted": "enacted",
    "law_amended": "amended",
    "law_repealed": "repealed",
}


def _law_text(called: Mapping[str, Any], texts: Mapping[str, str]) -> str:
    """The text a law meeting is about: the proposed law's, the change's, or the law's own."""
    payload = called.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    law = payload.get("law")
    change = payload.get("change")
    proposed = _text(law, "text") if isinstance(law, Mapping) else ""
    changed = _text(change, "text") if isinstance(change, Mapping) else ""
    return proposed or changed or texts.get(_text(payload, "law_id"), "") or _text(called, "text")


def _charge(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    """What a sanction meeting tries the accused for, e.g. 'taking from Ada's house'."""
    act = _text(data, "act")
    if act == "took_from":
        return f"taking from {_victim(ctx, data)}'s {HOUSE}"
    if act == "broke_promise":
        return f"breaking a promise to {_victim(ctx, data)}"
    if act == "broke_law":
        return f"breaking {_text(data, 'law_id') or 'a law'}"
    return act.replace("_", " ") or "something"


def _shortfall(data: Mapping[str, Any]) -> str:
    short = sum(_bundle(data.get("shortfall")).values())
    return f"{short} short" if short else ""


def _penalty_clause(data: Mapping[str, Any]) -> str:
    """'fined 3 berries' or '3 berries confiscated', as a trial's sentence ends."""
    items = _items(data.get("items"))
    return f"{items} confiscated" if _text(data, "kind") == "confiscate" else f"fined {items}"


def _penalty_line(ctx: _Ctx, event: Event, cause: str) -> tuple[tuple[str, ...], str]:
    """(who, text) of an automatic penalty: 'Dov was fined 3 berries under law-2 (seen).'"""
    d = event.data
    target, law = _text(d, "target"), _text(d, "law_id")
    items = _items(d.get("items"))
    what = f"had {items} confiscated" if _text(d, "kind") == "confiscate" else f"was fined {items}"
    dead = _text(d, "reason") == "dead"
    if dead:
        what = "had died; nothing was taken"
    under = f" under {law}" if law else ""
    inside = ", ".join(part for part in (cause, "" if dead else _shortfall(d)) if part)
    tail = f" ({inside})" if inside else ""
    return _who(target), f"{ctx.name(target)} {what}{under}{tail}."


def _institution_lines(
    ctx: _Ctx, ordered: Sequence[Event], assemblies: frozenset[str]
) -> list[tuple[int, StoryLine]]:
    """Ad-hoc meeting calls, results, failures and lapses, law changes, skipped authority
    changes, trials and automatic penalties. The `assemblies` (meeting ids) are told by
    `_assembly_lines` and an office holder's penalty by `_office_lines`.

    A trial is a sanction meeting's result told as its verdict, with the penalty it applied; the
    votes and speeches of a meeting are details of its result. An automatic penalty names its
    `cause` (`seen`, `reported` or `always`); an event without one (an older run) has no
    parenthesis, and a failed meeting without `attendees` says only that it had no quorum."""
    out: list[tuple[int, StoryLine]] = []
    called: dict[str, Mapping[str, Any]] = {}
    speeches: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    votes: dict[str, list[tuple[str, str]]] = defaultdict(list)
    texts: dict[str, str] = {}  # law id -> its latest text
    taken: set[int] = set()  # penalties told as part of a trial
    n = ctx.name

    def add(
        pos: int,
        event: Event,
        who: tuple[str, ...],
        kind: str,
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
        ident = _text(d, "meeting")
        if kind in MEETING_KINDS | {"meeting_speech", "meeting_vote"} and ident in assemblies:
            continue
        if kind == "meeting_called":
            called[ident] = d
            caller, topic = _text(d, "caller"), _text(d, "topic") or "proposal"
            payload = d.get("payload")
            accused = _text(payload, "accused") if isinstance(payload, Mapping) else ""
            if topic == "sanction":
                about = f"a sanction against {n(accused)}." if accused else "a sanction."
            else:
                subject = _law_text(d, texts) if topic == "law" else _text(d, "text")
                about = f"{_noun(topic)}: {_quote(subject)}"
            add(
                pos,
                event,
                _who(caller),
                "meeting",
                f"{n(caller)} called a meeting at the town hall about {about}",
            )
        elif kind == "meeting_speech":
            speeches[ident].append((_int(d, "order") or 0, _text(d, "speaker"), _text(d, "text")))
        elif kind == "meeting_vote":
            votes[ident].append((_text(d, "voter"), _text(d, "vote")))
        elif kind == "meeting_failed":
            why = FAILURES.get(_text(d, "reason"), _text(d, "reason").replace("_", " "))
            topic = _text(called.get(ident, {}), "topic")
            what = f" on {_noun(topic)}" if topic else ""
            came = d.get("attendees")
            if _text(d, "reason") in COUNTED_FAILURES and isinstance(came, list):
                why = f"{len(came)} came; {why}"
            add(
                pos,
                event,
                _who(*(c for c in came if isinstance(c, str))) if isinstance(came, list) else (),
                "meeting",
                f"Meeting{what}: {why}.",
            )
        elif kind == "meeting_result":
            first = called.get(ident, {})
            topic = _text(first, "topic")
            yes, no = _int(d, "yes") or 0, _int(d, "no") or 0
            tally = f"{yes}{DASH}{no}"
            voters = tuple(v for v, _ in votes[ident])
            details = [f"{n(who)} said: {say}" for _, who, say in sorted(speeches[ident])]
            if votes[ident]:
                details.append(f"Votes: {', '.join(f'{n(v)} {x}' for v, x in votes[ident])}")
            payload = first.get("payload")
            payload = payload if isinstance(payload, Mapping) else {}
            if topic == "sanction" and _text(payload, "accused"):
                accused = _text(payload, "accused")
                verdict_ = f"guilty {tally}" if d.get("passed") is True else f"not guilty {tally}"
                found = next(
                    (
                        later
                        for later, e in enumerate(ordered[pos + 1 :], pos + 1)
                        if e.kind == PENALTY_KIND
                        and e.tick == event.tick
                        and _text(e.data, "cause") == TRIAL_CAUSE
                        and _text(e.data, "target") == accused
                    ),
                    None,
                )
                end = ""
                if d.get("passed") is True and found is not None:
                    taken.add(found)
                    sentence = ordered[found].data
                    short = _shortfall(sentence)
                    end = f"; {_penalty_clause(sentence)}" + (f" ({short})" if short else "")
                    if _text(sentence, "reason") == "dead":
                        end = "; the accused had died, nothing taken"
                text = f"Trial of {n(accused)} for {_charge(ctx, payload)}: {verdict_}{end}."
                add(pos, event, _who(accused, *voters), "meeting", text, *details, tags=("law",))
                continue
            abstained = _int(d, "abstain") or 0
            outcome = "passed" if d.get("passed") is True else "did not pass"
            what = f" on {_noun(topic)}" if topic else ""
            came = _int(d, "attendees")
            head = f"Meeting{what}: " + (f"{came} came; " if came is not None else "")
            text = f"{head}{outcome} {tally} ({abstained} abstained)."
            add(pos, event, _who(*voters), "meeting", text, *details)
        elif kind in LAW_KINDS:
            law = d.get("law")
            law = law if isinstance(law, Mapping) else {}
            ident_law = _text(law, "id") or _text(d, "law_id")
            if kind != "law_repealed":
                texts[ident_law] = _text(law, "text")
            author = _text(law, "author") or _text(d, "by")
            who_made = f"The {author}" if author else "Someone"
            version = _int(law, "version")
            head = f"{who_made} {LAW_VERBS[kind]} {ident_law or 'a law'}"
            details = []
            if kind == "law_enacted":
                text = f"{head}: {_quote(_text(law, 'text'))}"
            elif kind == "law_amended":
                text = f"{head} (v{version})" if version is not None else head
                details.append(f"Now: {_quote(_text(law, 'text'))}")
            else:
                text = head
            if kind != "law_repealed":
                details += _law_details(law)
            add(pos, event, (), "law", text, *details)
        elif kind == "topic_lapsed" and ident not in assemblies:
            topic = _text(called.get(ident, {}), "topic")
            what = f" on {_noun(topic)}" if topic else ""
            add(pos, event, (), "meeting", f"Meeting{what}: lapsed, {_lapse_words(d)}.")
        elif kind == "authority_change_skipped":
            op, law = _text(d, "op") or "change", _text(d, "law_id") or "a law"
            why = SKIP_REASONS.get(_text(d, "reason"), _text(d, "reason") or "no reason given")
            add(pos, event, (), "law", f"Scheduled authority change skipped: {op} {law} ({why}).")
        elif kind == PENALTY_KIND and pos not in taken and _text(d, "cause") != OFFICE_CAUSE:
            cause = _text(d, "cause")
            who, text = _penalty_line(ctx, event, cause if cause in CAUSE_WORDS else "")
            add(pos, event, who, "law", text)
    return out


def _noun(topic: str) -> str:
    return f"{'an' if topic[:1] in VOWELS else 'a'} {topic}"


def _law_details(law: Mapping[str, Any]) -> list[str]:
    details = []
    if _text(law, "mode"):
        details.append(f"Mode: {_text(law, 'mode')}")
    penalty = law.get("penalty")
    if isinstance(penalty, Mapping):
        went = _text(penalty, "beneficiary")
        details.append(
            f"Penalty: {_penalty_clause(penalty)}" + (f", to the {went}" if went else "")
        )
    return details


LAPSE_INVALID = "invalid_payload"  # a lapse reason's prefix when the proposal is no longer valid


def _lapse_words(data: Mapping[str, Any]) -> str:
    """A lapse reason in words: 'proposer dead', 'no longer valid: unknown office'."""
    raw = _text(data, "reason")
    head, _, rest = raw.partition(":")
    if head == LAPSE_INVALID:
        return "no longer valid" + (f": {rest.replace('_', ' ')}" if rest else "")
    return raw.replace("_", " ") or "no reason given"
