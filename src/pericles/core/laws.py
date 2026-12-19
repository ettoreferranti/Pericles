"""Laws, their versions and who knows them (REQ-SOC-007, REQ-SOC-008).

A law is enacted, amended (a new version, same id) or repealed, each with an event and a
`law_posted` board notice. Superseded and repealed versions are kept in `state.law_history`
so that `law_at` can say which version was in force at any tick. What a villager knows of the
laws is `state.law_knowledge` (villager -> law id -> highest version seen).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from pericles.core import board, buildings, life, offices
from pericles.core.context import Context
from pericles.core.events import EventSink
from pericles.core.state import WorldState

HOOKS = ("forbid", "tax", "quota")
TAX_SOURCES = ("gather", "craft")
TAX_BENEFICIARIES = ("village", "office")
RULE_ACTIONS = ("take", "eat", "gather", "deposit", "build", "craft")
AUTHORS = ("villagers", "authority")
MODES = ("by_villagers", "on_detection", "certain", "block")
PENALTY_KINDS = ("fine", "confiscate")
BENEFICIARIES = ("victim", "village", "authority")
CHANGE_KEYS = ("text", "mode", "penalty", "rule")
# How a villager learned a law; named for the board module, not spelled as a content id
HOW_BOARD = board.__name__.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class Scope:
    """Where a rule applies: one building kind, one building tag, or places the actor may not
    use (`not_may_use` true). Exactly one field must be set; `law_problem` enforces it, and
    to_dict/from_dict keep whatever was given so a malformed scope is never silently changed."""

    building_type: str | None = None
    building_tag: str | None = None
    not_may_use: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.building_type is not None:
            data["building_type"] = self.building_type
        if self.building_tag is not None:
            data["building_tag"] = self.building_tag
        if self.not_may_use is not None:
            data["not_may_use"] = self.not_may_use
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Scope:
        building_type = data.get("building_type")
        building_tag = data.get("building_tag")
        return cls(
            None if building_type is None else str(building_type),
            None if building_tag is None else str(building_tag),
            data.get("not_may_use"),  # kept as given; `law_problem` rejects a non-bool
        )


@dataclass(frozen=True)
class Rule:
    """What counts as a violation (`forbid`, `quota`) or is taxed (`tax`): a `hook` on an `action`,
    within an optional `scope`. A `tax` also has `pct`, a `beneficiary` (`office` names its
    `office`) and optionally an `item`; a `quota` has an `item` and `per_day`. `law_problem`
    rejects a field that belongs to another hook."""

    hook: str
    action: str
    scope: Scope | None = None
    item: str | None = None
    pct: int | None = None
    beneficiary: str | None = None
    office: str | None = None
    per_day: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "hook": self.hook,
            "action": self.action,
            "scope": None if self.scope is None else self.scope.to_dict(),
        }
        for key in _EXTRA_KEYS:
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Rule:
        scope = data.get("scope")
        return cls(
            str(data["hook"]),
            str(data["action"]),
            None if scope is None else Scope.from_dict(scope),
            **{key: data[key] for key in _EXTRA_KEYS if data.get(key) is not None},
        )


# The optional Rule keys written only when set, so a stored forbid rule serialises as it always did
_EXTRA_KEYS = ("item", "pct", "beneficiary", "office", "per_day")


@dataclass(frozen=True)
class Penalty:
    """What a violation costs: `fine` or `confiscate` of `items`, paid to `beneficiary`."""

    kind: str
    items: tuple[tuple[str, int], ...]
    beneficiary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "items": {item: qty for item, qty in sorted(self.items)},
            "beneficiary": self.beneficiary,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Penalty:
        items = tuple(sorted((str(i), int(q)) for i, q in data["items"].items()))
        return cls(str(data["kind"]), items, str(data["beneficiary"]))


@dataclass(frozen=True)
class Law:
    id: str
    version: int
    text: str
    author: str
    enacted_tick: int
    mode: str
    penalty: Penalty | None = None
    rule: Rule | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "text": self.text,
            "author": self.author,
            "enacted_tick": self.enacted_tick,
            "mode": self.mode,
            "penalty": None if self.penalty is None else self.penalty.to_dict(),
            "rule": None if self.rule is None else self.rule.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Law:
        penalty = data.get("penalty")
        rule = data.get("rule")
        return cls(
            id=str(data.get("id", "")),
            version=int(data.get("version", 1)),
            text=str(data["text"]),
            author=str(data["author"]),
            enacted_tick=int(data.get("enacted_tick", 0)),
            mode=str(data["mode"]),
            penalty=None if penalty is None else Penalty.from_dict(penalty),
            rule=None if rule is None else Rule.from_dict(rule),
        )


def law_problem(ctx: Context, law: Law) -> str | None:
    """The first reason `law` is invalid, or None."""
    if law.author not in AUTHORS:
        return f"unknown author {law.author!r}"
    if law.mode not in MODES:
        return f"unknown mode {law.mode!r}"
    text = law.text.strip()
    if not text:
        return "empty text"
    if len(text) > ctx.config.law_text_max_chars:
        return "text too long"
    if law.author == "villagers" and law.mode == "block":
        return "block is for an authority's laws"
    if law.penalty is not None:
        problem = _penalty_problem(ctx, law)
        if problem:
            return problem
    if law.rule is not None:
        if law.rule.hook == "tax" and law.mode == "block":
            return "a tax law cannot be in block mode"
        return _rule_problem(ctx, law.rule)
    return None


def state_problem(ctx: Context, state: WorldState, law: Law) -> str | None:
    """The first reason `law` cannot be enacted in this world, or None: a village tax needs a
    village store, an office tax an office in force."""
    rule = law.rule
    if rule is None or rule.hook != "tax":
        return None
    if rule.beneficiary == "village" and buildings.village_store(ctx, state) is None:
        return "a village tax needs a village store"
    if rule.beneficiary == "office" and rule.office not in state.offices:
        return f"unknown office {rule.office!r}"
    return None


def _penalty_problem(ctx: Context, law: Law) -> str | None:
    penalty = law.penalty
    assert penalty is not None
    if penalty.kind not in PENALTY_KINDS:
        return f"unknown penalty kind {penalty.kind!r}"
    if penalty.beneficiary not in BENEFICIARIES:
        return f"unknown beneficiary {penalty.beneficiary!r}"
    if penalty.beneficiary == "authority" and law.author != "authority":
        return "the beneficiary authority is for an authority's laws"
    if not penalty.items:
        return "penalty needs items"
    for item, qty in penalty.items:
        if item not in ctx.registry.items:
            return f"unknown penalty item {item!r}"
        if qty < 1:
            return f"penalty quantity of {item!r} must be at least 1"
    return None


def _rule_problem(ctx: Context, rule: Rule) -> str | None:
    if rule.hook not in HOOKS:
        return f"unknown hook {rule.hook!r}"
    problem = _hook_problem(ctx, rule)
    if problem:
        return problem
    scope = rule.scope
    if scope is None:
        return None
    named = [
        v for v in (scope.building_type, scope.building_tag, scope.not_may_use) if v is not None
    ]
    if len(named) != 1:
        return "scope must name exactly one of building_type, building_tag, not_may_use"
    flag: object = scope.not_may_use
    if flag is not None and not isinstance(flag, bool):
        return "scope not_may_use must be true"
    if scope.not_may_use is False:
        return "scope not_may_use can only be true"
    if scope.building_type is not None and scope.building_type not in ctx.registry.buildings:
        return f"unknown building type {scope.building_type!r}"
    if scope.building_tag is not None and not any(
        scope.building_tag in b.tags for b in ctx.registry.buildings.values()
    ):
        return f"unknown building tag {scope.building_tag!r}"
    return None


_TEXT_KEYS = ("item", "beneficiary", "office")
_COUNT_KEYS = ("pct", "per_day")


def _hook_problem(ctx: Context, rule: Rule) -> str | None:
    """What is wrong with the fields `rule`'s hook takes or must not take."""
    for key in _TEXT_KEYS:
        value: object = getattr(rule, key)
        if value is not None and not isinstance(value, str):
            return f"{rule.hook} {key} must be text"
    for key in _COUNT_KEYS:
        value = getattr(rule, key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            return f"{rule.hook} {key} must be a whole number"
    if rule.hook == "forbid":
        own: tuple[str, ...] = ()
        if rule.action not in RULE_ACTIONS:
            return f"unknown action {rule.action!r}"
    elif rule.hook == "tax":
        own = ("item", "pct", "beneficiary", "office")
        problem = _tax_problem(ctx, rule)
        if problem:
            return problem
    else:
        own = ("item", "per_day")
        problem = _quota_problem(ctx, rule)
        if problem:
            return problem
    for key in _EXTRA_KEYS:
        if key not in own and getattr(rule, key) is not None:
            return f"a {rule.hook} rule cannot have {key}"
    return None


def _tax_problem(ctx: Context, rule: Rule) -> str | None:
    if rule.action not in TAX_SOURCES:
        return f"unknown action {rule.action!r}"
    if rule.action == "gather" and rule.scope is not None:
        return "a gather tax cannot have a scope"
    top = ctx.config.max_tax_pct
    if not isinstance(rule.pct, int) or not 1 <= rule.pct <= top:
        return f"tax pct must be in 1..{top}"
    if rule.beneficiary not in TAX_BENEFICIARIES:
        return f"unknown beneficiary {rule.beneficiary!r}"
    if rule.beneficiary == "office" and not rule.office:
        return "an office tax needs an office"
    if rule.beneficiary == "village" and rule.office is not None:
        return "a village tax cannot name an office"
    if rule.item is not None and rule.item not in ctx.registry.items:
        return f"unknown item {rule.item!r}"
    return None


def _quota_problem(ctx: Context, rule: Rule) -> str | None:
    if rule.action != "take":
        return f"unknown action {rule.action!r}"
    if rule.item is None:
        return "a quota needs an item"
    if rule.item not in ctx.registry.items:
        return f"unknown item {rule.item!r}"
    if not isinstance(rule.per_day, int) or rule.per_day < 1:
        return "quota per_day must be at least 1"
    return None


def _publish(
    sink: EventSink,
    law: Law,
    kind: str,
    change: str,
    by: str,
    meeting: str | None,
) -> None:
    if kind == "law_repealed":
        sink.emit(kind, law_id=law.id, version=law.version, by=by, meeting=meeting)
    else:
        sink.emit(kind, law=law.to_dict(), by=by, meeting=meeting)
    sink.emit("law_posted", law_id=law.id, version=law.version, change=change)


def _announce(ctx: Context, state: WorldState, law: Law, sink: EventSink) -> None:
    if ctx.config.law_awareness != "universal":
        return
    for villager_id in sorted(state.villagers):
        if state.villagers[villager_id].adult:
            learn(state, villager_id, law.id, law.version, "universal", sink)


def enact(
    ctx: Context,
    state: WorldState,
    law: Law,
    by: str,
    meeting: str | None,
    sink: EventSink,
) -> str | None:
    """Enact `law` as version 1 under the next id `law-<n>`; return a rejection reason or None."""
    candidate = replace(law, author=by)
    problem = law_problem(ctx, candidate) or state_problem(ctx, state, candidate)
    if problem:
        return problem
    state.next_law += 1
    enacted = replace(
        candidate,
        id=f"law-{state.next_law}",
        version=1,
        text=candidate.text.strip(),
        enacted_tick=state.tick,
    )
    state.laws[enacted.id] = enacted
    _publish(sink, enacted, "law_enacted", "enacted", by, meeting)
    _announce(ctx, state, enacted, sink)
    return None


def amend(
    ctx: Context,
    state: WorldState,
    law_id: str,
    change: Mapping[str, Any],
    by: str,
    meeting: str | None,
    sink: EventSink,
) -> str | None:
    """Amend law `law_id` with `change` (any of text, mode, penalty, rule), as the next version
    under the same id. The amended law is judged as `by`'s own. Return a reason or None."""
    current = state.laws.get(law_id)
    if current is None:
        return "unknown law"
    if not change:
        return "empty change"
    unknown = sorted(set(change) - set(CHANGE_KEYS))
    if unknown:
        return f"unknown change {unknown[0]!r}"
    merged = current.to_dict()
    merged.update(change)
    merged["author"] = by
    candidate = Law.from_dict(merged)
    problem = law_problem(ctx, candidate) or state_problem(ctx, state, candidate)
    if problem:
        return problem
    amended = replace(
        candidate,
        id=law_id,
        version=current.version + 1,
        text=candidate.text.strip(),
        enacted_tick=state.tick,
    )
    state.law_history.append(current)
    state.laws[law_id] = amended
    _publish(sink, amended, "law_amended", "amended", by, meeting)
    _announce(ctx, state, amended, sink)
    return None


def repeal(
    ctx: Context,
    state: WorldState,
    law_id: str,
    by: str,
    meeting: str | None,
    sink: EventSink,
) -> str | None:
    """Repeal law `law_id`; its last version goes into history with the repeal tick."""
    current = state.laws.pop(law_id, None)
    if current is None:
        return "unknown law"
    state.law_history.append(current)
    state.law_repealed[law_id] = state.tick
    _publish(sink, current, "law_repealed", "repealed", by, meeting)
    if ctx.config.law_awareness == "universal":
        for villager_id in sorted(state.villagers):
            if state.villagers[villager_id].adult:
                forget(state, villager_id, law_id, "universal", sink)
    return None


def learn(
    state: WorldState,
    villager_id: str,
    law_id: str,
    version: int,
    how: str,
    sink: EventSink,
) -> None:
    """Record that `villager_id` knows `law_id` at `version` (the highest seen); no-op if they
    already knew that version or a later one."""
    known = state.law_knowledge.setdefault(villager_id, {})
    if known.get(law_id, 0) >= version:
        return
    known[law_id] = version
    sink.emit("law_learned", villager=villager_id, law_id=law_id, version=version, how=how)


def forget(state: WorldState, villager_id: str, law_id: str, how: str, sink: EventSink) -> None:
    """Record that `villager_id` has heard `law_id` was repealed: they no longer know it. A
    villager who has not heard keeps knowing the law as they last learned it."""
    known = state.law_knowledge.get(villager_id)
    if known is None or law_id not in known:
        return
    del known[law_id]
    sink.emit("law_forgotten", villager=villager_id, law_id=law_id, how=how)


def law_at(state: WorldState, law_id: str, tick: int) -> Law | None:
    """The version of `law_id` in force at `tick`, or None before it was enacted or after its
    repeal."""
    versions = [law for law in state.law_history if law.id == law_id]
    if law_id in state.laws:
        versions.append(state.laws[law_id])
    started = [law for law in versions if law.enacted_tick <= tick]
    if not started:
        return None
    latest = max(started, key=lambda law: law.version)
    repealed = state.law_repealed.get(law_id)
    if (
        repealed is not None
        and tick >= repealed
        and latest.version == max(law.version for law in versions)
    ):
        return None
    return latest


def learn_from_board(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Each awake adult on the town square learns every law in force (`how` is `board`),
    forgets the ones they knew that were repealed, and learns every office in force.

    `state.board_laws_since` holds the tick at which each villager last looked; a villager who
    looked since the latest change (a law enacted, amended or repealed, or an office created,
    always before the tick's step ends) has nothing new to learn and is skipped, so a quiet board
    costs one comparison per villager."""
    if not (state.laws or state.law_repealed or state.offices) or not board.square_tiles(
        ctx, state
    ):
        return
    latest = max([law.enacted_tick for law in state.laws.values()], default=-1)
    created = [office.created_tick for office in state.offices.values()]
    latest = max(latest, *state.law_repealed.values(), *created, -1)
    for villager_id in sorted(state.villagers):
        villager = state.villagers[villager_id]
        if not villager.adult or life.sleeping(villager):
            continue
        if state.board_laws_since.get(villager_id, -1) >= latest:
            continue
        if not board.on_square(ctx, state, villager.pos):
            continue
        for law_id in sorted(state.laws, key=lambda i: (len(i), i)):
            law = state.laws[law_id]
            learn(state, villager_id, law.id, law.version, HOW_BOARD, sink)
        for law_id in sorted(state.law_repealed, key=lambda i: (len(i), i)):
            forget(state, villager_id, law_id, HOW_BOARD, sink)
        for office_id in sorted(state.offices, key=offices.office_order):
            offices.learn_office(state, villager_id, office_id, HOW_BOARD, sink)
        state.board_laws_since[villager_id] = state.tick
