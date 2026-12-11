"""Narrate a run's events as days of story lines plus routine summaries (REQ-EXP-009, ADR-0022).

`narrate` is pure: it reads no files and does not need a finished run, which makes it the seam
for a later live view. Every sentence is a template over recorded data; nothing is invented.
Routine activity is counted into one summary sentence per villager per day, and repeated
failures into one "rough day" line per villager per day, so the story never becomes a log.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pericles.analysis.accusations import UNVERIFIABLE, known_villagers, verdict
from pericles.analysis.chronicle.load import MINUTES_PER_HOUR, Calendar
from pericles.analysis.metrics import OPPORTUNIST
from pericles.core.events import Event

KINDS = (
    "talk",
    "trade",
    "gift",
    "family",
    "building",
    "learning",
    "promise",
    "mind",
    "trouble",
    "crime",
    "board",
    "meeting",
    "law",
    "assembly",
    "office",
    "contract",
)

DIALOGUE_KINDS = frozenset(
    {"dialogue_started", "dialogue_turn", "dialogue_turn_invalid", "dialogue_ended"}
)
# Outcome events that carry a `dialogue` id and fold into that dialogue's line.
FOLDED_KINDS = frozenset(
    {
        "trade_executed",
        "trade_failed",
        "gift",
        "gift_failed",
        "promise_made",
        "promise_rejected",
        "lesson_started",
        "lesson_rejected",
        "couple_failed",
    }
)
# Dialogue notes without a dialogue id: matched to a dialogue of the same tick and pair.
# Dialogue notes: folded by dialogue id, else by same tick and pair, else told on their own.
NOTE_KINDS = frozenset(
    {"dialogue_declined", "help_refused", "trade_refused", "reported", "accused"}
)
FAMILY_KINDS = frozenset(
    {"couple_formed", "conceived", "born", "died", "pregnancy_lost", "came_of_age"}
)
SITE_KIND = "site_placed"
BUILDING_KINDS = frozenset({SITE_KIND, "building_completed"})
BUILDING = "building"  # a building whose kind is not recorded
VILLAGE = "The village"  # who finishes a building (completions name no builder)
PLURAL_SUFFIX = "s"  # "14 palisades"
LEARNING_KINDS = frozenset({"lesson_started", "taught", "lesson_void", "technology_learned"})
PROMISE_KINDS = frozenset({"promise_made", "promise_kept", "promise_broken", "promise_void"})
MIND_KINDS = frozenset({"reflected"})
TRADE_KINDS = frozenset({"trade_executed", "trade_failed"})
CRITICAL_KIND = "need_critical"
NATURAL_DEATH_CAUSES = frozenset({"old_age"})  # any other death is also tagged trouble
# Folded outcome kind -> the tag it adds to its talk line.
OUTCOME_TAGS: Mapping[str, str] = {
    "trade_executed": "trade",
    "trade_failed": "trade",
    "gift": "gift",
    "gift_failed": "gift",
    "promise_made": "promise",
    "promise_rejected": "promise",
    "lesson_started": "learning",
    "lesson_rejected": "learning",
    "couple_failed": "family",
}

# Failures counted into one "rough day" line per villager per day.
TROUBLE_KINDS = frozenset(
    {
        "plan_invalid",
        "mind_fallback",
        "intent_rejected",
        "move_failed",
        "gift_failed",
        "reflection_invalid",
        "promise_rejected",
        "lesson_rejected",
    }
)
STEP_KIND = "plan_step"
STEP_FAILED = "failed"
# Failure kind -> (label for one, label for many).
TROUBLE_LABELS: Mapping[str, tuple[str, str]] = {
    "plan_invalid": ("plan rejected", "plans rejected"),
    "mind_fallback": ("fallback to the scripted mind", "fallbacks to the scripted mind"),
    "intent_rejected": ("action refused", "actions refused"),
    "move_failed": ("move failed", "moves failed"),
    STEP_KIND: ("plan step failed", "plan steps failed"),
    "gift_failed": ("gift refused", "gifts refused"),
    "reflection_invalid": ("reflection rejected", "reflections rejected"),
    "promise_rejected": ("promise refused", "promises refused"),
    "lesson_rejected": ("lesson refused", "lessons refused"),
}

# Counted into each villager's daily routine summary, never told as story.
ROUTINE_KINDS = frozenset(
    {
        "moved",
        "move_started",
        "arrived",
        "stopped",
        "work_started",
        "work_done",
        "work_interrupted",
        "ate",
        "fell_asleep",
        "woke",
        "item_taken",
        "item_deposited",
        "delivered",
        STEP_KIND,
        "plan_routine",
        "plan_made",  # its goal and reason appear in talk and gift details
        "moved_in",
        "couple_proposed",
        "couple_proposal_expired",
        "tool_broken",
        "inherited",
        "estate_lost",
        "ownership_changed",
        "couple_failed",
        "estate_stored",
        "office_pay",  # a holder's pay; a shortfall is told (`office_pay_short`)
    }
)
# M3b: thefts, losses, interventions, guarding (kind `crime`) and board posts (kind `board`).
# Each is told by its own builder below, never counted as routine. `trust_changed` is log-only
# (REQ-SOC-013): it explains the opinions on a villager's page, and has no story line.
CRIME_KINDS = frozenset({"take_started", "take_unowned", "loss_discovered", "intervened"})
WATCH_KINDS = frozenset({"watch_started", "watch_ended"})
BOARD_KIND = "board_posted"
# M3c (REQ-SOC-005, -014, -015): meetings, laws and penalties are told by `_institution_lines`.
# Votes and speeches fold into the meeting result. Violations and attempts are ground truth: told
# only as "analyst:" details of a crime line, or as "analyst:" crime lines of their own when no
# take carries them (`_crime_lines`). The other law kinds restate a line already told.
MEETING_KINDS = frozenset({"meeting_called", "meeting_result", "meeting_failed"})
LAW_KINDS = frozenset({"law_enacted", "law_amended", "law_repealed"})
PENALTY_KIND = "penalty_applied"
ANALYST_KINDS = frozenset({"law_violation", "attempted_violation"})
AUTHORITY_KINDS = frozenset({"authority_change_skipped"})
# M3d (REQ-SOC-018 to -020, -024): an assembly is one line with its report, topics, votes and
# lapses as details (`_assembly_lines`); offices, permission uses and detentions are told by
# `_office_lines` (a use's ground truth only in an "analyst:" detail); contracts by
# `_contract_lines`, one line per period judged.
ASSEMBLY_KINDS = frozenset(
    {
        "assembly_report",
        "assembly_skipped",
        "meeting_topic",
        "topic_lapsed",
        "goal_set",
        "project_placed",
        "project_failed",
        "resolution_passed",
    }
)
OFFICE_KINDS = frozenset(
    {
        "office_created",
        "office_amended",
        "office_abolished",
        "office_seated",
        "office_vacated",
        "office_pay_short",
        "permission_used",
        "detained",
        "released",
    }
)
CONTRACT_KINDS = frozenset(
    {
        "contract_made",
        "contract_fulfilled",
        "contract_breached",
        "contract_terminated",
        "contract_ended",
    }
)
INSTITUTION_KINDS = (
    MEETING_KINDS
    | LAW_KINDS
    | {PENALTY_KIND}
    | ANALYST_KINDS
    | AUTHORITY_KINDS
    | ASSEMBLY_KINDS
    | OFFICE_KINDS
    | CONTRACT_KINDS
)
IGNORED_KINDS = frozenset(
    {
        "trust_changed",
        "meeting_speech",
        "meeting_vote",
        "law_posted",
        "law_learned",
        "law_forgotten",
        "law_notice",
        "penalty_items_removed",
        "claim_made",
        "topic_proposed",  # told when its topic is heard, or as a lapse of the assembly
        "office_learned",
        "contract_paid",  # restated by the period's `contract_fulfilled`
        "outcome_rejected",  # a dialogue outcome dropped for a bad speaker: nothing happened
    }
)
GUARD_VERBS: Mapping[str, str] = {"guard": "guarded", "patrol": "patrolled"}
# `accused` events that restate a claim already told by a `reported` or `board_posted` event.
RESTATED_VIA = frozenset({"dialogue", "board"})
HOUSE = "house"  # what a store is called when the log never names its building kind
A_BUILDING = "a building"
VIOLATION_TAGS = (("under_duress", "under duress"), ("unaware", "unaware"))
VERDICT_LABEL = "analyst"  # verdicts are analysis, never villager knowledge (REQ-SOC-012 AC3)
CLAIM_ACTS = ("took_from", "broke_promise")
STORY_KINDS = (
    DIALOGUE_KINDS
    | FOLDED_KINDS
    | NOTE_KINDS
    | FAMILY_KINDS
    | BUILDING_KINDS
    | LEARNING_KINDS
    | PROMISE_KINDS
    | MIND_KINDS
    | TRADE_KINDS
    | CRIME_KINDS
    | WATCH_KINDS
    | IGNORED_KINDS
    | INSTITUTION_KINDS
    | {CRITICAL_KIND, BOARD_KIND}
)
# Routine phrases: event kind -> verb phrase taking a "N times" count.
ROUTINE_PHRASES: Mapping[str, str] = {
    "ate": "ate",
    "delivered": "delivered to building sites",
    "item_taken": "took from stores",
    "item_deposited": "stored goods",
    "couple_proposed": "proposed",
    "moved_in": "moved into a home",
    "office_pay": "was paid for an office",
}
MOVE_KIND = "moved"
WORK_KIND = "work_done"
BUILD_WORK = "construction"  # work_done.work for building a site
SLEEP_KIND, WAKE_KIND = "fell_asleep", "woke"
OTHER = "other"
ACTOR_FIELDS = ("actor", "giver", "promisor", "teacher", "villager", "mother", "holder")

DAY_NUMBER_BASE = 1  # days are shown 1-based ("Day 1" is day index 0)
GIFT_WINDOW_MINUTES = 360  # a giver's gifts this close together read as one spree
QUOTE_LIMIT = 80  # longest error quoted in a sentence; details keep the full text
ELLIPSIS = "…"
SOMEONE = "someone"
ENDINGS: Mapping[str, str] = {
    "leave": "a speaker left",
    "max_turns": "turn limit",
    "declined": "declined",
}
ERROR_ENDING = "stopped by invalid output"
BACKEND_ENDING = "stopped by a backend error"
BACKEND_PREFIX = "backend:"
DECLINED = "declined"
TALK_STEP = "talk"
GIVE_STEP = "give"
COUPLE_OUTCOME = "couple"

NameOf = Callable[[str], str]


@dataclass(frozen=True)
class Turn:
    speaker: str
    say: str
    intent: str
    terms: Mapping[str, Any] | None
    about: str | None
    invalid: str | None  # the error of a rejected retry; `say` is "" then


@dataclass(frozen=True)
class StoryLine:
    day: int
    tick: int
    kind: str
    who: tuple[str, ...]  # villager ids involved, the actor first
    text: str  # plain text, not escaped
    details: tuple[str, ...]
    transcript: tuple[Turn, ...] = ()
    tags: tuple[str, ...] = ()  # every kind the line matches; always includes `kind`

    def __post_init__(self) -> None:
        tags = {*self.tags, self.kind}
        ordered = tuple(k for k in KINDS if k in tags) + tuple(sorted(tags - set(KINDS)))
        object.__setattr__(self, "tags", ordered)


@dataclass(frozen=True)
class Day:
    index: int
    lines: tuple[StoryLine, ...]
    routine: Mapping[str, str]  # villager id -> one-sentence routine summary


# -- small readers -----------------------------------------------------------------------------


def _text(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ""


def _int(data: Mapping[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bundle(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(k): v
        for k, v in sorted(value.items())
        if isinstance(v, int) and not isinstance(v, bool)
    }


def _join(parts: Sequence[str]) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def _items(value: Any) -> str:
    bundle = _bundle(value)
    return _join([f"{qty} {item}" for item, qty in bundle.items()]) or "nothing"


def _clause(text: str) -> str:
    """Model text used inside a sentence: trimmed, without a closing full stop."""
    return text.strip().rstrip(".").strip()


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def _quote(text: str) -> str:
    short = text if len(text) <= QUOTE_LIMIT else text[: QUOTE_LIMIT - 1] + ELLIPSIS
    return f"'{short}'"


def _first_actor(data: Mapping[str, Any]) -> str:
    for key in ACTOR_FIELDS:
        value = _text(data, key)
        if value:
            return value
    return ""


@dataclass(frozen=True)
class _Ctx:
    calendar: Calendar
    name_of: NameOf
    # (tick, seq) of a claim event -> its verdict; analysts only, set by `narrate`
    verdicts: Mapping[tuple[int, int], str] = field(default_factory=dict)

    def name(self, vid: str) -> str:
        return self.name_of(vid) if vid else SOMEONE

    def names(self, vids: Iterable[str]) -> str:
        return _join([self.name(v) for v in vids])

    def day_number(self, tick: int | None) -> str:
        return "?" if tick is None else str(self.calendar.day(tick) + DAY_NUMBER_BASE)

    def analyst(self, event: Event) -> str | None:
        """The detail line giving an event's verdict, if one was judged for it."""
        found = self.verdicts.get((event.tick, event.seq))
        return None if found is None else f"{VERDICT_LABEL}: {found}"

    def reason(self, raw: str) -> str:
        """An engine failure reason in words, e.g. `missing:elin:fish` -> 'Elin had no fish'."""
        parts = raw.split(":")
        if parts[0] == "missing" and len(parts) == 3:
            return f"{self.name(parts[1])} did not have enough {parts[2]}"
        if parts[0] == "carry_limit" and len(parts) == 2:
            return f"{self.name(parts[1])} could not carry it"
        if parts[0] == "died" and len(parts) == 2:
            return f"{self.name(parts[1])} died"
        return raw.replace("_", " ") if raw else "no reason given"


def _who(*vids: str) -> tuple[str, ...]:
    out: list[str] = []
    for vid in vids:
        if vid and vid not in out:
            out.append(vid)
    return tuple(out)


# -- plans -------------------------------------------------------------------------------------

PLAN_KINDS = frozenset({"plan_made", "plan_routine", "mind_fallback"})


class _Plans:
    """Each villager's plan decisions in log order, to find the plan behind a talk or gift."""

    def __init__(self, ordered: Sequence[Event]) -> None:
        self._by_actor: dict[str, list[tuple[int, Event]]] = defaultdict(list)
        for pos, event in enumerate(ordered):
            actor = _text(event.data, "actor")
            if event.kind in PLAN_KINDS and actor:
                self._by_actor[actor].append((pos, event))

    def latest(self, actor: str, pos: int) -> Event | None:
        found = None
        for at, event in self._by_actor.get(actor, ()):
            if at > pos:
                break
            found = event
        return found

    def latest_made(self, actor: str, pos: int) -> tuple[int, Event] | None:
        found = None
        for at, event in self._by_actor.get(actor, ()):
            if at > pos:
                break
            if event.kind == "plan_made":
                found = (at, event)
        return found


def _plan_detail(ctx: _Ctx, actor: str, plan: Mapping[str, Any]) -> str:
    goal, reason = _text(plan, "goal"), _text(plan, "reason")
    return f"{ctx.name(actor)}'s plan: {goal or 'no goal given'} — {reason or 'no reason given'}"


def _talk_reason(ctx: _Ctx, plans: _Plans, initiator: str, partner: str, pos: int) -> str | None:
    """The initiator's reason, from their latest plan if it is an LLM plan with a talk step."""
    plan = plans.latest(initiator, pos)
    if plan is None or plan.kind != "plan_made":
        return None
    talks = _has_step(plan.data, TALK_STEP, partner)
    return _plan_detail(ctx, initiator, plan.data) if talks else None


def _has_step(plan: Mapping[str, Any], action: str, target: str | None = None) -> bool:
    """Whether the plan has a step with this action (and this target, when given)."""
    steps = plan.get("steps")
    return isinstance(steps, list) and any(
        isinstance(s, Mapping)
        and s.get("action") == action
        and (target is None or s.get("target") == target)
        for s in steps
    )


# -- dialogues ---------------------------------------------------------------------------------


@dataclass
class _Talk:
    ident: str
    events: list[tuple[int, Event]]


def _dialogue_groups(ordered: Sequence[Event]) -> tuple[dict[str, _Talk], set[int]]:
    """Dialogue id -> its events (dialogue events, outcomes, notes); and the positions used."""
    talks: dict[str, _Talk] = {}
    for pos, event in enumerate(ordered):
        ident = _text(event.data, "dialogue")
        if event.kind in DIALOGUE_KINDS and ident:
            talks.setdefault(ident, _Talk(ident, [])).events.append((pos, event))
    used = {pos for talk in talks.values() for pos, _ in talk.events}
    pairs: dict[tuple[int, frozenset[str]], str] = {}
    for talk in talks.values():
        for _, event in talk.events:
            if event.kind == "dialogue_started":
                pair = frozenset((_text(event.data, "initiator"), _text(event.data, "partner")))
                pairs.setdefault((event.tick, pair), talk.ident)
    for pos, event in enumerate(ordered):
        ident = _text(event.data, "dialogue")
        if event.kind in FOLDED_KINDS and ident in talks:
            talks[ident].events.append((pos, event))
            used.add(pos)
        elif event.kind in NOTE_KINDS:
            other = _text(event.data, "target") or _text(event.data, "listener")
            key = (event.tick, frozenset((_text(event.data, "actor"), other)))
            found = ident if ident in talks else pairs.get(key)
            if found is not None:
                talks[found].events.append((pos, event))
                used.add(pos)
    for talk in talks.values():
        talk.events.sort(key=lambda item: item[0])
    return talks, used


def _trade_phrase(ctx: _Ctx, event: Event) -> tuple[str, str | None]:
    """A trade outcome as a phrase, plus a detail line when it failed."""
    data = event.data
    a, b = _text(data, "a"), _text(data, "b")
    if event.kind == "trade_executed":
        gives, gets = _items(data.get("a_gives")), _items(data.get("b_gives"))
        return f"{ctx.name(a)} traded {gives} for {ctx.name(b)}'s {gets}", None
    raw = _text(data, "reason")
    words = ctx.reason(raw)
    gives, gets = _items(data.get("gives")), _items(data.get("gets"))
    phrase = (
        f"{ctx.name(a)} agreed to trade {gives} for {ctx.name(b)}'s {gets}, "
        f"but the trade failed: {words}"
    )
    return phrase, f"Trade failed: {words} (engine reason: {raw or 'none'})"


def _outcome(ctx: _Ctx, event: Event) -> tuple[str | None, str | None]:
    """A dialogue outcome or note as (phrase for the sentence, detail line)."""
    data, kind = event.data, event.kind
    if kind in TRADE_KINDS:
        return _trade_phrase(ctx, event)
    raw = _text(data, "reason")
    if kind == "gift":
        giver, receiver = _text(data, "giver"), _text(data, "receiver")
        return f"{ctx.name(giver)} gave {ctx.name(receiver)} {_items(data.get('items'))}", None
    if kind == "gift_failed":
        giver = _text(data, "giver")
        phrase = f"a gift of {_items(data.get('items'))} from {ctx.name(giver)} failed"
        return phrase, f"Gift failed: {ctx.reason(raw)} (engine reason: {raw or 'none'})"
    if kind == "promise_made":
        return _promise_made(ctx, data), None
    if kind == "promise_rejected":
        promisor = _text(data, "promisor")
        phrase = f"a promise of {_items(data.get('give'))} by {ctx.name(promisor)} failed"
        return phrase, f"Promise refused: {ctx.reason(raw)} (engine reason: {raw or 'none'})"
    if kind == "lesson_started":
        return _lesson_started(ctx, data), None
    if kind == "lesson_rejected":
        teacher, knowledge = _text(data, "teacher"), _text(data, "knowledge")
        phrase = f"{ctx.name(teacher)}'s lesson in {knowledge or 'something'} failed"
        return phrase, f"Lesson refused: {ctx.reason(raw)} (engine reason: {raw or 'none'})"
    if kind == "couple_failed":
        return "becoming a couple failed", f"Couple failed: {ctx.reason(raw)}"
    actor = ctx.name(_text(data, "actor"))
    if kind == "dialogue_declined":
        return None, f"{actor} declined: {_text(data, 'reason')}"
    if kind == "help_refused":
        target = ctx.name(_text(data, "target"))
        return None, f"{actor} refused to help {target}: {_text(data, 'reason')}"
    if kind == "trade_refused":
        target = ctx.name(_text(data, "target"))
        return None, f"{actor} refused {target}'s trade: {_text(data, 'reason')}"
    if kind == "accused" and _text(data, "via") in RESTATED_VIA:
        return None, None  # the `reported` or `board_posted` event tells it
    about = ctx.name(_text(data, "about"))
    detail = f"{actor} spoke about {about}: {_text(data, 'say')}"
    return _report_sentence(ctx, event, f"{actor} told {ctx.name(_text(data, 'listener'))}"), detail


def _report_sentence(ctx: _Ctx, event: Event, told: str) -> str | None:
    """The sentence (without its full stop) for a spoken claim, or None for gossip with no claim.
    `told` is the speaker and listener ('Bram told Dov'); an accusation is 'Bram accused X'."""
    data = event.data
    about, act = _text(data, "about"), _text(data, "act")
    if _accusation(event):
        speaker = ctx.name(_text(data, "actor"))
        return (
            f"{speaker} accused {ctx.name(about)}{_accused_of(ctx, act, data)}{_heard(ctx, data)}"
        )
    claim = _claim_phrase(ctx, about, act, data)
    return f"{told} that {claim}{_heard(ctx, data)}" if claim else None


def _victim(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    return ctx.name(_text(data, "victim"))


def _claim_phrase(ctx: _Ctx, about: str, act: str, data: Mapping[str, Any]) -> str | None:
    """What a claim says happened, e.g. 'Hugo took from Cora's house'; None when it names no act."""
    if act == "took_from":
        return f"{ctx.name(about)} took from {_victim(ctx, data)}'s {HOUSE}"
    if act == "broke_promise":
        return f"{ctx.name(about)} broke a promise to {_victim(ctx, data)}"
    if act == "broke_law":
        return f"{ctx.name(about)} broke {_text(data, 'law_id') or 'a law'}"
    return None


def _accused_of(ctx: _Ctx, act: str, data: Mapping[str, Any]) -> str:
    """The charge of an accusation, e.g. ' of taking from Cora's house'; empty for no known act."""
    if act == "took_from":
        return f" of taking from {_victim(ctx, data)}'s {HOUSE}"
    if act == "broke_promise":
        return f" of breaking a promise to {_victim(ctx, data)}"
    if act == "broke_law":
        return f" of breaking {_text(data, 'law_id') or 'a law'}"
    return ""


def _chain(data: Mapping[str, Any]) -> list[str]:
    chain = data.get("chain")
    return [c for c in chain if isinstance(c, str)] if isinstance(chain, list) else []


def _heard(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    """' (heard from Elin)': the speaker's own source, the first of the hearsay chain."""
    chain = _chain(data)
    return f" (heard from {ctx.name(chain[0])})" if chain else ""


def _report_details(ctx: _Ctx, event: Event) -> list[str]:
    """Detail lines of a spoken claim: its hearsay chain when longer than one, and its verdict."""
    out: list[str] = []
    chain = _chain(event.data)
    if len(chain) > 1:
        out.append(f"Hearsay chain: {', '.join(ctx.name(c) for c in chain)}")
    found = ctx.analyst(event)
    if found is not None:
        out.append(found)
    return out


def _theft_claim(event: Event) -> bool:
    """A spoken claim that someone took from a store: its talk line also matches `crime`."""
    return event.kind == "reported" and _text(event.data, "act") == "took_from"


def _accusation(event: Event) -> bool:
    return event.kind == "accused" or event.data.get("accusation") is True


_REFUSAL_VERBS = {
    "dialogue_declined": "declined to talk with",
    "help_refused": "refused to help",
    "trade_refused": "refused a trade with",
}


def _note_line(ctx: _Ctx, event: Event) -> tuple[str, tuple[str, ...], str, tuple[str, ...]]:
    """A dialogue note with no dialogue to join, told on its own talk line."""
    data, n = event.data, ctx.name
    actor = _text(data, "actor")
    if event.kind in _REFUSAL_VERBS:
        target = _text(data, "target")
        verb = _REFUSAL_VERBS[event.kind]
        reason = _text(data, "reason")
        details = (f"{n(actor)} said: {reason}",) if reason else ()
        return "talk", _who(actor, target), f"{n(actor)} {verb} {n(target)}.", details
    listener, about = _text(data, "listener"), _text(data, "about")
    told = _report_sentence(ctx, event, f"{n(actor)} told {n(listener)}")
    if told is None:
        told = f"{n(actor)} told {n(listener)} about {n(about)}"
    elif _accusation(event):
        told = told.replace(f"accused {n(about)}", f"accused {n(about)} to {n(listener)}", 1)
    say = _text(data, "say")
    said = [f"{n(actor)} said: {say}"] if say else []
    return "talk", _who(actor, listener, about), f"{told}.", (*said, *_report_details(ctx, event))


def _talk_line(ctx: _Ctx, talk: _Talk, plans: _Plans) -> tuple[int, StoryLine]:
    started = next((e for _, e in talk.events if e.kind == "dialogue_started"), None)
    ended = next((e for _, e in talk.events if e.kind == "dialogue_ended"), None)
    first_pos, first = talk.events[0]
    pos, anchor = next(
        ((p, e) for p, e in talk.events if e.kind == "dialogue_started"), (first_pos, first)
    )
    transcript: list[Turn] = []
    phrases: list[str] = []
    details: list[str] = []
    tags = {OUTCOME_TAGS[e.kind] for _, e in talk.events if e.kind in OUTCOME_TAGS}
    tags |= {"crime" for _, e in talk.events if _theft_claim(e)}
    for _, event in talk.events:
        data = event.data
        if event.kind == "dialogue_turn":
            terms = data.get("terms")
            about = data.get("about")
            transcript.append(
                Turn(
                    speaker=_text(data, "speaker"),
                    say=_text(data, "say"),
                    intent=_text(data, "intent"),
                    terms=terms if isinstance(terms, Mapping) else None,
                    about=about if isinstance(about, str) else None,
                    invalid=None,
                )
            )
        elif event.kind == "dialogue_turn_invalid":
            error = data.get("error")
            transcript.append(
                Turn(_text(data, "speaker"), "", "", None, None, str(error or "invalid"))
            )
        elif event.kind not in DIALOGUE_KINDS:
            phrase, detail = _outcome(ctx, event)
            if phrase:
                phrases.append(phrase)
            if detail:
                details.append(detail)
            if event.kind in ("reported", "accused"):
                details.extend(_report_details(ctx, event))
    speakers = [t.speaker for t in transcript if t.speaker]
    initiator = _text(started.data, "initiator") if started else ""
    partner = _text(started.data, "partner") if started else ""
    initiator = initiator or (speakers[0] if speakers else "")
    partner = partner or next((s for s in speakers if s != initiator), "")
    end = ended.data if ended else {}
    turns = _int(end, "turns")
    turns = turns if turns is not None else sum(1 for t in transcript if t.invalid is None)
    reason = _text(end, "reason")
    outcomes = end.get("outcomes")
    if (
        isinstance(outcomes, list)
        and COUPLE_OUTCOME in outcomes
        and not any(e.kind == "couple_failed" for _, e in talk.events)
    ):
        phrases.append("they agreed to become a couple")
    if isinstance(outcomes, list) and COUPLE_OUTCOME in outcomes:
        tags.add(OUTCOME_TAGS["couple_failed"])
    me, them = ctx.name(initiator), ctx.name(partner)
    if phrases:
        text = f"{me} talked with {them}: {'; '.join(phrases)}."
    elif reason == DECLINED:
        text = f"{them} declined to talk with {me}."
    elif turns == 0:
        text = f"{me} tried to talk with {them}, but no valid words were exchanged."
    else:
        text = f"{me} and {them} talked ({turns} turn{'' if turns == 1 else 's'}, no agreement)."
    why = _talk_reason(ctx, plans, initiator, partner, pos)
    head = [why] if why else []
    error = end.get("error")
    after = f"after {turns} turn{'' if turns == 1 else 's'}"
    if error:
        backend = str(error).startswith(BACKEND_PREFIX)
        head.append(f"Ended: {BACKEND_ENDING if backend else ERROR_ENDING} {after}")
        head.append(f"Error: {error}")
    elif ended is not None:
        head.append(f"Ended: {ENDINGS.get(reason, reason or 'unknown')} {after}")
    line = StoryLine(
        day=ctx.calendar.day(anchor.tick),
        tick=anchor.tick,
        kind="talk",
        who=_who(initiator, partner),
        text=text,
        details=(*head, *details),
        transcript=tuple(transcript),
        tags=tuple(tags),
    )
    return pos, line


# -- single-event lines ------------------------------------------------------------------------


def _promise_made(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    promisor, promisee = _text(data, "promisor"), _text(data, "promisee")
    due = ctx.day_number(_int(data, "due_tick"))
    give = _items(data.get("give"))
    return f"{ctx.name(promisor)} promised {ctx.name(promisee)} {give} by day {due}"


def _lesson_started(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    teacher, learner = _text(data, "teacher"), _text(data, "learner")
    knowledge = _text(data, "knowledge") or "something"
    return f"{ctx.name(teacher)} began teaching {ctx.name(learner)} {knowledge}"


def _single(
    ctx: _Ctx, event: Event, promises: Mapping[str, Mapping[str, Any]]
) -> tuple[str, tuple[str, ...], str, tuple[str, ...]] | None:
    """(kind, who, text, details) for an event told on its own line, or None."""
    data, kind, n = event.data, event.kind, ctx.name
    if kind in TRADE_KINDS:
        phrase, detail = _trade_phrase(ctx, event)
        who = _who(_text(data, "a"), _text(data, "b"))
        return "trade", who, f"{phrase[0].upper()}{phrase[1:]}.", (detail,) if detail else ()
    if kind == "couple_formed":
        pair = data.get("villagers")
        vids = [str(v) for v in pair] if isinstance(pair, list) else []
        return "family", _who(*vids), f"{ctx.names(vids) or SOMEONE} became a couple.", ()
    if kind == "conceived":
        mother, father = _text(data, "mother"), _text(data, "father")
        due = ctx.day_number(_int(data, "due_tick"))
        text = f"{n(mother)} is expecting a child with {n(father)}, due on day {due}."
        return "family", _who(mother, father), text, ()
    if kind == "born":
        child, mother, father = _text(data, "child"), _text(data, "mother"), _text(data, "father")
        text = f"{n(mother)} gave birth to {n(child)}."
        details: tuple[str, ...] = (
            f"Father: {n(father)}",
            f"Sex: {_text(data, 'sex') or 'unknown'}",
        )
        return "family", _who(mother, child, father), text, details
    if kind == "died":
        vid = _text(data, "villager")
        cause = _text(data, "cause") or "unknown causes"
        age = _int(data, "age_days")
        details = (f"Age: {age} days",) if age is not None else ()
        return "family", _who(vid), f"{n(vid)} died of {cause.replace('_', ' ')}.", details
    if kind == "pregnancy_lost":
        mother = _text(data, "mother")
        return "family", _who(mother, _text(data, "father")), f"{n(mother)} lost a pregnancy.", ()
    if kind == "came_of_age":
        vid = _text(data, "villager")
        return "family", _who(vid), f"{n(vid)} came of age.", ()
    if kind == "lesson_started":
        who = _who(_text(data, "teacher"), _text(data, "learner"))
        return "learning", who, f"{_lesson_started(ctx, data)}.", ()
    if kind == "taught":
        teacher, learner = _text(data, "teacher"), _text(data, "learner")
        knowledge = _text(data, "knowledge") or "something"
        text = f"{n(learner)} learned {knowledge} from {n(teacher)}."
        return "learning", _who(teacher, learner), text, ()
    if kind == "lesson_void":
        teacher, learner = _text(data, "teacher"), _text(data, "learner")
        knowledge = _text(data, "knowledge") or "something"
        why = ctx.reason(_text(data, "reason"))
        text = f"{n(teacher)}'s lesson in {knowledge} for {n(learner)} ended unfinished: {why}."
        return "learning", _who(teacher, learner), text, ()
    if kind == "technology_learned":
        actor = _text(data, "actor")
        what = _text(data, "technology") or "something"
        return "learning", _who(actor), f"{n(actor)} learned {what}.", ()
    if kind == "promise_made":
        who = _who(_text(data, "promisor"), _text(data, "promisee"))
        return "promise", who, f"{_promise_made(ctx, data)}.", ()
    if kind in ("promise_kept", "promise_broken", "promise_void"):
        made = promises.get(_text(data, "id"), {})
        promisor = _text(data, "promisor") or _text(made, "promisor")
        promisee = _text(data, "promisee") or _text(made, "promisee")
        who = _who(promisor, promisee)
        if kind == "promise_kept":
            give = _items(data.get("give") or made.get("give"))
            return "promise", who, f"{n(promisor)} kept a promise to {n(promisee)}: {give}.", ()
        if kind == "promise_broken":
            owed = _items(data.get("owed"))
            details = (f"Delivered: {_items(data.get('delivered'))}",)
            text = f"{n(promisor)} broke a promise to {n(promisee)}, still owing {owed}."
            return "promise", who, text, details
        why = ctx.reason(_text(data, "reason"))
        text = f"{n(promisor)}'s promise to {n(promisee)} no longer holds: {why}."
        return "promise", who, text, ()
    if kind == CRITICAL_KIND:
        actor, need = _text(data, "actor"), _text(data, "need") or "a need"
        return "trouble", _who(actor), f"{n(actor)}'s {need} became critical.", ()
    return None


def _reflection_lines(ctx: _Ctx, ordered: Sequence[Event]) -> list[tuple[int, StoryLine]]:
    """Reflections made at the same tick as one mind line, each villager's goals as details."""
    groups: dict[int, list[tuple[int, Event]]] = {}
    for pos, event in enumerate(ordered):
        if event.kind == "reflected" and _text(event.data, "actor"):
            groups.setdefault(event.tick, []).append((pos, event))
    out: list[tuple[int, StoryLine]] = []
    for tick, group in groups.items():
        actors = _who(*(_text(e.data, "actor") for _, e in group))
        wants: dict[str, list[str]] = {}
        details: list[str] = []
        for _, event in group:
            actor = _text(event.data, "actor")
            goals = event.data.get("goals")
            wants[actor] = [_clause(str(g)) for g in goals] if isinstance(goals, list) else []
            if wants[actor]:
                details.append(f"{ctx.name(actor)} wants: {'; '.join(wants[actor])}")
            memories = _int(event.data, "memories")
            changes = _int(event.data, "opinion_updates")
            if memories is not None or changes is not None:
                details.append(
                    f"{ctx.name(actor)}: {memories or 0} new memories, "
                    f"{changes or 0} opinion changes"
                )
        if len(actors) == 1:
            goals_one = wants[actors[0]]
            text = f"{ctx.name(actors[0])} reflected" + (
                f" and now wants: {'; '.join(goals_one)}." if goals_one else "."
            )
        else:
            text = f"{ctx.names(actors)} reflected on the day and set their goals."
        line = StoryLine(ctx.calendar.day(tick), tick, "mind", actors, text, tuple(details))
        out.append((group[0][0], line))
    return out


# -- buildings ---------------------------------------------------------------------------------


def _building_what(event: Event) -> str:
    return _text(event.data, "kind") or BUILDING


def _building_lines(ctx: _Ctx, ordered: Sequence[Event]) -> list[tuple[int, StoryLine]]:
    """Building starts per (day, builder, kind) and completions per (day, kind), one line each.

    Palisades go up one segment at a time, so a busy day would otherwise repeat the same
    sentence dozens of times. A single building keeps its own sentence; a group is told with its
    count, and every start or completion stays in the details with its time and building id.
    """
    groups: dict[tuple[str, int, str, str], list[tuple[int, Event]]] = {}
    for pos, event in enumerate(ordered):
        if event.kind not in BUILDING_KINDS:
            continue
        actor = _text(event.data, "actor") if event.kind == SITE_KIND else ""
        key = (event.kind, ctx.calendar.day(event.tick), actor, _building_what(event))
        groups.setdefault(key, []).append((pos, event))
    out: list[tuple[int, StoryLine]] = []
    for (kind, day, actor, what), group in groups.items():
        first_pos, first = group[0]
        many = f"{len(group)} {what}{PLURAL_SUFFIX}"
        if kind == SITE_KIND:
            who = _who(actor)
            subject, verb = ctx.name(actor), "started"
            one = f"{subject} started building a {what}."
        else:
            who = ()
            subject, verb = VILLAGE, "finished"
            one = f"{VILLAGE} finished a {what}."
        if len(group) == 1:
            used = _bundle(first.data.get("destroyed"))
            details: tuple[str, ...] = (f"Used: {_items(used)}",) if used else ()
            text = one
        else:
            text = f"{subject} {verb} {many}."
            details = tuple(_building_detail(ctx, verb, event) for _, event in group)
        out.append((first_pos, StoryLine(day, first.tick, "building", who, text, details)))
    return out


def _building_detail(ctx: _Ctx, verb: str, event: Event) -> str:
    ident = _text(event.data, "building")
    detail = f"{ctx.calendar.clock(event.tick)} {verb} {_building_what(event)}"
    detail += f" {ident}" if ident else ""
    used = _bundle(event.data.get("destroyed"))
    return f"{detail}, used {_items(used)}" if used else detail


# -- gifts outside dialogues -------------------------------------------------------------------


@dataclass
class _Gifts:
    giver: str
    day: int
    gifts: list[tuple[int, Event]]
    plans: list[int]  # positions of the plans behind the gifts; -1 for none


def _gift_lines(
    ctx: _Ctx, ordered: Sequence[Event], used: set[int], plans: _Plans
) -> list[tuple[int, StoryLine]]:
    """Gifts outside dialogues: one line per giver and spree on a day.

    A gift joins the giver's open group when the same plan made it, or when it follows the
    group's last gift within `GIFT_WINDOW_MINUTES` (a villager may re-plan every few minutes).
    """
    window = GIFT_WINDOW_MINUTES / ctx.calendar.tick_minutes
    groups: list[_Gifts] = []
    open_groups: dict[tuple[str, int], _Gifts] = {}
    for pos, event in enumerate(ordered):
        if event.kind != "gift" or pos in used:
            continue
        giver = _text(event.data, "giver")
        made = plans.latest_made(giver, pos)
        plan_pos = made[0] if made else -1
        key = (giver, ctx.calendar.day(event.tick))
        group = open_groups.get(key)
        if group is None or (
            plan_pos not in group.plans and event.tick - group.gifts[-1][1].tick > window
        ):
            group = _Gifts(giver, key[1], [], [])
            open_groups[key] = group
            groups.append(group)
        group.gifts.append((pos, event))
        if plan_pos not in group.plans:
            group.plans.append(plan_pos)
    out: list[tuple[int, StoryLine]] = []
    for group in groups:
        giver, day, gifts = group.giver, group.day, group.gifts
        totals: dict[str, Counter[str]] = {}
        for _, event in gifts:
            receiver = _text(event.data, "receiver")
            totals.setdefault(receiver, Counter()).update(_bundle(event.data.get("items")))
        receivers = list(totals)
        bundles = [dict(sorted(totals[r].items())) for r in receivers]
        if len(receivers) > 1 and all(b == bundles[0] for b in bundles):
            text = f"{ctx.name(giver)} gave {_items(bundles[0])} each to {ctx.names(receivers)}."
        else:
            given = [
                f"{_items(b)} to {ctx.name(r)}" for r, b in zip(receivers, bundles, strict=True)
            ]
            mixed = any(len(b) > 1 for b in bundles)  # "a and b" inside a part: use semicolons
            text = f"{ctx.name(giver)} gave {'; '.join(given) if mixed else _join(given)}."
        details = list(
            dict.fromkeys(
                _plan_detail(ctx, giver, ordered[p].data)
                for p in group.plans
                if p >= 0 and _has_step(ordered[p].data, GIVE_STEP)
            )
        )
        details.append(f"{len(gifts)} gift{'' if len(gifts) == 1 else 's'}")
        first_pos, first = gifts[0]
        who = _who(giver, *receivers)
        out.append((first_pos, StoryLine(day, first.tick, "gift", who, text, tuple(details))))
    return out


# -- failures ----------------------------------------------------------------------------------


def _failure(ctx: _Ctx, event: Event) -> tuple[str, str, str] | None:
    """(villager, category kind, error text) for a failure event, or None."""
    data, kind = event.data, event.kind
    if kind == STEP_KIND:
        if data.get("status") != STEP_FAILED:
            return None
        action = _text(data, "action") or "step"
        return _text(data, "actor"), kind, f"{action}: {_text(data, 'reason') or 'failed'}"
    if kind not in TROUBLE_KINDS:
        return None
    actor = _first_actor(data)
    if kind in ("plan_invalid", "reflection_invalid"):
        return actor, kind, str(data.get("error") or "invalid output")
    if kind == "mind_fallback":
        return actor, kind, _text(data, "reason") or "no reason given"
    words = ctx.reason(_text(data, "reason"))
    if kind == "intent_rejected":
        return actor, kind, f"{_text(data, 'intent') or 'action'}: {words}"
    return actor, kind, words


def _trouble_lines(
    ctx: _Ctx, ordered: Sequence[Event], folded: set[int]
) -> tuple[list[tuple[int, StoryLine]], set[int]]:
    """One 'rough day' line per villager per day; and the positions of the failure events."""
    days: dict[tuple[int, str], dict[str, Counter[str]]] = {}
    first: dict[tuple[int, str], tuple[int, int]] = {}
    used: set[int] = set()
    for pos, event in enumerate(ordered):
        found = None if pos in folded else _failure(ctx, event)
        if found is None:
            continue
        actor, kind, error = found
        if not actor:
            continue  # nobody to tell it about; `_Routine.add` drops actorless events too
        used.add(pos)
        key = (ctx.calendar.day(event.tick), actor)
        days.setdefault(key, {}).setdefault(kind, Counter())[error] += 1
        first.setdefault(key, (pos, event.tick))
    out: list[tuple[int, StoryLine]] = []
    for key, kinds in days.items():
        day, actor = key
        order = sorted(kinds, key=lambda k: (-sum(kinds[k].values()), k))
        parts: list[str] = []
        details: list[str] = []
        for kind in order:
            errors = kinds[kind]
            total = sum(errors.values())
            top = errors.most_common(1)[0][0]
            quoted = f"mostly {_quote(top)}" if len(errors) > 1 else _quote(top)
            one, many = TROUBLE_LABELS[kind]
            parts.append(f"{total} {one if total == 1 else many}, {quoted}")
            details.extend(f"{many}: {count} x {error}" for error, count in errors.most_common())
        text = f"{ctx.name(actor)} had a rough day: {'; '.join(parts)}."
        pos, tick = first[key]
        out.append((pos, StoryLine(day, tick, "trouble", _who(actor), text, tuple(details))))
    return out, used


# -- thefts, losses, board and watches (M3b) ---------------------------------------------------


def claim_verdict(events: Sequence[Event], event: Event, known: frozenset[str]) -> str:
    """The verdict on one claim; a log from before the claim fields existed is unverifiable
    rather than an error (REQ-EXP-009 AC5)."""
    try:
        return verdict(events, event, known)
    except (KeyError, TypeError):
        return UNVERIFIABLE


def _claim_verdicts(ordered: Sequence[Event]) -> dict[tuple[int, int], str]:
    """A verdict for every spoken or posted claim that names an act. Used by analysts only."""
    known = known_villagers(ordered)
    found: dict[tuple[int, int], str] = {}
    for event in ordered:
        spoken = event.kind == "reported"
        posted = event.kind == BOARD_KIND and event.data.get("accusation") is True
        if (spoken or posted) and event.data.get("act") is not None:
            found[event.tick, event.seq] = claim_verdict(ordered, event, known)
    return found


def _owners(data: Mapping[str, Any], key: str = "owners") -> tuple[str, ...]:
    value = data.get(key)
    return tuple(v for v in value if isinstance(v, str)) if isinstance(value, list) else ()


class _Places:
    """What the log says about each building: its kind and owners, as of any position.

    Sources are the starting buildings (the earliest snapshot), `site_placed` (kind, owners),
    `building_completed` (kind), `ownership_changed`
    and the owners named by takes. A building the log never names is told as 'the house'."""

    def __init__(
        self, ordered: Sequence[Event], starting: Sequence[Mapping[str, Any]] = ()
    ) -> None:
        self._seen: dict[str, list[tuple[int, str | None, tuple[str, ...] | None]]] = {}
        for building in starting:  # the village as it began: the log never places these
            ownership = building.get("ownership")
            owners = _owners(ownership) if isinstance(ownership, Mapping) else None
            self._note(-1, _text(building, "id"), _text(building, "kind") or None, owners)
        for pos, event in enumerate(ordered):
            d, kind = event.data, event.kind
            if kind == "site_placed":
                ownership = d.get("ownership")
                owners = _owners(ownership) if isinstance(ownership, Mapping) else None
                self._note(pos, _text(d, "building"), _text(d, "kind") or None, owners)
            elif kind == "building_completed":
                self._note(pos, _text(d, "building"), _text(d, "kind") or None, None)
            elif kind == "ownership_changed":
                self._note(pos, _text(d, "building"), None, _owners(d, "to_owners"))
            elif kind in ("take_started", "take_unowned"):
                self._note(pos, _text(d, "store"), None, _owners(d))
            elif kind == "loss_discovered" and not self._owned(_text(d, "store")):
                # an owner found the loss: if nothing else names the owners, this one will do
                self._note(pos, _text(d, "store"), None, _owners({"o": [_text(d, "owner")]}, "o"))

    def _note(self, pos: int, building: str, kind: str | None, owners: Any) -> None:
        if building:
            self._seen.setdefault(building, []).append((pos, kind, owners))

    def _owned(self, building: str) -> bool:
        return any(owners for _, _, owners in self._seen.get(building, ()))

    def _resolve(self, building: str, pos: int) -> tuple[str, tuple[str, ...]]:
        """The building's kind (words) and owners as of `pos`."""
        kind, owners = HOUSE, tuple[str, ...]()
        for at, found_kind, found_owners in self._seen.get(building, ()):
            if at > pos:
                break
            kind = found_kind or kind
            owners = found_owners if found_owners is not None else owners
        return kind.replace("_", " "), owners

    def name(self, ctx: _Ctx, building: str, pos: int) -> str:
        """'Cora's house', 'Cora and Dov's house', 'the house' (owners unknown)."""
        if not building:
            return A_BUILDING
        what, owners = self._resolve(building, pos)
        return f"{ctx.names(owners)}'s {what}" if owners else f"the {what}"

    def own(self, building: str, pos: int) -> str:
        """'their house': what an owner calls the store they found a loss in."""
        return f"their {self._resolve(building, pos)[0]}"

    def owners(self, building: str, pos: int) -> tuple[str, ...]:
        return self._resolve(building, pos)[1]


def _scripted(plans: _Plans, actor: str, pos: int) -> str:
    """' (scripted)' when the villager's latest plan before `pos` is the opportunist's, the same
    rule as the M3b metrics' thefts split."""
    made = plans.latest_made(actor, pos)
    return " (scripted)" if made is not None and made[1].data.get("template") == OPPORTUNIST else ""


def _loss_window(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    since, until = _int(data, "since_tick"), _int(data, "until_tick")
    if since is None or until is None:
        return ""
    if ctx.calendar.day(since) == ctx.calendar.day(until):
        return f" (between {ctx.calendar.clock(since)} and {ctx.calendar.clock(until)})"
    first = f"day {ctx.day_number(since)} {ctx.calendar.clock(since)}"
    last = f"day {ctx.day_number(until)} {ctx.calendar.clock(until)}"
    return f" (between {first} and {last})"


def _tick_or(event: Event, key: str) -> int:
    """A tick field of the event, or the event's own tick when it has none (0 is a tick)."""
    value = _int(event.data, key)
    return event.tick if value is None else value


def _take_detail(ctx: _Ctx, event: Event) -> str:
    qty, item = _int(event.data, "qty") or 0, _text(event.data, "item") or "goods"
    return f"{ctx.calendar.clock(event.tick)}: {qty} {item}"


def _loss_detail(ctx: _Ctx, event: Event) -> str:
    items = _items(event.data.get("items"))
    return f"{ctx.calendar.clock(event.tick)}: {items}{_loss_window(ctx, event.data)}"


def _act_key(event: Event) -> tuple[int, str, str, str]:
    d = event.data
    return event.tick, _text(d, "actor"), _text(d, "store"), _text(d, "item")


def _violations(ordered: Sequence[Event]) -> dict[tuple[int, str, str, str], list[Event]]:
    """Each `law_violation`, by the take it came with (tick, actor, store, item)."""
    found: dict[tuple[int, str, str, str], list[Event]] = {}
    for event in ordered:
        if event.kind == "law_violation":
            found.setdefault(_act_key(event), []).append(event)
    return found


def _violation_detail(ctx: _Ctx, event: Event) -> str:
    """A violation as an analyst's detail: ground truth, never villager knowledge."""
    d = event.data
    tags = [label for key, label in VIOLATION_TAGS if d.get(key) is True]
    tail = f" ({', '.join(tags)})" if tags else ""
    law = _text(d, "law_id") or "a law"
    return f"{VERDICT_LABEL}: {ctx.calendar.clock(event.tick)}: broke {law}{tail}"


def _crime_lines(
    ctx: _Ctx, ordered: Sequence[Event], plans: _Plans, places: _Places
) -> list[tuple[int, StoryLine]]:
    """Completed takes, takes stopped by someone, other stopped work and discovered losses."""
    out: list[tuple[int, StoryLine]] = []
    open_takes: dict[str, Event] = {}  # thief -> the take they have started
    # Repeats fold per villager, day and place, as guarding does: one line, every event a detail.
    takes: dict[tuple[int, str, str, str, str], list[tuple[int, Event]]] = {}
    found: dict[tuple[int, str, str], list[tuple[int, Event]]] = {}
    n = ctx.name
    broken = _violations(ordered)

    def add(pos: int, event: Event, who: tuple[str, ...], text: str, *details: str) -> None:
        line = StoryLine(ctx.calendar.day(event.tick), event.tick, "crime", who, text, details)
        out.append((pos, line))

    for pos, event in enumerate(ordered):
        data, kind = event.data, event.kind
        if kind == "take_started":
            open_takes[_text(data, "actor")] = event
        elif kind == "take_unowned":
            thief, store = _text(data, "actor"), _text(data, "store")
            open_takes.pop(thief, None)
            item = _text(data, "item") or "goods"
            mark = _scripted(plans, thief, pos)
            key = (ctx.calendar.day(event.tick), thief, store, item, mark)
            takes.setdefault(key, []).append((pos, event))
        elif kind == "intervened":
            actor, target = _text(data, "actor"), _text(data, "target")
            store = _text(data, "store")
            if store:
                begun = open_takes.pop(target, None)
                text = f"{n(target)} tried to take from {places.name(ctx, store, pos)}"
                text += f"{_scripted(plans, target, pos)} but was stopped by {n(actor)}."
                meant: tuple[str, ...] = ()
                if begun is not None:
                    meant = (
                        f"Started at {ctx.calendar.clock(begun.tick)}, meaning to take "
                        f"{_int(begun.data, 'qty') or 0} {_text(begun.data, 'item') or 'goods'}",
                    )
                add(pos, event, _who(target, actor, *places.owners(store, pos)), text, *meant)
            else:
                work = _text(data, "ident") or _text(data, "work") or "work"
                text = f"{n(actor)} stopped {n(target)}'s {work.replace('_', ' ')}."
                add(pos, event, _who(actor, target), text)
        elif kind == "loss_discovered":
            owner, store = _text(data, "owner"), _text(data, "store")
            found.setdefault((ctx.calendar.day(event.tick), owner, store), []).append((pos, event))
    for (_, thief, store, item, mark), group in takes.items():
        pos, first = group[0]
        total = sum(_int(e.data, "qty") or 0 for _, e in group)
        text = f"{n(thief)} took {total} {item} from {places.name(ctx, store, pos)}{mark}"
        text += "." if len(group) == 1 else f" ({len(group)} takes)."
        details = () if len(group) == 1 else tuple(_take_detail(ctx, e) for _, e in group)
        analysis = tuple(
            _violation_detail(ctx, v) for _, e in group for v in broken.get(_act_key(e), ())
        )
        add(pos, first, _who(thief, *_owners(first.data)), text, *details, *analysis)
    for (_, owner, store), losses in found.items():
        pos, first = losses[0]
        merged: dict[str, int] = {}
        for _, e in losses:
            for item, qty in _bundle(e.data.get("items")).items():
                merged[item] = merged.get(item, 0) + qty
        window = dict(first.data)
        if len(losses) > 1:
            window["since_tick"] = min(_tick_or(e, "since_tick") for _, e in losses)
            window["until_tick"] = max(_tick_or(e, "until_tick") for _, e in losses)
        text = f"{n(owner)} found {_items(merged)} missing from "
        text += f"{places.own(store, pos)}{_loss_window(ctx, window)}"
        text += "." if len(losses) == 1 else f" (found {_times(len(losses))})."
        details = () if len(losses) == 1 else tuple(_loss_detail(ctx, e) for _, e in losses)
        add(pos, first, _who(owner), text, *details)
    carried = {_act_key(e) for group in takes.values() for _, e in group}
    for pos, event in enumerate(ordered):
        told = event.kind == "law_violation" and _act_key(event) in carried
        if event.kind in ANALYST_KINDS and not told:
            day = ctx.calendar.day(event.tick)
            who, text = _who(_text(event.data, "actor")), _analyst_line(ctx, event)
            out.append((pos, StoryLine(day, event.tick, "crime", who, text, (), tags=("law",))))
    return out


def _analyst_line(ctx: _Ctx, event: Event) -> str:
    """A violation no take carries, or an attempt, as the analyst's line: ground truth, never
    villager knowledge (REQ-SOC-012 AC3)."""
    d = event.data
    who, law, act = ctx.name(_text(d, "actor")), _text(d, "law_id") or "a law", _text(d, "act")
    if event.kind == "law_violation":
        parts = [
            part for part in (act, *(t for k, t in VIOLATION_TAGS if d.get(k) is True)) if part
        ]
        tail = f" ({', '.join(parts)})" if parts else ""
        return f"{VERDICT_LABEL}: {who} broke {law}{tail}."
    reason = _text(d, "reason")
    what = f"{who}'s {act or 'act'}"
    if reason == "blocked":
        return f"{VERDICT_LABEL}: {what} was blocked by {law}."
    if reason == "interrupted":
        return f"{VERDICT_LABEL}: {what} was interrupted before it broke {law}."
    return f"{VERDICT_LABEL}: {what} nearly broke {law} ({reason.replace('_', ' ')})."


def _board_lines(ctx: _Ctx, ordered: Sequence[Event]) -> list[tuple[int, StoryLine]]:
    """Board posts; an accusation post is one sentence naming who is accused of what. Repeats
    fold per poster and day (plain posts) or per accuser, accused and charge and day
    (accusations), every post staying a detail."""
    groups: dict[tuple[Any, ...], list[tuple[int, Event]]] = {}
    for pos, event in enumerate(ordered):
        if event.kind != BOARD_KIND:
            continue
        data = event.data
        actor, about = _text(data, "actor"), _text(data, "about")
        day = ctx.calendar.day(event.tick)
        if data.get("accusation") is True and about:
            charge = _accused_of(ctx, _text(data, "act"), data)
            key: tuple[Any, ...] = (day, actor, about, charge, _text(data, "victim"))
        else:
            key = (day, actor)
        groups.setdefault(key, []).append((pos, event))
    out: list[tuple[int, StoryLine]] = []
    for key, group in groups.items():
        pos, first = group[0]
        actor = _text(first.data, "actor")
        count = len(group)
        if len(key) == 2:
            text = (
                f"{ctx.name(actor)} posted on the board: {_quote(_text(first.data, 'text'))}"
                if count == 1
                else f"{ctx.name(actor)} posted on the board {_times(count)}."
            )
            who = _who(actor)
        else:
            _, _, about, charge, victim = key
            text = f"{ctx.name(actor)} accused {ctx.name(about)} on the board{charge}"
            text += "." if count == 1 else f" ({_times(count)})."
            who = _who(actor, about, victim)
        details: list[str] = []
        for _, event in group:
            post = _text(event.data, "text")
            if post:
                details.append(f"{ctx.name(actor)} posted: {post}")
            details.extend(_report_details(ctx, event))
        line = StoryLine(
            ctx.calendar.day(first.tick), first.tick, "board", who, text, tuple(details)
        )
        out.append((pos, line))
    return out


@dataclass(frozen=True)
class _Watch:
    pos: int
    start: int
    end: int
    villager: str
    mode: str
    target: str


def _watches(ordered: Sequence[Event]) -> list[_Watch]:
    """Every watch from its `watch_started` to its `watch_ended`, or to the next `watch_started`
    of the same villager, or to their death, or, if they lived, to the run's last tick (the
    rule `metrics.m3b_metrics` uses for guard hours)."""
    open_watch: dict[str, tuple[int, int, str, str]] = {}
    done: list[_Watch] = []

    def close(vid: str, tick: int) -> None:
        pos, start, mode, target = open_watch.pop(vid)
        done.append(_Watch(pos, start, tick, vid, mode, target))

    for pos, event in enumerate(ordered):
        vid = _text(event.data, "actor") or _text(event.data, "villager")
        if event.kind == "watch_started" and vid:
            if vid in open_watch:
                close(vid, event.tick)
            open_watch[vid] = (
                pos,
                event.tick,
                _text(event.data, "mode"),
                _text(event.data, "target"),
            )
        elif event.kind in ("watch_ended", "died") and vid in open_watch:
            close(vid, event.tick)
    for vid in sorted(open_watch):
        close(vid, ordered[-1].tick)
    return sorted(done, key=lambda w: w.pos)


def _hours(ticks: int, calendar: Calendar) -> str:
    return f"{round(ticks * calendar.tick_minutes / MINUTES_PER_HOUR, 1):g} h"


def _watch_lines(
    ctx: _Ctx, ordered: Sequence[Event], places: _Places
) -> list[tuple[int, StoryLine]]:
    """Guarding and patrolling, one line per villager, day, mode and building: 'Fenn guarded
    Cora's house 3 times (5 h)'. Following and keeping watch are not told."""
    groups: dict[tuple[int, str, str, str], list[_Watch]] = {}
    for watch in _watches(ordered):
        if watch.mode in GUARD_VERBS:
            key = (ctx.calendar.day(watch.start), watch.villager, watch.mode, watch.target)
            groups.setdefault(key, []).append(watch)
    out: list[tuple[int, StoryLine]] = []
    for (day, vid, mode, target), group in groups.items():
        first = group[0]
        total = sum(w.end - w.start for w in group)
        owners = places.owners(target, first.pos)
        store = (
            places.own(target, first.pos) if vid in owners else places.name(ctx, target, first.pos)
        )
        text = f"{ctx.name(vid)} {GUARD_VERBS[mode]} {store} {_times(len(group))} "
        text += f"({_hours(total, ctx.calendar)})."
        details = tuple(
            f"{ctx.calendar.clock(w.start)} to {ctx.calendar.clock(w.end)} "
            f"({_hours(w.end - w.start, ctx.calendar)})"
            for w in group
        )
        who = _who(vid, *owners)
        out.append((first.pos, StoryLine(day, first.start, "crime", who, text, details)))
    return out


# -- routine -----------------------------------------------------------------------------------


class _Routine:
    """Counts of routine activity per (day, villager), told as one sentence each."""

    def __init__(self, ctx: _Ctx) -> None:
        self.ctx = ctx
        self.counts: dict[tuple[int, str], Counter[str]] = defaultdict(Counter)
        self.work: dict[tuple[int, str], Counter[str]] = defaultdict(Counter)
        self.slept: dict[tuple[int, str], int] = defaultdict(int)  # minutes
        self.asleep: dict[str, int] = {}

    def add(self, event: Event) -> None:
        actor = _first_actor(event.data)
        if not actor:
            return
        key = (self.ctx.calendar.day(event.tick), actor)
        kind = event.kind
        if kind not in ROUTINE_KINDS:
            self.counts[key][OTHER] += 1
        elif kind == WORK_KIND:
            work = _text(event.data, "work")
            ident = (_text(event.data, "ident") or "work").replace("_", " ")
            self.work[key][f"worked on a {ident}" if work == BUILD_WORK else f"did {ident}"] += 1
        elif kind == SLEEP_KIND:
            self.asleep[actor] = event.tick
            self.slept.setdefault(key, 0)  # asleep today, even if the night is unfinished
        elif kind == WAKE_KIND and actor in self.asleep:
            start = self.asleep.pop(actor)
            minutes = (event.tick - start) * self.ctx.calendar.tick_minutes
            self.slept[(self.ctx.calendar.day(start), actor)] += minutes
        elif kind == MOVE_KIND or kind in ROUTINE_PHRASES:
            self.counts[key][kind] += 1

    def summaries(self, day: int) -> dict[str, str]:
        actors = sorted({a for d, a in (*self.counts, *self.work, *self.slept) if d == day})
        out: dict[str, str] = {}
        for actor in actors:
            parts = self._parts((day, actor))
            if parts:
                out[actor] = f"{self.ctx.name(actor)} {_join(parts)}."
        return out

    def _parts(self, key: tuple[int, str]) -> list[str]:
        counts = self.counts.get(key, Counter())
        parts: list[str] = []
        if counts[MOVE_KIND]:
            parts.append(f"walked {counts[MOVE_KIND]} steps")
        for ident, n in sorted(self.work.get(key, Counter()).items(), key=lambda x: (-x[1], x[0])):
            parts.append(f"{ident} {_times(n)}")
        for kind, verb in ROUTINE_PHRASES.items():
            if counts[kind]:
                parts.append(f"{verb} {_times(counts[kind])}")
        if key in self.slept:
            hours = round(self.slept[key] / MINUTES_PER_HOUR)
            parts.append(f"slept {hours} h" if hours else "fell asleep")
        if counts[OTHER]:
            parts.append(f"{counts[OTHER]} {OTHER} event{'' if counts[OTHER] == 1 else 's'}")
        return parts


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


def _death_from_needs(event: Event) -> bool:
    return event.kind == "died" and _text(event.data, "cause") not in NATURAL_DEATH_CAUSES


# -- the assembly, offices and contracts (M3d) -------------------------------------------------

HALL = "the town hall"
FLOOR = " (from the floor)"
NO_STORE = "no village store"
EXPERIMENTER = "The experimenter"  # who made an office, goal or project with no meeting
VILLAGE_PARTY = "village"  # a contract party or an assembly's caller
THE_VILLAGE = "the village"
LAPSE_INVALID = "invalid_payload"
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


def _lapse_words(data: Mapping[str, Any]) -> str:
    """A lapse reason in words: 'proposer dead', 'no longer valid: unknown office'."""
    raw = _text(data, "reason")
    head, _, rest = raw.partition(":")
    if head == LAPSE_INVALID:
        return "no longer valid" + (f": {rest.replace('_', ' ')}" if rest else "")
    return raw.replace("_", " ") or "no reason given"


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


# -- narrate -----------------------------------------------------------------------------------


def narrate(
    events: Sequence[Event],
    calendar: Calendar,
    name_of: NameOf,
    starting: Sequence[Mapping[str, Any]] = (),
) -> list[Day]:
    """Days 0..last of story lines in time order, with each villager's routine summary.
    `starting` is the earliest snapshot's buildings (id, kind, ownership), which name the
    buildings the log never places."""
    if not events:
        return []
    ordered = sorted(events, key=lambda e: (e.tick, e.seq))
    ctx = _Ctx(calendar, name_of, _claim_verdicts(ordered))
    plans = _Plans(ordered)
    places = _Places(ordered, starting)
    talks, used = _dialogue_groups(ordered)
    lines = [_talk_line(ctx, talk, plans) for talk in talks.values()]
    lines += _gift_lines(ctx, ordered, used, plans)
    trouble, failures = _trouble_lines(ctx, ordered, used)
    lines += trouble
    lines += _reflection_lines(ctx, ordered)
    lines += _building_lines(ctx, ordered)
    lines += _crime_lines(ctx, ordered, plans, places)
    lines += _watch_lines(ctx, ordered, places)
    lines += _board_lines(ctx, ordered)
    assemblies = _assemblies(ordered)
    lines += _institution_lines(ctx, ordered, assemblies)
    lines += _assembly_lines(ctx, ordered, assemblies)
    lines += _office_lines(ctx, ordered, assemblies)
    lines += _contract_lines(ctx, ordered)
    promises = {_text(e.data, "id"): e.data for e in ordered if e.kind == "promise_made"}
    routine = _Routine(ctx)
    for pos, event in enumerate(ordered):
        if pos in used or pos in failures or event.kind in BUILDING_KINDS:
            continue
        restated = event.kind == "accused" and _text(event.data, "via") in RESTATED_VIA
        if (
            restated
            or event.kind
            in CRIME_KINDS | WATCH_KINDS | IGNORED_KINDS | INSTITUTION_KINDS | {BOARD_KIND}
        ):
            continue  # told by a builder above, or not told at all
        told = _note_line(ctx, event) if event.kind in NOTE_KINDS else _single(ctx, event, promises)
        if told is not None:
            kind, who, text, details = told
            day = calendar.day(event.tick)
            tags: tuple[str, ...] = ("trouble",) if _death_from_needs(event) else ()
            if _theft_claim(event):
                tags += ("crime",)
            lines.append((pos, StoryLine(day, event.tick, kind, who, text, details, tags=tags)))
        elif event.kind not in STORY_KINDS:
            routine.add(event)
    lines.sort(key=lambda item: (item[1].tick, item[0]))
    last = calendar.day(ordered[-1].tick)
    by_day: dict[int, list[StoryLine]] = defaultdict(list)
    for _, line in lines:
        by_day[line.day].append(line)
    return [Day(d, tuple(by_day.get(d, ())), routine.summaries(d)) for d in range(last + 1)]
