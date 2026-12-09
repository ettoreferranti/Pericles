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
from pericles.core.board import square_tiles
from pericles.core.buildings import storage_capacity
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
NO_TARGET = frozenset({"sleep", "rest", "go_home", "move_in", "keep_watch", "post"})
# Free text goes in `text`, never in a target (ADR-0021 Am. 3)
HAS_TEXT = frozenset({"post", "call_meeting"})
HAS_CLAIM = frozenset({"post"})  # the actions that may carry an accusation
MEETING_TOPICS = ("law", "sanction")
OPTIONAL_TARGET = frozenset({"eat", "store"})
UNLISTED = frozenset({"store"})  # accepts any item id in the packs; listing them all is noise
HAS_ITEM = frozenset({"give"})  # takes a villager as target and an item in `item`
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
}
# What plan.v6 says of `post` in place of USAGE's text, which is plan.v5's
POST_LAW_USAGE = USAGE["post"][: USAGE["post"].index("act to ")] + (
    "act to took_from, broke_promise, broke_law or other, and victim to who it was done to (or "
    "null); for broke_law, set law_id to a law you know"
)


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
    # only for `call_meeting` (REQ-SOC-005): what the meeting is about, and what is proposed
    topic: Literal["law", "sanction"] | None = None
    payload: dict[str, Any] | None = None


def step_payload(step: Step) -> dict[str, Any]:
    """`step` as event and snapshot data; `text`, the claim fields, `topic` and `payload` appear
    only on a step that has them."""
    data = step.model_dump(mode="json")
    for key in ("text", "topic", "payload", *CLAIM_FIELDS):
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

    def for_template(self, version: str) -> Catalog:
        """This catalog as the plan template `version` presents it."""
        return replace(self, law_vocabulary=uses_law_vocabulary(version))

    def lines(self) -> list[str]:
        out = []
        for action in ACTIONS:
            if action in self.unavailable or (not self.law_vocabulary and action in LAW_ACTIONS):
                continue
            valid = self.targets.get(action, ())
            needs_target = action not in NO_TARGET and action not in OPTIONAL_TARGET
            if needs_target and not valid:
                continue
            usage = POST_LAW_USAGE if action == "post" and self.law_vocabulary else USAGE[action]
            line = f"- {usage}"
            if valid and action not in UNLISTED:
                line += f"; targets: {', '.join(valid)}"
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
    known = {*state.villagers, *state.dead}
    return Catalog(
        targets,
        unavailable,
        tuple(sorted(registry.items)),
        seen_stores,
        tuple(sorted(known - {villager.id})),
        tuple(sorted(known)),
        tuple(law.id for law in view.known_laws(villager)),
        partial(payload_problem, ctx, state),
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
    """Why the topic and payload of `step` are wrong, or None (REQ-SOC-005)."""
    if step.action != "call_meeting":
        given = [k for k in ("topic", "payload") if getattr(step, k) is not None]
        return f"steps[{i}].{given[0]}: only call_meeting takes {given[0]}" if given else None
    if step.topic is None:
        return f"steps[{i}].topic: call_meeting needs topic, one of {', '.join(MEETING_TOPICS)}"
    if step.payload is None:
        return f"steps[{i}].payload: call_meeting needs payload, what is proposed"
    problem = catalog.payload_check(step.topic, step.payload) if catalog.payload_check else None
    return None if problem is None else f"steps[{i}].payload: {problem}"


def check_plan(plan: Plan, catalog: Catalog, max_steps: int) -> str | None:
    """None if every step's action and target is in `catalog`; else the first problem."""
    if len(plan.steps) > max_steps:
        return f"steps: at most {max_steps} steps, got {len(plan.steps)}"
    for i, step in enumerate(plan.steps):
        where = f"steps[{i}].target"
        if step.item is not None and step.action not in HAS_ITEM | AT_STORE:
            return f"steps[{i}].item: {step.action} takes no item (only give does)"
        if step.action in HAS_TEXT and not (step.text and step.text.strip()):
            return f"steps[{i}].text: {step.action} needs the notice in text"
        if not catalog.law_vocabulary and step.action in LAW_ACTIONS:
            return f"steps[{i}].action: {step.action} is not an action you can use"
        problem = _claim_problem(step, i, catalog) or _meeting_problem(step, i, catalog)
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


def plan_schema(catalog: Catalog, limit: int) -> dict[str, Any]:
    """`Plan`'s JSON schema with each step's target and item limited to what `catalog` allows
    (ADR-0021 §2). Constrained decoding then cannot invent an id; `check_plan` stays the
    authority on which action takes which target."""
    schema = copy.deepcopy(Plan.model_json_schema())
    props = schema["$defs"]["Step"]["properties"]
    targets = sorted({t for valid in catalog.targets.values() for t in valid})
    props["target"] = nullable_enum(targets, limit, props["target"])
    props["item"] = nullable_enum(sorted(catalog.items), limit, props["item"])
    props["about"] = nullable_enum(sorted(catalog.villagers), limit, props["about"])
    props["victim"] = nullable_enum(sorted(catalog.victims), limit, props["victim"])
    if not catalog.law_vocabulary:
        props["act"]["anyOf"][0]["enum"] = list(M3B_CLAIM_ACTS)
        for name in LAW_FIELDS:
            del props[name]
        props["action"]["enum"] = [a for a in props["action"]["enum"] if a not in LAW_ACTIONS]
        return schema
    props["law_id"] = nullable_enum(sorted(catalog.laws), limit, props["law_id"])
    return schema
