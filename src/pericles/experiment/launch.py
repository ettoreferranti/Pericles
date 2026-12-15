"""Start, continue and advance a run directory from an experiment (ADR-0016 §5-§7)."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pericles.agents.controller import Controller
from pericles.agents.dialogue import Dialogues
from pericles.agents.intentmind import intent_minds
from pericles.agents.meetings import Meetings
from pericles.agents.planmind import plan_minds
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.analysis.metrics import (
    daily_survival,
    llm_usage,
    m3b_metrics,
    m3c_metrics,
    m3d_metrics,
)
from pericles.core.engine import Engine
from pericles.core.state import WorldState
from pericles.experiment.config import Experiment, build_world, experiment_from_mapping
from pericles.experiment.llm import build_backends, open_gateway, replay_source, run_meta
from pericles.experiment.rundir import RunDirectory
from pericles.experiment.runner import AUTHORITY_KEY, Authority, resume, run
from pericles.llm.backend import Backend
from pericles.llm.cache import CacheMiss
from pericles.llm.gateway import BackendUnavailable, Gateway, check_models


@dataclass
class Session:
    run_dir: RunDirectory
    experiment: Experiment
    engine: Engine
    state: WorldState
    controller: Controller
    gateway: Gateway
    authority: Authority = field(init=False)

    def __post_init__(self) -> None:
        self.authority = Authority(self.experiment.laws)

    def close(self) -> None:
        self.gateway.close()
        self.run_dir.close()


def _backends(experiment: Experiment) -> dict[str, Backend]:
    """Build every backend, and check its models unless the run replays a cache.

    A replay needs no model installed (ADR-0017 §5); anything else fails here, before
    anything is written (§11)."""
    backends = build_backends(experiment.llm)
    if experiment.llm.cache != "replay":
        check_models(experiment.llm.models, backends, embedder=experiment.llm.embedder)
    return backends


def _controller(experiment: Experiment, engine: Engine, gateway: Gateway) -> Controller:
    """Scripted minds plus one plan mind per model key (ADR-0018 §1), or in intent mode one intent
    mind per model key (ADR-0026), all sharing one Social
    and the gateway's embedder, if any (ADR-0019). Runs with model minds also get the dialogue
    runner (ADR-0020); scripted-only runs cannot talk."""
    social = Social()
    embed = gateway.embed_all if gateway.embedder else None
    agents = experiment.agents
    limit = experiment.llm.max_enum_values
    build = intent_minds if agents.mind_mode == "intent" else plan_minds
    minds = build(
        experiment.llm.models,
        gateway.complete_all,
        agents,
        experiment.seed,
        social,
        embed,
        limit,
        experiment.llm.roles,
    )
    dialogues = meetings = None
    if minds:
        dialogues = Dialogues(gateway.complete_all, agents, experiment.seed, social, embed, limit)
        meetings = Meetings(gateway.complete_all, agents, experiment.seed, social)
    return scripted_controller(
        engine.context,
        agents,
        minds,
        embed=embed,
        social=social,
        dialogues=dialogues,
        meetings=meetings,
    )


def start(experiment: Experiment, out: Path) -> Session:
    """Build and check everything first, so a run that cannot start leaves no directory."""
    state = build_world(experiment)
    engine = Engine(experiment.registry, experiment.engine, experiment.restricted)
    backends = _backends(experiment)
    if experiment.llm.cache == "replay":  # a resumed replay run already holds its copy
        assert experiment.llm.cache_from is not None
        replay_source(Path(experiment.llm.cache_from))
    existed = out.exists()
    agents = experiment.agents
    templates = {
        "plan": agents.intent_template if agents.mind_mode == "intent" else agents.plan_template,
        "reflect": agents.reflection_template,
        "dialogue": agents.dialogue_template,
    }
    run_dir = RunDirectory.create(
        out,
        experiment.resolved,
        seed=experiment.seed,
        extra={
            **run_meta(experiment.llm),
            "templates": templates,
            "agency_removed": experiment.laws.agency_removed,
        },
    )
    gateway: Gateway | None = None
    try:
        gateway = open_gateway(experiment.llm, backends, run_dir)
        controller = _controller(experiment, engine, gateway)
    except BaseException:
        if gateway is not None:
            gateway.close()
        run_dir.close()
        _remove_created(out, existed)
        raise
    return Session(run_dir, experiment, engine, state, controller, gateway)


def _remove_created(out: Path, existed: bool) -> None:
    """Undo RunDirectory.create: the directory itself goes only if that call made it."""
    if not existed:
        shutil.rmtree(out)
        return
    for child in out.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def stored_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """A run directory's resolved config, read back for a replay or a resume. A config stored
    before M3e has no `agents.mind_mode`; those runs were plan mode, so they stay plan mode
    (user YAML without the key gets the new default, intent, and never comes through here)."""
    stored = dict(config)
    agents = dict(stored.get("agents") or {})
    agents.setdefault("mind_mode", "plan")
    stored["agents"] = agents
    return stored


def reopen(out: Path) -> Session:
    """Continue from the last usable snapshot; the run directory is closed if that fails."""
    run_dir = RunDirectory.open(out)
    gateway: Gateway | None = None
    try:
        experiment = experiment_from_mapping(stored_config(run_dir.config), run_dir.path)
        engine = Engine(experiment.registry, experiment.engine, experiment.restricted)
        backends = _backends(experiment)
        gateway = open_gateway(experiment.llm, backends, run_dir)
        controller = _controller(experiment, engine, gateway)
        state, blob = resume(run_dir, controller.load)
        if gateway.calls is not None:
            gateway.calls.truncate_after(state.tick - 1)
    except BaseException:
        if gateway is not None:
            gateway.close()
        run_dir.close()
        raise
    session = Session(run_dir, experiment, engine, state, controller, gateway)
    session.authority.load(blob.get(AUTHORITY_KEY, {}))
    return session


SCRIPTED = "scripted"  # the metrics group of a villager with no model


def advance(session: Session, days: int | None = None) -> WorldState:
    """Run until `days` in-game days in total (default: run.days); then rewrite the metrics.

    The metrics run through the current tick's day: the last row is the village at the start
    of the current day (ADR-0016 §6)."""
    per_day = session.experiment.engine.calendar.ticks_per_day
    total = session.experiment.run.days if days is None else days
    try:
        session.state = run(
            session.run_dir,
            session.engine,
            session.state,
            session.controller,
            max(session.state.tick, total * per_day),
            session.experiment.run.snapshot_every_days * per_day,
            authority=session.authority,
        )
    except (BackendUnavailable, CacheMiss):
        _write_metrics(session)
        raise
    _write_metrics(session)
    return session.state


def _write_metrics(session: Session) -> None:
    log = session.run_dir.event_log
    last = log.last_tick()
    through = 0 if last is None else last + 1
    events = list(log.events())
    rows = daily_survival(session.run_dir.config, events, through)
    if session.gateway.calls is not None:
        per_day = session.experiment.engine.calendar.ticks_per_day
        rows += llm_usage(rows, session.gateway.calls.records(), per_day)
    calendar = session.experiment.engine.calendar
    state = session.state
    groups = {vid: d.model or SCRIPTED for vid, d in state.dead.items()}
    groups.update((vid, v.model or SCRIPTED) for vid, v in state.villagers.items())
    rows += m3b_metrics(
        events, groups, per_day=calendar.ticks_per_day, tick_minutes=calendar.tick_minutes
    )
    rows += m3c_metrics(
        events,
        groups,
        per_day=calendar.ticks_per_day,
        tick_minutes=calendar.tick_minutes,
        report_window_hours=session.experiment.engine.report_window_hours,
    )
    adults = {r.day: r.value for r in rows if r.metric == "adults"}
    rows += m3d_metrics(
        events,
        groups,
        per_day=calendar.ticks_per_day,
        tick_minutes=calendar.tick_minutes,
        adults=adults,
    )
    session.run_dir.write_metrics(rows)
