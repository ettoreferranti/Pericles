"""What every step-planner recipe shares: the job in hand and the plain failure (REQ-AGT-013)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pericles.agents.config import HOURS_PER_DAY, MINUTES_PER_HOUR, AgentConfig
from pericles.agents.intents_base import NONE_VALUE, Intent
from pericles.agents.plan import Catalog, Plan, Step
from pericles.agents.view import View
from pericles.core.state import Villager


@dataclass(frozen=True)
class Unexpandable:
    """Why an intention cannot be turned into steps now, in plain words."""

    reason: str


class Missing(Exception):
    """An intention lacks the field a recipe needs (its name is the only argument)."""


@dataclass(frozen=True)
class Job:
    """One intention to expand, with the world and catalog it is expanded in."""

    view: View
    villager: Villager
    intent: Intent
    catalog: Catalog
    config: AgentConfig

    def value(self, name: str) -> Any:
        """The intention's field `name`; `Missing` if it has none."""
        found = self.intent.fields.get(name)
        if found is None:
            raise Missing(name)
        return found

    def chosen(self, name: str) -> str | None:
        """The field `name`, or None where it names nothing (`NONE_VALUE`)."""
        found = self.value(name)
        return None if found == NONE_VALUE else str(found)

    def number(self, name: str) -> int:
        return int(self.value(name))

    def name(self, villager: str) -> str:
        """A villager's display name, or the id of one no longer living."""
        found = self.view.state.villagers.get(villager)
        return villager if found is None else found.name

    def plan(self, *steps: Step) -> Plan:
        return Plan(goal=self.intent.kind, steps=steps, reason=self.intent.reason)


Recipe = Callable[[Job], Plan | Unexpandable]


def at_night(view: View, config: AgentConfig) -> bool:
    """Whether the hour of day is from `scorer.night_from` on and before `scorer.night_to`
    (the night may cross midnight)."""
    hour = view.ctx.config.calendar.time_of(view.tick).minute_of_day // MINUTES_PER_HOUR
    start, end = config.scorer.night_from, config.scorer.night_to
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def night_hours_left(view: View, config: AgentConfig) -> int:
    """The whole hours, rounded up, from now to the end of the night (`scorer.night_to`)."""
    minute = view.ctx.config.calendar.time_of(view.tick).minute_of_day
    end = config.scorer.night_to * MINUTES_PER_HOUR
    left = (end - minute) % (HOURS_PER_DAY * MINUTES_PER_HOUR)
    return math.ceil(left / MINUTES_PER_HOUR)


def public_text(job: Job, text: str, limit: int | None = None) -> str:
    """`text` as others hear or read it: at most `limit` characters, by default core's
    proposal text limit (the one core sets for a meeting's words)."""
    return text[: job.view.ctx.config.proposal_text_max_chars if limit is None else limit]


def notice(job: Job, fallback: str, limit: int | None = None) -> str:
    """The words to pin up or put to a meeting: the villager's own reason, else `fallback`;
    at most `limit` characters (see `public_text`)."""
    return public_text(job, job.intent.reason.strip() or fallback, limit)
