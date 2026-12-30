"""The intention vocabulary as analysis reads it (REQ-EXP-006, REQ-EXP-009).

Analysis reads only the event schema and never imports `pericles.agents`, so the kinds are
mirrored here; `tests/pericles/test_metrics_m3e.py` pins them to the agents' own sets.
"""

from __future__ import annotations

from collections.abc import Mapping

LLM = "llm"  # `decided_by` of an `intent_chosen` the model picked (the scorer's is "scorer")
INTENT_MODE = "intent"  # the `mode` of an intent-mode `mind_fallback`
SELF_INTENTS = frozenset(
    {"eat", "sleep", "shelter", "go_home", "work", "build_my_house", "store", "carry_on"}
)
# What each kind of intention is, as a verb phrase: "<Name> decided to <words>".
KIND_WORDS: Mapping[str, str] = {
    "eat": "eat",
    "sleep": "sleep",
    "shelter": "take shelter",
    "go_home": "go home",
    "work": "work",
    "build_my_house": "build a house",
    "work_on_project": "work on the village project",
    "store": "store goods",
    "carry_on": "carry on",
    "talk": "talk to someone",
    "give": "give something away",
    "court": "court someone",
    "take": "take something",
    "inspect": "inspect a store",
    "guard": "guard a place",
    "patrol": "patrol the village",
    "follow": "follow someone",
    "keep_watch": "keep watch",
    "intervene": "step in",
    "post": "post a notice",
    "accuse": "accuse someone",
    "attend": "attend a meeting",
    "propose_resolution": "propose a resolution",
    "propose_law": "propose a law",
    "propose_tax": "propose a tax",
    "propose_quota": "propose a quota",
    "amend_law": "amend a law",
    "repeal_law": "repeal a law",
    "propose_office": "propose an office",
    "elect": "elect an officeholder",
    "propose_project": "propose a project",
    "propose_sanction": "propose a sanction",
    "propose_contract": "propose a contract",
    "fine": "fine someone",
    "confiscate": "confiscate goods",
    "detain": "detain someone",
    "release": "release someone",
    "spend_communal": "spend communal goods",
    "resign": "resign an office",
    "terminate_contract": "end a contract",
}
INTENT_KINDS = tuple(KIND_WORDS)
