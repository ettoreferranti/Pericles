"""The civic intentions: meetings, the assembly, offices and contracts (REQ-AGT-013).

Every field is flat: an enum, a list of enum values or short text. The step planner (Task 5)
builds core's topic payload from them, so each value that payload needs is a field here. The
venue (`where`) is a meeting called at a town hall or the topic queued for the next assembly.
Option texts state what an act is, never whether it is allowed (REQ-AGT-010).
"""

from __future__ import annotations

from pericles.agents.config import AgentConfig
from pericles.agents.intents_base import (
    NONE_VALUE,
    Field,
    count_values,
    enum_field,
    hour_values,
)
from pericles.agents.plan import CLAIM_ACTS, Catalog
from pericles.core.config import EngineConfig
from pericles.core.laws import (
    AUTHORS,
    BENEFICIARIES,
    MODES,
    PENALTY_KINDS,
    RULE_ACTIONS,
    TAX_BENEFICIARIES,
    TAX_SOURCES,
)
from pericles.core.offices import PERMISSION_KINDS

WHERE = ("meeting", "assembly")  # call a meeting at a town hall, or queue a topic for the assembly
CIVIC_KINDS: tuple[str, ...] = (
    "attend",
    "propose_resolution",
    "propose_law",
    "propose_tax",
    "propose_quota",
    "amend_law",
    "repeal_law",
    "propose_office",
    "elect",
    "propose_project",
    "propose_sanction",
    "propose_contract",
    "fine",
    "confiscate",
    "detain",
    "release",
    "spend_communal",
    "resign",
    "terminate_contract",
)
CIVIC_TEXT = {
    "attend": "walk to a meeting you are invited to and take part",
    "propose_resolution": "put a resolution to a meeting or to the next assembly",
    "propose_law": "put a new law to a meeting or to the next assembly",
    "propose_tax": "put a law to a meeting or to the next assembly that takes a share of what "
    "villagers gather or craft for the village or an office",
    "propose_quota": "put a law to a meeting or to the next assembly that limits how much of an "
    "item each villager takes from a store each day",
    "amend_law": "put a change to a law you know to a meeting or to the next assembly",
    "repeal_law": "put the end of a law you know to a meeting or to the next assembly",
    "propose_office": "put a new office, with its duties, seats and pay, to a meeting or to "
    "the next assembly",
    "elect": "put a villager for an office to a meeting or to the next assembly",
    "propose_project": "put a building for the village to build to a meeting or to the next "
    "assembly",
    "propose_sanction": "put a penalty for a villager's act to a meeting or to the next assembly",
    "propose_contract": "put a contract between you and the village to a meeting or to the "
    "next assembly",
    "fine": "fine a villager, using an office that gives you that power",
    "confiscate": "take items from a villager, using an office that gives you that power",
    "detain": "hold a villager in a building for some hours, using an office that gives you "
    "that power",
    "release": "let a detained villager go, using an office that gives you that power",
    "spend_communal": "spend items from the village store, using an office that gives you "
    "that power",
    "resign": "give up an office you hold",
    "terminate_contract": "give notice to end a contract you are party to",
}
# the topic a kind puts to a meeting; core's `TOPICS` are all covered
TOPIC_OF = {
    "propose_resolution": "proposal",
    "propose_law": "law",
    "propose_tax": "law",
    "propose_quota": "law",
    "amend_law": "law",
    "repeal_law": "law",
    "propose_office": "office",
    "elect": "election",
    "propose_project": "project",
    "propose_sanction": "sanction",
    "propose_contract": "contract",
}
# A kind of a venue is possible while either venue is: its reason is the first one's.
VENUE_ACTIONS = ("call_meeting", "propose_topic")
# The plan actions a civic kind expands to (see `intents.ACTIONS_OF`); the rest use their name.
CIVIC_ACTIONS = {kind: VENUE_ACTIONS for kind in TOPIC_OF}
# a villagers' law is never made for the authority (`core.laws`)
LAW_MODES = tuple(m for m in MODES if m != MODES[-1])  # the last, block, needs a rule
BENEFICIARY_VALUES = tuple(b for b in BENEFICIARIES if b != AUTHORS[-1])


def topic_missing(kind: str, catalog: Catalog) -> bool:
    """Whether the catalog's template has no topic for `kind` (a plan.v6 prompt has two)."""
    topic = TOPIC_OF.get(kind)
    return topic is not None and topic not in catalog.topics()


def venues(catalog: Catalog) -> tuple[str, ...]:
    """The venues that exist now: a town hall to call a meeting at, an assembly to queue for."""
    meeting, assembly = VENUE_ACTIONS
    found = []
    if catalog.targets.get(meeting) and meeting not in catalog.unavailable:
        found.append(WHERE[0])
    if catalog.offered(assembly) and assembly not in catalog.unavailable:
        found.append(WHERE[1])
    return tuple(found)


def _plus_none(values: tuple[str, ...]) -> tuple[str, ...]:
    return (*values, NONE_VALUE)


def civic_fields(
    kind: str, catalog: Catalog, config: AgentConfig, core: EngineConfig
) -> tuple[Field, ...]:
    """The fields of civic `kind`, each with its valid values (see `intents._fields_of`). Text
    and period limits are core's (`core`), so a proposal the menu allows passes core's check."""
    t = catalog.targets
    qty = count_values(config.intent_give_max_qty)
    pay_days = count_values(config.intent_office_pay_max_days)
    period_days = count_values(core.max_contract_period_days)
    where = enum_field("where", venues(catalog))
    person = enum_field("person", catalog.villagers)
    law = enum_field("law", catalog.laws)
    items = enum_field("item", catalog.items)
    resolution = Field("text", None, core.proposal_text_max_chars)
    law_text = Field("text", None, core.law_text_max_chars)
    # an office tax is possible only while an office is in force
    tax_beneficiaries = TAX_BENEFICIARIES if catalog.offices else TAX_BENEFICIARIES[:1]
    acts = tuple(a for a in CLAIM_ACTS if a != "broke_law" or catalog.laws)
    by_kind: dict[str, tuple[Field, ...]] = {
        "attend": (enum_field("meeting", t["attend"]),),
        "propose_resolution": (where, resolution),
        "propose_law": (
            where,
            law_text,
            enum_field("forbid", _plus_none(RULE_ACTIONS)),
            enum_field("mode", LAW_MODES),
            enum_field("penalty", _plus_none(PENALTY_KINDS)),
            enum_field("penalty_item", _plus_none(catalog.items)),
            enum_field("penalty_qty", qty),
            enum_field("beneficiary", BENEFICIARY_VALUES),
        ),
        "propose_tax": (
            where,
            law_text,
            enum_field("source", TAX_SOURCES),
            enum_field("item", _plus_none(catalog.items)),
            enum_field("pct", tuple(str(p) for p in config.intent_tax_pcts)),
            enum_field("beneficiary", tax_beneficiaries),
            enum_field("office", (*catalog.offices, NONE_VALUE)),
        ),
        "propose_quota": (
            where,
            law_text,
            items,
            enum_field("per_day", tuple(str(n) for n in config.intent_quota_per_day)),
            enum_field("store", _plus_none(catalog.store_kinds)),
            enum_field("mode", LAW_MODES),
            enum_field("penalty", _plus_none(PENALTY_KINDS)),
            enum_field("penalty_item", _plus_none(catalog.items)),
            enum_field("penalty_qty", qty),
            enum_field("beneficiary", BENEFICIARY_VALUES),
        ),
        "amend_law": (where, law, law_text),
        "repeal_law": (where, law),
        "propose_office": (
            where,
            Field("name", None, core.office_name_max_chars),
            Field("duties", None, core.office_duties_max_chars),
            enum_field("seats", count_values(config.intent_office_max_seats)),
            enum_field("pay_item", _plus_none(catalog.items)),
            enum_field("pay_qty", qty),
            enum_field("pay_every_days", pay_days),
            enum_field("permissions", PERMISSION_KINDS, many=True),
            enum_field("spend_item", _plus_none(catalog.items)),  # for spend_communal
        ),
        "elect": (
            where,
            enum_field("office", catalog.offices),
            enum_field("person", catalog.candidates),
            enum_field("replaces", _plus_none(catalog.holders)),
        ),
        "propose_project": (where, enum_field("building", t["build"]), resolution),
        "propose_sanction": (
            where,
            person,
            enum_field("act", acts),
            enum_field("victim", _plus_none(catalog.victims)),
            enum_field("law", _plus_none(catalog.laws)),
            enum_field("penalty", PENALTY_KINDS),
            enum_field("penalty_item", catalog.items),
            enum_field("penalty_qty", qty),
            enum_field("beneficiary", BENEFICIARY_VALUES),
        ),
        "propose_contract": (
            where,
            enum_field("give_item", _plus_none(catalog.items)),
            enum_field("give_qty", qty),
            enum_field("get_item", _plus_none(catalog.items)),
            enum_field("get_qty", qty),
            enum_field("every_days", period_days),
        ),
        "fine": (enum_field("person", t["fine"]), items, enum_field("qty", qty)),
        "confiscate": (enum_field("person", t["confiscate"]), items, enum_field("qty", qty)),
        "detain": (
            enum_field("person", t["detain"]),
            enum_field("place", catalog.places),
            enum_field("hours", hour_values(config)),
        ),
        "release": (enum_field("person", t["release"]),),
        "spend_communal": (
            enum_field("target", t["spend_communal"]),
            items,
            enum_field("qty", qty),
        ),
        "resign": (enum_field("office", catalog.seats),),
        "terminate_contract": (enum_field("contract", catalog.contracts),),
    }
    return by_kind[kind]
