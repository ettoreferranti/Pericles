"""The step planner's civic recipes: proposals put to a meeting or the assembly, and the
powers of an office (REQ-AGT-013; M3e spec §3).

A proposal is one step: `call_meeting` at the nearest town hall (then the lowest id) where
the engine would take the call now (`meeting_call`), or `propose_topic` for the next
assembly. Its payload is core's topic format, assembled from the intention's flat fields
(`core.meetings.payload_problem`); what no field names comes from the `intent_*` settings or
core's defaults. A payload core would refuse is unexpandable, with the reason in plain words.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from pericles.agents.expand_job import Job, Recipe, Unexpandable, notice, public_text
from pericles.agents.intents_civic import TOPIC_OF, VENUE_ACTIONS, WHERE
from pericles.agents.meeting_call import hall_to_call
from pericles.agents.plan import Plan, Step
from pericles.core.laws import HOOKS, MODES, Law, law_problem, state_problem
from pericles.core.penalties import BROKE_LAW

NO_HALL = "there is no town hall"
_, TAX_HOOK, QUOTA_HOOK = HOOKS


def _venue(job: Job, kind: str, text: str, payload: dict[str, Any]) -> Plan | Unexpandable:
    """Put `payload` with `text` where the intention says: the assembly or a meeting."""
    if not text.strip():
        return Unexpandable("say in text what you propose")
    meeting, assembly = VENUE_ACTIONS
    topic = TOPIC_OF[kind]
    if job.value("where") == WHERE[1]:
        return job.plan(Step(action=assembly, topic=topic, text=text, payload=payload))
    halls = job.catalog.targets[meeting]
    if not halls:
        return Unexpandable(job.catalog.unavailable.get(meeting, NO_HALL))
    hall = hall_to_call(job.view, job.villager, halls)
    if isinstance(hall, Unexpandable):
        return hall
    return job.plan(Step(action=meeting, target=hall, topic=topic, text=text, payload=payload))


def _penalty(job: Job, kind: str | None, item: str | None) -> dict[str, Any] | Unexpandable | None:
    """The penalty of a law or sanction: None for none; unexpandable without an item."""
    if kind is None:
        return None
    if item is None:
        return Unexpandable(f"a {kind} needs an item to pay it in")
    beneficiary = job.value("beneficiary")
    return {"kind": kind, "items": {item: job.number("penalty_qty")}, "beneficiary": beneficiary}


def _resolution(job: Job) -> Plan | Unexpandable:
    return _venue(job, "propose_resolution", job.value("text"), {})


def _law(job: Job) -> Plan | Unexpandable:
    penalty = _penalty(job, job.chosen("penalty"), job.chosen("penalty_item"))
    if isinstance(penalty, Unexpandable):
        return penalty
    forbid = job.chosen("forbid")
    rule = None if forbid is None else {"hook": HOOKS[0], "action": forbid, "scope": None}
    text = job.value("text")
    law = {"text": text, "mode": job.value("mode"), "penalty": penalty, "rule": rule}
    return _venue(job, "propose_law", text, {"op": "enact", "law": law})


def _drafted(
    job: Job, kind: str, mode: str, penalty: dict[str, Any] | None, rule: dict[str, Any]
) -> Plan | Unexpandable:
    """A tax or quota law to enact, once core would accept the draft: its own reason if not."""
    text = job.value("text")
    law = {"text": text, "mode": mode, "penalty": penalty, "rule": rule}
    if text.strip():  # an empty text is `_venue`'s to name
        draft = Law.from_dict({**law, "author": "villagers"})
        ctx, state = job.view.ctx, job.view.state
        problem = law_problem(ctx, draft) or state_problem(ctx, state, draft)
        if problem is not None:
            return Unexpandable(problem)
    return _venue(job, kind, text, {"op": "enact", "law": law})


def _tax(job: Job) -> Plan | Unexpandable:
    """A tax on what villagers gather or craft; it is by_villagers and has no penalty."""
    rule = {
        "hook": TAX_HOOK,
        "action": job.value("source"),
        "item": job.chosen("item"),
        "pct": job.number("pct"),
        "beneficiary": job.value("beneficiary"),
        "office": job.chosen("office"),
        "scope": None,
    }
    return _drafted(job, "propose_tax", MODES[0], None, rule)


def _quota(job: Job) -> Plan | Unexpandable:
    """A daily limit on what each villager takes of an item, at one kind of store or any."""
    penalty = _penalty(job, job.chosen("penalty"), job.chosen("penalty_item"))
    if isinstance(penalty, Unexpandable):
        return penalty
    store = job.chosen("store")
    rule = {
        "hook": QUOTA_HOOK,
        "action": "take",
        "item": job.value("item"),
        "per_day": job.number("per_day"),
        "scope": None if store is None else {"building_type": store},
    }
    return _drafted(job, "propose_quota", job.value("mode"), penalty, rule)


def _amend(job: Job) -> Plan | Unexpandable:
    text, law = job.value("text"), job.value("law")
    payload = {"op": "amend", "law_id": law, "change": {"text": text}}
    return _venue(job, "amend_law", text, payload)


def _repeal(job: Job) -> Plan | Unexpandable:
    law = job.value("law")
    return _venue(
        job,
        "repeal_law",
        notice(job, f"repeal {law}", job.view.ctx.config.law_text_max_chars),
        {"op": "repeal", "law_id": law},
    )


def _permission(job: Job, kind: str) -> dict[str, Any] | Unexpandable:
    """One permission of a proposed office, its limits from the settings."""
    config = job.config
    if kind == "detain":
        return {"kind": kind, "max_hours": config.intent_office_detain_hours}
    if kind == "spend_communal":
        item = job.chosen("spend_item")
        if item is None:
            return Unexpandable("a spend_communal power needs an item to spend")
        return {
            "kind": kind,
            "item": item,
            "limit": config.intent_office_spend_limit,
            "every_days": config.intent_office_spend_every_days,
        }
    return {"kind": kind}


def _office(job: Job) -> Plan | Unexpandable:
    name = job.value("name")
    draft: dict[str, Any] = {
        "name": name,
        "duties": job.value("duties"),
        "seats": job.number("seats"),
    }
    pay_item = job.chosen("pay_item")
    if pay_item is not None:  # no pay item: an unpaid office, pay_qty and pay_every_days unused
        pay_days = job.number("pay_every_days")
        draft["pay"] = {"item": pay_item, "qty": job.number("pay_qty"), "every_days": pay_days}
    permissions = []
    for kind in dict.fromkeys(job.value("permissions")):  # each power once, in the given order
        permission = _permission(job, kind)
        if isinstance(permission, Unexpandable):
            return permission
        permissions.append(permission)
    draft["permissions"] = permissions
    text = notice(job, f"create the office {name}")
    return _venue(job, "propose_office", text, {"op": "create", "office": draft})


def _elect(job: Job) -> Plan | Unexpandable:
    office_id, person, replaces = job.value("office"), job.value("person"), job.chosen("replaces")
    office = job.view.state.offices.get(office_id)
    if office is None:
        return Unexpandable(f"{office_id} is not an office now")
    holders = office.holder_ids()
    if replaces is not None and replaces not in holders:
        return Unexpandable(f"{replaces} does not hold {office_id}")
    if replaces is None and person not in holders and len(holders) >= office.seats:
        return Unexpandable(f"{office_id} is full: name a holder to replace")
    payload = {"office_id": office_id, "assign": person, "replaces": replaces}
    return _venue(job, "elect", notice(job, f"elect {job.name(person)} to {office_id}"), payload)


def _project(job: Job) -> Plan | Unexpandable:
    return _venue(job, "propose_project", job.value("text"), {"build": job.value("building")})


def _sanction(job: Job) -> Plan | Unexpandable:
    person, act, law = job.value("person"), job.value("act"), job.chosen("law")
    if act == BROKE_LAW and law is None:
        return Unexpandable("a sanction for a broken law needs the law")
    penalty = _penalty(job, job.value("penalty"), job.value("penalty_item"))
    payload = {
        "accused": person,
        "act": act,
        "victim": job.chosen("victim"),
        "law_id": law if act == BROKE_LAW else None,
        "penalty": penalty,
    }
    return _venue(job, "propose_sanction", notice(job, f"sanction {job.name(person)}"), payload)


def _bundle(job: Job, item_field: str, qty_field: str) -> dict[str, int]:
    item = job.chosen(item_field)
    return {} if item is None else {item: job.number(qty_field)}


def _contract(job: Job) -> Plan | Unexpandable:
    """A contract between the proposer and the village; its length, notice and payment come
    from the `intent_contract_*` settings."""
    gives, gets = _bundle(job, "give_item", "give_qty"), _bundle(job, "get_item", "get_qty")
    if not gives and not gets:
        return Unexpandable("a contract needs something given or received")
    if set(gives) & set(gets):
        return Unexpandable("a contract cannot give and receive the same item")
    period, config = job.number("every_days"), job.config
    longest = job.view.ctx.config.max_contract_duration_days
    duration = config.intent_contract_duration_days
    if duration is not None and not period <= duration <= longest:
        return Unexpandable(f"a contract lasts from {period} to {longest} days")
    me = job.villager.id
    payload = {
        "party": me,
        "party_gives": gives,
        "village_gives": gets,
        "period_days": period,
        "duration_days": duration,
        "notice_days": config.intent_contract_notice_days,
        "auto_pay": config.intent_contract_auto_pay,
    }
    return _venue(job, "propose_contract", notice(job, f"a contract with {job.name(me)}"), payload)


def _reason(job: Job) -> str | None:
    """The reason an office power states: the intention's, if it gave one, as others hear it."""
    return public_text(job, job.intent.reason.strip()) or None


def _power(action: str, job: Job) -> Plan | Unexpandable:
    """An office power over a villager (or, for spend_communal, a villager or site)."""
    target = job.value("target" if action == "spend_communal" else "person")
    return job.plan(Step(action=action, target=target, text=_reason(job)))


def _item_power(action: str, job: Job) -> Plan | Unexpandable:
    """An office power with an item and a quantity."""
    found = _power(action, job)
    if isinstance(found, Unexpandable):
        return found
    step = found.steps[0].model_copy(update={"item": job.value("item"), "qty": job.number("qty")})
    return job.plan(step)


def _detain(job: Job) -> Plan | Unexpandable:
    step = Step(
        action="detain",
        target=job.value("person"),
        place=job.value("place"),
        hours=float(job.value("hours")),
        text=_reason(job),
    )
    return job.plan(step)


def _attend(job: Job) -> Plan | Unexpandable:
    return job.plan(Step(action="attend", target=job.value("meeting")))


def _resign(job: Job) -> Plan | Unexpandable:
    return job.plan(Step(action="resign", office=job.value("office")))


def _terminate(job: Job) -> Plan | Unexpandable:
    step = Step(action="terminate_contract", contract=job.value("contract"), text=_reason(job))
    return job.plan(step)


CIVIC_RECIPES: Mapping[str, Recipe] = {
    "attend": _attend,
    "propose_resolution": _resolution,
    "propose_law": _law,
    "propose_tax": _tax,
    "propose_quota": _quota,
    "amend_law": _amend,
    "repeal_law": _repeal,
    "propose_office": _office,
    "elect": _elect,
    "propose_project": _project,
    "propose_sanction": _sanction,
    "propose_contract": _contract,
    "fine": partial(_item_power, "fine"),
    "confiscate": partial(_item_power, "confiscate"),
    "detain": _detain,
    "release": partial(_power, "release"),
    "spend_communal": partial(_item_power, "spend_communal"),
    "resign": _resign,
    "terminate_contract": _terminate,
}
