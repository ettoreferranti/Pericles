"""Meetings, votes and trials (REQ-SOC-005, REQ-SOC-006).

An adult with a model, standing at a complete town hall, calls a meeting on a topic (any of
`TOPICS`) with a payload saying what is proposed: the meeting's agenda is that one item. The
call is an event and a board notice, and the meeting is pending until its start tick (the call
plus the notice). The agents layer then sends a `HoldMeeting` carrying the speeches and votes;
core keeps those of the attendees, counts the votes and, if a majority of the attendees said
yes, carries the outcome out (see `_OUTCOMES`). The items of an agenda are heard in order, each
with its own speeches, vote and result, and each passed item acts on the world the items
before it left. Abstaining and not voting are both "not yes", so a tie fails. A meeting that
cannot be held (its caller is dead, its hall is gone, its law is gone, too few attendees, or
nobody held it by its start tick) is closed with `meeting_failed` and a reason. Scripted adults
(no model) are never invited and never attend, count or vote. The standing assembly
(`pericles.core.assembly`) is a meeting the village calls, whose agenda is drawn up at its
opening and whose caller never dies.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from operator import attrgetter
from typing import Any

from pericles.core import board, contracts, life, offices
from pericles.core.buildings import COMMUNAL, Building, Ownership, building_tiles
from pericles.core.construction import free_origin_near, place_site
from pericles.core.context import Context, reject
from pericles.core.events import EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import (
    CLAIM_ACTS,
    Bundle,
    CallMeeting,
    ContractTerms,
    HoldMeeting,
    Intent,
)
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
from pericles.core.offices import VILLAGE, Office, draft_office
from pericles.core.penalties import BROKE_LAW, MINUTES_PER_HOUR, apply_penalty
from pericles.core.state import Goal, Villager, WorldState

TOPICS = ("proposal", "law", "office", "election", "project", "sanction", "contract")
SUPPORTED_TOPICS = TOPICS
VOTES = ("yes", "no", "abstain")
LAW_OPS = ("enact", "amend", "repeal")
LAW_DRAFT_KEYS = ("text", "mode", "penalty", "rule")
SANCTION_KEYS = ("accused", "act", "victim", "law_id", "penalty")
OFFICE_OPS = ("create", "amend", "abolish")
ASSIGN_KEYS = ("office_id", "assign", "replaces")
REMOVE_KEYS = ("office_id", "remove")
CONTRACT_KEYS = (
    "party",
    "party_gives",
    "village_gives",
    "period_days",
    "duration_days",
    "notice_days",
    "auto_pay",
)
TRIAL = "trial"
MEETING = "meeting"
LAPSED = "topic_lapsed"


@dataclass
class AgendaItem:
    """One topic on a meeting's agenda: who proposed it, what, and whether it was raised from
    the floor of an assembly."""

    id: str
    proposer: str
    topic: str
    text: str
    payload: dict[str, Any]
    raised: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "proposer": self.proposer,
            "topic": self.topic,
            "text": self.text,
            "payload": self.payload,
            "raised": self.raised,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AgendaItem:
        return cls(
            id=str(data["id"]),
            proposer=str(data["proposer"]),
            topic=str(data["topic"]),
            text=str(data["text"]),
            payload=dict(data["payload"]),
            raised=bool(data.get("raised", False)),
        )


@dataclass
class Meeting:
    """A called meeting still waiting for its start tick, with its agenda. An ad-hoc meeting has
    one item, `<meeting>/1`, proposed by its caller; an assembly is the village's own."""

    id: str
    caller: str
    at_tick: int
    town_hall: str
    invited: list[str]
    agenda: list[AgendaItem]
    assembly: bool = False

    @classmethod
    def single(
        cls,
        id: str,
        caller: str,
        topic: str,
        text: str,
        payload: dict[str, Any],
        at_tick: int,
        town_hall: str,
        invited: list[str],
    ) -> Meeting:
        """An ad-hoc meeting on one topic, proposed by its caller."""
        item = AgendaItem(f"{id}/1", caller, topic, text, payload)
        return cls(id, caller, at_tick, town_hall, invited, [item])

    @property
    def topic(self) -> str:
        return self.agenda[0].topic

    @property
    def text(self) -> str:
        return self.agenda[0].text

    @property
    def payload(self) -> dict[str, Any]:
        return self.agenda[0].payload

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "caller": self.caller,
            "at_tick": self.at_tick,
            "hall": self.town_hall,
            "invited": list(self.invited),
            "agenda": [item.to_dict() for item in self.agenda],
            "assembly": self.assembly,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Meeting:
        """A meeting; an M3c one (topic, text and payload) loads as its one-item agenda."""
        meeting_id, caller = str(data["id"]), str(data["caller"])
        agenda = (
            [AgendaItem.from_dict(x) for x in data["agenda"]]
            if "agenda" in data
            else [
                AgendaItem(
                    f"{meeting_id}/1",
                    caller,
                    str(data["topic"]),
                    str(data["text"]),
                    dict(data["payload"]),
                )
            ]
        )
        return cls(
            id=meeting_id,
            caller=caller,
            at_tick=int(data["at_tick"]),
            town_hall=str(data["hall"]),
            invited=[str(v) for v in data["invited"]],
            agenda=agenda,
            assembly=bool(data.get("assembly", False)),
        )


@dataclass
class Losses:
    """The losses discovered since the last assembly: how many `loss_discovered` events, and
    the items they found missing, in total."""

    count: int = 0
    items: dict[str, int] = field(default_factory=dict)

    def add(self, items: Mapping[str, int]) -> None:
        """Count one more discovered loss of `items`."""
        self.count += 1
        for item, qty in items.items():
            self.items[item] = self.items.get(item, 0) + qty

    def to_dict(self) -> dict[str, Any]:
        return {"count": self.count, "items": dict(sorted(self.items.items()))}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Losses:
        items = data.get("items", {})
        return cls(int(data.get("count", 0)), {str(k): int(v) for k, v in items.items()})


@dataclass
class Meetings:
    """Pending meetings by id, the tick of each caller's last successful call, the ticks of the
    successful calls of the current day, and the id counter; for the standing assembly, the
    queued topics in order, their id counter and the losses discovered since the last one."""

    pending: dict[str, Meeting] = field(default_factory=dict)
    last_call: dict[str, int] = field(default_factory=dict)
    call_ticks: list[int] = field(default_factory=list)
    next_meeting: int = 0
    queue: list[AgendaItem] = field(default_factory=list)
    next_topic: int = 0
    losses_since: Losses = field(default_factory=Losses)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pending": [self.pending[k].to_dict() for k in sorted(self.pending)],
            "last_call": dict(sorted(self.last_call.items())),
            "call_ticks": list(self.call_ticks),
            "next_meeting": self.next_meeting,
            "queue": [item.to_dict() for item in self.queue],
            "next_topic": self.next_topic,
            "losses_since": self.losses_since.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Meetings:
        return cls(
            pending={m.id: m for m in (Meeting.from_dict(x) for x in data.get("pending", ()))},
            last_call={str(k): int(v) for k, v in data.get("last_call", {}).items()},
            call_ticks=[int(t) for t in data.get("call_ticks", ())],
            next_meeting=int(data.get("next_meeting", 0)),
            queue=[AgendaItem.from_dict(x) for x in data.get("queue", ())],
            next_topic=int(data.get("next_topic", 0)),
            losses_since=Losses.from_dict(data.get("losses_since", {})),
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
    ctx: Context,
    state: WorldState,
    topic: str,
    payload: Mapping[str, Any],
    proposer: str | None = None,
) -> str | None:
    """The first reason a topic `topic` with `payload`, proposed by `proposer`, cannot be put
    to a meeting now, or None. Never raises, whatever the payload holds. With no `proposer`
    the checks that need one (consent, what the proposer knows) are skipped.

    - `proposal`: `{}`; the text is the resolution.
    - `law`: `{op: enact, law}` (a draft with text, mode and optionally penalty and rule),
      `{op: amend, law_id, change}` or `{op: repeal, law_id}`; the law is judged as a
      villagers' law.
    - `office`: `{op: create, office}` (a draft with name, duties and optionally seats, pay,
      term_days, permissions and stores), `{op: amend, office_id, change}` or
      `{op: abolish, office_id}`.
    - `election`: `{office_id, assign, replaces}`: the candidate an adult with a model, and
      `replaces` a holder (needed when the office is full) or null; or `{office_id, remove}`
      with a holder.
    - `project`: `{build: kind}`, a building the proposer knows of, or `{goal: text}`.
    - `sanction`: `{accused, act, victim, law_id, penalty}`: the accused a villager, `act` one of
      the claim acts, `victim` null or a villager, `law_id` an existing law and required exactly
      when `act` is `broke_law`, `penalty` a fine or confiscation paid to the victim or village.
    - `contract`: `{party, party_gives, village_gives, period_days, duration_days, notice_days,
      auto_pay}`, a contract between `party` (who must be the proposer) and the village.
    """
    problem = topic_problem(topic)
    if problem is not None:
        return problem
    if not isinstance(payload, Mapping):
        return "payload must be an object"
    return _PAYLOAD_CHECKS[topic](ctx, state, payload, proposer)


def text_problem(ctx: Context, topic: str, text: str) -> str | None:
    """`empty_text`, or `text_too_long` for a resolution over `proposal_text_max_chars`."""
    if not text.strip():
        return "empty_text"
    if topic == "proposal" and len(text.strip()) > ctx.config.proposal_text_max_chars:
        return "text_too_long"
    return None


def _proposal_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
    return "proposal takes no payload" if payload else None


def _office_payload_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
    op = payload.get("op")
    if op == "create":
        problem = _keys_problem(payload, ("op", "office"))
        if problem:
            return problem
        draft = draft_office(payload["office"])
        return draft if isinstance(draft, str) else offices.office_problem(ctx, state, draft)
    if op == "amend":
        problem = _keys_problem(payload, ("op", "office_id", "change")) or _known_office_problem(
            state, payload["office_id"]
        )
        if problem:
            return problem
        change = payload["change"]
        if not isinstance(change, Mapping):
            return "change must be an object"
        found = offices.amended(ctx, state, payload["office_id"], change)
        return found if isinstance(found, str) else None
    if op == "abolish":
        return _keys_problem(payload, ("op", "office_id")) or _known_office_problem(
            state, payload["office_id"]
        )
    return f"op must be one of {', '.join(OFFICE_OPS)}"


def _known_office_problem(state: WorldState, office_id: object) -> str | None:
    if not isinstance(office_id, str) or office_id not in state.offices:
        return "unknown office"
    return None


def _election_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
    keys = set(payload)
    if keys not in (set(ASSIGN_KEYS), set(REMOVE_KEYS)):
        return f"payload needs exactly {', '.join(ASSIGN_KEYS)} or {', '.join(REMOVE_KEYS)}"
    problem = _known_office_problem(state, payload["office_id"])
    if problem:
        return problem
    office = state.offices[payload["office_id"]]
    holders = office.holder_ids()
    if "remove" in payload:
        return None if payload["remove"] in holders else "remove must name a holder"
    candidate = payload["assign"]
    found = state.villagers.get(candidate) if isinstance(candidate, str) else None
    if found is None or not found.adult or found.model is None:
        return "candidate must be an adult with a model"
    replaces = payload["replaces"]
    if replaces is not None and replaces not in holders:
        return "replaces must name a holder"
    if replaces is None and candidate not in holders and len(holders) >= office.seats:
        return "office is full: replaces must name a holder"
    return None


def _project_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
    if set(payload) not in ({"build"}, {"goal"}):
        return "payload needs exactly build or goal"
    if "goal" in payload:
        goal = payload["goal"]
        if not isinstance(goal, str):
            return "goal must be text"
        if not goal.strip():
            return "empty goal"
        if len(goal.strip()) > ctx.config.proposal_text_max_chars:
            return "goal too long"
        return None
    kind = payload["build"]
    if not isinstance(kind, str) or kind not in ctx.registry.buildings:
        return "unknown building"
    if proposer is None:
        return None
    villager = state.villagers.get(proposer)
    if villager is None:
        return "proposer is gone"
    if not ctx.available(state, villager, kind):
        return "building not available to the proposer"
    return None


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bundle(items: object) -> Bundle | None:
    """`items` (item -> whole quantity) as a sorted bundle, or None if malformed."""
    if not isinstance(items, Mapping) or not all(
        isinstance(item, str) and _whole(qty) for item, qty in items.items()
    ):
        return None
    return tuple(sorted(items.items()))


def _contract_terms(payload: Mapping[str, Any]) -> ContractTerms | str:
    """The terms of a contract payload, or why they are malformed."""
    gives, gets = _bundle(payload["party_gives"]), _bundle(payload["village_gives"])
    if gives is None:
        return "party_gives must map items to whole quantities"
    if gets is None:
        return "village_gives must map items to whole quantities"
    if not _whole(payload["period_days"]):
        return "period_days must be a whole number"
    for key in ("duration_days", "notice_days"):
        if payload[key] is not None and not _whole(payload[key]):
            return f"{key} must be a whole number or null"
    if not isinstance(payload["auto_pay"], bool):
        return "auto_pay must be true or false"
    return ContractTerms(
        gives,
        gets,
        payload["period_days"],
        payload["duration_days"],
        payload["notice_days"],
        payload["auto_pay"],
    )


def _contract_payload_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
    problem = _keys_problem(payload, CONTRACT_KEYS)
    if problem:
        return problem
    party = payload["party"]
    if not isinstance(party, str):
        return "party must be a villager"
    if proposer is not None and proposer != party:
        return "the proposer must be the party"
    terms = _contract_terms(payload)
    if isinstance(terms, str):
        return terms
    return contracts.contract_problem(ctx, state, party, VILLAGE, terms)


def _keys_problem(payload: Mapping[str, Any], required: tuple[str, ...]) -> str | None:
    if set(payload) != set(required):
        return f"payload needs exactly {', '.join(required)}"
    return None


def _law_payload_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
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


def _sanction_problem(
    ctx: Context, state: WorldState, payload: Mapping[str, Any], proposer: str | None
) -> str | None:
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


PayloadCheck = Callable[[Context, WorldState, Mapping[str, Any], str | None], str | None]
_PAYLOAD_CHECKS: dict[str, PayloadCheck] = {
    "proposal": _proposal_problem,
    "law": _law_payload_problem,
    "office": _office_payload_problem,
    "election": _election_problem,
    "project": _project_problem,
    "sanction": _sanction_problem,
    "contract": _contract_payload_problem,
}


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
    problem = payload_problem(ctx, state, intent.topic, intent.payload, intent.actor)
    if problem:
        return f"bad_payload:{problem}"
    problem = text_problem(ctx, intent.topic, intent.text)
    if problem:
        return problem
    if _hall_busy(ctx, state, hall, state.tick + notice_ticks(ctx)):
        return "hall_busy"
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


def _hall_busy(ctx: Context, state: WorldState, hall: Building, at_tick: int) -> bool:
    """Whether the assembly starts at `at_tick` at `hall`."""
    from pericles.core import assembly  # the assembly builds on meetings

    return assembly.next_tick(ctx, state) == at_tick and assembly.hall(ctx, state) == hall.id


def notice_ticks(ctx: Context) -> int:
    """The ticks between calling a meeting and its start."""
    return _ticks(ctx, ctx.config.meeting_notice_hours)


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
    meeting = Meeting.single(
        f"meeting-{meetings.next_meeting}",
        intent.actor,
        intent.topic,
        intent.text.strip(),
        plain(intent.payload),
        state.tick + notice_ticks(ctx),
        hall.id,
        [v.id for v in model_adults(state)],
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
        assembly=meeting.assembly,
    )
    board.pin(ctx, state, sink, meeting.caller, meeting.text)


def plain(payload: Mapping[str, Any]) -> dict[str, Any]:
    """A deep copy of `payload` as plain dicts, lists and scalars, so the meeting owns it."""
    import json

    return dict(json.loads(json.dumps(payload)))


def model_adults(state: WorldState) -> list[Villager]:
    return [v for _, v in sorted(state.villagers.items()) if v.adult and v.model is not None]


# --- holding --------------------------------------------------------------------------------


def _failure(ctx: Context, state: WorldState, meeting: Meeting) -> str | None:
    """Why `meeting` cannot be held now, or None. An ad-hoc meeting also fails when its law is
    gone or its topic is no longer valid; an assembly's items are judged one by one."""
    if not meeting.assembly and meeting.caller not in state.villagers:
        return "caller_dead"
    hall = state.buildings.get(meeting.town_hall)
    if hall is None or not hall.complete:
        return "town_hall_gone"
    for item in [] if meeting.assembly else meeting.agenda:
        if _law_gone(state, item.topic, item.payload):
            return "law_gone"
        if payload_problem(ctx, state, item.topic, item.payload, item.proposer):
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
    """Hold due meeting `intent.meeting`: count attendance once and check the quorum, then hear
    its agenda item by item. An assembly is held by one of its attendees; its agenda is drawn up
    at the opening (`assembly.open_sitting`) and its speeches are also capped per sitting."""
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
    if reason is None and meeting.assembly and intent.actor not in attendees:
        return reject(sink, intent, "not_attendee")
    if reason is None and len(attendees) < ctx.config.meeting_quorum:
        reason = "no_quorum"
    if reason is not None:
        return _fail(state, meeting, reason, sink, attendees)
    del state.meetings.pending[meeting.id]
    agenda, room = meeting.agenda, None
    if meeting.assembly:
        from pericles.core import assembly  # the assembly builds on meetings

        agenda = assembly.open_sitting(ctx, state, meeting, intent, attendees, sink)
        room = ctx.config.assembly_max_speeches_total
    for item in agenda:
        heard = _sit(ctx, state, intent, meeting, item, attendees, room, sink)
        room = None if room is None else room - heard
    return None


def _hearing(
    intent: HoldMeeting, meeting: Meeting, item: AgendaItem
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """The speeches and votes `item` heard: its own hearing if sent, else (ad-hoc meetings
    only) the intent's own speeches and votes."""
    for hearing in intent.hearings:
        if hearing.item == item.id:
            return hearing.speeches, hearing.votes
    return ((), ()) if meeting.assembly else (intent.speeches, intent.votes)


def _sit(
    ctx: Context,
    state: WorldState,
    intent: HoldMeeting,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    room: int | None,
    sink: EventSink,
) -> int:
    """Hear `item`'s speeches (at most `max_meeting_speeches`, and at most `room` if given) and
    votes, give its result and, if it passed, carry it out; an assembly first announces the
    item. The number of speeches heard."""
    if meeting.assembly:
        sink.emit(
            "meeting_topic",
            meeting=meeting.id,
            item=item.id,
            proposer=item.proposer,
            topic=item.topic,
            text=item.text,
            payload=item.payload,
            raised=item.raised,
        )
    speeches, votes = _hearing(intent, meeting, item)
    cap = (
        ctx.config.max_meeting_speeches
        if room is None
        else min(ctx.config.max_meeting_speeches, room)
    )
    heard = [(who, text) for who, text in speeches if who in attendees and text.strip()][:cap]
    for order, (speaker, text) in enumerate(heard):
        sink.emit(
            "meeting_speech",
            meeting=meeting.id,
            item=item.id,
            speaker=speaker,
            text=text,
            order=order,
        )
    cast: dict[str, str] = {}
    for voter, vote in votes:
        if voter in attendees and vote in VOTES and voter not in cast:
            cast[voter] = vote
            sink.emit("meeting_vote", meeting=meeting.id, item=item.id, voter=voter, vote=vote)
    yes, no = list(cast.values()).count("yes"), list(cast.values()).count("no")
    passed = yes > len(attendees) - yes  # more than half the attendees
    sink.emit(
        "meeting_result",
        meeting=meeting.id,
        item=item.id,
        passed=passed,
        yes=yes,
        no=no,
        abstain=len(attendees) - yes - no,
        attendees=len(attendees),
    )
    payload = item.payload
    if not passed:
        return len(heard)
    if item.topic == "election" and "assign" in payload and payload["assign"] not in attendees:
        _lapse(meeting, item, "candidate_absent", sink)
    else:
        _carry_out(ctx, state, meeting, item, attendees, sink)
    return len(heard)


def _lapse(meeting: Meeting, item: AgendaItem, reason: str, sink: EventSink) -> None:
    lapse(meeting.id, item.id, reason, sink)


def lapse(meeting: str, item: str, reason: str, sink: EventSink) -> None:
    """Emit `topic_lapsed`: agenda item `item` of `meeting` will not be (or was not) acted on."""
    sink.emit(LAPSED, item=item, meeting=meeting, reason=reason)


def _carry_out(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    """Carry out passed `item` on the world as the items before it left it; an item that is no
    longer valid lapses instead."""
    problem = payload_problem(ctx, state, item.topic, item.payload, item.proposer)
    if problem:
        return _lapse(meeting, item, f"invalid_payload:{problem}", sink)
    _OUTCOMES[item.topic](ctx, state, meeting, item, attendees, sink)
    return None


def _body(meeting: Meeting) -> str:
    return "The assembly" if meeting.assembly else "The meeting"


def _name(state: WorldState, villager: str) -> str:
    return state.villagers[villager].name


def _resolution(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    sink.emit("resolution_passed", meeting=meeting.id, item=item.id, text=item.text)


def _sanction(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
    penalty = _trial_penalty(ctx, payload["penalty"])
    assert isinstance(penalty, Penalty)  # validated just before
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


def _law(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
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


def _office(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
    op = payload["op"]
    if op == "abolish":
        office_id = payload["office_id"]
        name = state.offices[office_id].name
        offices.abolish(ctx, state, office_id, meeting.id, sink)
        return board.pin(
            ctx, state, sink, VILLAGE, f"{_body(meeting)} abolished {office_id} {name}."
        )
    if op == "create":
        draft = draft_office(payload["office"])
        assert isinstance(draft, Office)  # validated just before
        offices.create(ctx, state, draft, meeting.id, sink)
        office_id, verb = f"office-{state.next_office}", "created"
    else:
        office_id, verb = payload["office_id"], "amended"
        offices.amend(ctx, state, office_id, payload["change"], meeting.id, sink)
    for vid in attendees:
        offices.learn_office(state, vid, office_id, MEETING, sink)
    name = state.offices[office_id].name
    board.pin(ctx, state, sink, VILLAGE, f"{_body(meeting)} {verb} {office_id} {name}.")
    return None


def _election(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
    office_id = payload["office_id"]
    office = f"{office_id} {state.offices[office_id].name}"
    if "remove" in payload:
        holder = payload["remove"]
        offices.unseat(state, office_id, holder, "removed", sink)
        text = f"{_name(state, holder)} was removed from {office}."
    else:
        candidate, replaces = payload["assign"], payload["replaces"]
        instead = "" if replaces in (None, candidate) else f" in place of {_name(state, replaces)}"
        offices.seat(ctx, state, office_id, candidate, replaces, meeting.id, sink)
        text = f"{_name(state, candidate)} was elected to {office}{instead}."
    for vid in attendees:
        offices.learn_office(state, vid, office_id, MEETING, sink)
    board.pin(ctx, state, sink, VILLAGE, text)


def _project(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
    if "goal" in payload:
        state.next_goal += 1
        goal = Goal(f"goal-{state.next_goal}", payload["goal"].strip(), meeting.id, state.tick)
        state.goals[goal.id] = goal
        sink.emit("goal_set", goal=goal.to_dict())
        return board.pin(ctx, state, sink, VILLAGE, f"Goal: {goal.text}")
    kind = payload["build"]
    hall = state.buildings[meeting.town_hall]
    origin = free_origin_near(ctx, state, kind, hall.origin)
    if origin is None:
        sink.emit("project_failed", meeting=meeting.id, item=item.id, reason="no_site")
        return None
    building = place_site(ctx, state, kind, origin, Ownership(COMMUNAL), item.proposer, sink)
    assert building is not None  # the origin is free
    sink.emit(
        "project_placed",
        meeting=meeting.id,
        item=item.id,
        building=building,
        kind=kind,
        origin=list(origin),
    )
    where = f"{origin.x},{origin.y}"
    board.pin(
        ctx, state, sink, VILLAGE, f"{_body(meeting)} placed a {kind} site {building} at {where}."
    )
    return None


def _items_text(items: Bundle) -> str:
    return ", ".join(f"{qty} {item}" for item, qty in items)


def _contract(
    ctx: Context,
    state: WorldState,
    meeting: Meeting,
    item: AgendaItem,
    attendees: list[str],
    sink: EventSink,
) -> None:
    payload = item.payload
    terms = _contract_terms(payload)
    assert isinstance(terms, ContractTerms)  # validated just before
    party = payload["party"]
    if contracts.make(ctx, state, party, VILLAGE, terms, meeting.id, sink) is not None:
        return
    gives = [
        f"{who} gives {_items_text(items)}"
        for who, items in ((_name(state, party), terms.gives), ("the village", terms.gets))
        if items
    ]
    every = "day" if terms.period_days == 1 else f"{terms.period_days} days"
    text = (
        f"contract-{state.next_contract} made with the village: {' and '.join(gives)} "
        f"every {every}."
    )
    board.pin(ctx, state, sink, VILLAGE, text)


Outcome = Callable[[Context, WorldState, Meeting, AgendaItem, list[str], EventSink], None]
_OUTCOMES: dict[str, Outcome] = {
    "proposal": _resolution,
    "law": _law,
    "office": _office,
    "election": _election,
    "project": _project,
    "sanction": _sanction,
    "contract": _contract,
}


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
