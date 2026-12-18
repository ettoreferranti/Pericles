"""Plan output and the valid-action catalog (REQ-AGT-003; ADR-0018 §3)."""

from __future__ import annotations

import copy
import typing
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pericles.agents import rules
from pericles.agents.view import View
from pericles.core import offices
from pericles.core.board import square_tiles
from pericles.core.buildings import storage_capacity
from pericles.core.contracts import ending
from pericles.core.laws import RULE_ACTIONS
from pericles.core.life import sleeping
from pericles.core.meetings import payload_problem
from pericles.core.state import Villager

Action = Literal[
    "gather",
    "eat",
    "sleep",
    "rest",
    "go_home",
    "move_in",
    "court",
    "store",
    "take",
    "build",
    "craft",
    "research",
    "talk",
    "give",
    "inspect",
    "guard",
    "patrol",
    "follow",
    "keep_watch",
    "intervene",
    "post",
    "call_meeting",
    "attend",
    "propose_topic",
    "fine",
    "confiscate",
    "detain",
    "release",
    "spend_communal",
    "resign",
    "terminate_contract",
]
ACTIONS: tuple[str, ...] = typing.get_args(Action)
# What a report, accusation or accusation post says someone did (REQ-SOC-012). Defined here,
# below the dialogue module, so that plan steps and dialogue turns share it.
ClaimAct = Literal["took_from", "broke_promise", "broke_law", "other"]
CLAIM_ACTS: tuple[str, ...] = typing.get_args(ClaimAct)
# The acts of plan.v5 and dialogue.v3, which stay as M3b pinned them; broke_law is plan.v6+ only
M3B_CLAIM_ACTS: tuple[str, ...] = tuple(a for a in CLAIM_ACTS if a != "broke_law")
LAW_ACTIONS = frozenset({"call_meeting", "attend"})
LAW_FIELDS = ("law_id", "topic", "payload")
# What a meeting or the assembly decides (`core.meetings.TOPICS`; a test asserts they match)
Topic = Literal["proposal", "law", "office", "election", "project", "sanction", "contract"]
TOPIC_NAMES: tuple[str, ...] = typing.get_args(Topic)
# The actions and step fields of the assembly and institutions: plan.v7 and later only (M3d)
INSTITUTION_ACTIONS = frozenset(
    {
        "propose_topic",
        "fine",
        "confiscate",
        "detain",
        "release",
        "spend_communal",
        "resign",
        "terminate_contract",
    }
)
INSTITUTION_FIELDS = ("office", "contract", "hours", "place")
# The office permission each permission action needs (`release` is a use of `detain`)
PERMISSION_OF = {
    "fine": "fine",
    "confiscate": "confiscate",
    "detain": "detain",
    "release": "detain",
    "spend_communal": "spend_communal",
}
NO_OFFICE = "you hold no office that allows it"
# The one action that takes each new field (`hours` is also the length of a project's `build`,
# which only the step planner writes: the plan templates do not offer it)
FIELD_ACTION = {
    "office": "resign",
    "contract": "terminate_contract",
    "hours": "detain",
    "place": "detain",
}
LAWS_FROM = 6  # the first plan template version with laws, meetings and broke_law claims
INSTITUTIONS_FROM = 7  # the first with the assembly, offices, contracts and goals (M3d)


def _plan_from(version: str, first: int) -> bool:
    head, _, number = version.rpartition(".v")
    return head == "plan" and number.isdigit() and int(number) >= first


def uses_law_vocabulary(version: str) -> bool:
    """Whether the plan template `version` (plan.vN) has the law vocabulary: from plan.v6."""
    return _plan_from(version, LAWS_FROM)


def uses_institutions(version: str) -> bool:
    """Whether the plan template `version` (plan.vN) shows the assembly, offices, contracts,
    goals and the last report: from plan.v7."""
    return _plan_from(version, INSTITUTIONS_FROM)


CLAIM_FIELDS = ("accusation", "about", "act", "victim", "law_id")
NO_TARGET = frozenset(
    {
        "sleep",
        "rest",
        "go_home",
        "move_in",
        "keep_watch",
        "post",
        "propose_topic",
        "resign",
        "terminate_contract",
    }
)
# Free text goes in `text`, never in a target (ADR-0021 Am. 3)
HAS_TEXT = frozenset({"post", "call_meeting", "propose_topic"})
HAS_CLAIM = frozenset({"post"})  # the actions that may carry an accusation
HAS_TOPIC = ("call_meeting", "propose_topic")  # the actions that take a topic and payload
MEETING_TOPICS = ("law", "sanction")  # the topics of plan.v6
OPTIONAL_TARGET = frozenset({"eat", "store"})
UNLISTED = frozenset({"store"})  # accepts any item id in the packs; listing them all is noise
# Take a target (a villager, or a site for spend_communal) and an item in `item`
HAS_ITEM = frozenset({"give", "fine", "confiscate", "spend_communal"})
# Actions whose target may be a store (then `item` names what to take or eat; ADR-0021 Am. 3)
AT_STORE = frozenset({"take", "eat"})
WATCH_ACTIONS = frozenset({"guard", "patrol", "follow", "keep_watch"})
USAGE = {
    "gather": "gather <item> [qty]: collect a raw item from the land",
    "eat": "eat [food]: eat food you carry, or fetch it from a store; name a store you can see "
    "in target and the food in item to choose which",
    "sleep": "sleep: go home if you have one, and sleep until rested",
    "rest": "rest [hours]: stay where you are; it relieves no need",
    "go_home": "go_home: walk home",
    "move_in": "move_in: take a bed in a house with room",
    "court": "court <villager>: ask to become partners, or accept their proposal",
    "store": "store [item] [qty]: put items you carry into a store you may use",
    "take": "take <item> [qty]: take items from a store; name a store you can see in target "
    "and the item in item to choose which",
    "build": "build <building>: start or continue a building; carry its materials to it",
    "craft": "craft <recipe> [qty]: make a recipe at its workplace, qty times",
    "research": "research <technology>: study a technology at its workplace",
    "talk": "talk <villager>: walk up to them and talk",
    "give": "give <villager> <item> [qty]: hand items over",
    "inspect": "inspect <store>: go to one of your own stores and look at what it holds",
    "guard": "guard <building>: stand at a building and watch; you see acts from farther away",
    "patrol": "patrol <building>: walk around a building and watch; you see acts from farther away",
    "follow": "follow <villager>: stay close to them and watch",
    "keep_watch": "keep_watch: stay awake where you are and watch; tiredness builds more slowly",
    "intervene": "intervene <villager>: walk up to them and stop what they are doing",
    "post": "post: walk to the town-square board and pin a short notice; put the notice in text. "
    "To accuse a villager, also set accusation to true, about to them, act to took_from, "
    "broke_promise or other, and victim to who it was done to (or null)",
    "call_meeting": "call_meeting <town hall>: walk to the town hall and call a meeting; put "
    "the notice in text, the topic (law or sanction) in topic and what is proposed in payload. "
    'A law payload is {"op": "enact", "law": {"text", "mode", "penalty", "rule"}}, '
    '{"op": "amend", "law_id", "change": {any of text, mode, penalty, rule}} or '
    '{"op": "repeal", "law_id"}; mode is by_villagers, on_detection or certain; penalty is null '
    'or {"kind": "fine" or "confiscate", "items": {item: qty}, "beneficiary": "victim" or '
    '"village"}; rule is null or {"hook": "forbid", "action": one of '
    f"{', '.join(RULE_ACTIONS)}"
    ', "scope": null, {"building_type": id}, {"building_tag": tag} or {"not_may_use": true}}. '
    'A sanction payload is {"accused", "act", "victim", "law_id", "penalty"}, law_id being '
    "null unless act is broke_law",
    "attend": "attend <meeting>: walk to the meeting's town hall and wait there until it starts",
    # plan.v7: its system text describes these and the topics, once; each line only says
    # which fields the action takes
    "propose_topic": "propose_topic: with topic, text and payload",
    "fine": "fine <villager> <item> [qty]",
    "confiscate": "confiscate <villager> <item> [qty]",
    "detain": "detain <villager>: with place and hours",
    "release": "release <villager>",
    "spend_communal": "spend_communal <villager or site> <item> [qty]",
    "resign": "resign",
    "terminate_contract": "terminate_contract",
}
# What plan.v6 says of `post` in place of USAGE's text, which is plan.v5's
POST_LAW_USAGE = USAGE["post"][: USAGE["post"].index("act to ")] + (
    "act to took_from, broke_promise, broke_law or other, and victim to who it was done to (or "
    "null); for broke_law, set law_id to a law you know"
)
# What plan.v7 says of `call_meeting`: its system text gives the topics and their payloads
CALL_MEETING_V7_USAGE = (
    "call_meeting <town hall>: walk to the town hall and call a meeting; put the notice in "
    "text, with topic and payload"
)
# The ids a `NO_TARGET` action takes in its own field, shown on its line in plan.v7
FIELD_LISTS = {"resign": ("office", "seats"), "terminate_contract": ("contract", "contracts")}


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    target: str | None = None
    item: str | None = None  # only for `give`: what to hand over
    qty: int | None = Field(default=None, ge=1)
    text: str | None = None  # only for `post`: the notice
    # only for an accusation `post` (REQ-SOC-012): who did what to whom
    accusation: bool | None = None
    about: str | None = None
    act: ClaimAct | None = None
    victim: str | None = None
    law_id: str | None = None  # an accusation that someone broke this law
    # only for `call_meeting` (REQ-SOC-005) and `propose_topic` (REQ-SOC-024): what the meeting
    # is about, and what is proposed; plan.v6 allows only law and sanction
    topic: Topic | None = None
    payload: dict[str, Any] | None = None
    office: str | None = None  # only for `resign`: the office whose seat is left
    contract: str | None = None  # only for `terminate_contract`
    hours: float | None = Field(default=None, gt=0)  # only for `detain`: how long
    place: str | None = None  # only for `detain`: the building the target is held at


def step_payload(step: Step) -> dict[str, Any]:
    """`step` as event and snapshot data; `text`, the claim fields, `topic`, `payload` and the
    institution fields appear only on a step that has them."""
    data = step.model_dump(mode="json")
    for key in ("text", "topic", "payload", *CLAIM_FIELDS, *INSTITUTION_FIELDS):
        if data[key] is None:
            del data[key]
    return data


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    goal: str = Field(min_length=1)
    steps: tuple[Step, ...] = Field(min_length=1)
    reason: str


@dataclass(frozen=True)
class Catalog:
    """Each action's valid targets for one villager now; `NO_TARGET` actions take none.
    `unavailable` maps actions the villager cannot do now to the reason (left out of the
    prompt; a plan naming one is invalid, and the retry gives the reason)."""

    targets: Mapping[str, tuple[str, ...]]
    unavailable: Mapping[str, str] = field(default_factory=dict)
    items: tuple[str, ...] = ()  # every item id in the packs, for `give`, `take` and `eat`
    stores: tuple[str, ...] = ()  # the stores the villager can see, valid targets of `take`/`eat`
    villagers: tuple[str, ...] = ()  # whom an accusation may name: every villager but oneself
    victims: tuple[str, ...] = ()  # whom it may say was wronged: anyone known, oneself included
    laws: tuple[str, ...] = ()  # the laws the villager knows, for an accusation of broken law
    # the core check of a meeting payload (topic, payload) -> reason; None when not given
    payload_check: Callable[[str, Mapping[str, Any]], str | None] | None = field(
        default=None, compare=False
    )
    # False for a plan.v5 or earlier prompt, which keeps its M3b vocabulary (see for_template)
    law_vocabulary: bool = True
    seats: tuple[str, ...] = ()  # the offices whose seat the villager holds, for `resign`
    contracts: tuple[str, ...] = ()  # the contracts the villager is a party to
    places: tuple[str, ...] = ()  # the complete buildings, where `detain` may hold someone
    offices: tuple[str, ...] = ()  # the offices in force the villager knows, for an election
    holders: tuple[str, ...] = ()  # who holds a seat of those offices, whom an election may replace
    candidates: tuple[str, ...] = ()  # the living adults with a model, whom an election may seat
    # False for a plan.v6 or earlier prompt, which has no institutions (see for_template)
    institutions: bool = True
    store_kinds: tuple[str, ...] = ()  # the building kinds that store, where a quota may apply

    def for_template(self, version: str) -> Catalog:
        """This catalog as the plan template `version` presents it."""
        return replace(
            self,
            law_vocabulary=uses_law_vocabulary(version),
            institutions=uses_institutions(version),
        )

    def offered(self, action: str) -> bool:
        """Whether this catalog's template has `action` at all."""
        if action in LAW_ACTIONS:
            return self.law_vocabulary
        return action not in INSTITUTION_ACTIONS or self.institutions

    def topics(self) -> tuple[str, ...]:
        """The topics this catalog's template allows."""
        return TOPIC_NAMES if self.institutions else MEETING_TOPICS

    def _usage(self, action: str) -> str:
        if action == "post" and self.law_vocabulary:
            return POST_LAW_USAGE
        if action == "call_meeting" and self.institutions:
            return CALL_MEETING_V7_USAGE
        return USAGE[action]

    def lines(self) -> list[str]:
        out = []
        for action in ACTIONS:
            if action in self.unavailable or not self.offered(action):
                continue
            valid = self.targets.get(action, ())
            needs_target = action not in NO_TARGET and action not in OPTIONAL_TARGET
            if needs_target and not valid:
                continue
            line = f"- {self._usage(action)}"
            if valid and action not in UNLISTED:
                line += f"; targets: {', '.join(valid)}"
            if action in FIELD_LISTS:
                name, attr = FIELD_LISTS[action]
                line += f"; {name}: {', '.join(getattr(self, attr))}"
            out.append(line)
        return out


def talkable(other: Villager) -> bool:
    """Whether `other` can be talked to: an awake adult with a model.

    LLM-minded means a model is set; the catalog cannot see which models have a planner."""
    return other.adult and other.model is not None and not sleeping(other)


def catalog_for(view: View, villager: Villager, started_today: int = 0) -> Catalog:
    """The catalog for `villager` now; `started_today` dialogues count against
    `dialogues_per_day`, past which `talk` is unavailable."""
    state, ctx = view.state, view.ctx
    registry = ctx.registry
    radius = view.config.perception_radius
    gatherable = sorted(
        {item for action in rules.jobs(view, villager, registry.items) for item in action.outputs}
    )
    stocked = sorted(
        {
            item
            for building in view.stores(villager)
            for item, qty in view.held(building).items()
            if qty > 0
        }
    )
    seen_stores = tuple(building.id for building, _ in view.visible_stores(villager))
    own_stores = tuple(
        sorted(
            b.id
            for b in state.buildings.values()
            if villager.id in b.ownership.owners and storage_capacity(registry, b) > 0
        )
    )
    partners: tuple[str, ...] = ()
    if villager.partner is None:
        partners = tuple(
            sorted(
                other.id
                for other in state.villagers.values()
                if other.id != villager.id
                and other.adult
                and other.partner is None
                and villager.pos.manhattan(other.pos) <= radius
                and rules.compatible(view, villager, other)
            )
        )
    in_sight = [
        other
        for _, other in sorted(state.villagers.items())
        if other.id != villager.id and villager.pos.manhattan(other.pos) <= radius
    ]
    watchable = tuple(
        sorted(
            b.id
            for b in state.buildings.values()
            if villager.pos.manhattan(b.origin) <= radius
            or villager.id in b.ownership.owners
            or b.id == villager.home
        )
    )
    partners_to_talk = tuple(o.id for o in in_sight if talkable(o))
    researchable = sorted(
        tech.id
        for tech in registry.technologies.values()
        if tech.id
        not in (state.village_knowledge if tech.scope == "village" else villager.knowledge)
    )
    # `gather` is content-level (items some node action yields for this villager now: season,
    # skill and child tags), not limited to perceived nodes: the executor reaches farther than
    # perception, and a missing node just fails the step so the villager re-plans (ADR-0018 §3).
    # `store` and `eat` are deliberately lenient and content-level too, so later steps can
    # store or eat what earlier steps gather.
    targets: dict[str, tuple[str, ...]] = {action: () for action in NO_TARGET}
    targets |= {
        "gather": tuple(gatherable),
        "eat": (*view.foods, *seen_stores),
        "store": tuple(sorted(registry.items)),
        "take": (*stocked, *seen_stores),
        "court": partners,
        "build": tuple(sorted(k for k in registry.buildings if ctx.available(state, villager, k))),
        "craft": tuple(sorted(r for r in registry.recipes if ctx.available(state, villager, r))),
        "research": tuple(researchable),
        "talk": partners_to_talk,
        "give": tuple(o.id for o in in_sight),
        "inspect": own_stores,
        "guard": watchable,
        "patrol": watchable,
        "follow": tuple(o.id for o in in_sight),
        "intervene": tuple(o.id for o in in_sight),
        "call_meeting": view.town_halls(),
        "attend": tuple(m.id for m in view.meetings_for(villager)),
    }
    others = tuple(sorted(v for v in state.villagers if v != villager.id))
    targets |= {
        "fine": others,
        "confiscate": others,
        "detain": tuple(o.id for o in in_sight),
        "release": tuple(sorted(v for v in state.detentions if v != villager.id)),
        "spend_communal": (*sorted(state.villagers), *(b.id for b in view.sites())),
    }
    unavailable = {}
    hunger, eat_at = view.level(villager, "eat"), view.config.act_at["eat"]
    if hunger < eat_at:  # the executor refuses to eat below act_at (ADR-0018 §3)
        unavailable["eat"] = (
            f"you are not hungry enough (eating works from {eat_at:.0f}, you are at {hunger:.0f})"
        )
    if not square_tiles(ctx, state):
        unavailable["post"] = "there is no town-square board yet"
    if not targets["call_meeting"]:
        unavailable["call_meeting"] = "there is no town hall yet"
    if not targets["attend"]:
        unavailable["attend"] = "you are not invited to a meeting"
    limit = view.config.dialogues_per_day
    if started_today >= limit:
        unavailable["talk"] = talk_limit(limit, started_today)
    if not ctx.config.assembly_enabled:
        unavailable["propose_topic"] = "there is no village assembly"
    elif view.queued_topic(villager) is not None:
        unavailable["propose_topic"] = "you already have a topic queued for the next assembly"
    for action, kind in PERMISSION_OF.items():
        if not offices.holds(state, villager.id, kind):
            unavailable[action] = NO_OFFICE
    seats = tuple(dict.fromkeys(office.id for office, _ in view.own_seats(villager)))
    if not seats:
        unavailable["resign"] = "you hold no office"
    days = ctx.config.calendar.ticks_per_day
    party_to = view.contracts_of(villager)
    contracts = tuple(c.id for c in party_to if not ending(c, state.tick, days))
    if not party_to:
        unavailable["terminate_contract"] = "you are party to no contract"
    elif not contracts:
        unavailable["terminate_contract"] = "your contracts are ending already"
    known = {*state.villagers, *state.dead}
    known_offices = view.known_offices(villager)
    return Catalog(
        targets,
        unavailable,
        tuple(sorted(registry.items)),
        seen_stores,
        tuple(sorted(known - {villager.id})),
        tuple(sorted(known)),
        tuple(law.id for law in view.known_laws(villager)),
        partial(payload_problem, ctx, state, proposer=villager.id),
        seats=seats,
        contracts=contracts,
        places=tuple(sorted(b.id for b in state.buildings.values() if b.complete)),
        offices=tuple(o.id for o in known_offices),
        holders=tuple(sorted({h for o in known_offices for h in o.holder_ids()})),
        candidates=tuple(sorted(v.id for v in state.villagers.values() if v.adult and v.model)),
        store_kinds=tuple(sorted(k for k, b in registry.buildings.items() if b.storage)),
    )


def talk_limit(limit: int, started: int) -> str:
    return f"you may start {limit} dialogue(s) a day and have started {started} today"


def _listing(valid: tuple[str, ...]) -> str:
    return ", ".join(valid) if valid else "none right now"


def _claim_problem(step: Step, i: int, catalog: Catalog) -> str | None:
    """Why the claim fields of `step` are wrong, or None (REQ-SOC-012)."""
    # `accusation: false` is what a model writes on every step; it means no claim
    given = [key for key in CLAIM_FIELDS if getattr(step, key) not in (None, False)]
    if given and step.action not in HAS_CLAIM:
        return f"steps[{i}].{given[0]}: only post takes {given[0]}"
    if step.about is not None and step.about not in catalog.villagers:
        return f"steps[{i}].about: {step.about!r} is not a villager you can name"
    if step.victim is not None and step.victim not in catalog.victims:
        return f"steps[{i}].victim: {step.victim!r} is not a villager you know"
    if not catalog.law_vocabulary and (step.act == "broke_law" or step.law_id is not None):
        return f"steps[{i}].act: an accusation needs act, one of {', '.join(M3B_CLAIM_ACTS)}"
    if step.law_id is not None and step.act != "broke_law":
        return f"steps[{i}].law_id: only an accusation with act broke_law takes law_id"
    if step.act == "broke_law" and step.law_id not in catalog.laws:
        return f"steps[{i}].law_id: act broke_law needs law_id, a law you know"
    if step.accusation:
        if step.about is None:
            return f"steps[{i}].about: an accusation needs about"
        if step.act is None:
            return f"steps[{i}].act: an accusation needs act, one of {', '.join(CLAIM_ACTS)}"
    elif step.about is not None or step.act is not None or step.victim is not None:
        return f"steps[{i}].accusation: set accusation to true to make a claim"
    return None


def _meeting_problem(step: Step, i: int, catalog: Catalog) -> str | None:
    """Why the topic and payload of `step` are wrong, or None (REQ-SOC-005, REQ-SOC-024)."""
    if step.action not in HAS_TOPIC:
        given = [k for k in ("topic", "payload") if getattr(step, k) is not None]
        if not given:
            return None
        takers = [a for a in HAS_TOPIC if catalog.offered(a)]
        if not takers:
            return f"steps[{i}].{given[0]}: no action you can use takes {given[0]}"
        verb = "takes" if len(takers) == 1 else "take"
        return f"steps[{i}].{given[0]}: only {' and '.join(takers)} {verb} {given[0]}"
    topics = catalog.topics()
    if step.topic not in topics:
        return f"steps[{i}].topic: {step.action} needs topic, one of {', '.join(topics)}"
    payload = _proposed(step)
    if payload is None:
        return f"steps[{i}].payload: {step.action} needs payload, what is proposed"
    problem = catalog.payload_check(step.topic, payload) if catalog.payload_check else None
    return None if problem is None else f"steps[{i}].payload: {problem}"


def _proposed(step: Step) -> dict[str, Any] | None:
    """What `step` proposes: its payload, or `{}` for a proposal that left it out (a
    resolution takes none)."""
    if step.payload is None and step.topic == "proposal":
        return {}
    return step.payload


def _institution_problem(
    step: Step, i: int, catalog: Catalog, max_build_hours: float | None = None
) -> str | None:
    """Why the office, contract, hours or place of `step` are wrong, or None (M3d)."""
    for name in INSTITUTION_FIELDS:
        owner = FIELD_ACTION[name]
        timed_build = name == "hours" and step.action == "build" and max_build_hours is not None
        if getattr(step, name) is not None and step.action != owner and not timed_build:
            if not catalog.institutions:
                return f"steps[{i}].{name}: no action you can use takes {name}"
            return f"steps[{i}].{name}: only {owner} takes {name}"
    hours = step.hours  # inf and NaN fail the comparison below, as a day or more does
    timed = step.action == "build" and hours is not None and max_build_hours is not None
    if timed and not 0 < hours <= max_build_hours:  # type: ignore[operator]
        return f"steps[{i}].hours: build takes hours above 0 and at most {max_build_hours:g}"
    if step.action == "resign" and step.office not in catalog.seats:
        return f"steps[{i}].office: resign needs office, one of {_listing(catalog.seats)}"
    if step.action == "terminate_contract" and step.contract not in catalog.contracts:
        valid = _listing(catalog.contracts)
        return f"steps[{i}].contract: terminate_contract needs contract, one of {valid}"
    if step.action == "detain":
        if step.hours is None:
            return f"steps[{i}].hours: detain needs hours"
        if step.place not in catalog.places:
            return f"steps[{i}].place: detain needs place, a building id; got {step.place!r}"
    return None


def _item_takers(catalog: Catalog) -> str:
    """Which actions take an item, as plan.v6 and earlier (give alone) or plan.v7 say it."""
    if not catalog.institutions:
        return "only give does"
    return "only give, fine, confiscate, spend_communal, and take or eat at a store do"


def check_plan(
    plan: Plan, catalog: Catalog, max_steps: int, *, max_build_hours: float | None = None
) -> str | None:
    """None if every step's action and target is in `catalog`; else the first problem.
    `max_build_hours` is set only by the step planner, whose project builds carry `hours` (at
    most that many); a model's plan cannot."""
    if len(plan.steps) > max_steps:
        return f"steps: at most {max_steps} steps, got {len(plan.steps)}"
    for i, step in enumerate(plan.steps):
        where = f"steps[{i}].target"
        if step.item is not None and step.action not in HAS_ITEM | AT_STORE:
            return f"steps[{i}].item: {step.action} takes no item ({_item_takers(catalog)})"
        if step.action in HAS_TEXT and not (step.text and step.text.strip()):
            return f"steps[{i}].text: {step.action} needs the notice in text"
        if not catalog.offered(step.action):
            return f"steps[{i}].action: {step.action} is not an action you can use"
        problem = (
            _claim_problem(step, i, catalog)
            or _meeting_problem(step, i, catalog)
            or _institution_problem(step, i, catalog, max_build_hours)
        )
        if problem is not None:
            return problem
        # hunger rises while earlier steps run, so `eat` is only checked as the first step
        if step.action in catalog.unavailable and (step.action != "eat" or i == 0):
            reason = catalog.unavailable[step.action]
            return f"steps[{i}].action: {step.action} is not possible now: {reason}"
        valid = catalog.targets.get(step.action, ())
        if step.action in NO_TARGET:  # a stray target is ignored (`without_ignored_targets`)
            continue
        if step.target is None:
            if step.action in OPTIONAL_TARGET:
                continue
            return f"{where}: {step.action} needs a target; valid: {_listing(valid)}"
        if step.target not in valid:
            return (
                f"{where}: {step.target!r} is not a valid target for {step.action}; "
                f"valid: {_listing(valid)}"
            )
        if step.action in HAS_ITEM and step.item not in catalog.items:
            return f"steps[{i}].item: {step.action} needs an item id; got {step.item!r}"
        if step.action in AT_STORE:
            at_store = step.target in catalog.stores
            if step.item is not None and not at_store:
                return f"steps[{i}].item: {step.action} takes an item only with a store as target"
            if step.item is not None and step.item not in catalog.items:
                return f"steps[{i}].item: {step.action} needs an item id; got {step.item!r}"
            if at_store and step.item is None and step.action == "take":
                return f"steps[{i}].item: take from a store needs an item id"
    return None


def normalised(plan: Plan) -> Plan:
    """`plan` with a stray `item` handled: only `give` has one, and `take`/`eat` when they name
    a store. Elsewhere a model that put the resource in `item` meant it as the target, so it
    fills a missing target and is then dropped."""
    steps = tuple(
        s
        if s.action in HAS_ITEM or s.item is None or (s.action in AT_STORE and s.target is not None)
        else s.model_copy(
            update={
                "target": s.item if s.target is None and s.action not in NO_TARGET else s.target,
                "item": None,
            }
        )
        for s in plan.steps
    )
    return plan.model_copy(update={"steps": steps})


def resolved(plan: Plan, catalog: Catalog, names: Mapping[str, str]) -> Plan:
    """`plan` with each target that is not valid as written mapped to the one valid target it
    clearly meant: the same id in another case, or a villager's display name (`names` maps
    villager ids to names) whose id is valid. An ambiguous or unknown target stays as written."""

    def fix(step: Step) -> Step:
        valid = catalog.targets.get(step.action, ())
        if step.action in NO_TARGET or step.target is None or step.target in valid:
            return step
        wanted = step.target.casefold()
        exact = [v for v in valid if v.casefold() == wanted]
        if len(exact) == 1:
            return step.model_copy(update={"target": exact[0]})
        bearers = [vid for vid, name in names.items() if name.casefold() == wanted]
        if len(bearers) == 1 and bearers[0] in valid:  # a shared name is ambiguous
            return step.model_copy(update={"target": bearers[0]})
        return step

    return plan.model_copy(update={"steps": tuple(fix(s) for s in plan.steps)})


def without_ignored_targets(plan: Plan) -> Plan:
    """`plan` with the targets of `NO_TARGET` steps dropped: `sleep house b0` means sleep."""
    steps = tuple(
        s.model_copy(update={"target": None}) if s.action in NO_TARGET else s for s in plan.steps
    )
    return plan.model_copy(update={"steps": steps})


def nullable_enum(values: Sequence[str], limit: int, original: Mapping[str, Any]) -> dict[str, Any]:
    """A schema for an optional id: one of `values`, or null. No values allows only null; more
    than `limit` values keep the `original` schema, since a grammar that long is not worth it."""
    if len(values) > limit:
        return dict(original)
    if not values:
        return {"type": "null"}
    return {"anyOf": [{"enum": list(values)}, {"type": "null"}]}


def _in_schema(catalog: Catalog, action: str) -> bool:
    """Whether `action`'s targets go into the schema's target enum: an institution action's
    only when its template offers it and the villager can use it now, so neither a plan.v6
    schema nor a non-holder's gains any (REQ-SOC-018 AC5). Other actions' targets stay, as
    before M3d."""
    if action not in INSTITUTION_ACTIONS:
        return True
    return catalog.offered(action) and action not in catalog.unavailable


def plan_schema(catalog: Catalog, limit: int) -> dict[str, Any]:
    """`Plan`'s JSON schema with each step's target and item limited to what `catalog` allows
    (ADR-0021 §2). Constrained decoding then cannot invent an id; `check_plan` stays the
    authority on which action takes which target."""
    schema = copy.deepcopy(Plan.model_json_schema())
    props = schema["$defs"]["Step"]["properties"]
    targets = sorted(
        {
            t
            for action, valid in catalog.targets.items()
            if _in_schema(catalog, action)
            for t in valid
        }
    )
    props["target"] = nullable_enum(targets, limit, props["target"])
    props["item"] = nullable_enum(sorted(catalog.items), limit, props["item"])
    props["about"] = nullable_enum(sorted(catalog.villagers), limit, props["about"])
    props["victim"] = nullable_enum(sorted(catalog.victims), limit, props["victim"])
    props["action"]["enum"] = [a for a in props["action"]["enum"] if catalog.offered(a)]
    if not catalog.institutions:  # plan.v6 and earlier keep their schema (REQ-SOC-018 AC5)
        for name in INSTITUTION_FIELDS:
            del props[name]
        props["topic"]["anyOf"][0]["enum"] = list(MEETING_TOPICS)
    else:
        props["office"] = nullable_enum(catalog.seats, limit, props["office"])
        props["contract"] = nullable_enum(catalog.contracts, limit, props["contract"])
        props["place"] = nullable_enum(catalog.places, limit, props["place"])
    if not catalog.law_vocabulary:
        props["act"]["anyOf"][0]["enum"] = list(M3B_CLAIM_ACTS)
        for name in LAW_FIELDS:
            del props[name]
        return schema
    props["law_id"] = nullable_enum(sorted(catalog.laws), limit, props["law_id"])
    return schema
