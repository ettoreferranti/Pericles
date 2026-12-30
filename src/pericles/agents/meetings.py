"""Meetings as the agents run them: speeches and votes from the LLM (REQ-SOC-005, REQ-SOC-006,
REQ-SOC-024).

At a meeting's start tick the controller asks `Meetings.run` for a `HoldMeeting`. An ad-hoc
meeting has one item: the caller speaks first; in a trial the accused is offered the next turn;
the other attendees follow in an order fixed by the seed, up to `max_meeting_speeches`. Each
speaker gets one call, with the topic, the payload in plain words, the caller's text and the
speeches so far. Every attendee then votes in one batch of calls.

A standing assembly first asks the attendees with no queued topic, one by one in seeded order
and while topic slots remain, whether they raise a topic from the floor (`raise_topics`). Its
agenda is then the one core will draw up (`pericles.core.assembly.agenda`), and each item is
heard in turn, the proposer first (in a trial the accused next), within both the per-item and
the per-sitting speech caps, then voted on by every attendee. Its prompts show the village
report and the results of the items before.

Invalid output is no speech, no raise, or an abstention, and is logged as an `invalid_turn`
agent event. The prompts state facts and the choices; they never say what to do.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pericles.agents import law_words
from pericles.agents.config import AgentConfig
from pericles.agents.dialogue import _one_line
from pericles.agents.memories import report_text
from pericles.agents.planmind import SEED_SPACE, Complete, seed_for
from pericles.agents.prompt import (
    ALWAYS,
    LAWS,
    PENALTY_MODES,
    SAID,
    Section,
    Template,
    _bundle,
    _goals,
    _law_line,
    _name,
    _needs,
    _traits,
    _you,
    fit,
    load_template,
    render,
)
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core import assembly
from pericles.core.intents import Hearing, HoldMeeting, Raised
from pericles.core.laws import RULE_ACTIONS
from pericles.core.meetings import AgendaItem, Meeting
from pericles.core.offices import VILLAGE
from pericles.llm.types import Message, Request, Result

MEETING_SPEECH, MEETING_VOTE = "meeting_speech", "meeting_vote"  # call kinds
ASSEMBLY_RAISE = "assembly_raise"  # call kind: "anything to raise?"
LEGACY = frozenset({"meeting_speech.v1", "meeting_vote.v1"})  # frozen: the M3c sections
INVALID_TURN = "invalid_turn"
ABSTAIN = "abstain"
NO_OUTPUT = "no valid output"
SANCTION = "sanction"
MEETING_BODY, ASSEMBLY_BODY = "a meeting of the villagers", "the village assembly"
BENEFICIARIES = {"victim": "the victim", "village": "the village", "authority": "the authority"}
ACTS = {
    "took_from": "took something from",
    "broke_promise": "broke a promise to",
    "other": "wronged",
}


class Speech(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    say: str = Field(min_length=1)


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    vote: Literal["yes", "no", "abstain"]


# The topics a raise may name: `pericles.core.meetings.TOPICS` (a test asserts they match)
RaiseTopic = Literal["proposal", "law", "office", "election", "project", "sanction", "contract"]


class Raise(BaseModel):
    """An attendee's answer to "anything to raise?": `{"raise": false}`, or `{"raise": true,
    "topic", "text", "payload"}`."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    raise_: bool = Field(alias="raise")
    topic: RaiseTopic | None = None
    text: str | None = None
    payload: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _complete(self) -> Raise:
        if self.raise_ and (self.topic is None or self.text is None):
            raise ValueError("a raise needs topic and text")
        return self


Note = tuple[str, dict[str, Any]]


# --- the payload in words ---------------------------------------------------------------------


def _penalty(penalty: Mapping[str, Any] | None) -> str:
    if penalty is None:
        return "no penalty"
    who = BENEFICIARIES.get(str(penalty["beneficiary"]), str(penalty["beneficiary"]))
    return f"{penalty['kind']} {_bundle(penalty['items'])}, paid to {who}"


def _rule(view: View, rule: Mapping[str, Any] | None) -> str:
    if rule is None:
        return "no rule the engine checks"
    words = law_words.terms(rule, partial(law_words.office_name, view))
    if words is not None:  # a tax or a quota; a forbidding rule is told below
        return words
    scope = rule.get("scope")
    where = ""
    if scope is not None and "building_type" in scope:
        where = f", at a {scope['building_type']}"
    elif scope is not None and "building_tag" in scope:
        where = f", at buildings tagged {scope['building_tag']}"
    elif scope is not None and scope.get("not_may_use"):
        where = ", at stores the person may not use"
    return f"forbids the act '{rule['action']}'{where}"


def _draft(view: View, law: Mapping[str, Any]) -> list[str]:
    return [
        f"Text: {law['text']}",
        f"Mode: {PENALTY_MODES.get(str(law['mode']), law['mode'])}",
        f"Penalty: {_penalty(law.get('penalty'))}",
        f"Rule: {_rule(view, law.get('rule'))}",
    ]


def _law_text(view: View, law_id: str) -> str:
    law = view.state.laws.get(law_id)
    return f"{law_id}: {law.text}" if law is not None else law_id


def _every(days: Any) -> str:
    return "every day" if days == 1 else f"every {days} days"


def _source(source: Any) -> str:
    return "the village store" if source in (None, VILLAGE) else f"the store {source}"


def _pay(pay: Mapping[str, Any] | None) -> str:
    if pay is None:
        return "none"
    return (
        f"{pay['qty']} {pay['item']} {_every(pay['every_days'])}, from {_source(pay.get('source'))}"
    )


def _term(days: Any) -> str:
    return "no end" if days is None else f"{days} days"


def _permission(permission: Mapping[str, Any]) -> str:
    kind = permission["kind"]
    if kind == "detain":
        return f"detain up to {float(permission['max_hours']):g} h"
    if kind == "spend_communal":
        return (
            f"spend up to {permission['limit']} {permission['item']} "
            f"{_every(permission['every_days'])} from the village store"
        )
    return str(kind)


def _permissions(permissions: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(_permission(p) for p in permissions) or "nothing beyond any villager"


def _stores(stores: Sequence[str]) -> str:
    return ", ".join(stores) or "none"


OFFICE_WORDS: dict[str, Callable[[Any], str]] = {
    "name": str,
    "duties": str,
    "seats": str,
    "pay": _pay,
    "term_days": _term,
    "permissions": _permissions,
    "stores": _stores,
}


def _office_name(view: View, office_id: str) -> str:
    office = view.state.offices.get(office_id)
    return f"{office_id} {office.name}" if office is not None else office_id


def _who(view: View, vid: Any) -> str:
    return f"{_name(view, str(vid))} ({vid})"


def _office(view: View, payload: Mapping[str, Any]) -> list[str]:
    op = payload["op"]
    if op == "create":
        office = payload["office"]
        return [
            f"Proposal: create the office {office['name']}.",
            f"Duties: {office['duties']}",
            f"Seats: {office.get('seats', 1)}",
            f"Pay: {_pay(office.get('pay'))}",
            f"Term: {_term(office.get('term_days'))}",
            f"May: {_permissions(office.get('permissions', []))}",
            f"Keeps the stores: {_stores(office.get('stores', []))}",
        ]
    name = _office_name(view, str(payload["office_id"]))
    if op == "abolish":
        return [f"Proposal: abolish the office {name}"]
    changes = payload["change"]
    lines = [f"Proposal: change the office {name}"]
    for key in sorted(changes):
        lines.append(f"- {key} becomes: {OFFICE_WORDS.get(key, str)(changes[key])}")
    return lines


def _election(view: View, payload: Mapping[str, Any]) -> list[str]:
    office = _office_name(view, str(payload["office_id"]))
    if "remove" in payload:
        return [f"Proposal: remove {_who(view, payload['remove'])} from the office {office}"]
    replaces = payload["replaces"]
    instead = "" if replaces is None else f", in place of {_who(view, replaces)}"
    return [f"Election: {_who(view, payload['assign'])} to the office {office}{instead}"]


def _project(payload: Mapping[str, Any]) -> list[str]:
    if "goal" in payload:
        return [f"Proposal: the village goal becomes: {payload['goal']}"]
    return [f"Proposal: the village builds a {payload['build']} near the town hall"]


def _contract(view: View, payload: Mapping[str, Any]) -> list[str]:
    party = str(payload["party"])
    every = _every(payload["period_days"])
    duration, notice = payload["duration_days"], payload["notice_days"]
    return [
        f"Proposal: a contract between {_who(view, party)} and the village",
        f"{_name(view, party)} gives: {_bundle(payload['party_gives'])} {every}",
        f"The village gives: {_bundle(payload['village_gives'])} {every}",
        f"Lasts: {'until ended' if duration is None else f'{duration} days'}",
        "Ending it: " + ("at any time" if notice is None else f"{notice} days' notice"),
        f"Paid automatically: {'yes' if payload['auto_pay'] else 'no'}",
    ]


def _sanction(view: View, payload: Mapping[str, Any]) -> list[str]:
    accused = payload["accused"]
    did = ACTS.get(str(payload["act"]), "wronged")
    victim = payload["victim"]
    lines = [f"A trial: {_name(view, accused)} is accused of this."]
    if payload["act"] == "broke_law":
        lines.append(f"Accused of: breaking the law {_law_text(view, str(payload['law_id']))}")
    else:
        lines.append(f"Accused of: having {did} {_name(view, victim) if victim else 'someone'}")
    lines.append(f"Proposed penalty: {_penalty(payload['penalty'])}")
    return lines


def _law(view: View, payload: Mapping[str, Any]) -> list[str]:
    op = payload["op"]
    if op == "enact":
        return ["Proposal: a new law.", *_draft(view, payload["law"])]
    law_id = str(payload["law_id"])
    if op == "repeal":
        return [f"Proposal: repeal the law {_law_text(view, law_id)}"]
    changes = payload["change"]
    lines = [f"Proposal: change the law {_law_text(view, law_id)}"]
    for key in sorted(changes):
        value = changes[key]
        words = _rule(view, value) if key == "rule" else {"penalty": _penalty}.get(key, str)(value)
        lines.append(f"- {key} becomes: {words}")
    return lines


def proposal(view: View, item: AgendaItem) -> list[str]:
    """What agenda `item` asks the meeting to decide, in plain words, for every topic."""
    payload = item.payload
    if item.topic == "proposal":
        return [f"Proposal: the village resolves: {item.text}"]
    if item.topic == SANCTION:
        return _sanction(view, payload)
    if item.topic == "office":
        return _office(view, payload)
    if item.topic == "election":
        return _election(view, payload)
    if item.topic == "project":
        return _project(payload)
    if item.topic == "contract":
        return _contract(view, payload)
    return _law(view, payload)


def _heading(view: View, item: AgendaItem) -> str:
    """ "- topic-1 (proposal, proposed by Ana)": an item as a list entry."""
    return f"- {item.id} ({item.topic}, proposed by {_name(view, item.proposer)})"


# --- the runner -------------------------------------------------------------------------------


@dataclass
class _Held:
    """One item being heard: its meeting, the speeches given so far, and at an assembly the
    village report and the results of the items before."""

    meeting: Meeting
    item: AgendaItem
    report: str | None = None
    earlier: tuple[str, ...] = ()
    speeches: list[tuple[str, str]] = field(default_factory=list)

    def key(self) -> str:
        """The seed key of the item: the meeting's id, and at an assembly the item's too."""
        return f"{self.meeting.id}/{self.item.id}" if self.meeting.assembly else self.meeting.id


class Meetings:
    """Runs a meeting's speeches and votes, and an assembly's raises, through the gateway
    (REQ-SOC-005, REQ-SOC-024)."""

    def __init__(self, complete: Complete, config: AgentConfig, seed: int, social: Social) -> None:
        self.complete = complete
        self.config = config
        self.seed = seed
        self.social = social
        self.speech_template = load_template(config.meeting_speech_template, ("system", "user"))
        self.vote_template = load_template(config.meeting_vote_template, ("system", "user"))
        self.raise_template = load_template(config.assembly_raise_template, ("system", "user"))
        self._events: list[Note] = []

    def take_events(self) -> list[Note]:
        out, self._events = self._events, []
        return out

    def run(self, view: View, meeting: Meeting, attendees: Sequence[str]) -> HoldMeeting:
        """The `HoldMeeting` for `meeting` with `attendees` present (at least the quorum). An
        ad-hoc meeting is held by its caller: speeches in order, then one vote from each
        attendee. An assembly is held by the first attendee by id: the topics raised, then
        each agenda item's speeches and votes."""
        if meeting.assembly:
            return self._assembly(view, meeting, sorted(attendees))
        held = _Held(meeting, meeting.agenda[0])
        for vid in self._speakers(view, held, attendees, view.ctx.config.max_meeting_speeches):
            self._speak(view, held, vid)
        votes = self._votes(view, held, attendees)
        return HoldMeeting(meeting.caller, meeting.id, tuple(held.speeches), tuple(votes))

    def _assembly(self, view: View, meeting: Meeting, present: list[str]) -> HoldMeeting:
        ctx, state = view.ctx, view.state
        names = {vid: v.name for vid, v in state.villagers.items()}
        report = report_text(assembly.report(ctx, state), names)
        raised = self.raise_topics(view, meeting, present, report)
        agenda, _ = assembly.agenda(ctx, state, meeting.id, state.meetings.queue, raised, present)
        room = ctx.config.assembly_max_speeches_total
        earlier: list[str] = []
        hearings: list[Hearing] = []
        for item in agenda:
            held = _Held(meeting, item, report, tuple(earlier))
            cap = min(ctx.config.max_meeting_speeches, room)
            for vid in self._speakers(view, held, present, cap):
                self._speak(view, held, vid)
            room -= sum(1 for _, text in held.speeches if text.strip())
            votes = self._votes(view, held, present)
            hearings.append(Hearing(item.id, tuple(held.speeches), tuple(votes)))
            yes = sum(1 for _, v in votes if v == "yes")
            no = sum(1 for _, v in votes if v == "no")
            passed = "passed" if yes > len(present) - yes else "did not pass"
            earlier.append(
                f"{_heading(view, item)}: {passed}, {yes} yes, {no} no, "
                f"{len(present) - yes - no} abstained"
            )
        return HoldMeeting(present[0], meeting.id, hearings=tuple(hearings), raised=tuple(raised))

    def raise_topics(
        self, view: View, meeting: Meeting, attendees: Sequence[str], report: str
    ) -> list[Raised]:
        """Ask the `attendees` of assembly `meeting` with no queued topic, one at a time in
        seeded order, whether they raise a topic from the floor, while the agenda has room.
        A raise that core would not hear (its topic, payload or text) is no raise, and is
        logged as `invalid_turn`. The valid raises, in order."""
        ctx, state = view.ctx, view.state
        queued = {item.proposer for item in state.meetings.queue}
        asked = [vid for vid in sorted(attendees) if vid not in queued]
        asked.sort(key=lambda vid: seed_for(self.seed, f"{meeting.id}/{vid}/raise", view.tick))
        raised: list[Raised] = []
        for vid in asked:
            agenda, _ = assembly.agenda(
                ctx, state, meeting.id, state.meetings.queue, raised, attendees
            )
            if len(agenda) >= ctx.config.assembly_max_topics:
                break
            request = self._raise_request(view, meeting, vid, report, agenda)
            (result,) = self.complete([request])
            value, error = self._value(result)
            if value is None:
                self._invalid(meeting, vid, ASSEMBLY_RAISE, error)
                continue
            answer = cast(Raise, value)
            if not answer.raise_:
                continue
            one = Raised(
                vid, str(answer.topic), _one_line(str(answer.text)), dict(answer.payload or {})
            )
            problem = assembly.raised_problem(ctx, state, one)
            if problem is not None:
                self._invalid(meeting, vid, ASSEMBLY_RAISE, problem)
                continue
            raised.append(one)
        return raised

    def _raise_request(
        self,
        view: View,
        meeting: Meeting,
        vid: str,
        report: str,
        agenda: Sequence[AgendaItem],
    ) -> Request:
        villager = view.state.villagers[vid]
        assert villager.model is not None  # only attendees with a model are asked
        config = view.ctx.config
        template = self.raise_template
        system = template.system.substitute(
            name=villager.name,
            max_topics=config.assembly_max_topics,
            max_text=config.proposal_text_max_chars,
            max_term=config.max_office_term_days,
            rule_actions=", ".join(RULE_ACTIONS),
        )
        on_agenda = tuple(f"{_heading(view, item)}: {item.text}" for item in agenda)
        parts = [
            *self._person(view, vid),
            Section("The village report", (report,), ALWAYS),
            Section("On the agenda so far", on_agenda or ("nothing yet",), ALWAYS),
        ]
        seed = seed_for(self.seed, f"{meeting.id}/{vid}/{ASSEMBLY_RAISE}", view.tick)
        return self._ask(view, vid, ASSEMBLY_RAISE, template, system, parts, seed, Raise)

    def _speakers(self, view: View, held: _Held, attendees: Sequence[str], cap: int) -> list[str]:
        """The proposer (an ad-hoc meeting's caller), then in a trial the accused, then the
        rest in seeded order, at most `cap`."""
        present = sorted(attendees)
        first = [held.item.proposer]
        if held.item.topic == SANCTION:
            first.append(str(held.item.payload["accused"]))
        order = [vid for vid in dict.fromkeys(first) if vid in present]
        rest = [vid for vid in present if vid not in order]
        rest.sort(key=lambda vid: seed_for(self.seed, f"{held.key()}/{vid}/order", view.tick))
        return [*order, *rest][:cap]

    def _person(self, view: View, villager_id: str) -> list[Section]:
        villager = view.state.villagers[villager_id]
        known = tuple(_law_line(view, law) for law in view.known_laws(villager))
        goals = self.social.goals.get(villager_id, ())
        return [
            _you(view, villager),
            _traits(view, villager),
            _needs(view, villager),
            *([_goals(goals)] if goals else []),
            Section("Laws you know", known, LAWS),
        ]

    def _sections(self, view: View, held: _Held, villager_id: str, legacy: bool) -> list[Section]:
        meeting, item = held.meeting, held.item
        said = tuple(f"- {_name(view, who)}: {text}" for who, text in held.speeches)
        if legacy:  # the frozen v1 prompt of an ad-hoc meeting
            return [
                *self._person(view, villager_id),
                Section(
                    "The meeting",
                    (
                        f"Topic: {item.topic}",
                        f"Called by {_name(view, meeting.caller)} ({meeting.caller}): "
                        f"{_one_line(item.text)}",
                    ),
                    ALWAYS,
                ),
                Section("What is proposed", tuple(proposal(view, item)), ALWAYS),
                Section("Said so far at the meeting", said or ("nothing yet",), SAID, True),
            ]
        if meeting.assembly:
            about = Section("The meeting", ("The village assembly.",), ALWAYS)
        else:
            caller = f"Called by {_name(view, meeting.caller)} ({meeting.caller})."
            about = Section("The meeting", (caller,), ALWAYS)
        heading = (
            f"Item {item.id} ({item.topic}), proposed by {_who(view, item.proposer)}: "
            f"{_one_line(item.text)}"
        )
        return [
            *self._person(view, villager_id),
            about,
            *([Section("The village report", (held.report,), ALWAYS)] if held.report else []),
            *([Section("Earlier items", held.earlier, ALWAYS)] if held.earlier else []),
            Section("The item being heard", (heading, *proposal(view, item)), ALWAYS),
            Section("Said so far on this item", said or ("nothing yet",), SAID, True),
        ]

    def _request(self, view: View, held: _Held, vid: str, kind: str, template: Template) -> Request:
        villager = view.state.villagers[vid]
        assert villager.model is not None  # only attendees with a model are asked
        body = ASSEMBLY_BODY if held.meeting.assembly else MEETING_BODY
        system = template.system.substitute(
            name=villager.name, max_say=self.config.meeting_speech_max_chars, gathering=body
        )
        legacy = template.version in LEGACY and not held.meeting.assembly
        parts = self._sections(view, held, vid, legacy)
        seed = seed_for(self.seed, f"{held.key()}/{vid}/{kind}", view.tick)
        output = Speech if kind == MEETING_SPEECH else Vote
        return self._ask(view, vid, kind, template, system, parts, seed, output)

    def _ask(
        self,
        view: View,
        vid: str,
        kind: str,
        template: Template,
        system: str,
        parts: Sequence[Section],
        seed: int,
        output: type[BaseModel],
    ) -> Request:
        villager = view.state.villagers[vid]
        assert villager.model is not None
        frame = template.user.substitute(sections="")
        sections = fit(
            parts,
            self.config.prompt_budget_tokens,
            self.config.chars_per_token,
            len(system) + 1 + len(frame),
        )
        user = template.user.substitute(sections=render(sections))
        return Request(
            kind,
            vid,
            view.tick,
            villager.model,
            (Message("system", system), Message("user", user)),
            seed % SEED_SPACE,
            output=output,
            template=template.version,
        )

    def _speak(self, view: View, held: _Held, vid: str) -> None:
        request = self._request(view, held, vid, MEETING_SPEECH, self.speech_template)
        (result,) = self.complete([request])
        value, error = self._value(result)
        if value is None:
            self._invalid(held.meeting, vid, MEETING_SPEECH, error)
            return
        text = _one_line(cast(Speech, value).say)[: self.config.meeting_speech_max_chars]
        held.speeches.append((vid, text))

    def _votes(self, view: View, held: _Held, attendees: Sequence[str]) -> list[tuple[str, str]]:
        voters = sorted(attendees)
        requests = [
            self._request(view, held, vid, MEETING_VOTE, self.vote_template) for vid in voters
        ]
        cast_votes = []
        for vid, result in zip(voters, self.complete(requests) if requests else [], strict=True):
            value, error = self._value(result)
            if value is None:
                self._invalid(held.meeting, vid, MEETING_VOTE, error)
                cast_votes.append((vid, ABSTAIN))
            else:
                cast_votes.append((vid, cast(Vote, value).vote))
        return cast_votes

    @staticmethod
    def _value(result: Result) -> tuple[BaseModel | None, str]:
        if result.backend_error is not None:
            return None, f"backend: {result.backend_error}"
        if result.error is not None:
            return None, result.error
        if result.value is None:
            return None, NO_OUTPUT
        return result.value, ""

    def _invalid(self, meeting: Meeting, vid: str, call: str, error: str) -> None:
        data = {"meeting": meeting.id, "villager": vid, "call": call, "error": error}
        self._events.append((INVALID_TURN, data))
