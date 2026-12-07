"""Meetings as the agents run them: speeches and votes from the LLM (REQ-SOC-005, REQ-SOC-006).

At a meeting's start tick the controller asks `Meetings.run` for a `HoldMeeting`. The caller
speaks first; in a trial the accused is offered the next turn; the other attendees follow in an
order fixed by the seed, up to `max_meeting_speeches`. Each speaker gets one call, with the topic,
the payload in plain words, the caller's text and the speeches so far. Every attendee then votes
in one batch of calls. Invalid output is no speech, or an abstention, and is logged as an
`invalid_turn` agent event. The prompts state facts and the choices; they never say what to do.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from pericles.agents.config import AgentConfig
from pericles.agents.dialogue import _one_line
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
from pericles.core.intents import HoldMeeting
from pericles.core.meetings import Meeting
from pericles.llm.types import Message, Request, Result

MEETING_SPEECH, MEETING_VOTE = "meeting_speech", "meeting_vote"  # call kinds
SPEECH_TEMPLATE, VOTE_TEMPLATE = "meeting_speech.v1", "meeting_vote.v1"
INVALID_TURN = "invalid_turn"
ABSTAIN = "abstain"
NO_OUTPUT = "no valid output"
SANCTION = "sanction"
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


Note = tuple[str, dict[str, Any]]


# --- the payload in words ---------------------------------------------------------------------


def _penalty(penalty: Mapping[str, Any] | None) -> str:
    if penalty is None:
        return "no penalty"
    who = BENEFICIARIES.get(str(penalty["beneficiary"]), str(penalty["beneficiary"]))
    return f"{penalty['kind']} {_bundle(penalty['items'])}, paid to {who}"


def _rule(rule: Mapping[str, Any] | None) -> str:
    if rule is None:
        return "no rule the engine checks"
    scope = rule.get("scope")
    where = ""
    if scope is not None and "building_type" in scope:
        where = f", at a {scope['building_type']}"
    elif scope is not None and "building_tag" in scope:
        where = f", at buildings tagged {scope['building_tag']}"
    elif scope is not None and scope.get("not_may_use"):
        where = ", at stores the person may not use"
    return f"forbids the act '{rule['action']}'{where}"


def _draft(law: Mapping[str, Any]) -> list[str]:
    return [
        f"Text: {law['text']}",
        f"Mode: {PENALTY_MODES.get(str(law['mode']), law['mode'])}",
        f"Penalty: {_penalty(law.get('penalty'))}",
        f"Rule: {_rule(law.get('rule'))}",
    ]


def _law_text(view: View, law_id: str) -> str:
    law = view.state.laws.get(law_id)
    return f"{law_id}: {law.text}" if law is not None else law_id


def proposal(view: View, meeting: Meeting) -> list[str]:
    """What the meeting is asked to decide, in plain words."""
    payload = meeting.payload
    if meeting.topic == SANCTION:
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
    op = payload["op"]
    if op == "enact":
        return ["Proposal: a new law.", *_draft(payload["law"])]
    law_id = str(payload["law_id"])
    if op == "repeal":
        return [f"Proposal: repeal the law {_law_text(view, law_id)}"]
    changes = payload["change"]
    lines = [f"Proposal: change the law {_law_text(view, law_id)}"]
    for key in sorted(changes):
        value = changes[key]
        words = {"penalty": _penalty, "rule": _rule}.get(key, str)(value)
        lines.append(f"- {key} becomes: {words}")
    return lines


# --- the runner -------------------------------------------------------------------------------


@dataclass
class _Held:
    """One meeting being run: the speeches given so far."""

    meeting: Meeting
    speeches: list[tuple[str, str]] = field(default_factory=list)


class Meetings:
    """Runs a meeting's speeches and votes through the gateway (REQ-SOC-005)."""

    def __init__(self, complete: Complete, config: AgentConfig, seed: int, social: Social) -> None:
        self.complete = complete
        self.config = config
        self.seed = seed
        self.social = social
        self.speech_template = load_template(SPEECH_TEMPLATE, ("system", "user"))
        self.vote_template = load_template(VOTE_TEMPLATE, ("system", "user"))
        self._events: list[Note] = []

    def take_events(self) -> list[Note]:
        out, self._events = self._events, []
        return out

    def run(self, view: View, meeting: Meeting, attendees: Sequence[str]) -> HoldMeeting:
        """The `HoldMeeting` for `meeting`, held by its caller: speeches in order, then one vote
        from each of `attendees`."""
        held = _Held(meeting)
        for vid in self._speakers(view, meeting, attendees):
            self._speak(view, held, vid)
        votes = self._votes(view, held, attendees)
        return HoldMeeting(meeting.caller, meeting.id, tuple(held.speeches), tuple(votes))

    def _speakers(self, view: View, meeting: Meeting, attendees: Sequence[str]) -> list[str]:
        """The caller, then in a trial the accused, then the rest in seeded order."""
        present = sorted(attendees)
        first = [meeting.caller]
        if meeting.topic == SANCTION:
            first.append(str(meeting.payload["accused"]))
        order = [vid for vid in dict.fromkeys(first) if vid in present]
        rest = [vid for vid in present if vid not in order]
        rest.sort(key=lambda vid: seed_for(self.seed, f"{meeting.id}/{vid}/order", view.tick))
        return [*order, *rest][: view.ctx.config.max_meeting_speeches]

    def _sections(self, view: View, held: _Held, villager_id: str) -> list[Section]:
        villager = view.state.villagers[villager_id]
        meeting = held.meeting
        said = tuple(f"- {_name(view, who)}: {text}" for who, text in held.speeches)
        known = tuple(_law_line(law) for law in view.known_laws(villager))
        goals = self.social.goals.get(villager_id, ())
        return [
            _you(view, villager),
            _traits(view, villager),
            _needs(view, villager),
            *([_goals(goals)] if goals else []),
            Section("Laws you know", known, LAWS),
            Section(
                "The meeting",
                (
                    f"Topic: {meeting.topic}",
                    f"Called by {_name(view, meeting.caller)} ({meeting.caller}): "
                    f"{_one_line(meeting.text)}",
                ),
                ALWAYS,
            ),
            Section("What is proposed", tuple(proposal(view, meeting)), ALWAYS),
            Section("Said so far at the meeting", said or ("nothing yet",), SAID, trim_front=True),
        ]

    def _request(self, view: View, held: _Held, vid: str, kind: str, template: Template) -> Request:
        villager = view.state.villagers[vid]
        assert villager.model is not None  # only attendees with a model are asked
        system = template.system.substitute(
            name=villager.name, max_say=self.config.meeting_speech_max_chars
        )
        frame = template.user.substitute(sections="")
        sections = fit(
            self._sections(view, held, vid),
            self.config.prompt_budget_tokens,
            self.config.chars_per_token,
            len(system) + 1 + len(frame),
        )
        user = template.user.substitute(sections=render(sections))
        seed = seed_for(self.seed, f"{held.meeting.id}/{vid}/{kind}", view.tick) % SEED_SPACE
        return Request(
            kind,
            vid,
            view.tick,
            villager.model,
            (Message("system", system), Message("user", user)),
            seed,
            output=Speech if kind == MEETING_SPEECH else Vote,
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
