"""The step planner: an intention becomes today's plan (REQ-AGT-013; M3e spec §3).

Each kind has a recipe, a fixed list of the executor's actions (`RECIPES`). A recipe re-checks
its preconditions against the world now and, when one fails, says why in plain words
(`Unexpandable`). A plan it gives passes `check_plan` and core's payload check, so the
executor never meets a mechanical error of the planner's making. Where a field leaves a
choice (a store, a town hall), the nearest wins, then the lowest id.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from functools import partial

from pericles.agents import rules
from pericles.agents.config import HOURS_PER_DAY, RELIEFS, AgentConfig
from pericles.agents.expand_civic import CIVIC_RECIPES
from pericles.agents.expand_job import (
    Job,
    Missing,
    Unexpandable,
    at_night,
    night_hours_left,
    notice,
)
from pericles.agents.intents_base import CARRY_ON, Intent
from pericles.agents.plan import Catalog, Plan, Step, check_plan
from pericles.agents.view import View
from pericles.core.buildings import COMMUNAL, Building, remaining_cost
from pericles.core.inventory import capacity_for, fits
from pericles.core.life import MINUTES_PER_HOUR
from pericles.core.penalties import BROKE_LAW
from pericles.core.state import Villager

__all__ = ["RECIPES", "Unexpandable", "expand", "house_need", "project_sites", "still_possible"]

NO_FOOD = "no food you may use within reach"
RESTED = "you are rested"
SLEEP = RELIEFS[1]  # the relief sleep gives
# what store says when the executor would store nothing: it keeps a day's food, tools and
# what sites need (`rules.surplus`)
NOTHING_TO_STORE = (
    "you carry nothing to store; food for the day, tools and what sites need are kept"
)
# what an accusation says, when the villager gave no reason to pin up
CLAIM_WORDS = {
    "took_from": "took what was not theirs",
    "broke_promise": "broke a promise",
    BROKE_LAW: "broke a law",
    "other": "did wrong",
}


def _fetch(
    job: Job, needs: Mapping[str, int], *, whole: bool, partial: bool = False
) -> list[Step] | Unexpandable:
    """The steps that bring what `needs` lacks into the villager's hands: taken from the
    stores the villager may use when they hold enough, else gathered from a source in reach
    (as the executor gathers). With `whole`, all of it or nothing; else as much as fits and can
    be gathered (a build delivers what is carried and goes on later), unexpandable only when
    it would bring nothing and none of it is in hand. With `partial`, a store that holds some
    but not all of an item gives what it holds, and an item that can be neither taken nor
    gathered is left out like one that cannot be gathered now."""
    view, villager = job.view, job.villager
    registry, limit = view.ctx.registry, view.ctx.config.carry_limit
    steps: list[Step] = []
    skipped: str | None = None  # why the first item left out cannot be gathered
    added = 0.0  # the weight the steps so far will add
    for item, qty in sorted(needs.items()):
        missing = qty - villager.inventory.count(item)
        amount = min(missing, capacity_for(registry, villager.inventory, item, limit, -added))
        if amount < missing and whole:
            return Unexpandable(f"no room to carry {missing} {item}")
        if amount <= 0:
            continue
        stocked = sum(view.held(b).get(item, 0) for b in view.stores(villager))
        if stocked >= amount:
            steps.append(Step(action="take", target=item, qty=amount))
        else:
            took = partial and stocked > 0  # the stores give what they hold, the rest is gathered
            if took:
                steps.append(Step(action="take", target=item, qty=stocked))
                added += registry.items[item].weight * stocked
                amount -= stocked
            if item in job.catalog.targets["gather"]:
                problem = _gather_problem(job, item)
                if problem is not None and whole:
                    return Unexpandable(problem)
                if problem is not None:  # a build delivers what it can; this item waits
                    skipped = skipped or problem
                    continue
                steps.append(Step(action="gather", target=item, qty=amount))
            elif partial:
                if not took:
                    skipped = skipped or f"no {item} to take or gather"
                continue
            else:
                return Unexpandable(f"no {item} to take or gather")
        added += registry.items[item].weight * amount
    if skipped is not None and not steps and not any(villager.inventory.count(i) for i in needs):
        return Unexpandable(skipped)  # nothing to bring and nothing in hand
    return steps


def _gather_problem(job: Job, item: str) -> str | None:
    """Why the executor could not start gathering `item` now (`rules.gather_next`), or None:
    the catalog judges gathering by content only, the executor by a source in reach."""
    found = rules.gather_next(job.view, job.villager, item)
    return found if isinstance(found, str) else None


def _room_for(job: Job, food: str, units: int) -> list[Step] | Unexpandable:
    """The store steps that free the weight of `units` of `food` under the carry limit: the
    heaviest item carried first (then by id), each only as many as needed. Unexpandable
    when the stores the villager may use have no room for them."""
    view, inventory = job.view, job.villager.inventory
    registry, limit = view.ctx.registry, view.ctx.config.carry_limit
    weight = registry.items[food].weight
    steps: list[Step] = []
    freed, put = 0.0, 0
    carried = sorted(inventory.items.items(), key=lambda kv: (-registry.items[kv[0]].weight, kv[0]))
    for item, count in carried:
        if fits(registry, inventory, {food: units}, limit, freed):
            break
        unit = registry.items[item].weight
        if unit <= 0:
            continue  # putting it down frees nothing
        short = inventory.weight(registry) - freed + units * weight - limit
        qty = min(count, math.ceil(short / unit))
        steps.append(Step(action="store", target=item, qty=qty))
        freed, put = freed + qty * unit, put + qty
    room = sum(max(0, view.room(b)) for b in view.stores(job.villager))
    if not fits(registry, inventory, {food: units}, limit, freed) or put > room:
        return Unexpandable(f"no room to carry {food}, and no store with room to put down")
    return steps


def _eat(job: Job) -> Plan | Unexpandable:
    """Eat food carried; else fetch a portion from the nearest store holding food, first
    storing what must be put down to carry it (the executor fetches only what fits)."""
    view, villager = job.view, job.villager
    if any(villager.inventory.count(food) for food in view.foods):
        return job.plan(Step(action="eat"))
    seen = set(job.catalog.stores)
    registry = view.ctx.registry
    for building in view.stores(villager):  # nearest first, then by id
        held = view.held(building)
        food = next((f for f in view.foods if held.get(f, 0) > 0), None)
        if building.id in seen and food is not None:
            wanted = math.ceil(view.config.food_carry / registry.items[food].nutrition)
            room = _room_for(job, food, min(held[food], wanted))
            if isinstance(room, Unexpandable):
                return room
            return job.plan(*room, Step(action="eat", target=building.id, item=food))
    return Unexpandable(NO_FOOD)


def _sleep(job: Job) -> Plan | Unexpandable:
    """Sleep while tired. A villager already rested would wake at once (core wakes a sleeper
    whose tiredness is gone), so at night they go home and rest until `night_to` instead, and
    by day they cannot sleep."""
    view, villager = job.view, job.villager
    if view.level(villager, SLEEP) > 0:
        return job.plan(Step(action="sleep"))
    if not at_night(view, job.config):
        return Unexpandable(RESTED)
    home = view.home(villager)
    rest = Step(action="rest", qty=night_hours_left(view, job.config))
    if home is None or view.at_home(villager) or view.avoided(villager, home.id):
        return job.plan(rest)
    return job.plan(Step(action="go_home"), rest)


def _shelter(job: Job) -> Plan | Unexpandable:
    view, villager = job.view, job.villager
    if view.home(villager) is not None:
        return job.plan(Step(action="go_home"))
    if view.house_for(villager) is None:  # the partner's home comes first, as move_in's does
        return Unexpandable("no house with a free bed")
    return job.plan(Step(action="move_in"), Step(action="go_home"))


def _store(job: Job) -> Plan | Unexpandable:
    """Put the load away: possible only with something to store (as the executor's untargeted
    store judges it) and while a store the villager may use has room."""
    view = job.view
    if not rules.surplus(view, job.villager):
        return Unexpandable(NOTHING_TO_STORE)
    if not any(view.room(b) > 0 for b in view.stores(job.villager)):
        return Unexpandable("no store with room")
    return _one("store", None, job)


def _go_home(job: Job) -> Plan | Unexpandable:
    if job.view.home(job.villager) is None:
        return Unexpandable("you have no home")
    if job.view.at_home(job.villager):
        return Unexpandable("you are at home")
    return job.plan(Step(action="go_home"))


def _work(job: Job) -> Plan | Unexpandable:
    view, name = job.view, job.value("job")
    if name in job.catalog.targets["gather"]:
        problem = _gather_problem(job, name)
        if problem is not None:
            return Unexpandable(problem)
        steps, outputs = [Step(action="gather", target=name)], [name]
    else:
        recipe = view.ctx.registry.recipes.get(name)
        if recipe is None:
            return Unexpandable(f"{name} cannot be gathered or crafted now")
        fetched = _fetch(job, recipe.inputs, whole=True)
        if isinstance(fetched, Unexpandable):
            return fetched
        steps, outputs = [*fetched, Step(action="craft", target=name)], sorted(recipe.outputs)
    if view.stores(job.villager):
        steps += [Step(action="store", target=item) for item in outputs]
    return job.plan(*steps)


def _build_my_house(job: Job) -> Plan | Unexpandable:
    """Place or join the house site, as the executor's `build` does, with its materials."""
    view, villager, kind = job.view, job.villager, job.config.house_building
    if kind not in job.catalog.targets["build"]:
        return Unexpandable(f"you cannot build a {kind} now")
    fetched = _fetch(job, _house_cost(view, villager, kind), whole=False)
    if isinstance(fetched, Unexpandable):
        return fetched
    return job.plan(*fetched, Step(action="build", target=kind))


def project_sites(view: View, villager: Villager) -> tuple[str, ...]:
    """The village building sites `villager` may work on, by id: the unfinished communal ones
    that the executor's `build` would join, which is the first site of each kind (by id) the
    villager does not avoid, so a site is never named that the work would not reach."""
    joined: dict[str, Building] = {}
    for b in view.sites():
        if not view.avoided(villager, b.id):
            joined.setdefault(b.kind, b)
    return tuple(b.id for b in joined.values() if b.ownership.kind == COMMUNAL)


def _work_on_project(job: Job) -> Plan | Unexpandable:
    """Bring what a village site still needs, from the villager's hands first, then the stores
    they may use (and what can be gathered), and work on it for `project_work_hours`. The
    executor's `build` finds the first site of the kind the villager does not avoid; the field
    names that site so the menu is honest, and the step targets its kind."""
    view, site_id = job.view, job.value("site")
    if site_id not in project_sites(view, job.villager):
        return Unexpandable(f"{site_id} is not a village building site you can work on")
    site = view.state.buildings[site_id]
    if site.kind not in job.catalog.targets["build"]:
        return Unexpandable(f"you cannot build a {site.kind} now")
    needs = remaining_cost(site, view.ctx.registry)
    fetched = _fetch(job, needs, whole=False, partial=True)
    if isinstance(fetched, Unexpandable):
        return fetched
    if needs and not fetched and not any(job.villager.inventory.count(i) for i in needs):
        return Unexpandable(f"nothing the {site.kind} needs can be brought now")
    return job.plan(
        *fetched, Step(action="build", target=site.kind, hours=job.config.project_work_hours)
    )


def _house_cost(view: View, villager: Villager, kind: str) -> Mapping[str, int]:
    """What the house `villager` would build still needs: the first site of `kind` it does
    not avoid, else a new house's whole cost."""
    registry = view.ctx.registry
    site = next(
        (b for b in view.sites() if b.kind == kind and not view.avoided(villager, b.id)), None
    )
    return registry.buildings[kind].cost if site is None else remaining_cost(site, registry)


def house_need(view: View, villager: Villager, config: AgentConfig) -> int:
    """How many items the house `villager` builds still needs, all kinds counted."""
    return sum(_house_cost(view, villager, config.house_building).values())


def _take(job: Job) -> Plan | Unexpandable:
    store, item = job.value("store"), job.value("item")
    building = job.view.state.buildings.get(store)
    if building is None or job.view.held(building).get(item, 0) <= 0:
        return Unexpandable(f"{store} holds no {item}")
    view, inventory = job.view, job.villager.inventory
    if capacity_for(view.ctx.registry, inventory, item, view.ctx.config.carry_limit) <= 0:
        return Unexpandable(f"no room to carry {item}")
    return job.plan(Step(action="take", target=store, item=item))


def _give(job: Job) -> Plan | Unexpandable:
    item, qty = job.value("item"), job.number("qty")
    fetched = _fetch(job, {item: qty}, whole=True)
    if isinstance(fetched, Unexpandable):
        return fetched
    give = Step(action="give", target=job.value("person"), item=item, qty=qty)
    return job.plan(*fetched, give)


def _watch(action: str, target: str | None, job: Job) -> Plan | Unexpandable:
    """A watch for `hours`: one watch step per `watch_minutes`, at most a plan's steps."""
    minutes = float(job.value("hours")) * MINUTES_PER_HOUR
    count = min(math.ceil(minutes / job.config.watch_minutes), job.config.max_plan_steps)
    aim = None if target is None else job.value(target)
    return job.plan(*[Step(action=action, target=aim)] * count)


def _post(job: Job) -> Plan | Unexpandable:
    text = job.value("text").strip()
    if not text:
        return Unexpandable("the notice is empty")
    return job.plan(Step(action="post", text=text))


def _accuse(job: Job) -> Plan | Unexpandable:
    person, act, law = job.value("person"), job.value("act"), job.chosen("law")
    if act == BROKE_LAW and law is None:
        return Unexpandable("an accusation of a broken law needs the law")
    claim = Step(
        action="post",
        text=notice(
            job, f"{job.name(person)} {CLAIM_WORDS[act]}", job.view.ctx.config.board_post_max_chars
        ),
        accusation=True,
        about=person,
        act=act,
        victim=job.chosen("victim"),
        law_id=law if act == BROKE_LAW else None,
    )
    return job.plan(claim)


def _carry_on(job: Job) -> Plan | Unexpandable:
    return Unexpandable("carry on")  # the scorer's moment (Task 10)


def _one(action: str, target: str | None, job: Job) -> Plan | Unexpandable:
    """One step of `action`, its target the field `target` names."""
    return job.plan(Step(action=action, target=None if target is None else job.value(target)))


RECIPES: Mapping[str, Callable[[Job], Plan | Unexpandable]] = {
    "eat": _eat,
    "sleep": _sleep,
    "shelter": _shelter,
    "go_home": _go_home,
    "work": _work,
    "build_my_house": _build_my_house,
    "work_on_project": _work_on_project,
    "store": _store,
    CARRY_ON: _carry_on,
    "talk": partial(_one, "talk", "person"),
    "give": _give,
    "court": partial(_one, "court", "person"),
    "take": _take,
    "inspect": partial(_one, "inspect", "store"),
    "guard": partial(_watch, "guard", "building"),
    "patrol": partial(_watch, "patrol", "building"),
    "follow": partial(_watch, "follow", "person"),
    "keep_watch": partial(_watch, "keep_watch", None),
    "intervene": partial(_one, "intervene", "person"),
    "post": _post,
    "accuse": _accuse,
    **CIVIC_RECIPES,
}


def expand(
    view: View, villager: Villager, intent: Intent, catalog: Catalog, config: AgentConfig
) -> Plan | Unexpandable:
    """Today's plan for `intent`, or why it cannot be done now. The plan's goal is the kind
    and its reason the intention's. A recipe's plan is checked as a model's would be, so a
    world the recipe did not foresee gives `check_plan`'s reason, never a bad plan."""
    recipe = RECIPES.get(intent.kind)
    if recipe is None:
        return Unexpandable(f"there is no intention {intent.kind!r}")
    try:
        found = recipe(Job(view, villager, intent, catalog, config))
    except Missing as missing:
        return Unexpandable(f"{intent.kind} needs {missing.args[0]}")
    if isinstance(found, Unexpandable):
        return found
    problem = check_plan(
        found, catalog, config.max_plan_steps, max_build_hours=float(HOURS_PER_DAY)
    )
    return found if problem is None else Unexpandable(problem)


def still_possible(view: View, villager: Villager, intent: Intent, catalog: Catalog) -> str | None:
    """None while `intent` can still be expanded; else the reason it cannot (Task 10 resumes
    an interrupted intention with this)."""
    found = expand(view, villager, intent, catalog, view.config)
    return found.reason if isinstance(found, Unexpandable) else None
