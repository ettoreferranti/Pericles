"""Story lines of intentions (M3e) (REQ-EXP-009, ADR-0022)."""

from __future__ import annotations

from pericles.analysis.chronicle.common import _Ctx, _text, _who
from pericles.analysis.intent_vocab import KIND_WORDS, LLM
from pericles.core.events import Event


def intention(ctx: _Ctx, event: Event) -> tuple[str, tuple[str, ...], str, tuple[str, ...]] | None:
    """An LLM intention as a line of its own; a scorer's is routine (None: the caller counts
    it), and a failed one reads as what the villager could not do."""
    data = event.data
    actor, kind = _text(data, "actor"), _text(data, "kind")
    words, reason = KIND_WORDS.get(kind, kind.replace("_", " ")), _text(data, "reason")
    if event.kind == "intent_failed":
        return "trouble", _who(actor), f"{ctx.name(actor)} could not {words}: {reason}", ()
    if _text(data, "decided_by") != LLM:
        return None
    details = tuple(f"{key}: {data[key]}" for key in ("why",) if data.get(key))
    return "mind", _who(actor), f'{ctx.name(actor)} decided to {words}: "{reason}"', details
