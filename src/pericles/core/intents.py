"""What villagers ask the engine to do (spec §3.2: intents, not mutations)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar

from pericles.core.canonical import canonical_json
from pericles.core.geometry import Coord


@dataclass(frozen=True)
class Intent:
    actor: str
    kind: ClassVar[str] = "intent"

    def sort_key(self) -> tuple[str, str, str]:
        return (self.actor, self.kind, canonical_json(asdict(self)))


WATCH_MODES = ("guard", "patrol", "follow", "keep_watch")


@dataclass(frozen=True)
class MoveTo(Intent):
    target: Coord
    keep_watch: bool = False  # a move made as part of a watch does not end it
    kind: ClassVar[str] = "move_to"


@dataclass(frozen=True)
class Wait(Intent):
    kind: ClassVar[str] = "wait"


@dataclass(frozen=True)
class StartAction(Intent):
    action: str
    target: str | None = None
    kind: ClassVar[str] = "start_action"


@dataclass(frozen=True)
class PlaceBuilding(Intent):
    building: str
    origin: Coord
    ownership: str = "personal"
    co_owners: tuple[str, ...] = ()
    kind: ClassVar[str] = "place_building"


@dataclass(frozen=True)
class Deliver(Intent):
    building: str
    item: str
    qty: int
    kind: ClassVar[str] = "deliver"


@dataclass(frozen=True)
class Construct(Intent):
    building: str
    kind: ClassVar[str] = "construct"


@dataclass(frozen=True)
class Deposit(Intent):
    building: str
    item: str
    qty: int
    kind: ClassVar[str] = "deposit"


@dataclass(frozen=True)
class Take(Intent):
    building: str
    item: str
    qty: int
    kind: ClassVar[str] = "take"


@dataclass(frozen=True)
class Inspect(Intent):
    building: str
    kind: ClassVar[str] = "inspect"


@dataclass(frozen=True)
class Craft(Intent):
    recipe: str
    building: str
    kind: ClassVar[str] = "craft"


@dataclass(frozen=True)
class Research(Intent):
    technology: str
    building: str
    kind: ClassVar[str] = "research"


@dataclass(frozen=True)
class Eat(Intent):
    item: str
    qty: int = 1
    kind: ClassVar[str] = "eat"


@dataclass(frozen=True)
class Sleep(Intent):
    kind: ClassVar[str] = "sleep"


@dataclass(frozen=True)
class StartWatch(Intent):
    """Watch for `minutes`: `guard`/`patrol` a building, `follow` a villager, or `keep_watch`
    (no target). Any other intent from the watcher ends the watch (REQ-SOC-021)."""

    mode: str
    target: str | None
    minutes: int
    kind: ClassVar[str] = "start_watch"


@dataclass(frozen=True)
class Intervene(Intent):
    """Stop `target`'s multi-tick work, if they are within `intervene_reach` (REQ-SOC-022)."""

    target: str
    kind: ClassVar[str] = "intervene"


@dataclass(frozen=True)
class Post(Intent):
    """Pin a notice on the town-square board; the actor must be within `square_radius` of a
    complete board (REQ-SOC-004). The claim fields describe an accusation (REQ-SOC-012)."""

    text: str
    accusation: bool = False
    about: str | None = None
    act: str | None = None
    victim: str | None = None
    law_id: str | None = None
    kind: ClassVar[str] = "post"


@dataclass(frozen=True)
class CallMeeting(Intent):
    """Call a meeting of `topic` at a town hall the actor stands at (REQ-SOC-005). `payload`
    says what is proposed; see `pericles.core.meetings.payload_problem`."""

    topic: str
    text: str
    payload: dict[str, Any] = field(default_factory=dict)
    kind: ClassVar[str] = "call_meeting"


@dataclass(frozen=True)
class ProposeTopic(Intent):
    """Queue `topic` for the next standing assembly, from anywhere (REQ-SOC-024); at most one
    queued topic per proposer. `payload` is validated as `CallMeeting`'s."""

    topic: str
    text: str
    payload: dict[str, Any] = field(default_factory=dict)
    kind: ClassVar[str] = "propose_topic"


@dataclass(frozen=True)
class Hearing:
    """What one agenda item heard: its speeches, as (speaker, text) in order, and its votes, as
    (voter, yes|no|abstain)."""

    item: str
    speeches: tuple[tuple[str, str], ...] = ()
    votes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Raised:
    """A topic an attendee raises from the floor of an assembly (REQ-SOC-024)."""

    proposer: str
    topic: str
    text: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HoldMeeting(Intent):
    """Hold the due meeting `meeting`: the speeches given, as (speaker, text) in order, and the
    votes, as (voter, yes|no|abstain). Sent by the agents layer at the meeting's start tick.
    `hearings` give an agenda item its own speeches and votes, in place of these; `raised` are
    the topics raised from the floor of an assembly."""

    meeting: str
    speeches: tuple[tuple[str, str], ...] = ()
    votes: tuple[tuple[str, str], ...] = ()
    hearings: tuple[Hearing, ...] = ()
    raised: tuple[Raised, ...] = ()
    kind: ClassVar[str] = "hold_meeting"


@dataclass(frozen=True)
class Resign(Intent):
    """Leave a seat of office `office` (REQ-SOC-018), from anywhere."""

    office: str
    kind: ClassVar[str] = "resign"


@dataclass(frozen=True)
class SetHome(Intent):
    building: str
    kind: ClassVar[str] = "set_home"


@dataclass(frozen=True)
class ProposeCouple(Intent):
    target: str
    kind: ClassVar[str] = "propose_couple"


@dataclass(frozen=True)
class AcceptCouple(Intent):
    proposer: str
    kind: ClassVar[str] = "accept_couple"


Bundle = tuple[tuple[str, int], ...]
"""Sorted `(item, qty)` pairs, each with `qty >= 1`."""


@dataclass(frozen=True)
class Give(Intent):
    target: str
    items: Bundle
    kind: ClassVar[str] = "give"


@dataclass(frozen=True)
class TradeOutcome:
    """The initiator gives `gives` and gets `gets`."""

    gives: Bundle
    gets: Bundle


@dataclass(frozen=True)
class GiftOutcome:
    giver: str
    items: Bundle


@dataclass(frozen=True)
class PromiseOutcome:
    promisor: str
    give: Bundle
    due_tick: int


@dataclass(frozen=True)
class TeachOutcome:
    teacher: str
    knowledge: str


@dataclass(frozen=True)
class CoupleOutcome:
    pass


CLAIM_ACTS = ("took_from", "broke_promise", "broke_law", "other")


@dataclass(frozen=True)
class ClaimOutcome:
    """`speaker` tells the other party of the conversation that `about` did `act` (a `broke_law`
    claim names `law_id`) to `victim`, as a report or, with `accusation`, an accusation. A
    `speaker` of None is the `Converse`'s actor."""

    about: str
    act: str
    victim: str | None = None
    law_id: str | None = None
    accusation: bool = False
    speaker: str | None = None


@dataclass(frozen=True)
class InformLawOutcome:
    """`speaker` (None: the `Converse`'s actor) tells the other party the law `law_id`, as they
    know it."""

    law_id: str
    speaker: str | None = None


@dataclass(frozen=True)
class ContractTerms:
    """Party `a` gives `gives` and party `b` gives `gets`, every `period_days` days, for
    `duration_days` (None: open-ended); termination takes `notice_days` (None: at will).
    With `auto_pay`, what a villager party still owes moves at each period end (REQ-SOC-019)."""

    gives: Bundle
    gets: Bundle
    period_days: int
    duration_days: int | None
    notice_days: int | None
    auto_pay: bool


@dataclass(frozen=True)
class ContractOutcome:
    """A contract `proposer` (party `a`) agreed with the other party of the conversation."""

    proposer: str
    terms: ContractTerms


Outcome = (
    TradeOutcome
    | GiftOutcome
    | PromiseOutcome
    | TeachOutcome
    | CoupleOutcome
    | ClaimOutcome
    | InformLawOutcome
    | ContractOutcome
)


@dataclass(frozen=True)
class Fine(Intent):
    """Fine `target` `items` for the village, as an office holder with `fine` (REQ-SOC-020)."""

    target: str
    items: Bundle
    reason: str
    kind: ClassVar[str] = "fine"


@dataclass(frozen=True)
class Confiscate(Intent):
    """Confiscate `items` from `target` for the village, with `confiscate` (REQ-SOC-020)."""

    target: str
    items: Bundle
    reason: str
    kind: ClassVar[str] = "confiscate"


@dataclass(frozen=True)
class Detain(Intent):
    """Keep `target` at `building` for `hours`, with `detain` (REQ-SOC-020 AC4)."""

    target: str
    building: str
    hours: float
    reason: str
    kind: ClassVar[str] = "detain"


@dataclass(frozen=True)
class Release(Intent):
    """End `target`'s detention, as any holder of a `detain` permission (REQ-SOC-020)."""

    target: str
    reason: str
    kind: ClassVar[str] = "release"


@dataclass(frozen=True)
class SpendCommunal(Intent):
    """Move `qty` of `item` from the village store to `to`, a villager or a construction site,
    with `spend_communal` (REQ-SOC-020)."""

    item: str
    qty: int
    to: str
    reason: str
    kind: ClassVar[str] = "spend_communal"


@dataclass(frozen=True)
class TerminateContract(Intent):
    """End `contract`, as one of its villager parties, by its termination terms (REQ-SOC-019)."""

    contract: str
    reason: str
    kind: ClassVar[str] = "terminate_contract"


@dataclass(frozen=True)
class Converse(Intent):
    partner: str
    dialogue: str
    outcomes: tuple[Outcome, ...]
    kind: ClassVar[str] = "converse"
