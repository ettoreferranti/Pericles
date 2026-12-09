"""Meetings, votes and trials (REQ-SOC-005, REQ-SOC-006).

An adult with a model, standing at a complete town hall, calls a meeting on a topic (`law` or
`sanction` in M3c) with a payload saying what is proposed. The call is an event and a board
notice, and the meeting is pending until its start tick (the call plus the notice). The agents
layer then sends a `HoldMeeting` carrying the speeches and votes; core keeps those of the
attendees, counts the votes and, if a majority of the attendees said yes, carries the outcome
out. Abstaining and not voting are both "not yes", so a tie fails. A meeting that cannot be held
(its caller is dead, its hall is gone, its law is gone, too few attendees, or nobody held it by
its start tick) is closed with `meeting_failed` and a reason. Scripted adults (no
model) are never invited and never attend, count or vote.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from operator import attrgetter
from typing import Any

from pericles.core import board, life
from pericles.core.buildings import Building, building_tiles
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import CLAIM_ACTS, CallMeeting, HoldMeeting, Intent
from pericles.core.laws import (
    CHANGE_KEYS,
    Law,
    Penalty,
    amend,
    enact,
    forget,
    law_problem,
    learn,
    repeal,
)
from pericles.core.penalties import BROKE_LAW, MINUTES_PER_HOUR, apply_penalty
from pericles.core.state import Villager, WorldState

TOPICS = ("proposal", "law", "office", "election", "project", "sanction", "contract")
SUPPORTED_TOPICS = ("law", "sanction")
VOTES = ("yes", "no", "abstain")
LAW_OPS = ("enact", "amend", "repeal")
LAW_DRAFT_KEYS = ("text", "mode", "penalty", "rule")
SANCTION_KEYS = ("accused", "act", "victim", "law_id", "penalty")
TRIAL = "trial"
MEETING = "meeting"


@dataclass
class Meeting:
    """A called meeting still waiting for its start tick."""

    id: str
    caller: str
    topic: str
    text: str
    payload: dict[str, Any]
    at_tick: int
    town_hall: str
    invited: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "caller": self.caller,
            "topic": self.topic,
            "text": self.text,
            "payload": self.payload,
            "at_tick": self.at_tick,
            "hall": self.town_hall,
            "invited": list(self.invited),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Meeting:
        return cls(
            id=str(data["id"]),
            caller=str(data["caller"]),
            topic=str(data["topic"]),
            text=str(data["text"]),
            payload=dict(data["payload"]),
            at_tick=int(data["at_tick"]),
            town_hall=str(data["hall"]),
            invited=[str(v) for v in data["invited"]],
        )


@dataclass
class Meetings:
    """Pending meetings by id, the tick of each caller's last successful call, the ticks of the
    successful calls of the current day, and the id counter."""

    pending: dict[str, Meeting] = field(default_factory=dict)
    last_call: dict[str, int] = field(default_factory=dict)
    call_ticks: list[int] = field(default_factory=list)
    next_meeting: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "pending": [self.pending[k].to_dict() for k in sorted(self.pending)],
            "last_call": dict(sorted(self.last_call.items())),
            "call_ticks": list(self.call_ticks),
            "next_meeting": self.next_meeting,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Meetings:
        return cls(
            pending={m.id: m for m in (Meeting.from_dict(x) for x in data.get("pending", ()))},
            last_call={str(k): int(v) for k, v in data.get("last_call", {}).items()},
            call_ticks=[int(t) for t in data.get("call_ticks", ())],
            next_meeting=int(data.get("next_meeting", 0)),
        )


# --- payloads -------------------------------------------------------------------------------


def topic_problem(topic: str) -> str | None:
    """`unknown_topic` or `topic_not_supported` (a topic of REQ-SOC-005 not held yet), or None."""
    if topic not in TOPICS:
        return "unknown_topic"
    if topic not in SUPPORTED_TOPICS:
        return "topic_not_supported"
    return None


def payload_problem(
    ctx: Context, state: WorldState, topic: str, payload: Mapping[str, Any]
) -> str | None:
    """The first reason a meeting of `topic` with `payload` cannot be called now, or None.

    - `law`: `{op: enact, law}` (a draft with text, mode and optionally penalty and rule),
      `{op: amend, law_id, change}` or `{op: repeal, law_id}`; the law is judged as a
      villagers' law.
    - `sanction`: `{accused, act, victim, law_id, penalty}`: the accused a villager, `act` one of
      the claim acts, `victim` null or a villager, `law_id` an existing law and required exactly
      when `act` is `broke_law`, `penalty` a fine or confiscation paid to the victim or village.
    """
    problem = topic_problem(topic)
    if problem is not None:
        return problem
    if topic == "law":
        return _law_payload_problem(ctx, state, payload)
    return _sanction_problem(ctx, state, payload)


def _keys_problem(payload: Mapping[str, Any], required: tuple[str, ...]) -> str | None:
    if set(payload) != set(required):
        return f"payload needs exactly {', '.join(required)}"
    return None


def _law_payload_problem(ctx: Context, state: WorldState, payload: Mapping[str, Any]) -> str | None:
    op = payload.get("op")
    if op == "enact":
        return _keys_problem(payload, ("op", "law")) or _draft_problem(ctx, payload["law"])
    if op == "amend":
        return _keys_problem(payload, ("op", "law_id", "change")) or _amend_problem(
            ctx, state, payload["law_id"], payload["change"]
        )
    if op == "repeal":
        return _keys_problem(payload, ("op", "law_id")) or _known_law_problem(
            state, payload["law_id"]
        )
    return f"op must be one of {', '.join(LAW_OPS)}"


def _known_law_problem(state: WorldState, law_id: object) -> str | None:
    if not isinstance(law_id, str) or law_id not in state.laws:
        return "unknown law"
    return None


def _draft(draft: object) -> Law | str:
    """The villagers' `Law` a draft describes, or the reason it is malformed."""
    if not isinstance(draft, Mapping):
        return "law must be an object"
    unknown = sorted(set(draft) - set(LAW_DRAFT_KEYS))
    if unknown:
        return f"unknown law field {unknown[0]!r}"
    if not isinstance(draft.get("text"), str) or not isinstance(draft.get("mode"), str):
        return "law needs text and mode"
    shape = _penalty_shape_problem(draft.get("penalty"))
    if shape:
        return shape
    try:
        return Law.from_dict({**draft, "author": "villagers"})
    except (KeyError, TypeError, ValueError, AttributeError):
        return "malformed law"


def _draft_problem(ctx: Context, draft: object) -> str | None:
    law = _draft(draft)
    return law if isinstance(law, str) else law_problem(ctx, law)


def _amend_problem(ctx: Context, state: WorldState, law_id: object, change: object) -> str | None:
    problem = _known_law_problem(state, law_id)
    if problem:
        return problem
    if not isinstance(change, Mapping) or not change:
        return "empty change"
    unknown = sorted(set(change) - set(CHANGE_KEYS))
    if unknown:
        return f"unknown change {unknown[0]!r}"
    assert isinstance(law_id, str)
    merged = {**state.laws[law_id].to_dict(), **change, "author": "villagers"}
    if "penalty" in change:
        shape = _penalty_shape_problem(change["penalty"])
        if shape:
            return shape
    try:
        return law_problem(ctx, Law.from_dict(merged))
    except (KeyError, TypeError, ValueError, AttributeError):
        return "malformed change"


def _penalty_shape_problem(penalty: object) -> str | None:
    """A malformed penalty object (None is no penalty); the value rules are `law_problem`'s."""
    if penalty is None:
        return None
    if not isinstance(penalty, Mapping) or set(penalty) != {"kind", "items", "beneficiary"}:
        return "penalty needs kind, items and beneficiary"
    items = penalty["items"]
    if not isinstance(items, Mapping) or not all(
        isinstance(q, int) and not isinstance(q, bool) for q in items.values()
    ):
        return "penalty items must map items to whole quantities"
    return None


def _trial_penalty(ctx: Context, penalty: object) -> Penalty | str:
    """The `Penalty` of a sanction payload, or why it is invalid."""
    shape = _penalty_shape_problem(penalty)
    if shape or penalty is None:
        return shape or "sanction needs a penalty"
    assert isinstance(penalty, Mapping)
    try:
        found = Penalty.from_dict(penalty)
    except (KeyError, TypeError, ValueError, AttributeError):
        return "malformed penalty"
    law = Law("", 1, TRIAL, "villagers", 0, "by_villagers", found)
    return law_problem(ctx, law) or found


def _sanction_problem(ctx: Context, state: WorldState, payload: Mapping[str, Any]) -> str | None:
    problem = _keys_problem(payload, SANCTION_KEYS)
    if problem:
        return problem
    accused, victim, law_id = payload["accused"], payload["victim"], payload["law_id"]
    if not isinstance(accused, str) or accused not in state.villagers:
        return "unknown accused"
    if victim is not None and (not isinstance(victim, str) or victim not in state.villagers):
        return "unknown victim"
    if payload["act"] not in CLAIM_ACTS:
        return f"act must be one of {', '.join(CLAIM_ACTS)}"
    if (payload["act"] == BROKE_LAW) != (law_id is not None):
        return "law_id is given exactly when the act is broke_law"
    if law_id is not None and not (isinstance(law_id, str) and law_id in state.laws):
        return "unknown law"
    penalty = _trial_penalty(ctx, payload["penalty"])
    return penalty if isinstance(penalty, str) else None


def _law_gone(state: WorldState, topic: str, payload: Mapping[str, Any]) -> bool:
    """Whether the law the meeting is about no longer exists."""
    law_id = payload.get("law_id")
    if topic == "law" and payload.get("op") == "enact":
        return False
    return law_id is not None and law_id not in state.laws


# --- calling --------------------------------------------------------------------------------


def _ticks(ctx: Context, hours: float) -> int:
    return max(1, round(hours * MINUTES_PER_HOUR / ctx.config.calendar.tick_minutes))


def _distance(ctx: Context, hall: Building, pos: Coord) -> int:
    return min(pos.manhattan(tile) for tile in building_tiles(hall, ctx.registry))


def _hall_at(ctx: Context, state: WorldState, pos: Coord) -> Building | None:
    """The nearest complete town hall within `meeting_reach` of `pos` (ties by id), if any."""
    kind = ctx.config.town_hall_building
    halls = sorted(
        (b for b in state.buildings.values() if b.kind == kind and b.complete), key=attrgetter("id")
    )
    reach = [b for b in halls if _distance(ctx, b, pos) <= ctx.config.meeting_reach]
    return min(reach, key=lambda b: _distance(ctx, b, pos), default=None)


def _has_hall(ctx: Context, state: WorldState) -> bool:
    kind = ctx.config.town_hall_building
    return any(b.kind == kind and b.complete for b in state.buildings.values())


def _call_problem(ctx: Context, state: WorldState, intent: CallMeeting) -> str | None:
    caller = state.villagers[intent.actor]
    if caller.model is None:
        return "no_model"
    if not _has_hall(ctx, state):
        return "no_town_hall"
    hall = _hall_at(ctx, state, caller.pos)
    if hall is None:
        return "not_at_town_hall"
    problem = topic_problem(intent.topic)
    if problem:
        return problem
    problem = payload_problem(ctx, state, intent.topic, intent.payload)
    if problem:
        return f"bad_payload:{problem}"
    if not intent.text.strip():
        return "empty_text"
    meetings = state.meetings
    if any(m.town_hall == hall.id for m in meetings.pending.values()):
        return "meeting_pending"
    last = meetings.last_call.get(intent.actor)
    if last is not None and state.tick < last + _ticks_or_zero(
        ctx, ctx.config.meeting_cooldown_hours
    ):
        return "cooldown"
    today = state.tick // ctx.config.calendar.ticks_per_day
    per_day = ctx.config.calendar.ticks_per_day
    if (
        sum(1 for t in meetings.call_ticks if t // per_day == today)
        >= ctx.config.max_meetings_per_day
    ):
        return "daily_limit"
    return None


def _ticks_or_zero(ctx: Context, hours: float) -> int:
    return 0 if hours == 0 else _ticks(ctx, hours)


def call(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, CallMeeting)
    problem = _call_problem(ctx, state, intent)
    if problem:
        return reject(sink, intent, problem)
    hall = _hall_at(ctx, state, state.villagers[intent.actor].pos)
    assert hall is not None
    meetings = state.meetings
    meetings.next_meeting += 1
    meeting = Meeting(
        id=f"meeting-{meetings.next_meeting}",
        caller=intent.actor,
        topic=intent.topic,
        text=intent.text.strip(),
        payload=_plain(intent.payload),
        at_tick=state.tick + _ticks(ctx, ctx.config.meeting_notice_hours),
        town_hall=hall.id,
        invited=[v.id for v in _model_adults(state)],
    )
    meetings.pending[meeting.id] = meeting
    meetings.last_call[intent.actor] = state.tick
    per_day = ctx.config.calendar.ticks_per_day
    meetings.call_ticks = [t for t in meetings.call_ticks if t // per_day == state.tick // per_day]
    meetings.call_ticks.append(state.tick)
    sink.emit(
        "meeting_called",
        meeting=meeting.id,
        caller=meeting.caller,
        topic=meeting.topic,
        text=meeting.text,
        payload=meeting.payload,
        at_tick=meeting.at_tick,
        town_hall=meeting.town_hall,
        invited=list(meeting.invited),
    )
    board.pin(ctx, state, sink, meeting.caller, meeting.text)


def _plain(payload: Mapping[str, Any]) -> dict[str, Any]:
    """A deep copy of `payload` as plain dicts, lists and scalars, so the meeting owns it."""
    import json

    return dict(json.loads(json.dumps(payload)))


def _model_adults(state: WorldState) -> list[Villager]:
    return [v for _, v in sorted(state.villagers.items()) if v.adult and v.model is not None]


# --- holding --------------------------------------------------------------------------------


def _failure(ctx: Context, state: WorldState, meeting: Meeting) -> str | None:
    """Why `meeting` cannot be held now, or None."""
    if meeting.caller not in state.villagers:
        return "caller_dead"
    hall = state.buildings.get(meeting.town_hall)
    if hall is None or not hall.complete:
        return "town_hall_gone"
    if _law_gone(state, meeting.topic, meeting.payload):
        return "law_gone"
    if payload_problem(ctx, state, meeting.topic, meeting.payload):
        return "invalid_payload"
    return None


def _fail(
    state: WorldState,
    meeting: Meeting,
    reason: str,
    sink: EventSink,
    attendees: Sequence[str] = (),
) -> None:
    """Close `meeting`; `attendees` are who was present, empty if it never got to attendance."""
    state.meetings.pending.pop(meeting.id, None)
    sink.emit("meeting_failed", meeting=meeting.id, reason=reason, attendees=sorted(attendees))


def present_at(ctx: Context, state: WorldState, meeting: Meeting) -> list[str]:
    """The invited model adults who are alive, awake and within reach of the hall."""
    hall = state.buildings[meeting.town_hall]
    present = []
    for vid in meeting.invited:
        villager = state.villagers.get(vid)
        if (
            villager is not None
            and villager.adult
            and villager.model is not None
            and not life.sleeping(villager)
            and _distance(ctx, hall, villager.pos) <= ctx.config.meeting_reach
        ):
            present.append(vid)
    return present


def hold(ctx: Context, state: WorldState, intent: Intent, sink: EventSink) -> None:
    assert isinstance(intent, HoldMeeting)
    sender = state.villagers.get(intent.actor)
    if sender is None or not sender.adult:
        return reject(sink, intent, "unknown_actor" if sender is None else "too_young")
    meeting = state.meetings.pending.get(intent.meeting)
    if meeting is None:
        return reject(sink, intent, "unknown_meeting")
    if state.tick < meeting.at_tick:
        return reject(sink, intent, "not_due")
    reason = _failure(ctx, state, meeting)
    attendees = present_at(ctx, state, meeting) if reason is None else []
    if reason is None and len(attendees) < ctx.config.meeting_quorum:
        reason = "no_quorum"
    if reason is not None:
        return _fail(state, meeting, reason, sink, attendees)
    del state.meetings.pending[meeting.id]
    _speeches(ctx, intent, meeting, attendees, sink)
    yes, no = _count(intent, meeting, attendees, sink)
    passed = yes > len(attendees) - yes  # more than half the attendees
    sink.emit(
        "meeting_result",
        meeting=meeting.id,
        passed=passed,
        yes=yes,
        no=no,
        abstain=len(attendees) - yes - no,
        attendees=len(attendees),
    )
    if passed:
        _carry_out(ctx, state, meeting, attendees, sink)


def _speeches(
    ctx: Context, intent: HoldMeeting, meeting: Meeting, attendees: list[str], sink: EventSink
) -> None:
    heard = [(who, text) for who, text in intent.speeches if who in attendees and text.strip()]
    for order, (speaker, text) in enumerate(heard[: ctx.config.max_meeting_speeches]):
        sink.emit("meeting_speech", meeting=meeting.id, speaker=speaker, text=text, order=order)


def _count(
    intent: HoldMeeting, meeting: Meeting, attendees: list[str], sink: EventSink
) -> tuple[int, int]:
    """Emit each attendee's first valid vote; return the yes and no counts."""
    cast: dict[str, str] = {}
    for voter, vote in intent.votes:
        if voter in attendees and vote in VOTES and voter not in cast:
            cast[voter] = vote
            sink.emit("meeting_vote", meeting=meeting.id, voter=voter, vote=vote)
    tally = list(cast.values())
    return tally.count("yes"), tally.count("no")


def _carry_out(
    ctx: Context, state: WorldState, meeting: Meeting, attendees: list[str], sink: EventSink
) -> None:
    payload = meeting.payload
    if meeting.topic == "sanction":
        penalty = _trial_penalty(ctx, payload["penalty"])
        assert isinstance(penalty, Penalty)  # validated when the meeting started
        apply_penalty(
            ctx,
            state,
            payload["accused"],
            penalty,
            payload["law_id"],
            TRIAL,
            payload["victim"],
            sink,
        )
        return
    op = payload["op"]
    if op == "repeal":
        if repeal(ctx, state, payload["law_id"], "villagers", meeting.id, sink) is None:
            for vid in attendees:
                forget(state, vid, payload["law_id"], MEETING, sink)
        return
    if op == "enact":
        law = _draft(payload["law"])
        assert isinstance(law, Law)
        mark = len(sink.events)
        problem = enact(ctx, state, law, "villagers", meeting.id, sink)
        made = next((e for e in sink.events[mark:] if e.kind == "law_enacted"), None)
        law_id = None if made is None else str(made.data["law"]["id"])
    else:
        law_id = payload["law_id"]
        problem = amend(ctx, state, law_id, payload["change"], "villagers", meeting.id, sink)
    if problem is not None or law_id is None:
        return
    current = state.laws[law_id]
    for vid in attendees:
        learn(state, vid, current.id, current.version, MEETING, sink)


def settle(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Close the due meetings that cannot be held (caller dead, hall or law gone) and, at the end
    of the start tick, the ones nobody held: `no_quorum` if fewer than the quorum were present,
    else `not_held`."""
    for meeting in sorted(state.meetings.pending.values(), key=lambda m: m.id):
        if state.tick < meeting.at_tick:
            continue
        reason = _failure(ctx, state, meeting)
        came: list[str] = []
        if reason is None:  # still pending at the end of its start tick: nobody held it
            came = present_at(ctx, state, meeting)
            reason = "no_quorum" if len(came) < ctx.config.meeting_quorum else "not_held"
        _fail(state, meeting, reason, sink, came if reason == "no_quorum" else ())
