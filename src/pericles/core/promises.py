"""The promise ledger (REQ-SOC-002); Task 3 of M3a fills it in."""

from __future__ import annotations

from pericles.core.intents import Bundle
from pericles.core.state import WorldState


def credit(state: WorldState, giver: str, receiver: str, items: Bundle) -> None:
    """Count `items` given by `giver` to `receiver` towards their open promises.

    A no-op until the ledger exists.
    """
