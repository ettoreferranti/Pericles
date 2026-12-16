"""The decision router: which of a villager's decisions go to the LLM and which to the scorer
(REQ-AGT-014; spec M3e §1, "who decides")."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pericles.agents.config import RouterConfig
from pericles.agents.intents import Intent
from pericles.core.events import Event

LLM = "llm"
SCORER = "scorer"
NO_RELIEF = "no relief"  # why: a pressing need has no relief the scorer may choose
# Event payload fields (schema labels, not tunables) that name a villager an act reaches: a
# single id, or `parties`, a list of ids.
AFFECTED_FIELDS = (
    "target",
    "victim",
    "about",
    "to",
    "villager",
    "receiver",
    "party",
    "listener",
)
PARTIES_FIELD = "parties"
CONTRACT_FIELD = "contract"  # contract_made nests the contract, with its parties
# Fields naming who performs the act: whoever they name is not involved by it.
ACTING_FIELDS = ("actor", "giver", "by", "holder")


@dataclass(frozen=True)
class Route:
    by: str  # "llm" | "scorer"
    why: str


def _named(data: Any, vid: str) -> bool:
    """Whether the payload `data` (an event's, or a nested contract's) names `vid` as affected."""
    if any(data.get(name) == vid for name in AFFECTED_FIELDS):
        return True
    parties = data.get(PARTIES_FIELD)
    return isinstance(parties, (list, tuple)) and vid in parties


def _acts(data: Any, vid: str) -> bool:
    return any(data.get(name) == vid for name in ACTING_FIELDS)


def involving(events: Sequence[Event], vid: str, kinds: Sequence[str]) -> bool:
    """Whether an event of one of `kinds` names `vid` as affected, and not as the one acting."""
    for event in events:
        if event.kind not in kinds:
            continue
        data = event.data
        contract = data.get(CONTRACT_FIELD)
        nested = contract if isinstance(contract, dict) else {}
        if _acts(data, vid) or _acts(nested, vid):
            continue
        if _named(data, vid) or _named(nested, vid):
            return True
    return False


def route(
    fired: tuple[str, ...],
    involved: bool,
    periodic_due: bool,
    scorer_choice: Intent | None,
    unrelieved: Sequence[str],
    config: RouterConfig,
) -> Route:
    """Who decides this moment: the first row of the precedence table that holds.
    `unrelieved` names the pressing needs with no relief the scorer may choose: the LLM
    decides, though the scorer would choose something else (REQ-AGT-014 AC1), and the reason
    names them ("no relief: eat")."""
    for name in fired:
        if name in config.llm_triggers:
            return Route(LLM, f"trigger:{name}")
    if involved:
        return Route(LLM, "involved")
    if periodic_due:
        return Route(LLM, "periodic")
    if unrelieved:
        return Route(LLM, f"{NO_RELIEF}: {', '.join(unrelieved)}")
    if scorer_choice is None:
        return Route(LLM, "nothing to do")
    return Route(SCORER, "self")
