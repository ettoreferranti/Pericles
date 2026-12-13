import copy
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Intent
from pericles.core.laws import Law, repeal
from pericles.core.mapgen import TileMap
from pericles.core.state import Villager, WorldState
from pericles.experiment.config import (
    ExperimentError,
    InitialLaw,
    LawChange,
    LawsSpec,
    experiment_from_mapping,
)
from pericles.experiment.launch import advance, reopen, start
from pericles.experiment.rundir import RunDirectory
from pericles.experiment.runner import Authority
from pericles.llm.gateway import BackendUnavailable

PER_DAY = 144  # tick_minutes 10
BASE: dict[str, Any] = {
    "seed": 5,
    "map": {
        "width": 24,
        "height": 24,
        "bands": [
            {"terrain": "grass", "share": 0.6},
            {"terrain": "forest", "share": 0.3},
            {"terrain": "rock", "share": 0.1},
        ],
        "start_terrain": "grass",
        "start_radius": 4,
        "feature_size": 8,
    },
    "population": [
        {"id": "a", "name": "A", "sex": "female", "age_days": 200},
        {"id": "b", "name": "B", "sex": "male", "age_days": 200},
    ],
    "run": {"days": 2, "snapshot_every_days": 1},
    "engine": {
        "calendar": {
            "tick_minutes": 10,
            "day_minutes": 1440,
            "sunrise_minute": 360,
            "sunset_minute": 1200,
            "seasons": [{"name": "year", "days": 40}],
        }
    },
}
NO_TAKING: dict[str, Any] = {
    "text": "No taking from a store you may not use.",
    "mode": "on_detection",
    "penalty": {"kind": "fine", "items": {"berries": 1}, "beneficiary": "victim"},
    "rule": {"hook": "forbid", "action": "take", "scope": {"not_may_use": True}},
}


def with_laws(laws: dict[str, Any] | None) -> dict[str, Any]:
    data = copy.deepcopy(BASE)
    if laws is not None:
        data["laws"] = laws
    return data


def events_of(out: Path, *kinds: str) -> list[Event]:
    run_dir = RunDirectory.open(out)
    try:
        return [e for e in run_dir.event_log.events() if e.kind in kinds]
    finally:
        run_dir.close()


@pytest.mark.req("REQ-SOC-007", "REQ-EXP-004")
def test_scheduled_authority_law_enacted_at_tick(tmp_path: Path) -> None:
    """REQ-SOC-007 AC3, REQ-EXP-004 AC1: initial laws land at tick 0, scheduled ones at their
    tick before anything else, each with its law event and a board notice."""
    laws = {
        "initial": [{"ref": "r1", **NO_TAKING, "text": "First."}],
        "schedule": [
            {
                "day": 2,
                "hour": 6,
                "op": "enact",
                "ref": "r2",
                "law": {**NO_TAKING, "text": "Second."},
            },
            {"day": 2, "hour": 8, "op": "amend", "ref": "r2", "change": {"text": "Two."}},
            {"day": 2, "hour": 10, "op": "repeal", "ref": "r1"},
        ],
    }
    out = tmp_path / "run"
    session = start(experiment_from_mapping(with_laws(laws), tmp_path), out)
    advance(session)
    session.close()
    seen = events_of(out, "law_enacted", "law_amended", "law_repealed", "law_posted")
    got = [(e.tick, e.seq, e.kind) for e in seen]
    assert got == [
        (0, 0, "law_enacted"),
        (0, 1, "law_posted"),
        (PER_DAY + 36, 0, "law_enacted"),
        (PER_DAY + 36, 1, "law_posted"),
        (PER_DAY + 48, 0, "law_amended"),
        (PER_DAY + 48, 1, "law_posted"),
        (PER_DAY + 60, 0, "law_repealed"),
        (PER_DAY + 60, 1, "law_posted"),
    ]
    assert seen[0].data["law"]["author"] == "authority" and seen[0].data["by"] == "authority"
    assert seen[2].data["law"]["id"] == "law-2"
    assert seen[4].data["law"]["text"] == "Two."
    log_ticks = [e.tick for e in events_of(out, "law_enacted")]
    assert log_ticks == [0, PER_DAY + 36]
    seqs = [(e.tick, e.seq) for e in RunDirectory.open(out).event_log.events()]
    assert len(seqs) == len(set(seqs))  # the engine's events were numbered on after


@pytest.mark.req("REQ-EXP-001")
@pytest.mark.parametrize(
    ("laws", "prefix"),
    [
        (
            {
                "schedule": [
                    {
                        "day": 1,
                        "hour": 0,
                        "op": "enact",
                        "ref": "r1",
                        "law": {**NO_TAKING, "rule": {"hook": "forbid", "action": "juggle"}},
                    }
                ]
            },
            "laws.schedule[0].law.rule.action: unknown action",
        ),
        (
            {"initial": [{"ref": "r1", **NO_TAKING, "mode": "soft"}]},
            "laws.initial[0].mode: unknown mode",
        ),
        ({"initial": [{"ref": "r1", **NO_TAKING, "text": " "}]}, "laws.initial[0].text:"),
        (
            {
                "initial": [
                    {
                        "ref": "r1",
                        **NO_TAKING,
                        "penalty": {"kind": "fine", "items": {"gold": 1}, "beneficiary": "victim"},
                    }
                ]
            },
            "laws.initial[0].penalty: unknown penalty item",
        ),
        ({"initial": [{"ref": "r1", **NO_TAKING, "id": "law-9"}]}, "laws.initial[0].id:"),
        ({"initial": "x"}, "laws.initial: expected a list"),
        (
            {"schedule": [{"day": 0, "hour": 0, "op": "repeal", "ref": "r1"}]},
            "laws.schedule[0].day:",
        ),
        (
            {"schedule": [{"day": 1, "hour": 24, "op": "repeal", "ref": "r1"}]},
            "laws.schedule[0].hour:",
        ),
        (
            {"schedule": [{"day": 1, "hour": 0.01, "op": "repeal", "ref": "r1"}]},
            "laws.schedule[0].hour: not a whole number of ticks",
        ),
        (
            {"schedule": [{"day": 3, "hour": 0, "op": "repeal", "ref": "r1"}]},
            "laws.schedule[0].day: after the run",
        ),
        ({"schedule": [{"day": 1, "hour": 0, "op": "bless", "ref": "r1"}]}, "laws.schedule[0].op:"),
        (
            {"schedule": [{"day": 1, "hour": 0, "op": "enact", "ref": "r1"}]},
            "laws.schedule[0].law: missing",
        ),
        (
            {"schedule": [{"day": 1, "hour": 0, "op": "enact", "law": NO_TAKING}]},
            "laws.schedule[0].ref: Field required",
        ),
        ({"initial": [NO_TAKING]}, "laws.initial[0].ref: Field required"),
        ({"initial": [{"ref": "Bad Ref", **NO_TAKING}]}, "laws.initial[0].ref:"),
        (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [{"day": 1, "hour": 0, "op": "enact", "ref": "r1", "law": NO_TAKING}],
            },
            "laws.schedule[0].ref: duplicate ref 'r1'",
        ),
        (
            {"initial": [{"ref": "r1", **NO_TAKING}, {"ref": "r1", **NO_TAKING}]},
            "laws.initial[1].ref: duplicate ref 'r1'",
        ),
        (
            {"schedule": [{"day": 1, "hour": 0, "op": "repeal", "ref": "r1", "law": NO_TAKING}]},
            "laws.schedule[0].law: not for repeal",
        ),
        (
            {"schedule": [{"day": 1, "hour": 0, "op": "repeal", "ref": "r1"}]},
            "laws.schedule[0].ref: unknown ref 'r1'",
        ),
        (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [
                    {"day": 1, "hour": 1, "op": "amend", "ref": "r1", "change": {"mode": "x"}}
                ],
            },
            "laws.schedule[0].change.mode: unknown mode",
        ),
        (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [{"day": 1, "hour": 1, "op": "amend", "ref": "r1", "change": {}}],
            },
            "laws.schedule[0].change:",
        ),
        (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [
                    {"day": 1, "hour": 1, "op": "amend", "ref": "r1", "change": {"id": "z"}}
                ],
            },
            "laws.schedule[0].change.id:",
        ),
        (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [
                    {"day": 1, "hour": 1, "op": "repeal", "ref": "r1"},
                    {"day": 1, "hour": 2, "op": "repeal", "ref": "r1"},
                ],
            },
            "laws.schedule[1].ref: unknown ref 'r1'",
        ),
    ],
)
def test_invalid_law_names_field(tmp_path: Path, laws: dict[str, Any], prefix: str) -> None:
    """AC2: a bad law, change or time is refused at load, naming the field."""
    with pytest.raises(ExperimentError) as caught:
        experiment_from_mapping(with_laws(laws), tmp_path)
    assert str(caught.value).startswith(prefix), str(caught.value)


@pytest.mark.req("REQ-EXP-001")
def test_amend_after_enact_is_valid_in_schedule_order_not_list_order(tmp_path: Path) -> None:
    """AC1: ids are given in order of enactment, so an amend listed first but timed later
    names the law enacted earlier in time."""
    laws = {
        "schedule": [
            {"day": 2, "hour": 0, "op": "amend", "ref": "r1", "change": {"text": "x"}},
            {"day": 1, "hour": 0, "op": "enact", "ref": "r1", "law": NO_TAKING},
        ]
    }
    experiment = experiment_from_mapping(with_laws(laws), tmp_path)
    assert [c.op for c in experiment.laws.schedule] == ["enact", "amend"]


@pytest.mark.req("REQ-SOC-007")
@pytest.mark.req("REQ-SOC-015")
def test_block_sets_agency_removed(tmp_path: Path) -> None:
    """REQ-SOC-007 AC1 / REQ-SOC-015 AC4:
    meta.json says agency_removed when an authority law blocks, else false."""
    blocked = {"mode": "block", "penalty": None}
    cases = {
        "none": (None, False),
        "plain": ({"initial": [{"ref": "r1", **NO_TAKING}]}, False),
        "initial": ({"initial": [{"ref": "r1", **NO_TAKING, **blocked}]}, True),
        "enacted": (
            {
                "schedule": [
                    {
                        "day": 2,
                        "hour": 0,
                        "op": "enact",
                        "ref": "r1",
                        "law": {**NO_TAKING, **blocked},
                    }
                ]
            },
            True,
        ),
        "amended": (
            {
                "initial": [{"ref": "r1", **NO_TAKING}],
                "schedule": [{"day": 2, "hour": 0, "op": "amend", "ref": "r1", "change": blocked}],
            },
            True,
        ),
    }
    for name, (laws, expected) in cases.items():
        out = tmp_path / name
        session = start(experiment_from_mapping(with_laws(laws), tmp_path), out)
        session.close()
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        assert meta["agency_removed"] is expected, name


@pytest.mark.req("REQ-EXP-003")
def test_scheduled_changes_survive_resume(tmp_path: Path) -> None:
    """REQ-EXP-003 AC3: after a resume a change already applied is not applied again, and
    one not yet due still fires."""
    laws = {
        "initial": [{"ref": "r1", **NO_TAKING}],
        "schedule": [
            {
                "day": 1,
                "hour": 2,
                "op": "enact",
                "ref": "r2",
                "law": {**NO_TAKING, "text": "Early."},
            },
            {"day": 2, "hour": 0, "op": "enact", "ref": "r3", "law": {**NO_TAKING, "text": "Due."}},
        ],
    }
    out = tmp_path / "run"
    first = start(experiment_from_mapping(with_laws(laws), tmp_path), out)
    advance(first, 1)
    first.close()
    second = reopen(out)
    assert sorted(second.state.laws) == ["law-1", "law-2"]
    advance(second)
    assert sorted(second.state.laws) == ["law-1", "law-2", "law-3"]
    second.close()
    enacted = events_of(out, "law_enacted")
    assert [(e.tick, e.data["law"]["id"]) for e in enacted] == [
        (0, "law-1"),
        (12, "law-2"),
        (PER_DAY, "law-3"),
    ]


@pytest.mark.req("REQ-EXP-001")
def test_no_laws_section_changes_nothing(tmp_path: Path) -> None:
    """AC1: without `laws:` nothing is enacted and the resolved config has no laws."""
    experiment = experiment_from_mapping(with_laws(None), tmp_path)
    assert experiment.laws.initial == () and experiment.laws.schedule == ()
    assert "laws" not in experiment.resolved
    again = experiment_from_mapping(
        experiment_from_mapping(
            with_laws({"initial": [{"ref": "r1", **NO_TAKING}]}), tmp_path
        ).resolved,
        tmp_path,
    )
    assert len(again.laws.initial) == 1


@pytest.mark.req("REQ-SOC-007")
def test_refs_find_the_law_when_villager_laws_take_ids_first(tmp_path: Path) -> None:
    """AC3: an amend by ref reaches the experiment's own law even when another law took the
    ids between the enact and the amend; the map survives a resume."""
    laws = {
        "initial": [{"ref": "mine", **NO_TAKING}],
        "schedule": [
            {"day": 1, "hour": 1, "op": "amend", "ref": "mine", "change": {"text": "Mine."}},
            {"day": 2, "hour": 0, "op": "repeal", "ref": "mine"},
        ],
    }
    out = tmp_path / "run"
    first = start(experiment_from_mapping(with_laws(laws), tmp_path), out)
    advance(first, 1)
    first.state.next_law += 5  # laws of other authors took ids law-2 .. law-6
    first.close()
    second = reopen(out)
    second.state.next_law += 5
    advance(second)
    second.close()
    seen = events_of(out, "law_amended", "law_repealed")
    assert [(e.kind, e.tick) for e in seen] == [("law_amended", 6), ("law_repealed", PER_DAY)]
    assert seen[1].data["law_id"] == "law-1"


@pytest.mark.req("REQ-EXP-003")
def test_retried_tick_logs_the_law_events_once(tmp_path: Path) -> None:
    """AC3: a tick that fails after the authority ran and is retried in-process logs the law
    events exactly once."""
    laws = {"initial": [{"ref": "r1", **NO_TAKING}]}
    out = tmp_path / "run"
    session = start(experiment_from_mapping(with_laws(laws), tmp_path), out)
    real = session.controller.intents
    calls = {"n": 0}

    def flaky(state: WorldState) -> Sequence[Intent]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise BackendUnavailable("down")
        return real(state)

    session.controller.intents = flaky  # type: ignore[method-assign,assignment]
    with pytest.raises(BackendUnavailable):
        advance(session, 1)
    assert session.state.laws  # the authority had already acted
    advance(session, 1)
    session.close()
    assert [e.tick for e in events_of(out, "law_enacted")] == [0]
    assert [e.tick for e in events_of(out, "law_posted")] == [0]


@pytest.mark.req("REQ-EXP-006")
def test_run_writes_m3c_metrics(tmp_path: Path) -> None:
    """AC1, AC3: a run's metrics file carries the M3c rows computed from its event log; the
    authority law counts under the village group and every group has the violation metrics."""
    out = tmp_path / "run"
    session = start(
        experiment_from_mapping(with_laws({"initial": [{"ref": "r1", **NO_TAKING}]}), tmp_path), out
    )
    advance(session)
    session.close()
    run_dir = RunDirectory.open(out)
    try:
        metrics = {r.metric: r.value for r in run_dir.read_metrics()}
    finally:
        run_dir.close()
    assert metrics["m3c.village.laws.enacted.authority"] == 1.0
    assert metrics["m3c.scripted.violations"] == 0.0
    assert metrics["m3c.scripted.compliance.authority"] == 0.0
    assert metrics["m3d.village.assemblies.held"] == 0.0  # REQ-EXP-006 AC4: the M3d rows too
    assert metrics["m3d.scripted.permissions.abuse"] == 0.0


@pytest.mark.req("REQ-SOC-007")
@pytest.mark.parametrize("op", ["repeal", "amend"])
def test_authority_change_to_a_law_the_villagers_repealed(registry: Registry, op: str) -> None:
    """AC3: a scheduled authority amend or repeal of a law the villagers already repealed does
    not crash the run; it is logged as `authority_change_skipped` with the reason and the run
    carries on (ADR-0024)."""
    tilemap = TileMap(8, 4, ["grass"] * 32, [0.0] * 32)
    state = WorldState.new(1, tilemap, [Villager("o", "Olu", Coord(1, 1))])
    ctx = Engine(registry, EngineConfig()).context
    law = Law("", 1, "No taking.", "authority", 0, "on_detection")
    change = LawChange(5, op, "r1", None, {"text": "Gentler."} if op == "amend" else None)
    authority = Authority(LawsSpec((InitialLaw("r1", law),), (change,)))
    authority.apply(ctx, state)
    assert repeal(ctx, state, "law-1", "villagers", "meeting-1", EventSink(2)) is None
    state.tick = 5
    events = authority.apply(ctx, state)
    (skipped,) = [e.data for e in events if e.kind == "authority_change_skipped"]
    assert skipped == {"ref": "r1", "op": op, "law_id": "law-1", "reason": "unknown law"}
    assert not state.laws
