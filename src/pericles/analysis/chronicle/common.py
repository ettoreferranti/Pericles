"""The vocabulary the chronicle's builders share: which event kinds are told, ignored or counted
as routine, the shapes of a day and its story lines, and small helpers that read event data
(REQ-EXP-009, ADR-0022)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pericles.analysis.chronicle.load import Calendar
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
REST_KIND = "mind_rested"  # the trouble category of an intent-mode `mind_fallback`
STEP_FAILED = "failed"
# Failure kind -> (label for one, label for many).
TROUBLE_LABELS: Mapping[str, tuple[str, str]] = {
    "plan_invalid": ("plan rejected", "plans rejected"),
    "mind_fallback": ("fallback to the scripted mind", "fallbacks to the scripted mind"),
    # an intent-mode `mind_fallback`: no scripted mind exists, the villager rested in place
    REST_KIND: ("rest after a failed decision", "rests after a failed decision"),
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
TAX_KINDS = frozenset({"tax_collected"})  # told by the daily tax line of `taxes.tax_lines` (M3f)
INSTITUTION_KINDS = (
    MEETING_KINDS
    | LAW_KINDS
    | {PENALTY_KIND}
    | ANALYST_KINDS
    | AUTHORITY_KINDS
    | ASSEMBLY_KINDS
    | OFFICE_KINDS
    | CONTRACT_KINDS
    | TAX_KINDS
)
# M3e (REQ-EXP-009): an LLM `intent_chosen` and every `intent_failed` are told by `_single`; a
# scorer's `intent_chosen` is routine, counted in the daily summary as `SCORED_KIND`. The kinds
# sit here, not in ROUTINE_KINDS, so each has one place; `intent_expanded` is ignored.
INTENTION_KINDS = frozenset({"intent_chosen", "intent_failed"})
SCORED_KIND = "intent_chosen"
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
        "intent_expanded",  # the steps of an intention, told by its `plan_step` events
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
    | INTENTION_KINDS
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
    SCORED_KIND: "followed routine",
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


def _victim(ctx: _Ctx, data: Mapping[str, Any]) -> str:
    return ctx.name(_text(data, "victim"))
