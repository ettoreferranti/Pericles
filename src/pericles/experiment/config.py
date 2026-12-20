"""experiment.yaml → a validated Experiment, and its starting world (REQ-EXP-001; ADR-0016 §5)."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)

from pericles.agents.config import AgentConfig
from pericles.agents.prompt import TemplateError, load_template
from pericles.core import inspection
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.construction import site_problem
from pericles.core.content.loader import ContentError, read_yaml
from pericles.core.content.registry import Registry, base_pack_path, load_registry
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import bundle_weight
from pericles.core.laws import CHANGE_KEYS, Law, law_problem
from pericles.core.mapgen import Band, MapParams, Vein, generate_map, start_area, validate
from pericles.core.nodes import place_nodes
from pericles.core.state import Goal, Villager, WorldState
from pericles.experiment.defaults import default_settings_mapping
from pericles.experiment.models import assign_models
from pericles.experiment.settings import (
    SettingsError,
    agent_config_from_mapping,
    as_mapping,
    engine_config_from_mapping,
    llm_config_from_mapping,
    llm_config_to_mapping,
    values_for,
)
from pericles.experiment.traits import draw_traits
from pericles.llm.config import LLMConfig

SECTIONS = (
    "seed",
    "packs",
    "map",
    "population",
    "knowledge",
    "buildings",
    "run",
    "laws",
    "goals",
    "engine",
    "agents",
    "llm",
)
REQUIRED = ("seed", "map", "population", "run")
BASE = "base"
ID = r"^[a-z][a-z0-9_]*$"


class ExperimentError(ValueError):
    """An experiment file is invalid; the message starts with the dotted field path."""


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class VillagerSpec(_Spec):
    id: Annotated[StrictStr, Field(pattern=ID)]
    name: Annotated[StrictStr, Field(min_length=1)]
    sex: StrictStr | None = None
    age_days: Annotated[StrictInt, Field(ge=0)]
    traits: tuple[StrictStr, ...] | None = None
    skills: dict[StrictStr, Annotated[StrictFloat | StrictInt, Field(ge=0)]] = Field(
        default_factory=dict
    )
    knowledge: tuple[StrictStr, ...] = ()
    model: StrictStr | None = None
    inventory: dict[StrictStr, Annotated[StrictInt, Field(gt=0)]] = Field(default_factory=dict)


class KnowledgeSpec(_Spec):
    restricted: tuple[StrictStr, ...] = ()


class BuildingSpec(_Spec):
    kind: Annotated[StrictStr, Field(pattern=ID)]
    ownership: Literal["communal", "personal"]
    owner: Annotated[StrictStr, Field(pattern=ID)] | None = None
    stock: dict[StrictStr, Annotated[StrictInt, Field(gt=0)]] = Field(default_factory=dict)
    complete: StrictBool = True  # false: an unfinished communal site, as a meeting would place it


class RunSpec(_Spec):
    days: Annotated[StrictInt, Field(gt=0)]
    snapshot_every_days: Annotated[StrictInt, Field(gt=0)]


class ScopeSpec(_Spec):
    building_type: StrictStr | None = None
    building_tag: StrictStr | None = None
    not_may_use: StrictBool | None = None


class PenaltySpec(_Spec):
    kind: StrictStr
    items: dict[StrictStr, StrictInt]
    beneficiary: StrictStr


class RuleSpec(_Spec):
    hook: StrictStr
    action: StrictStr
    scope: ScopeSpec | None = None


class LawSpec(_Spec):
    """A law as written in the experiment: Law.to_dict without id, version, author and tick."""

    text: StrictStr
    mode: StrictStr
    penalty: PenaltySpec | None = None
    rule: RuleSpec | None = None


class InitialLawSpec(LawSpec):
    ref: Annotated[StrictStr, Field(pattern=ID)]


class ChangeSpec(_Spec):
    """An amendment: any of the law's text, mode, penalty and rule; `null` clears the last two."""

    text: StrictStr | None = None
    mode: StrictStr | None = None
    penalty: PenaltySpec | None = None
    rule: RuleSpec | None = None


class ScheduledLawSpec(_Spec):
    day: Annotated[StrictInt, Field(ge=1)]  # 1-based, like the chronicle's "Day 1"
    hour: Annotated[StrictInt | StrictFloat, Field(ge=0, lt=24)]
    op: Literal["enact", "amend", "repeal"]
    ref: Annotated[StrictStr, Field(pattern=ID)]  # enact: the name given; else the law named
    law: LawSpec | None = None
    change: ChangeSpec | None = None


class LawsSection(_Spec):
    initial: tuple[InitialLawSpec, ...] = ()
    schedule: tuple[ScheduledLawSpec, ...] = ()


@dataclass(frozen=True)
class LawChange:
    """One scheduled authority change, due at the start of `tick`. `ref` is the experimenter's
    name for the law: given by an enact, looked up by an amend or repeal."""

    tick: int
    op: str
    ref: str
    law: Law | None = None
    change: dict[str, Any] | None = None


@dataclass(frozen=True)
class InitialLaw:
    ref: str
    law: Law


@dataclass(frozen=True)
class LawsSpec:
    """The authority's laws: `initial` are enacted at tick 0, then `schedule` (in tick order,
    ties in file order) as each tick comes. The engine assigns law ids, so the experiment names
    its laws by `ref`, unique across the file; an amend or repeal names a ref enacted earlier."""

    initial: tuple[InitialLaw, ...] = ()
    schedule: tuple[LawChange, ...] = ()

    @property
    def agency_removed(self) -> bool:
        """Whether any law of the authority blocks acts (mode `block`)."""
        enacted = [
            *(i.law for i in self.initial),
            *(c.law for c in self.schedule if c.law is not None),
        ]
        amended = [c.change for c in self.schedule if c.change is not None]
        return any(law.mode == "block" for law in enacted) or any(
            change.get("mode") == "block" for change in amended
        )


@dataclass(frozen=True)
class Experiment:
    seed: int
    packs: tuple[Path, ...]
    map: MapParams
    population: tuple[VillagerSpec, ...]
    run: RunSpec
    engine: EngineConfig
    agents: AgentConfig
    llm: LLMConfig
    registry: Registry
    resolved: dict[str, Any]
    restricted: frozenset[str] = frozenset()
    buildings: tuple[BuildingSpec, ...] = ()
    laws: LawsSpec = LawsSpec()
    goals: tuple[str, ...] = ()


def _path(loc: Sequence[int | str]) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in loc)


def _pydantic(model: type[_Spec], data: object, where: str) -> Any:
    if not isinstance(data, Mapping):
        raise ExperimentError(f"{where}: expected a mapping")
    try:
        return model.model_validate(data)
    except ValidationError as error:
        first = error.errors()[0]
        raise ExperimentError(f"{where}{_path(first['loc'])}: {first['msg']}") from None


def _list(data: object, where: str) -> list[Any]:
    if not isinstance(data, list):
        raise ExperimentError(f"{where}: expected a list")
    return data


def _packs(data: object, base_dir: Path) -> tuple[Path, ...]:
    raw = [BASE] if data is None else data
    if not isinstance(raw, list) or not raw or not all(isinstance(p, str) for p in raw):
        raise ExperimentError("packs: expected a non-empty list of pack paths")
    return tuple(base_pack_path() if p == BASE else (base_dir / p).resolve() for p in raw)


def _registry(packs: tuple[Path, ...]) -> Registry:
    try:
        return load_registry(list(packs))
    except (ContentError, OSError) as error:
        raise ExperimentError(f"packs: {error}") from None


REPLACED_WHOLE = ("calendar",)


def merged(section: str, data: object) -> dict[str, Any]:
    """The packaged defaults for `section` overridden key by key, one level deep.

    A nested mapping (such as `act_at`) merges with the default mapping; `calendar` replaces
    the default calendar whole (ADR-0016 §5)."""
    defaults = dict(default_settings_mapping()[section])
    overrides = {} if data is None else dict(as_mapping(data, section))
    out = dict(defaults)
    for key, value in overrides.items():
        default = out.get(key)
        if (
            key not in REPLACED_WHOLE
            and isinstance(value, Mapping)
            and isinstance(default, Mapping)
        ):
            out[key] = {**default, **value}
        else:
            out[key] = value
    return out


def _map(data: object, registry: Registry, engine: EngineConfig) -> MapParams:
    raw = as_mapping(data, "map")
    values = values_for(MapParams, raw, "map", nested={"bands", "veins"})

    def parts(key: str, cls: type[Any]) -> tuple[Any, ...]:
        items = _list(raw.get(key, []), f"map.{key}")
        return tuple(
            cls(**values_for(cls, as_mapping(item, f"map.{key}[{i}]"), f"map.{key}[{i}]", set()))
            for i, item in enumerate(items)
        )

    params = MapParams(**values, bands=parts("bands", Band), veins=parts("veins", Vein))
    tiles = params.width * params.height
    if tiles > engine.max_map_tiles:
        raise ExperimentError(
            f"map: {params.width} × {params.height} = {tiles} tiles is more than "  # noqa: RUF001
            f"engine.max_map_tiles {engine.max_map_tiles}"
        )
    entry_lists: tuple[tuple[str, Sequence[Band | Vein]], ...] = (
        ("bands", params.bands),
        ("veins", params.veins),
    )
    for key, entries in entry_lists:
        seen: set[str] = set()
        for i, entry in enumerate(entries):
            if entry.terrain in seen:
                raise ExperimentError(
                    f"map.{key}[{i}].terrain: duplicate terrain {entry.terrain!r}"
                )
            seen.add(entry.terrain)
    try:
        validate(params, registry)
    except ValueError as error:
        raise ExperimentError(f"map: {error}") from None
    return params


def _check_engine(engine: EngineConfig, registry: Registry) -> None:
    for name in ("board_building", "town_hall_building", "village_store_building"):
        kind = getattr(engine, name)  # "" means none; anything else must be a building
        if kind and kind not in registry.buildings:
            raise ExperimentError(f"engine.{name}: unknown building {kind!r}")
    store = engine.village_store_building
    if store and not registry.buildings[store].storage:
        raise ExperimentError(f"engine.village_store_building: {store!r} has no storage")


def _check_witness_radii(engine: EngineConfig, agents: AgentConfig) -> None:
    """The engine's detection radii copy the agents' witness radii: they must not disagree."""
    for name in ("witness_radius", "watch_radius"):
        if getattr(engine, name) != getattr(agents, name):
            raise ExperimentError(f"engine.{name} must equal agents.{name}")


def _check_tax_pcts(engine: EngineConfig, agents: AgentConfig) -> None:
    """A tax share the menu offers must be one core accepts."""
    if agents.intent_tax_pcts[-1] > engine.max_tax_pct:
        raise ExperimentError(
            f"agents.intent_tax_pcts: at most engine.max_tax_pct {engine.max_tax_pct}"
        )


def _check_agents(agents: AgentConfig, registry: Registry) -> None:
    for name, attribute in (("house_building", "housing"), ("store_building", "storage")):
        kind = getattr(agents, name)
        if kind not in registry.buildings:
            raise ExperimentError(f"agents.{name}: unknown building {kind!r}")
        if not getattr(registry.buildings[kind], attribute):
            raise ExperimentError(f"agents.{name}: {kind!r} has no {attribute}")
    try:
        load_template(agents.plan_template)
    except TemplateError as error:
        raise ExperimentError(f"agents.plan_template: {error}") from None


def _skills(registry: Registry) -> set[str]:
    named = {a.skill for a in registry.actions.values()}
    named |= {a.requires.skill for a in registry.actions.values()}
    named |= {r.skill for r in registry.recipes.values()}
    return {skill for skill in named if skill}


def _population(data: object, registry: Registry, engine: EngineConfig) -> tuple[VillagerSpec, ...]:
    skills = _skills(registry)
    known = registry.all_ids()
    specs: list[VillagerSpec] = []
    entries = _list(data, "population")
    if not entries:
        raise ExperimentError("population: expected at least one villager")
    for i, entry in enumerate(entries):
        where = f"population[{i}]"
        spec: VillagerSpec = _pydantic(VillagerSpec, entry, where)
        if any(s.id == spec.id for s in specs):
            raise ExperimentError(f"{where}.id: duplicate id {spec.id!r}")
        if spec.sex is not None and spec.sex not in engine.sexes:
            raise ExperimentError(f"{where}.sex: must be one of {engine.sexes}")
        for j, trait in enumerate(spec.traits or ()):
            if trait not in registry.traits:
                raise ExperimentError(f"{where}.traits[{j}]: unknown trait {trait!r}")
        for skill in sorted(spec.skills):
            if skill not in skills:
                raise ExperimentError(f"{where}.skills.{skill}: unknown skill")
            if spec.skills[skill] > engine.max_skill:
                raise ExperimentError(
                    f"{where}.skills.{skill}: at most max_skill {engine.max_skill}"
                )
        for j, ident in enumerate(spec.knowledge):
            if ident not in known:
                raise ExperimentError(f"{where}.knowledge[{j}]: unknown id {ident!r}")
        for item in sorted(spec.inventory):
            if item not in registry.items:
                raise ExperimentError(f"{where}.inventory.{item}: unknown item")
        if bundle_weight(registry, spec.inventory) > engine.carry_limit:
            raise ExperimentError(
                f"{where}.inventory: weighs more than carry_limit {engine.carry_limit}"
            )
        specs.append(spec)
    return tuple(specs)


def _restricted(data: object, registry: Registry) -> tuple[str, ...]:
    """Recipe or building ids kept out of the common manual (SOC-003 AC3, ECO-003 AC3)."""
    spec: KnowledgeSpec = _pydantic(KnowledgeSpec, {} if data is None else data, "knowledge")
    teachable = set(registry.recipes) | set(registry.buildings)
    for i, ident in enumerate(spec.restricted):
        if ident not in teachable:
            raise ExperimentError(f"knowledge.restricted[{i}]: unknown id {ident!r}")
    return spec.restricted


def _buildings(
    data: object, registry: Registry, population: Sequence[VillagerSpec]
) -> tuple[BuildingSpec, ...]:
    specs: list[BuildingSpec] = []
    for i, entry in enumerate(_list([] if data is None else data, "buildings")):
        where = f"buildings[{i}]"
        spec: BuildingSpec = _pydantic(BuildingSpec, entry, where)
        if spec.kind not in registry.buildings:
            raise ExperimentError(f"{where}.kind: unknown building {spec.kind!r}")
        for item in spec.stock:
            if item not in registry.items:
                raise ExperimentError(f"{where}.stock: unknown item {item!r}")
        if sum(spec.stock.values()) > registry.buildings[spec.kind].storage:
            raise ExperimentError(f"{where}.stock: more than the building holds")
        if spec.ownership == "personal":
            if spec.owner is None:
                raise ExperimentError(f"{where}.owner: a personal building needs an owner")
            if all(spec.owner != v.id for v in population):
                raise ExperimentError(f"{where}.owner: unknown villager {spec.owner!r}")
        elif spec.owner is not None:
            raise ExperimentError(f"{where}.owner: only a personal building has an owner")
        if not spec.complete:
            if spec.ownership != "communal":
                raise ExperimentError(f"{where}.complete: only a communal building can be a site")
            if spec.stock:
                raise ExperimentError(f"{where}.stock: an unfinished site holds nothing")
        specs.append(spec)
    return tuple(specs)


def _building_dict(spec: BuildingSpec) -> dict[str, Any]:
    """The resolved form: `complete` appears only for a site, so earlier configs read the same."""
    data = spec.model_dump(mode="json", exclude_none=True)
    if spec.complete:
        del data["complete"]
    return data


def _goals(data: object) -> tuple[str, ...]:
    goals: list[str] = []
    for i, entry in enumerate(_list([] if data is None else data, "goals")):
        if not isinstance(entry, str) or not entry.strip():
            raise ExperimentError(f"goals[{i}]: expected a non-empty string")
        goals.append(entry.strip())
    return tuple(goals)


def _llm_paths(llm: LLMConfig, base_dir: Path) -> LLMConfig:
    """Fake replies and cache_from resolve against the experiment file (ADR-0017 §9)."""

    def absolute(path: str | None) -> str | None:
        return None if path is None else str((base_dir / path).resolve())

    backends = {
        key: dataclasses.replace(spec, replies=absolute(spec.replies))
        for key, spec in llm.backends.items()
    }
    return dataclasses.replace(llm, backends=backends, cache_from=absolute(llm.cache_from))


def _check_models(population: Sequence[VillagerSpec], engine: EngineConfig, llm: LLMConfig) -> None:
    for i, spec in enumerate(population):
        if spec.model is not None and spec.model not in llm.models:
            raise ExperimentError(
                f"population[{i}].model: unknown model {spec.model!r}; define it under llm.models"
            )
    if engine.adult_model is not None and engine.adult_model not in llm.models:
        raise ExperimentError(
            f"engine.adult_model: unknown model {engine.adult_model!r}; define it under llm.models"
        )


LAW_FIELDS = (
    ("empty text", "text"),
    ("text too long", "text"),
    ("unknown mode", "mode"),
    ("block is", "mode"),
    ("unknown hook", "rule.hook"),
    ("unknown action", "rule.action"),
    ("scope", "rule.scope"),
    ("unknown building", "rule.scope"),
    ("unknown penalty kind", "penalty.kind"),
    ("unknown beneficiary", "penalty.beneficiary"),
    ("the beneficiary", "penalty.beneficiary"),
    ("unknown penalty item", "penalty"),
    ("penalty", "penalty"),
)


def _law_field(problem: str) -> str:
    """The field of a law that `law_problem`'s reason is about."""
    return next((field for start, field in LAW_FIELDS if problem.startswith(start)), "")


def _law_error(where: str, problem: str) -> ExperimentError:
    field = _law_field(problem)
    return ExperimentError(f"{where}{'.' + field if field else ''}: {problem}")


def _law_of(spec: LawSpec) -> Law:
    body = spec.model_dump(exclude_none=True, exclude={"ref"})
    return Law.from_dict({**body, "author": "authority"})


def _at_tick(spec: ScheduledLawSpec, where: str, engine: EngineConfig, days: int) -> int:
    calendar = engine.calendar
    ticks = spec.hour * 60 / calendar.tick_minutes
    if abs(ticks - round(ticks)) > 1e-9:
        raise ExperimentError(
            f"{where}.hour: not a whole number of ticks ({calendar.tick_minutes} minutes each)"
        )
    if spec.day > days:
        raise ExperimentError(f"{where}.day: after the run ({days} days)")
    return (spec.day - 1) * calendar.ticks_per_day + round(ticks)


def _laws(data: object, ctx: Context, engine: EngineConfig, days: int) -> LawsSpec:
    """Parse and check `laws:`. Every law is judged by the engine's own rules, and the
    schedule is replayed in time order so an amend or repeal must name a law that exists then."""
    if data is None:
        return LawsSpec()
    if isinstance(data, Mapping):
        for key in ("initial", "schedule"):
            if data.get(key) is not None:
                _list(data[key], f"laws.{key}")
    section: LawsSection = _pydantic(LawsSection, data, "laws")
    refs: set[str] = set()

    def define(ref: str, where: str) -> None:
        if ref in refs:
            raise ExperimentError(f"{where}.ref: duplicate ref {ref!r}")
        refs.add(ref)

    initial = []
    for i, spec in enumerate(section.initial):
        define(spec.ref, f"laws.initial[{i}]")
        law = _law_of(spec)
        problem = law_problem(ctx, law)
        if problem:
            raise _law_error(f"laws.initial[{i}]", problem)
        initial.append(InitialLaw(spec.ref, law))
    changes: list[LawChange] = []
    for i, entry in enumerate(section.schedule):
        where = f"laws.schedule[{i}]"
        change = _scheduled(entry, where, _at_tick(entry, where, engine, days))
        if change.op == "enact":
            define(change.ref, where)
        changes.append(change)
    live = {i.ref: i.law for i in initial}
    for i in sorted(range(len(changes)), key=lambda i: (changes[i].tick, i)):
        change, where = changes[i], f"laws.schedule[{i}]"
        if change.op == "enact":
            assert change.law is not None
            problem = law_problem(ctx, change.law)
            if problem:
                raise _law_error(f"{where}.law", problem)
            live[change.ref] = change.law
            continue
        current = live.get(change.ref)
        if current is None:
            raise ExperimentError(
                f"{where}.ref: unknown ref {change.ref!r}; an amend or repeal names a law"
                " enacted earlier (initial, or earlier in time) and not yet repealed"
            )
        if change.op == "repeal":
            del live[change.ref]
            continue
        assert change.change is not None
        merged_law = Law.from_dict({**current.to_dict(), **change.change})
        problem = law_problem(ctx, merged_law)
        if problem:
            raise _law_error(f"{where}.change", problem)
        live[change.ref] = merged_law
    return LawsSpec(tuple(initial), tuple(sorted(changes, key=lambda c: c.tick)))


def _scheduled(entry: ScheduledLawSpec, where: str, tick: int) -> LawChange:
    wanted = {"enact": {"law"}, "amend": {"change"}, "repeal": set()}[entry.op]
    given = {"law": entry.law, "change": entry.change}
    for name, value in given.items():
        if value is None and name in wanted:
            raise ExperimentError(f"{where}.{name}: missing for {entry.op}")
        if value is not None and name not in wanted:
            raise ExperimentError(f"{where}.{name}: not for {entry.op}")
    if entry.change is not None:
        change = entry.change.model_dump(exclude_unset=True)
        if not change:
            raise ExperimentError(f"{where}.change: empty change; give one of {CHANGE_KEYS}")
        return LawChange(tick, entry.op, entry.ref, None, change)
    law = None if entry.law is None else _law_of(entry.law)
    return LawChange(tick, entry.op, entry.ref, law)


def experiment_from_mapping(raw: object, base_dir: Path) -> Experiment:
    if not isinstance(raw, Mapping):
        raise ExperimentError("experiment: expected a mapping")
    for key in raw:
        if not isinstance(key, str):
            raise ExperimentError(f"experiment: setting names must be strings, got {key!r}")
    for key in sorted(raw):
        if key not in SECTIONS:
            raise ExperimentError(f"{key}: unknown section")
    for key in REQUIRED:
        if key not in raw:
            raise ExperimentError(f"{key}: missing")
    seed = raw["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ExperimentError("seed: expected an integer")
    try:
        packs = _packs(raw.get("packs"), base_dir)
        registry = _registry(packs)
        engine_data = merged("engine", raw.get("engine"))
        agents_data = merged("agents", raw.get("agents"))
        engine = engine_config_from_mapping(engine_data, "engine")
        agents = agent_config_from_mapping(agents_data, "agents")
        llm = _llm_paths(llm_config_from_mapping(merged("llm", raw.get("llm")), "llm"), base_dir)
        _check_agents(agents, registry)
        _check_engine(engine, registry)
        _check_witness_radii(engine, agents)
        _check_tax_pcts(engine, agents)
        params = _map(raw["map"], registry, engine)
        population = _population(raw["population"], registry, engine)
        _check_models(population, engine, llm)
        population = assign_models(population, engine.adult_age_days, llm.assign, seed)
        try:
            population = tuple(
                draw_traits(population, sorted(registry.traits), agents.drawn_traits, seed)
            )
        except ValueError as error:
            raise ExperimentError(f"agents.{error}") from None
        restricted = _restricted(raw.get("knowledge"), registry)
        buildings = _buildings(raw.get("buildings"), registry, population)
        goals = _goals(raw.get("goals"))
        run: RunSpec = _pydantic(RunSpec, raw["run"], "run")
        laws = _laws(
            raw.get("laws"),
            Context.build(registry, engine, frozenset(restricted)),
            engine,
            run.days,
        )
    except SettingsError as error:
        raise ExperimentError(str(error)) from None
    resolved = {
        "seed": seed,
        "packs": [BASE if p == base_pack_path() else str(p) for p in packs],
        "map": json.loads(json.dumps(dataclasses.asdict(params))),
        "population": [spec.model_dump(mode="json", exclude_defaults=True) for spec in population],
        "knowledge": {"restricted": list(restricted)},
        "buildings": [_building_dict(spec) for spec in buildings],
        "run": run.model_dump(mode="json"),
        "engine": engine_data,
        "agents": agents_data,
        "llm": llm_config_to_mapping(llm),
    }
    if goals:
        resolved["goals"] = list(goals)
    if raw.get("laws") is not None:
        resolved["laws"] = _pydantic(LawsSection, raw["laws"], "laws").model_dump(
            mode="json", exclude_unset=True
        )
    return Experiment(
        seed,
        packs,
        params,
        population,
        run,
        engine,
        agents,
        llm,
        registry,
        resolved,
        frozenset(restricted),
        buildings,
        laws,
        goals,
    )


def load_experiment(path: Path) -> Experiment:
    try:
        raw = read_yaml(path)
    except ContentError as error:
        raise ExperimentError(str(error)) from None
    return experiment_from_mapping(raw, path.parent)


def build_world(experiment: Experiment) -> WorldState:
    """Generate the map and nodes, and place the population near the centre (ADR-0016 §5)."""
    registry, engine = experiment.registry, experiment.engine
    tilemap = generate_map(experiment.seed, experiment.map, registry)
    centre = tilemap.start()
    spots = sorted(
        (
            c
            for c in start_area(tilemap.width, tilemap.height, experiment.map.start_radius)
            if registry.terrains[tilemap.terrain_at(c)].walkable
        ),
        key=lambda c: (centre.manhattan(c), c.y, c.x),
    )
    if not spots:
        raise ExperimentError("map.start_radius: the start area has no walkable tile")
    ticks = engine.calendar.ticks_per_day
    villagers = []
    for i, spec in enumerate(experiment.population):
        adult = spec.age_days >= engine.adult_age_days
        villager = Villager(
            spec.id,
            spec.name,
            spots[i % len(spots)],
            skills={k: float(v) for k, v in spec.skills.items()},
            knowledge=set(spec.knowledge),
            traits=spec.traits or (),
            sex=spec.sex,
            born_tick=-spec.age_days * ticks,
            adult=adult,
            model=spec.model if adult else None,
        )
        for item, qty in sorted(spec.inventory.items()):
            villager.inventory.add(registry, item, qty)
        villagers.append(villager)
    nodes = place_nodes(experiment.seed, tilemap, registry)
    state = WorldState.new(experiment.seed, tilemap, villagers, nodes)
    _place_buildings(experiment, state, centre)
    for text in experiment.goals:
        state.next_goal += 1
        goal = Goal(f"goal-{state.next_goal}", text, "scenario", 0)
        state.goals[goal.id] = goal
    return state


def _place_buildings(experiment: Experiment, state: WorldState, centre: Coord) -> None:
    """Starting buildings stand complete (a site excepted), nearest the start, in list order."""
    ctx = Context.build(experiment.registry, experiment.engine, experiment.restricted)
    tilemap = state.tilemap
    origins = sorted(
        (Coord(x, y) for y in range(tilemap.height) for x in range(tilemap.width)),
        key=lambda c: (centre.manhattan(c), c.y, c.x),
    )
    for i, spec in enumerate(experiment.buildings):
        definition = experiment.registry.buildings[spec.kind]
        origin = next((o for o in origins if site_problem(ctx, state, definition, o) is None), None)
        if origin is None:
            raise ExperimentError(f"buildings[{i}]: no free place near the start")
        owners = (spec.owner,) if spec.owner is not None else ()
        ident = f"b{state.next_building}"
        state.next_building += 1
        building = Building(
            ident,
            spec.kind,
            origin,
            Ownership(spec.ownership, owners),
            # a finished building as construction leaves it, or a site with no work or materials in
            work_done=float(definition.build_work) if spec.complete else 0.0,
            complete=spec.complete,
        )
        for item, qty in spec.stock.items():
            building.storage.add(experiment.registry, item, qty)
        state.buildings[ident] = building
    inspection.seed_views(state)  # after stocking, so the owners' first views include it
