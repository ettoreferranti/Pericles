"""Plan prompts from versioned templates, within a token budget (REQ-AGT-002/010; ADR-0018)."""

from __future__ import annotations

import math
import string
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from importlib.resources import files
from pathlib import Path

from pericles.agents import law_words
from pericles.agents.config import MINUTES_PER_HOUR, RELIEFS, day_and_year
from pericles.agents.memories import MemoryItem
from pericles.agents.opinions import Opinion
from pericles.agents.plan import Catalog, Plan, uses_institutions, uses_law_vocabulary
from pericles.agents.social import ASSEMBLY_REPORT_TEXT, Post
from pericles.agents.view import View
from pericles.core.buildings import COMMUNAL, Building, remaining_cost
from pericles.core.contracts import Contract
from pericles.core.laws import RULE_ACTIONS, Law
from pericles.core.lifecycle import age_days
from pericles.core.offices import VILLAGE, Office, Pay, Permission
from pericles.core.state import Villager
from pericles.core.watch import FOLLOW, GUARD, KEEP_WATCH
from pericles.llm.types import Message

PROMPTS = Path(str(files("pericles.agents").joinpath("prompts")))
PARTS = ("system", "user", "retry")
ALWAYS = 99  # a rank: sections at this rank are never trimmed
# Ranks, first trimmed to last (ADR-0019 §9).
RECIPES, NEARBY, MEMORIES, OPINIONS, STORES, FAMILY, BELONGINGS = 1, 2, 3, 4, 5, 6, 7
LAWS = BELONGINGS + 1
KIN_STATE, MEETINGS = LAWS + 1, LAWS + 2  # plan.v6 sections: trimmed after the rest, in this order
# plan.v7 sections, trimmed after those, in this order: the report (also among the memories), the
# offices known, the goals, one's contracts and seats, and the assembly line last.
REPORT, OFFICES, VILLAGE_GOALS, CONTRACTS, OWN_OFFICE, ASSEMBLY = range(MEETINGS + 1, MEETINGS + 7)
# The dialogue prompt's own ranks, first trimmed to last: teachables, memories (3), said lines.
TEACHABLE, SAID = 1, 4
# How a memory that was not witnessed is marked, by its source.
MARKED = {"hearsay": " (heard)", "reflection": " (your thought)", "notice": " (public notice)"}
HEARD_FROM = "heard from"
# What relieves a need, by its relief; eating works only from `act_at["eat"]` (the executor).
RELIEVED_BY = {
    "eat": "eat relieves it, once it is {act_at:.0f} or more",
    "sleep": "only sleep relieves it",
    "shelter": "being at home relieves it",
}


NO_RETRY = string.Template("")  # the retry part of a template whose calls are not retried


class TemplateError(ValueError):
    """A prompt template version is missing or incomplete."""


@dataclass(frozen=True)
class Template:
    version: str
    system: string.Template
    user: string.Template
    retry: string.Template = NO_RETRY


def template_paths(version: str, parts: Sequence[str] = PARTS) -> list[Path]:
    return [PROMPTS / f"{version}.{part}.txt" for part in parts]


def load_template(version: str, parts: Sequence[str] = PARTS) -> Template:
    """The template's `parts` (a subset of `PARTS`, with system and user) from its files."""
    paths = template_paths(version, parts)
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        raise TemplateError(
            f"prompt template {version!r}: missing {', '.join(missing)} in {PROMPTS}"
        )
    loaded = {
        part: string.Template(p.read_text(encoding="utf-8"))
        for part, p in zip(parts, paths, strict=True)
    }
    return Template(version, **loaded)


@dataclass(frozen=True)
class Recall:
    """What a villager brings to mind: goals, memories in score order, opinions by id."""

    goals: tuple[str, ...] = ()
    memories: tuple[MemoryItem, ...] = ()
    opinions: tuple[tuple[str, str, Opinion], ...] = ()  # (id, name, opinion)


@dataclass(frozen=True)
class Situation:
    triggers: tuple[str, ...]
    plan: Plan | None
    index: int
    failure: str | None
    recall: Recall = Recall()


@dataclass(frozen=True)
class Section:
    title: str
    lines: tuple[str, ...]
    rank: int
    trim_front: bool = False  # trimmed from the first line, not the last


def estimate_tokens(text: str, chars_per_token: float) -> int:
    return math.ceil(len(text) / chars_per_token)


def render(parts: Sequence[Section]) -> str:
    return "\n\n".join(f"## {s.title}\n" + "\n".join(s.lines) for s in parts)


def _shown(parts: Sequence[Section]) -> list[Section]:
    return [s for s in parts if s.lines or s.rank >= ALWAYS]


def fit(
    parts: Sequence[Section], budget_tokens: int, chars_per_token: float, fixed_chars: int
) -> list[Section]:
    """Drop last lines (first, for `trim_front`) of the lowest-ranked trimmable section
    until the prompt fits."""
    current = list(parts)
    while math.ceil((fixed_chars + len(render(_shown(current)))) / chars_per_token) > budget_tokens:
        trimmable = [i for i, s in enumerate(current) if s.rank < ALWAYS and s.lines]
        if not trimmable:
            break
        i = min(trimmable, key=lambda j: (current[j].rank, j))
        lines = current[i].lines
        current[i] = replace(current[i], lines=lines[1:] if current[i].trim_front else lines[:-1])
    return _shown(current)


def _bundle(bundle: Mapping[str, int]) -> str:
    return ", ".join(f"{qty} {item}" for item, qty in sorted(bundle.items())) or "nothing"


def _you(view: View, villager: Villager) -> Section:
    calendar = view.ctx.config.calendar
    if not villager.adult:
        age = "a child"
    elif age_days(view.ctx, view.state, villager) >= view.ctx.config.old_age_days:
        age = "an elder"
    else:
        age = "an adult"
    sex = villager.sex or "of no stated sex"
    when = calendar.time_of(view.state.tick)
    day, year = day_and_year(calendar, view.state.tick)
    hour = when.minute_of_day // MINUTES_PER_HOUR
    return Section(
        "You",
        (
            f"You are {villager.name} ({villager.id}), {sex}, {age}.",
            f"It is {when.season}, day {day} of year {year}, hour {hour}.",
        ),
        ALWAYS,
    )


def _traits(view: View, villager: Villager) -> Section:
    traits = view.ctx.registry.traits
    lines = tuple(f"- {t}: {traits[t].description}" for t in villager.traits)
    return Section("Traits", lines or ("- none",), ALWAYS)


def _urgent(view: View, relief: str, level: float) -> bool:
    return level >= view.config.urgent_at[relief]


def _needs(view: View, villager: Villager) -> Section:
    needs = view.ctx.registry.needs
    lines = []
    for need, level in sorted(villager.needs.items()):
        relief = needs[need].relief
        line = f"- {need}: {level:.0f}/100"
        if relief in RELIEFS:
            line += " (urgent)" if _urgent(view, relief, level) else ""
            line += "; " + RELIEVED_BY[relief].format(act_at=view.config.act_at[relief])
        lines.append(line)
    if villager.damage > 0:
        lines.append(f"- injury: {villager.damage:.0f}")
    return Section("Needs", tuple(lines), ALWAYS)


def _plan(situation: Situation) -> Section:
    plan = situation.plan
    if plan is None:
        lines = ["- none yet"]
    else:
        lines = [f"Goal: {plan.goal}"]
        for n, step in enumerate(plan.steps):
            mark = "✓" if n < situation.index else "→" if n == situation.index else " "
            target = f" {step.target}" if step.target else ""
            target += f" {step.item}" if step.item else ""
            target += f' "{step.text}"' if step.text else ""
            qty = f" x{step.qty}" if step.qty else ""
            lines.append(f"{mark} {n + 1}. {step.action}{target}{qty}")
    if situation.failure:
        lines.append(f"Last step failed: {situation.failure}")
    lines.append(f"Deciding now because: {', '.join(situation.triggers)}")
    return Section("Your plan", tuple(lines), ALWAYS)


def _goals(goals: Sequence[str]) -> Section:
    return Section("Your goals", tuple(f"- {g}" for g in goals), ALWAYS)


def _days_ago(days: int) -> str:
    if days == 0:
        return "today"
    return "yesterday" if days == 1 else f"{days} days ago"


def _mark(view: View, item: MemoryItem) -> str:
    """ " (heard from Bram, who heard from Elin)" for hearsay with a chain; else its source mark."""
    if item.source != "hearsay" or not item.chain:
        return MARKED.get(item.source, "")
    first, *rest = (_name(view, vid) for vid in item.chain)
    through = "".join(f", who {HEARD_FROM} {name}" for name in rest)
    return f" ({HEARD_FROM} {first}{through})"


def _memories(
    view: View, memories: Sequence[MemoryItem], title: str = "What you remember"
) -> Section:
    calendar = view.ctx.config.calendar
    today = calendar.time_of(view.state.tick).day
    lines = []
    for item in memories:
        when = calendar.time_of(item.tick)
        hour = when.minute_of_day // MINUTES_PER_HOUR
        mark = _mark(view, item)
        lines.append(f"- {_days_ago(today - when.day)}, hour {hour}: {item.text}{mark}")
    return Section(title, tuple(lines), MEMORIES)


def _opinions(opinions: Sequence[tuple[str, str, Opinion]]) -> Section:
    lines = []
    for vid, name, opinion in opinions:
        note = f"; {opinion.note}" if opinion.note else ""
        lines.append(f"- {name} ({vid}): trust {opinion.trust:+.1f}{note}")
    return Section("What you think of others", tuple(lines), OPINIONS)


def involved(view: View, villager: Villager, plan: Plan | None, radius: int) -> frozenset[str]:
    """The living villagers in perception, the family, those the plan names, and those named in
    the board section the villager sees (poster and accused)."""
    villagers = view.state.villagers
    found = {vid for vid, other in villagers.items() if villager.pos.manhattan(other.pos) <= radius}
    found.update(p for p in (villager.partner, *villager.parents) if p is not None)
    found.update(vid for vid, other in villagers.items() if villager.id in other.parents)
    if plan is not None:
        found.update(s.target for s in plan.steps if s.target is not None)
    for post in view.board_for(villager):
        found.add(post.actor)
        if post.about is not None:
            found.add(post.about)
    return frozenset(vid for vid in found if vid in villagers and vid != villager.id)


def query_text(situation: Situation, names: Sequence[str]) -> str:
    """What recall is asked about: the plan's goal, the triggers, the involved villagers."""
    parts = [situation.plan.goal] if situation.plan is not None else []
    parts.append(", ".join(situation.triggers))
    if names:
        parts.append(", ".join(names))
    return ". ".join(parts)


def _belongings(view: View, villager: Villager) -> Section:
    totals = villager.inventory.totals()
    carrying = ", ".join(f"{qty} {item}" for item, qty in sorted(totals.items()) if qty > 0)
    home = view.home(villager)
    lines = [
        f"Carrying: {carrying or 'nothing'}",
        f"Home: {home.kind} {home.id}" if home else "Home: none",
    ]
    lines += [
        f"Owns: {b.kind} {b.id}"
        for _, b in sorted(view.state.buildings.items())
        if villager.id in b.ownership.owners
    ]
    return Section("Belongings", tuple(lines), BELONGINGS)


def _status(view: View, member: Villager) -> str:
    needs = view.ctx.registry.needs
    urgent = sorted(
        {
            relief
            for need, level in member.needs.items()
            if (relief := needs[need].relief) in RELIEFS and _urgent(view, relief, level)
        }
    )
    status = " and ".join(f"needs {r} urgently" for r in urgent) or "fine"
    return status + (", injured" if member.damage > 0 else "")


def _family(view: View, villager: Villager) -> Section:
    state = view.state
    radius = view.config.perception_radius
    relatives: list[tuple[str, Villager]] = []
    if villager.partner in state.villagers:
        relatives.append(("partner", state.villagers[villager.partner]))
    relatives += [
        ("child", c)
        for c in sorted(state.villagers.values(), key=lambda v: v.id)
        if villager.id in c.parents
    ]
    relatives += [("parent", state.villagers[p]) for p in villager.parents if p in state.villagers]
    lines = []
    for relation, member in relatives:
        known = villager.pos.manhattan(member.pos) <= radius or (
            villager.home is not None and member.home == villager.home
        )
        status = _status(view, member) if known else "not in sight"
        lines.append(f"- {relation} {member.name} ({member.id}): {status}")
    for proposer in sorted(state.proposals):
        proposal = state.proposals[proposer]
        if proposal.target == villager.id and state.tick < proposal.expires_tick:
            other = state.villagers.get(proposer)
            if other is not None:
                lines.append(f"- {other.name} ({other.id}) has asked you to be partners")
    return Section("Family", tuple(lines) or ("- none",), FAMILY)


def _nearby(view: View, villager: Villager) -> Section:
    state, registry = view.state, view.ctx.registry
    radius = view.config.perception_radius
    entries: list[tuple[int, str]] = []
    for other in state.villagers.values():
        d = villager.pos.manhattan(other.pos)
        if other.id != villager.id and d <= radius:
            if other.watch is not None:
                doing = _watching(view, other)
            elif other.activity is not None:
                doing = other.activity.ident
            else:
                doing = "walking" if other.path else "idle"
            entries.append((d, f"{other.name} ({other.id}), {d} steps away, {doing}"))
    for b in state.buildings.values():
        d = villager.pos.manhattan(b.origin)
        if d > radius:
            continue
        if b.complete:
            built = "complete"
        else:
            missing = remaining_cost(b, registry)
            built = f"site needing {_bundle(missing)}" if missing else "site ready to build"
        owned = (
            "" if b.ownership.kind == COMMUNAL else f", owned by {', '.join(b.ownership.owners)}"
        )
        entries.append((d, f"{b.kind} {b.id}, {d} steps away, {built}{owned}"))
    by_kind: dict[str, list[int]] = {}
    for node in state.nodes.values():
        d = villager.pos.manhattan(node.pos)
        if node.stock > 0 and d <= radius:
            by_kind.setdefault(node.kind, []).append(d)
    for kind, distances in by_kind.items():
        text = (
            f"{kind}: {len(distances)} within {radius} steps, nearest {min(distances)} steps away"
        )
        entries.append((min(distances), text))
    return Section("Nearby", tuple(f"- {text}" for _, text in sorted(entries)), NEARBY)


def _watching(view: View, watcher: Villager) -> str:
    """What a watcher is doing, as a plain fact: 'guarding Cora's house (b0)'."""
    watch = watcher.watch
    assert watch is not None
    if watch.mode == KEEP_WATCH:
        return "keeping watch"
    if watch.mode == FOLLOW:
        return f"following {_name(view, str(watch.target))} ({watch.target})"
    verb = "guarding" if watch.mode == GUARD else "patrolling around"
    building = view.state.buildings.get(str(watch.target))
    if building is None:
        return f"{verb} {watch.target}"
    if building.ownership.kind == COMMUNAL or not building.ownership.owners:
        return f"{verb} the {building.kind} {building.id}"
    owners = " and ".join(_name(view, o) for o in building.ownership.owners)
    return f"{verb} {owners}'s {building.kind} ({building.id})"


def _name(view: View, vid: str) -> str:
    other = view.state.villagers.get(vid)
    return other.name if other is not None else vid


def _watchers(view: View, villager: Villager) -> Section:
    lines = tuple(f"- {other.name} ({other.id})" for other in view.watchers(villager))
    return Section("Who could see you", lines, NEARBY)


def _charge(view: View, post: Post) -> str:
    """What a post accuses of, as plain words: ' accuses Dov of taking from Ada's house'."""
    victim = None if post.victim is None else _name(view, post.victim)
    if post.act == "took_from":
        what = f"taking from {victim}'s house" if victim else "taking something"
    elif post.act == "broke_law":
        what = "breaking a law"
    elif post.act == "broke_promise":
        what = f"breaking a promise to {victim}" if victim else "breaking a promise"
    else:
        what = f"wronging {victim}" if victim else "doing wrong"
    return f" accuses {_name(view, str(post.about))} of {what}"


def _board(view: View, villager: Villager, *, accusers: bool = False) -> Section:
    """The latest posts as plain facts: author, when, text; newest first. With `accusers`
    (plan.v6 and later) an accusation post says whom it accuses of what."""
    lines = []
    for post in view.board_for(villager):
        named = accusers and post.accusation and post.about is not None and post.act is not None
        if named:
            who = f"{_name(view, post.actor)}{_charge(view, post)}"
            lines.append(f"- {who}: {post.text} ({_when(view, post.tick)})")
        else:
            lines.append(f"- {_name(view, post.actor)} ({_when(view, post.tick)}): {post.text}")
    return Section("Town-square board", tuple(lines), NEARBY)


def names_accusations(version: str) -> bool:
    """Whether the plan template `version` (plan.vN) shows who accuses whom on the board, the
    laws, meetings and family state a villager knows: from plan.v6; plan.v5 and earlier keep
    their pinned prompts."""
    return uses_law_vocabulary(version)


def _when(view: View, tick: int) -> str:
    calendar = view.ctx.config.calendar
    days = calendar.time_of(tick).day - calendar.time_of(view.state.tick).day
    hour = calendar.time_of(tick).minute_of_day // MINUTES_PER_HOUR
    if days < 0:
        day = _days_ago(-days)
    elif days == 0:
        day = "today"
    else:
        day = "tomorrow" if days == 1 else f"in {days} days"
    return f"{day}, hour {hour}"


PENALTY_MODES = {
    "by_villagers": "decided by the villagers",
    "on_detection": "applied automatically when seen or reported",
    "certain": "always applied",
    "block": "the act is prevented",
}
AUTHORS = {"villagers": "the villagers", "authority": "the authority"}


def _law_line(view: View, law: Law) -> str:
    penalty = law.penalty
    rule = None if law.rule is None else law.rule.to_dict()
    words = law_words.terms(rule, partial(law_words.office_name, view))
    said = law.text if words is None else f"{law.text} ({words})"
    cost = (
        "no penalty"
        if penalty is None
        else f"penalty: {penalty.kind} {_bundle(dict(penalty.items))}"
    )
    return (
        f"- {law.id} (v{law.version}, by {AUTHORS[law.author]}): {said} "
        f"\u2014 {cost} ({PENALTY_MODES[law.mode]})"
    )


def _laws(view: View, villager: Villager) -> Section:
    lines = tuple(_law_line(view, law) for law in view.known_laws(villager))
    return Section("Laws you know", lines, LAWS)


def _meetings(view: View, villager: Villager) -> Section:
    lines = []
    for meeting in view.meetings_for(villager):
        if meeting.assembly:  # its agenda is drawn up only at the opening: no topic yet
            lines.append(
                f"- {meeting.id}: the village assembly (at the town hall {meeting.town_hall}; "
                f"{_when(view, meeting.at_tick)})"
            )
            continue
        lines.append(
            f"- {meeting.id}: {meeting.text} (called by {_name(view, meeting.caller)}; "
            f"topic {meeting.topic}; at the town hall {meeting.town_hall}; "
            f"{_when(view, meeting.at_tick)})"
        )
    return Section("Meetings you are invited to", tuple(lines), MEETINGS)


def _kin_state(view: View, villager: Villager) -> Section:
    lines = []
    for member in view.family_state(villager):
        needs = "; ".join(f"{need} {level:.0f}/100" for need, level in member.needs.items())
        health = f"health {member.health:.0f}/{view.ctx.config.max_health:.0f}"
        who = f"{member.villager.name} ({member.villager.id}), your {member.relation}"
        lines.append(f"- {who}: {'; '.join(filter(None, (needs, health)))}")
    return Section("Your family", tuple(lines), KIN_STATE)


def _promises(view: View, villager: Villager) -> Section:
    lines = []
    for promise in sorted(view.state.promises.values(), key=lambda p: (p.due_tick, p.id)):
        if villager.id not in (promise.promisor, promise.promisee):
            continue
        owed = _bundle(dict(promise.give))
        due = f"due {_when(view, promise.due_tick)}; delivered {_bundle(promise.delivered)}"
        if promise.promisor == villager.id:
            lines.append(f"- you promised {_name(view, promise.promisee)} {owed} {due}")
        else:
            lines.append(f"- {_name(view, promise.promisor)} promised you {owed} {due}")
    return Section("Your promises", tuple(lines), ALWAYS)


def _day(view: View, tick: int) -> int:
    """The day of the year of `tick`, as "You" numbers today."""
    return day_and_year(view.ctx.config.calendar, tick)[0]


def _on(view: View, tick: int) -> str:
    """'today', 'tomorrow' or 'day N' for a coming `tick`."""
    calendar = view.ctx.config.calendar
    days = calendar.time_of(tick).day - calendar.time_of(view.state.tick).day
    if days == 0:
        return "today"
    return "tomorrow" if days == 1 else f"day {_day(view, tick)}"


def _every(days: int) -> str:
    return "every day" if days == 1 else f"every {days} days"


def _items(bundle: Mapping[str, int]) -> str:
    """'2 berries and 1 wood', or 'nothing'."""
    return " and ".join(f"{qty} {item}" for item, qty in sorted(bundle.items())) or "nothing"


def _assembly(view: View, villager: Villager) -> Section:
    at_tick = view.next_assembly()
    if at_tick is None:
        return Section(
            "Village assembly", ("Next assembly: none; there is no town hall.",), ASSEMBLY
        )
    minute = view.ctx.config.calendar.time_of(at_tick).minute_of_day
    hour, minute = divmod(minute, MINUTES_PER_HOUR)
    line = f"Next assembly: {_on(view, at_tick)} {hour}:{minute:02d} at the town hall."
    item = view.queued_topic(villager)
    if item is not None:
        line += f" Your topic: {item.topic} \u2014 '{item.text}'"
    return Section("Village assembly", (line,), ASSEMBLY)


def _known_office(view: View, office: Office) -> str:
    holders = " and ".join(
        _name(view, seat.villager)
        + ("" if seat.term_end_tick is None else f" until day {_day(view, seat.term_end_tick)}")
        for seat in office.holders
    )
    seats = "1 seat" if office.seats == 1 else f"{office.seats} seats"
    return f"- {office.id} {office.name} (held by {holders or 'nobody'}; {seats}): {office.duties}"


def _offices(view: View, villager: Villager) -> Section:
    lines = tuple(_known_office(view, office) for office in view.known_offices(villager))
    return Section("Offices you know", lines, OFFICES)


def _permission(permission: Permission) -> str:
    if permission.kind == "detain":
        return f"detain up to {permission.max_hours:g} h"
    if permission.kind == "spend_communal":
        every = _every(int(permission.every_days or 1))
        return f"spend up to {permission.limit} {permission.item} {every} from the village store"
    return permission.kind


def _source(view: View, pay: Pay) -> str:
    if pay.source == VILLAGE:
        return "the village store"
    building = view.state.buildings.get(pay.source)
    return pay.source if building is None else f"{_store_name(view, building)} {building.id}"


def _own_office(view: View, villager: Villager) -> Section:
    lines = []
    for office, seat in view.own_seats(villager):
        end = seat.term_end_tick
        line = f"You hold {office.id} {office.name}"
        line += "." if end is None else f" until day {_day(view, end)}."
        line += f" Duties: {office.duties}"
        if office.permissions:
            line += f" You may: {', '.join(_permission(p) for p in office.permissions)}."
        pay = office.pay
        if pay is None:
            line += " Pay: none."
        else:
            line += (
                f" Pay: {pay.qty} {pay.item} {_every(pay.every_days)} from {_source(view, pay)}."
            )
        lines.append(line)
    return Section("Your office", tuple(lines), OWN_OFFICE)


def _party(view: View, party: str) -> str:
    return "the village" if party == VILLAGE else _name(view, party)


def _gave(contract: Contract, party: str) -> str:
    """What `party` delivered this period against what it owes: '1 of 2', or per item."""
    owed = contract.gives[party]
    done = contract.delivered.get(party, {})
    if len(owed) == 1:
        ((item, qty),) = owed.items()
        return f"{done.get(item, 0)} of {qty}"
    return " and ".join(f"{done.get(i, 0)} of {q} {i}" for i, q in sorted(owed.items()))


def _contract_line(view: View, villager: Villager, contract: Contract) -> str:
    me, other = villager.id, contract.other(villager.id)
    them = _party(view, other)
    end = contract.end_tick
    until = "" if end is None else f" until day {_day(view, end)}"
    terms = (
        f"you give {_items(contract.gives[me])}, {them} gives {_items(contract.gives[other])}, "
        f"{_every(contract.period_days)}{until}"
    )
    gave = [
        f"{who} gave {_gave(contract, party)}"
        for who, party in (("you", me), (them, other))
        if contract.gives[party]
    ]
    return f"- {contract.id} with {them}: {terms}; this period {', '.join(gave)}."


def _contracts(view: View, villager: Villager) -> Section:
    lines = tuple(_contract_line(view, villager, c) for c in view.contracts_of(villager))
    return Section("Your contracts", lines, CONTRACTS)


def village_sites(view: View) -> tuple[str, ...]:
    """The unfinished communal building sites, each with what it still needs: plain facts."""
    lines = []
    for b in view.sites():
        if b.ownership.kind != COMMUNAL:
            continue
        missing = remaining_cost(b, view.ctx.registry)
        built = f"site needing {_bundle(dict(missing))}" if missing else "site ready to build"
        lines.append(f"- {b.kind} {b.id}: {built}")
    return tuple(lines)


def _village_goals(view: View) -> Section:
    goals = tuple(f"- {g.id} (day {_day(view, g.tick)}): {g.text}" for g in view.goals())
    lines = goals + village_sites(view)
    return Section("Village goals", lines, VILLAGE_GOALS)


def _report(view: View, villager: Villager) -> Section:
    heard = view.last_report(villager)
    if heard is None:
        return Section("Last assembly report", (), REPORT)
    text = heard.text.removeprefix(ASSEMBLY_REPORT_TEXT)
    return Section(
        "Last assembly report",
        (f"Last assembly report (day {_day(view, heard.tick)}): {text}",),
        REPORT,
    )


def _institutions(view: View, villager: Villager) -> list[Section]:
    """plan.v7: the assembly line (only with the assembly on), then the offices known, one's
    seats, contracts, the village goals and the last report heard, each when it has lines."""
    found = [
        _offices(view, villager),
        _own_office(view, villager),
        _contracts(view, villager),
        _village_goals(view),
        _report(view, villager),
    ]
    line = [_assembly(view, villager)] if view.ctx.config.assembly_enabled else []
    return line + [s for s in found if s.lines]


def _stores(view: View, villager: Villager) -> Section:
    totals: dict[str, int] = {}
    for building in view.stores(villager):
        for item, qty in view.held(building).items():
            totals[item] = totals.get(item, 0) + qty
    lines = tuple(f"- {item}: {qty}" for item, qty in sorted(totals.items()) if qty > 0)
    return Section("Stores you may use", lines or ("- none you may use",), STORES)


def _store_name(view: View, building: Building) -> str:
    """A store by what it is: its owner's house, or the building kind when communal."""
    ownership = building.ownership
    if ownership.kind == COMMUNAL or not ownership.owners:
        return f"the {building.kind}"
    owners = " and ".join(_name(view, owner) for owner in ownership.owners)
    return f"{owners}'s {building.kind}"


def _sights(view: View, villager: Villager) -> Section:
    """Plain facts: each store within sight, its id (a target for take and eat) and contents."""
    lines = []
    for building, held in view.visible_stores(villager):
        contents = _bundle({item: qty for item, qty in sorted(held.items()) if qty > 0})
        lines.append(f"- {_store_name(view, building)}: {contents} ({building.id})")
    return Section("Stores you can see", tuple(lines), STORES)


def _knowledge(view: View, villager: Villager, catalog: Catalog) -> Section:
    registry, ctx, state = view.ctx.registry, view.ctx, view.state
    lines = [
        f"- {r.id}: {_bundle(r.inputs)} -> {_bundle(r.outputs)} at a {r.building}"
        for r in sorted(registry.recipes.values(), key=lambda r: r.id)
        if ctx.available(state, villager, r.id)
    ]
    lines += [
        f"- {b.id} costs {_bundle(b.cost)}"
        for b in sorted(registry.buildings.values(), key=lambda b: b.id)
        if ctx.available(state, villager, b.id)
    ]
    lines += [
        f"- {t} costs {_bundle(registry.technologies[t].cost)} at a "
        f"{registry.technologies[t].building}"
        for t in catalog.targets.get("research", ())
    ]
    return Section("Recipes and costs", tuple(lines), RECIPES)


def _actions(catalog: Catalog) -> Section:
    return Section("Actions you can use", tuple(catalog.lines()), ALWAYS)


def _known(view: View, villager: Villager) -> list[Section]:
    found = [_laws(view, villager), _meetings(view, villager), _kin_state(view, villager)]
    return [s for s in found if s.lines]


def sections(
    view: View,
    villager: Villager,
    situation: Situation,
    catalog: Catalog,
    *,
    accusers: bool = False,
    institutions: bool = False,
) -> list[Section]:
    """The prompt's sections; `accusers` (plan.v6 and later) adds who accuses whom on the board
    and the laws, meetings and family state the villager knows; `institutions` (plan.v7 and
    later) the assembly, offices, contracts, goals and the last report."""
    remembered = situation.recall
    goals = _goals(remembered.goals)
    promises = _promises(view, villager)
    board = _board(view, villager, accusers=accusers)
    return [
        _you(view, villager),
        _traits(view, villager),
        _needs(view, villager),
        *([goals] if goals.lines else []),  # never trimmed, but left out when there are none
        _plan(situation),
        _memories(view, remembered.memories),
        _opinions(remembered.opinions),
        _belongings(view, villager),
        _family(view, villager),
        _nearby(view, villager),
        _watchers(view, villager),
        *([promises] if promises.lines else []),  # never trimmed, but left out when there are none
        *([board] if board.lines else []),  # left out when the villager has no recent visit
        *(_known(view, villager) if accusers else []),
        *(_institutions(view, villager) if institutions else []),
        _stores(view, villager),
        _sights(view, villager),
        _knowledge(view, villager, catalog),
        _actions(catalog),
    ]


def plan_messages(
    view: View, villager: Villager, situation: Situation, catalog: Catalog, template: Template
) -> tuple[Message, Message]:
    config = view.config
    catalog = catalog.for_template(template.version)
    engine = view.ctx.config
    system = template.system.substitute(
        name=villager.name,
        max_steps=config.max_plan_steps,
        max_text=engine.proposal_text_max_chars,
        max_term=engine.max_office_term_days,
        rule_actions=", ".join(RULE_ACTIONS),
    )
    frame = template.user.substitute(sections="")
    fixed = len(system) + 1 + len(frame)  # the joining newline as estimate_tokens counts it
    version = template.version
    kept = fit(
        sections(
            view,
            villager,
            situation,
            catalog,
            accusers=names_accusations(version),
            institutions=uses_institutions(version),
        ),
        config.prompt_budget_tokens,
        config.chars_per_token,
        fixed,
    )
    user = template.user.substitute(sections=render(kept))
    return Message("system", system), Message("user", user)
