"""Dialogue turns, terms and the agreement protocol (REQ-SOC-001; spec §5.3-§5.4).

No LLM calls here: this is the schema a turn is validated against and the state machine that
turns agreed proposals into outcomes. Only `apply_turn` creates outcomes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pericles.agents.view import View
from pericles.core.context import knows
from pericles.core.intents import (
    Bundle,
    CoupleOutcome,
    GiftOutcome,
    Outcome,
    PromiseOutcome,
    TeachOutcome,
    TradeOutcome,
)

Intent = Literal[
    "offer",
    "accept",
    "reject",
    "promise",
    "inform",
    "ask",
    "threaten",
    "teach",
    "report",
    "accuse",
    "refuse_help",
    "leave",
]
NEEDS_TERMS = frozenset({"offer", "promise"})
NEEDS_ABOUT = frozenset({"teach", "report", "accuse"})
PROPOSALS = frozenset({"offer", "promise", "teach"})
MAX_SAY = 400

ENDED_LEAVE = "leave"
ENDED_DECLINED = "declined"
ENDED_MAX_TURNS = "max_turns"


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    give: dict[str, int] = Field(default_factory=dict)
    get: dict[str, int] = Field(default_factory=dict)
    partner: bool = False
    due_days: int | None = None


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    say: str = Field(min_length=1, max_length=MAX_SAY)
    intent: Intent
    terms: Terms | None = None
    about: str | None = None


@dataclass
class Talk:
    """One dialogue: the turns taken, the proposal still open, and what was agreed."""

    id: str
    initiator: str
    partner: str
    turns: list[tuple[str, Turn]] = field(default_factory=list)
    open: tuple[str, Turn] | None = None
    outcomes: list[Outcome] = field(default_factory=list)
    notes: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    ended: str | None = None


def _bundle(items: dict[str, int]) -> Bundle:
    return tuple(sorted(items.items()))


def _listener(talk: Talk, speaker: str) -> str:
    return talk.partner if speaker == talk.initiator else talk.initiator


def _known_villager(view: View, talk: Talk, ident: str) -> bool:
    if ident in (talk.initiator, talk.partner):
        return False
    return ident in view.state.villagers or ident in view.state.dead


# Keep in step with pericles.core.exchange._valid: the engine re-checks what is agreed here.
def _terms_problem(view: View, terms: Terms, intent: str) -> str | None:
    items = view.ctx.registry.items
    for side, bundle in (("give", terms.give), ("get", terms.get)):
        for item in bundle:
            if item not in items:
                return f"terms.{side}: unknown item '{item}'"
    if any(qty < 1 for qty in (*terms.give.values(), *terms.get.values())):
        return "terms: quantities must be at least 1"
    if intent == "promise" and not terms.give:
        return "terms.give: a promise needs items"
    if intent == "offer" and terms.get and not terms.give and not terms.partner:
        return "terms.give: an offer must give something"
    if intent == "promise":
        limit = view.ctx.config.max_promise_days
        if terms.due_days is None or not 1 <= terms.due_days <= limit:
            return f"terms.due_days: must be 1..{limit}"
    return None


def check_turn(talk: Talk, speaker: str, turn: Turn, view: View) -> str | None:
    """The first problem with `turn`, or None when the engine can apply it."""
    intent = turn.intent
    if intent == "accept" and (talk.open is None or talk.open[0] == speaker):
        return "accept: nothing to accept"
    terms = turn.terms
    if intent in NEEDS_TERMS and terms is None:
        return f"terms: {intent} needs terms"
    if intent in NEEDS_ABOUT and turn.about is None:
        return f"about: {intent} needs about"
    if terms is not None:
        problem = _terms_problem(view, terms, intent)
        if problem is not None:
            return problem
    about = turn.about
    if (
        intent in ("report", "accuse")
        and about is not None
        and not _known_villager(view, talk, about)
    ):
        return f"about: '{about}' is not a villager you know"
    if intent == "teach" and about is not None:
        teacher = view.state.villagers.get(speaker)
        if teacher is None or not knows(view.state, teacher, about):
            return f"about: you do not know '{about}'"
    if intent == "offer" and terms is not None and not (terms.give or terms.get or terms.partner):
        return "terms: an offer needs give, get or partner"
    return None


def _agree(talk: Talk, proposer: str, turn: Turn, view: View) -> Outcome | None:
    terms = turn.terms
    if turn.intent == "teach":
        assert turn.about is not None
        return TeachOutcome(proposer, turn.about)
    assert terms is not None
    if turn.intent == "promise":
        assert terms.due_days is not None
        ticks_per_day = view.ctx.config.calendar.ticks_per_day
        due = view.state.tick + terms.due_days * ticks_per_day
        return PromiseOutcome(proposer, _bundle(terms.give), due)
    if terms.partner:
        return CoupleOutcome()
    if not terms.get:
        return GiftOutcome(proposer, _bundle(terms.give))
    if proposer == talk.initiator:
        return TradeOutcome(_bundle(terms.give), _bundle(terms.get))
    return TradeOutcome(_bundle(terms.get), _bundle(terms.give))


def apply_turn(talk: Talk, speaker: str, turn: Turn, view: View) -> None:
    """Record `turn` and carry out its effect on the dialogue. The turn must pass `check_turn`."""
    if talk.ended is not None:
        raise ValueError("dialogue has ended")
    intent = turn.intent
    listener = _listener(talk, speaker)
    first_reply = speaker == talk.partner and all(s != talk.partner for s, _ in talk.turns)
    talk.turns.append((speaker, turn))
    if intent in PROPOSALS:
        talk.open = (speaker, turn)
    elif intent == "accept":
        assert talk.open is not None
        outcome = _agree(talk, talk.open[0], talk.open[1], view)
        if outcome is not None:
            talk.outcomes.append(outcome)
        talk.open = None
    elif intent == "reject":
        talk.open = None
    elif intent == "refuse_help":
        data = {"actor": speaker, "target": listener, "reason": turn.say}
        talk.notes.append(("help_refused", data))
    elif intent in ("report", "accuse"):
        reported: dict[str, Any] = {
            "actor": speaker,
            "listener": listener,
            "about": turn.about,
            "say": turn.say,
            "accusation": intent == "accuse",
        }
        talk.notes.append(("reported", reported))
    elif intent == "leave":
        if first_reply:
            talk.ended = ENDED_DECLINED
            data = {"actor": speaker, "target": listener, "reason": turn.say}
            talk.notes.append(("dialogue_declined", data))
        else:
            talk.ended = ENDED_LEAVE
    if talk.ended is None and len(talk.turns) >= view.config.max_dialogue_turns:
        talk.ended = ENDED_MAX_TURNS
