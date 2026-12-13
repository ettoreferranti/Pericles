"""Dialogue turns, terms, the agreement protocol and the runner (REQ-SOC-001; spec §5.3-§5.4).

`Talk`, `check_turn` and `apply_turn` are the schema a turn is validated against and the state
machine that turns agreed proposals into outcomes; only `apply_turn` creates outcomes.
`Dialogues` runs whole dialogues within one tick through the gateway.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from pericles.agents.config import AgentConfig, ticks_for_hours
from pericles.agents.memories import Embed, MemoryItem, recall
from pericles.agents.plan import CLAIM_ACTS, M3B_CLAIM_ACTS, ClaimAct, nullable_enum
from pericles.agents.planmind import SEED_SPACE, Complete, seed_for
from pericles.agents.prompt import (
    ALWAYS,
    SAID,
    TEACHABLE,
    Recall,
    Section,
    Template,
    _bundle,
    _goals,
    _laws,
    _memories,
    _name,
    _needs,
    _traits,
    _you,
    fit,
    load_template,
    render,
)
from pericles.agents.rules import compatible
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core.context import knows
from pericles.core.contracts import contract_problem
from pericles.core.intents import (
    Bundle,
    ClaimOutcome,
    ContractOutcome,
    ContractTerms,
    Converse,
    CoupleOutcome,
    GiftOutcome,
    InformLawOutcome,
    Outcome,
    PromiseOutcome,
    TeachOutcome,
    TradeOutcome,
)
from pericles.core.state import Villager
from pericles.llm.config import LLMConfig
from pericles.llm.types import Message, Request, Result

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
    "inform_law",  # dialogue.v4 on: tell the other a law you know
    "contract",  # dialogue.v5 on: propose a recurring agreement
]
NEEDS_TERMS = frozenset({"offer", "promise", "contract"})
NEEDS_ABOUT = frozenset({"teach", "report", "accuse"})
CLAIMS = frozenset({"report", "accuse"})  # turns that say who did what to whom (REQ-SOC-012)
__all__ = ["CLAIM_ACTS"]
PROPOSALS = frozenset({"offer", "promise", "teach", "contract"})
MAX_SAY = 400

ENDED_LEAVE = "leave"
ENDED_DECLINED = "declined"
ENDED_MAX_TURNS = "max_turns"

NO_REASON = "none_given"  # the stated reason of a refusal whose speech is blank (REQ-SOC-014)
DIALOGUE_KIND = "dialogue"
NO_OUTPUT = "no valid output"  # a result with neither a value nor an error
OUTCOME_KINDS: dict[type, str] = {
    TradeOutcome: "trade",
    GiftOutcome: "gift",
    PromiseOutcome: "promise",
    TeachOutcome: "teach",
    CoupleOutcome: "couple",
    ContractOutcome: "contract",
}


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    give: dict[str, int] = Field(default_factory=dict)
    get: dict[str, int] = Field(default_factory=dict)
    partner: bool = False
    due_days: int | None = None
    # dialogue.v5 on, a contract only: give and get each period of every_days, for for_days
    # (None: no end); ending it takes notice_days (None: at will); auto_pay settles what is owed
    every_days: int | None = None
    for_days: int | None = None
    notice_days: int | None = None
    auto_pay: bool = False


CONTRACT_TERMS = ("every_days", "for_days", "notice_days", "auto_pay")


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    say: str = Field(min_length=1, max_length=MAX_SAY)
    intent: Intent
    terms: Terms | None = None
    about: str | None = None
    act: ClaimAct | None = None  # for report and accuse: what `about` did
    victim: str | None = None  # for report and accuse: to whom
    law_id: str | None = None  # dialogue.v4 on: the law of a broke_law claim, or the one told


LAWS_FROM = 4  # the first dialogue template version with laws
CONTRACTS_FROM = 5  # the first dialogue template version with contracts


def _dialogue_from(version: str, first: int) -> bool:
    head, _, number = version.rpartition(".v")
    return head == "dialogue" and number.isdigit() and int(number) >= first


def uses_law_vocabulary(version: str) -> bool:
    """Whether the dialogue template `version` (dialogue.vN) has laws: from dialogue.v4."""
    return _dialogue_from(version, LAWS_FROM)


def uses_contracts(version: str) -> bool:
    """Whether the dialogue template `version` offers contracts: from dialogue.v5."""
    return _dialogue_from(version, CONTRACTS_FROM)


def turn_schema(
    items: Sequence[str],
    about: Sequence[str],
    limit: int,
    victims: Sequence[str] | None = None,
    laws: Sequence[str] | None = None,
    contracts: bool = False,
) -> dict[str, Any]:
    """`Turn`'s JSON schema with the trade items, `about` and `victim` limited to the given ids
    (ADR-0021 §2; `victims` defaults to `about`); `check_turn` stays the authority on
    ownership and knowledge. `laws` are the law ids the speaker knows: given (dialogue.v4 on),
    the schema offers broke_law, `law_id` and inform_law; None keeps dialogue.v3's schema.
    `contracts` (dialogue.v5 on) offers the contract intent and its terms; without it the
    schema is dialogue.v4's."""
    schema = copy.deepcopy(Turn.model_json_schema())
    terms = schema["$defs"]["Terms"]["properties"]
    if not contracts:
        for name in CONTRACT_TERMS:
            del terms[name]
        schema["properties"]["intent"]["enum"].remove("contract")
    for side in ("give", "get"):
        if len(items) <= limit:
            terms[side] = {
                "type": "object",
                "properties": {item: {"type": "integer", "minimum": 1} for item in items},
                "additionalProperties": False,
            }
    props = schema["properties"]
    if laws is None:
        props["act"]["anyOf"][0]["enum"] = list(M3B_CLAIM_ACTS)
        del props["law_id"]
        props["intent"]["enum"].remove("inform_law")
    else:
        props["act"]["anyOf"][0]["enum"] = list(CLAIM_ACTS)
        props["law_id"] = nullable_enum(sorted(laws), limit, props["law_id"])
    props["about"] = nullable_enum(sorted(about), limit, props["about"])
    props["victim"] = nullable_enum(
        sorted(about if victims is None else victims), limit, props["victim"]
    )
    return schema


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
    reason: str = ""  # the initiator's plan goal: why they started this talk
    law: bool = False  # dialogue.v4 on: law claims and telling laws are part of the dialogue
    contracts: bool = False  # dialogue.v5 on: contracts may be proposed
    # what each speaker says that is not agreed: claims and laws told (speaker, outcome)
    said: list[tuple[str, ClaimOutcome | InformLawOutcome]] = field(default_factory=list)


def _pairs(items: dict[str, int]) -> Bundle:
    return tuple(sorted(items.items()))


def _listener(talk: Talk, speaker: str) -> str:
    return talk.partner if speaker == talk.initiator else talk.initiator


def _known_villager(view: View, ident: str) -> bool:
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
    both = sorted(terms.give.keys() & terms.get.keys())
    if both:
        return f"terms: {both[0]} is on both sides"
    if intent != "contract":
        for name in CONTRACT_TERMS:
            if getattr(terms, name) not in (None, False):
                return f"terms.{name}: only a contract has it"
    elif terms.partner:
        return "terms: a contract cannot also make partners"
    elif terms.due_days is not None:
        return "terms.due_days: only a promise has it"
    if terms.partner and (terms.give or terms.get):
        return "terms: a partner offer cannot also trade or give"
    if intent == "promise" and not terms.give:
        return "terms.give: a promise needs items"
    if intent == "offer" and terms.get and not terms.give and not terms.partner:
        return "terms.give: an offer must give something"
    if intent == "promise":
        limit = view.ctx.config.max_promise_days
        if terms.due_days is None or not 1 <= terms.due_days <= limit:
            return f"terms.due_days: must be 1..{limit}"
    return None


def _contract_terms(terms: Terms) -> ContractTerms:
    """The engine's terms of a contract proposed with `terms`: `give` is the proposer's part."""
    assert terms.every_days is not None
    return ContractTerms(
        _pairs(terms.give),
        _pairs(terms.get),
        terms.every_days,
        terms.for_days,
        terms.notice_days,
        terms.auto_pay,
    )


def _contract_problem(talk: Talk, speaker: str, terms: Terms, view: View) -> str | None:
    """Why the engine would not make this contract (`contract_problem`), in the speaker's terms."""
    config = view.ctx.config
    period = f"terms.every_days: must be 1..{config.max_contract_period_days}"
    if terms.every_days is None:
        return period
    listener = _listener(talk, speaker)
    reason = contract_problem(view.ctx, view.state, speaker, listener, _contract_terms(terms))
    return {
        None: None,
        "bad_party": "contract: the two of you cannot make a contract",
        "same_party": "contract: the two of you cannot make a contract",
        "bad_items": "terms: a contract needs give or get",
        "bad_period": period,
        "bad_duration": f"terms.for_days: must be null or 1..{config.max_contract_duration_days}",
        "bad_notice": "terms.notice_days: must be null or at least 0",
    }.get(reason, f"contract: {reason}")


def _couple_problem(talk: Talk, speaker: str, view: View) -> str | None:
    """Why the pair cannot become partners: the rules of courting (ADR-0015 §6, ADR-0020)."""
    first = view.state.villagers[speaker]
    second = view.state.villagers[_listener(talk, speaker)]
    if not view.config.couples:
        return "terms.partner: couples are off"
    if not (first.adult and second.adult):
        return "terms.partner: both must be adults"
    if first.partner is not None:
        return "terms.partner: speaker already has a partner"
    if second.partner is not None:
        return "terms.partner: listener already has a partner"
    if not compatible(view, first, second):
        return "terms.partner: that pairing is not possible"
    return None


def _lacking(view: View, vid: str, bundle: Mapping[str, int]) -> str | None:
    """What `vid` lacks of `bundle` now, or None. Only the villager's own goods are checked,
    so a turn never tells a speaker what the other party holds (ADR-0020 Amendment 3)."""
    inventory = view.state.villagers[vid].inventory
    for item in sorted(bundle):
        held = inventory.count(item)
        if held < bundle[item]:
            return f"you have {held} {item}, not {bundle[item]}"
    return None


def _law_problem(view: View, speaker: str, law_id: str | None, intent: str) -> str | None:
    """Why `law_id` cannot be named by `speaker` in `intent`: it must be given and known."""
    if law_id is None:
        return f"law_id: {intent} needs law_id"
    if law_id not in view.state.law_knowledge.get(speaker, {}):
        return f"law_id: you do not know the law '{law_id}'"
    return None


def check_turn(talk: Talk, speaker: str, turn: Turn, view: View) -> str | None:
    """The first problem with `turn`, or None when the engine can apply it."""
    intent = turn.intent
    if not talk.law and (intent == "inform_law" or turn.law_id is not None):
        return "law_id: laws are not part of this dialogue"
    if intent == "inform_law":
        return _law_problem(view, speaker, turn.law_id, intent)
    if intent == "contract" and not talk.contracts:
        return "intent: contracts are not part of this dialogue"
    if intent == "accept":
        if talk.open is None or talk.open[0] == speaker:
            return "accept: nothing to accept"
        proposal = talk.open[1]
        if proposal.intent == "offer" and proposal.terms is not None:
            lacking = _lacking(view, speaker, proposal.terms.get)
            if lacking is not None:
                return f"accept: {lacking}"
    terms = turn.terms
    if intent in NEEDS_TERMS and terms is None:
        return f"terms: {intent} needs terms"
    if intent in NEEDS_ABOUT and turn.about is None:
        return f"about: {intent} needs about"
    if terms is not None:
        problem = _terms_problem(view, terms, intent)
        if problem is not None:
            return problem
    if intent == "contract" and terms is not None:
        problem = _contract_problem(talk, speaker, terms, view)
        if problem is not None:
            return problem
    if intent == "offer" and terms is not None:
        lacking = _lacking(view, speaker, terms.give)
        if lacking is not None:
            return f"terms.give: {lacking}"
    if intent == "offer" and terms is not None and terms.partner:
        problem = _couple_problem(talk, speaker, view)
        if problem is not None:
            return problem
    about = turn.about
    if intent in CLAIMS and about is not None:
        if about == speaker or not _known_villager(view, about):
            return f"about: '{about}' is not a villager you know"
        acts = CLAIM_ACTS if talk.law else M3B_CLAIM_ACTS  # dialogue.v3 keeps its M3b acts
        if turn.act not in acts:
            return f"act: {intent} needs act, one of {', '.join(acts)}"
        if turn.act == "broke_law":
            problem = _law_problem(view, speaker, turn.law_id, "a broke_law claim")
            if problem is not None:
                return problem
        elif turn.law_id is not None:
            return "law_id: only a broke_law claim names a law"
        if turn.victim is not None and not _known_villager(view, turn.victim):
            return f"victim: '{turn.victim}' is not a villager you know"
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
    if turn.intent == "contract":
        return ContractOutcome(proposer, _contract_terms(terms))
    if turn.intent == "promise":
        assert terms.due_days is not None
        ticks_per_day = view.ctx.config.calendar.ticks_per_day
        due = view.state.tick + terms.due_days * ticks_per_day
        return PromiseOutcome(proposer, _pairs(terms.give), due)
    if terms.partner:
        return CoupleOutcome()
    if not terms.get:
        return GiftOutcome(proposer, _pairs(terms.give))
    if proposer == talk.initiator:
        return TradeOutcome(_pairs(terms.give), _pairs(terms.get))
    return TradeOutcome(_pairs(terms.get), _pairs(terms.give))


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
        if talk.open is not None and talk.open[0] != speaker and _is_trade(talk.open[1]):
            data = {"actor": speaker, "target": listener, "reason": _stated_reason(turn)}
            talk.notes.append(("trade_refused", data))
        talk.open = None
    elif intent == "refuse_help":
        data = {"actor": speaker, "target": listener, "reason": _stated_reason(turn)}
        talk.notes.append(("help_refused", data))
    elif intent in ("report", "accuse"):
        chain = _chain(view, speaker, turn)
        reported: dict[str, Any] = {
            "actor": speaker,
            "listener": listener,
            "about": turn.about,
            "say": _one_line(turn.say),
            "accusation": intent == "accuse",
            "act": turn.act,
            "victim": turn.victim,
            "chain": list(chain),
        }
        if talk.law:
            reported["law_id"] = turn.law_id
            assert turn.about is not None and turn.act is not None
            claimed = ClaimOutcome(
                turn.about, turn.act, turn.victim, turn.law_id, intent == "accuse", speaker
            )
            talk.said.append((speaker, claimed))
        talk.notes.append(("reported", reported))
        if intent == "accuse":
            claim = {k: reported[k] for k in ("actor", "listener", "about")}
            claim |= {"act": turn.act, "victim": turn.victim, "via": "dialogue"}
            if talk.law:
                claim["law_id"] = turn.law_id
            talk.notes.append(("accused", claim))
    elif intent == "inform_law":
        assert turn.law_id is not None
        talk.said.append((speaker, InformLawOutcome(turn.law_id, speaker)))
    elif intent == "leave":
        if first_reply:
            talk.ended = ENDED_DECLINED
            data = {"actor": speaker, "target": listener, "reason": _stated_reason(turn)}
            talk.notes.append(("dialogue_declined", data))
        else:
            talk.ended = ENDED_LEAVE
    if talk.ended is None and len(talk.turns) >= view.config.max_dialogue_turns:
        talk.ended = ENDED_MAX_TURNS


def _chain(view: View, speaker: str, turn: Turn) -> tuple[str, ...]:
    """Who the speaker had this claim from: the chain of their latest hearsay memory of the
    same `about`, `act` and `victim`; empty when they tell it first-hand."""
    if view.social is None or turn.about is None or turn.act is None:
        return ()
    held = [
        m
        for m in view.social.memories.of(speaker)
        if m.source == "hearsay" and m.about == (turn.about,) and m.claim == (turn.act, turn.victim)
    ]
    return max(held, key=MemoryItem.sort_key).chain if held else ()


def _converses(talk: Talk) -> list[Converse]:
    """What `talk` sends the engine: one `Converse` by the initiator carrying the agreed
    outcomes, then every claim and law told, each naming its speaker."""
    outcomes = (*talk.outcomes, *(o for _, o in talk.said))
    return [Converse(talk.initiator, talk.partner, talk.id, outcomes)] if outcomes else []


def _terms_logged(turn: Turn) -> dict[str, Any] | None:
    """A turn's terms as logged; the contract fields only for a contract (dialogue.v4's log)."""
    if turn.terms is None:
        return None
    hidden = set() if turn.intent == "contract" else set(CONTRACT_TERMS)
    return turn.terms.model_dump(mode="json", exclude=hidden)


def _is_trade(offer: Turn) -> bool:
    """An offer that asks for something in return (a gift or promise is not a trade)."""
    return offer.intent == "offer" and offer.terms is not None and bool(offer.terms.get)


def _stated_reason(turn: Turn) -> str:
    """The refuser's stated reason, or a fixed code when their speech is blank."""
    return _one_line(turn.say) or NO_REASON


def _one_line(text: str) -> str:
    """`text` with every whitespace run as one space, so a speaker cannot forge sections."""
    return " ".join(text.split())


def _carrying(villager: Villager) -> Section:
    totals = villager.inventory.totals()
    lines = tuple(f"- {qty} {item}" for item, qty in sorted(totals.items()) if qty > 0)
    return Section("What you carry", lines or ("- nothing",), ALWAYS)


def _partner(view: View, talk: Talk, speaker: Villager, recall: Recall) -> list[Section]:
    other = _listener(talk, speaker.id)
    title = f"You are talking with {_name(view, other)} ({other})"
    opinion = next((op for vid, _, op in recall.opinions if vid == other), None)
    lines = [f"Trust: {opinion.trust if opinion else 0.0:+.1f}"]
    if opinion is not None and opinion.note:
        lines.append(f"Note: {opinion.note}")
    about = _memories(view, recall.memories, "What you remember of them")
    return [Section(title, tuple(lines), ALWAYS), about]


def _item_ids(view: View) -> Section:
    lines = tuple(f"- {item}" for item in sorted(view.ctx.registry.items))
    return Section("Items you may name in terms", lines, ALWAYS)


def _on_the_table(view: View, talk: Talk) -> Section:
    if talk.open is None:
        return Section("On the table", ("nothing",), ALWAYS)
    proposer, turn = talk.open
    who, terms = _name(view, proposer), turn.terms
    if turn.intent == "teach":
        words = f"{who} offers to teach {turn.about}"
    elif turn.intent == "promise" and terms is not None:
        words = f"{who} promises {_bundle(terms.give)} within {terms.due_days} days"
    elif turn.intent == "contract" and terms is not None:
        words = f"{who} offers a contract: {_contract_words(terms)}"
    else:
        parts = []
        if terms is not None:
            if terms.give:
                parts.append(f"gives {_bundle(terms.give)}")
            if terms.get:
                parts.append(f"wants {_bundle(terms.get)}")
            if terms.partner:
                parts.append("to become partners")
        words = f"{who} offers: {'; '.join(parts)}"
    return Section("On the table", (words,), ALWAYS)


def _contract_words(terms: Terms) -> str:
    """ "gives 2 berries; wants 1 wood; every 2 days for 10 days; ended at will" """
    parts = [f"gives {_bundle(terms.give)}"] if terms.give else []
    if terms.get:
        parts.append(f"wants {_bundle(terms.get)}")
    length = ", with no end" if terms.for_days is None else f" for {terms.for_days} days"
    parts.append(f"every {terms.every_days} days{length}")
    if terms.notice_days is None:
        parts.append("ended at will")
    else:
        parts.append(f"{terms.notice_days} days' notice to end it")
    if terms.auto_pay:
        parts.append("paid automatically")
    return "; ".join(parts)


def _reason(talk: Talk, speaker: Villager) -> list[Section]:
    """Why the initiator started the talk: their own plan goal, shown to them alone."""
    if speaker.id != talk.initiator or not talk.reason:
        return []
    return [Section("Why you came to talk", (_one_line(talk.reason),), ALWAYS)]


def dialogue_messages(
    view: View, speaker: Villager, talk: Talk, recall: Recall, template: Template
) -> tuple[Message, Message]:
    """The system and user messages for `speaker`'s next turn, within the prompt budget."""
    config = view.config
    other = _name(view, _listener(talk, speaker.id))
    engine = view.ctx.config
    system = template.system.substitute(
        name=speaker.name,
        partner=other,
        max_say=MAX_SAY,
        max_period=engine.max_contract_period_days,
        max_duration=engine.max_contract_duration_days,
    )
    turn = len(talk.turns) + 1
    numbers = {"turn": turn, "max_turns": config.max_dialogue_turns, "partner": other}
    frame = template.user.substitute(sections="", **numbers)
    fixed = len(system) + 1 + len(frame)
    teachable = tuple(f"- {ident}" for ident in sorted(speaker.knowledge))
    said = tuple(f"- {_name(view, who)}: {_one_line(t.say)} [{t.intent}]" for who, t in talk.turns)
    parts = [
        _you(view, speaker),
        _traits(view, speaker),
        _needs(view, speaker),
        *([_goals(recall.goals)] if recall.goals else []),
        _carrying(speaker),
        _item_ids(view),
        Section("What you could teach", teachable, TEACHABLE),
        *([_laws(view, speaker)] if talk.law else []),
        *_partner(view, talk, speaker, recall),
        *_reason(talk, speaker),
        Section("Said so far", said, SAID, trim_front=True),
        _on_the_table(view, talk),
    ]
    kept = fit(parts, config.prompt_budget_tokens, config.chars_per_token, fixed)
    user = template.user.substitute(sections=render(kept), **numbers)
    return Message("system", system), Message("user", user)


Note = tuple[str, dict[str, Any]]


@dataclass
class _Run:
    """One dialogue being run: the talk, its log of turns, and why it was cut short."""

    talk: Talk
    log: list[Note] = field(default_factory=list)
    error: str | None = None
    retry: Request | None = None


class Dialogues:
    """Runs this tick's dialogues: each round sends the next speaker of every live dialogue
    in one `complete` call (REQ-SOC-001; ADR-0020 §5)."""

    def __init__(
        self,
        complete: Complete,
        config: AgentConfig,
        seed: int,
        social: Social,
        embed: Embed | None,
        max_enum_values: int = LLMConfig.max_enum_values,
    ) -> None:
        self.complete = complete
        self.config = config
        self.max_enum_values = max_enum_values
        self.seed = seed
        self.social = social
        self.embed = embed
        self.template = load_template(config.dialogue_template)
        self.law = uses_law_vocabulary(self.template.version)
        self.contracts = uses_contracts(self.template.version)
        self.finished: list[Talk] = []  # the dialogues of the last `run`, in request order
        self._events: list[Note] = []

    def take_events(self) -> list[Note]:
        out, self._events = self._events, []
        return out

    def run(self, view: View, requests: Sequence[tuple[str, str, str]]) -> list[Converse]:
        """Run a dialogue for each `(initiator, partner, goal)`, the goal being why the
        initiator came to talk; the `Converse` of each that agreed something, in request order."""
        runs = [
            _Run(Talk(f"{view.tick}-{i}", i, p, reason=g, law=self.law, contracts=self.contracts))
            for i, p, g in requests
        ]
        recalls = self._recalls(view, [r.talk for r in runs])
        live = list(runs)
        while live:
            batch = [r.retry or self._request(view, r.talk, recalls) for r in live]
            for run, result in zip(live, self.complete(batch), strict=True):
                run.retry = None
                self._settle(view, run, result)
            live = [r for r in live if r.talk.ended is None]
        for run in runs:
            self._log(run)
        self.finished = [r.talk for r in runs]
        return [c for t in self.finished for c in _converses(t)]

    def _recalls(self, view: View, talks: Sequence[Talk]) -> dict[str, Recall]:
        """What each party recalls of the other, by `talk id/speaker`; one embed call."""
        villagers, social = view.state.villagers, self.social
        sides = [
            (t.id, me, other)
            for t in talks
            for me, other in ((t.initiator, t.partner), (t.partner, t.initiator))
        ]
        texts = [villagers[other].name for _, _, other in sides]
        texts += [m.text for _, me, _ in sides for m in social.memories.of(me)]
        social.ensure_vectors(texts, view.tick, self.embed)
        per_hour = ticks_for_hours(view.ctx.config.calendar.tick_minutes, 1.0)
        out: dict[str, Recall] = {}
        for tid, me, other in sides:
            query = social.vectors.get(villagers[other].name)
            memories = recall(
                social, me, view.tick, query, frozenset({other}), self.config, per_hour
            )
            opinion = social.opinions.of(me).get(other)
            opinions = () if opinion is None else ((other, villagers[other].name, opinion),)
            out[f"{tid}/{me}"] = Recall(social.goals.get(me, ()), tuple(memories), opinions)
        return out

    def _request(self, view: View, talk: Talk, recalls: dict[str, Recall]) -> Request:
        index = len(talk.turns)
        vid = _listener(talk, talk.turns[-1][0]) if talk.turns else talk.initiator
        speaker = view.state.villagers[vid]
        assert speaker.model is not None  # the controller pairs only villagers with a model
        recalled = recalls[f"{talk.id}/{vid}"]
        return Request(
            DIALOGUE_KIND,
            vid,
            view.tick,
            speaker.model,
            dialogue_messages(view, speaker, talk, recalled, self.template),
            (seed_for(self.seed, vid, view.tick) + index) % SEED_SPACE,
            output=Turn,
            template=self.template.version,
            schema=self._schema(view, speaker, talk),
        )

    def _schema(self, view: View, speaker: Villager, talk: Talk) -> dict[str, Any]:
        state = view.state
        known = {*state.villagers, *state.dead}
        about = {*speaker.knowledge, *state.village_knowledge, *(known - {speaker.id})}
        laws = sorted(state.law_knowledge.get(speaker.id, {})) if talk.law else None
        return turn_schema(
            sorted(view.ctx.registry.items),
            sorted(about),
            self.max_enum_values,
            sorted(known),
            laws,
            talk.contracts,
        )

    def _settle(self, view: View, run: _Run, result: Result) -> None:
        talk, request = run.talk, result.request
        speaker = request.villager
        if result.backend_error is not None:
            run.error, talk.ended = f"backend: {result.backend_error}", ENDED_LEAVE
            return
        turn = cast(Turn | None, result.value)
        error = result.error
        if turn is None and error is None:
            error = NO_OUTPUT
        if error is None and turn is not None:
            error = check_turn(talk, speaker, turn, view)
        if error is None and turn is not None:
            apply_turn(talk, speaker, turn, view)
            data = {
                "dialogue": talk.id,
                "turn": len(talk.turns),
                "speaker": speaker,
                "say": _one_line(turn.say),
                "intent": turn.intent,
                "terms": _terms_logged(turn),
                "about": turn.about,
            }
            run.log.append(("dialogue_turn", data))
            return
        invalid = {"dialogue": talk.id, "speaker": speaker, "attempt": request.attempt}
        run.log.append(("dialogue_turn_invalid", {**invalid, "error": error}))
        if request.attempt < self.config.max_retries:
            follow = self.template.retry.substitute(error=str(error))
            messages = (
                *request.messages,
                Message("assistant", result.text),
                Message("user", follow),
            )
            run.retry = replace(request, messages=messages, attempt=request.attempt + 1)
            return
        run.error = f"invalid output after {request.attempt + 1} attempts: {error}"
        talk.ended = ENDED_LEAVE

    def _log(self, run: _Run) -> None:
        talk = run.talk
        started = {"dialogue": talk.id, "initiator": talk.initiator, "partner": talk.partner}
        ended = {
            "dialogue": talk.id,
            "turns": len(talk.turns),
            "reason": talk.ended,
            "error": run.error,
            "outcomes": [OUTCOME_KINDS[type(o)] for o in talk.outcomes],
        }
        self._events.extend([("dialogue_started", started), *run.log, *talk.notes])
        self._events.append(("dialogue_ended", ended))
