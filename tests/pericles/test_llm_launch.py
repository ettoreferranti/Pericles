import copy
import json
import socket
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from pydantic import BaseModel, ConfigDict

from pericles.core.events import Event
from pericles.core.intents import Intent
from pericles.core.state import WorldState
from pericles.experiment.cli import main
from pericles.experiment.config import load_experiment
from pericles.experiment.launch import advance, reopen, start
from pericles.experiment.rundir import RunDirectory
from pericles.llm.backend import LLMSetupError
from pericles.llm.cache import CacheMiss, ResponseCache
from pericles.llm.calls import CallRecord
from pericles.llm.config import EmbedderSpec
from pericles.llm.fake import FakeBackend
from pericles.llm.gateway import BackendUnavailable, Gateway
from pericles.llm.types import Message, Request

TINY: dict[str, Any] = {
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
    "run": {"days": 1, "snapshot_every_days": 1},
    "agents": {"mind_mode": "plan"},  # these tests drive plan-format replies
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
GOOD = [{"replies": ['{"pick": 4}']}]
DOWN_AFTER_TWO = [{"replies": ['{"pick": 1}', '{"pick": 2}', {"error": "down"}]}]
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "tired"})


def thought(about: str) -> str:
    """A reflection that adds a memory, adjusts trust in `about` and sets a goal."""
    return json.dumps(
        {
            "memories": [{"text": f"I worked beside {about.upper()}.", "importance": 5}],
            "opinion_updates": [{"villager": about, "trust_delta": 0.2, "note": "steady"}],
            "goals": ["store food"],
        }
    )


# a and b each reflect about the other (an update about oneself is invalid).
THOUGHTS = [
    {"kind": "reflection", "villager": "a", "replies": [thought("b")]},
    {"kind": "reflection", "villager": "b", "replies": [thought("a")]},
]
EMBEDDER = {"embedder": {"backend": "f", "name": "fake-embed"}}
EAT = json.dumps(
    {
        "goal": "eat",
        "steps": [{"action": "eat"}, {"action": "gather", "target": "berries", "qty": 4}],
        "reason": "hungry",
    }
)
URGENT_EAT = {"kind": "plan", "pattern": "\\(urgent\\)", "replies": [EAT]}
LONG_REST = json.dumps(
    {"goal": "rest", "steps": [{"action": "rest", "qty": 12}], "reason": "a long day ahead"}
)


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pick: int


class Asker:
    """Stand-in for a mind: from tick `first` on, every 7 ticks each villager asks the gateway."""

    def __init__(self, gateway: Gateway, first: int = 0) -> None:
        self.gateway = gateway
        self.first = first

    def intents(self, state: WorldState) -> Sequence[Intent]:
        if state.tick % 7 == 0 and state.tick >= self.first:
            self.gateway.complete_all(
                [
                    Request("probe", v, state.tick, "m", (Message("user", v),), state.tick, Probe)
                    for v in sorted(state.villagers)
                ]
            )
        return []

    def observe(self, state: WorldState, events: Sequence[Event]) -> None:
        return None

    def events(self) -> list[tuple[str, dict[str, Any]]]:
        return []

    def to_dict(self) -> dict[str, Any]:
        return {}


def experiment_file(tmp_path: Path, replies: list[Any], **llm: Any) -> Path:
    (tmp_path / "replies.yaml").write_text(yaml.safe_dump(replies), encoding="utf-8")
    data = copy.deepcopy(TINY)
    data["llm"] = {
        "backoff_base_s": 0.001,
        "backoff_max_s": 0.001,
        "max_backend_failures": 2,
        "backends": {"f": {"kind": "fake", "replies": "replies.yaml"}},
        "models": {"m": {"backend": "f", "name": "fake-m"}},
        "assign": {"m": 1.0},
        **llm,
    }
    path = tmp_path / "exp.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def calls_of(session_gateway: Gateway) -> list[CallRecord]:
    assert session_gateway.calls is not None
    return list(session_gateway.calls.records())


@pytest.mark.req("REQ-LLM-009")
def test_a_backend_that_stays_down_stops_advance_writes_metrics_and_resumes(
    tmp_path: Path,
) -> None:
    """AC1: advance stops at a tick boundary with metrics written, and reopen continues."""
    out = tmp_path / "out"
    session = start(load_experiment(experiment_file(tmp_path, DOWN_AFTER_TWO)), out)
    session.controller = cast(Any, Asker(session.gateway))
    with pytest.raises(BackendUnavailable, match="2 failures in a row"):
        advance(session)
    assert session.run_dir.event_log.last_tick() == 6
    assert {r.day for r in session.run_dir.read_metrics()} == {0}
    session.close()

    (tmp_path / "replies.yaml").write_text(yaml.safe_dump(GOOD), encoding="utf-8")
    again = reopen(out)
    again.controller = cast(Any, Asker(again.gateway))
    advance(again)
    assert again.run_dir.event_log.last_tick() == 143
    rows = calls_of(again.gateway)
    assert not any((r.error or "").startswith("backend:") for r in rows)
    assert Counter(r.tick for r in rows) == {t: 2 for t in range(0, 144, 7)}
    assert {r.day for r in again.run_dir.read_metrics()} == {0, 1}
    again.close()


@pytest.mark.req("REQ-LLM-005")
def test_a_cache_miss_also_writes_the_metrics_before_it_propagates(tmp_path: Path) -> None:
    """AC1: a replay miss mid-run keeps the run resumable and its metrics current."""
    empty = tmp_path / "empty.sqlite"
    ResponseCache(empty, "record").close()
    path = experiment_file(tmp_path, GOOD, cache="replay", cache_from="empty.sqlite")
    session = start(load_experiment(path), tmp_path / "out")
    session.controller = cast(Any, Asker(session.gateway, first=7))
    with pytest.raises(CacheMiss):
        advance(session)
    assert session.run_dir.event_log.last_tick() == 6
    assert {r.day for r in session.run_dir.read_metrics()} == {0}
    session.close()


@pytest.mark.req("REQ-LLM-009")
def test_reopen_drops_call_rows_from_ticks_that_will_run_again(tmp_path: Path) -> None:
    """AC1: rows at or after the resume tick are removed; earlier rows stay."""
    out = tmp_path / "out"
    session = start(load_experiment(experiment_file(tmp_path, GOOD)), out)
    advance(session)  # to tick 144, snapshot at 144
    assert session.gateway.calls is not None
    ran = [r.tick for r in calls_of(session.gateway)]  # the plan minds' own calls
    assert ran and max(ran) < 144
    for tick in (143, 144, 200):
        session.gateway.calls.append(
            CallRecord(
                tick,
                "a",
                "probe",
                "m",
                "f",
                "fake-m",
                "h",
                1,
                1,
                0.0,
                True,
                None,
                1,
                False,
                None,
                "{}",
            )
        )
    session.close()
    again = reopen(out)
    assert again.state.tick == 144
    assert [r.tick for r in calls_of(again.gateway)] == [*ran, 143]
    again.close()


@pytest.mark.req("REQ-LLM-002")
def test_replay_needs_no_model_installed(tmp_path: Path) -> None:
    """ADR-0017: a recorded run replays without any model; the model check is skipped."""
    ResponseCache(tmp_path / "cache.sqlite", "record").close()
    baseline = tmp_path / "baseline"
    plain = tmp_path / "plain.yaml"
    plain.write_text(yaml.safe_dump(TINY), encoding="utf-8")
    assert main(["run", str(plain), "--out", str(baseline), "--days", "2"]) == 0
    data = copy.deepcopy(TINY)
    data["llm"] = {
        "cache": "replay",
        "cache_from": "cache.sqlite",
        "backends": {"local": {"kind": "ollama", "url": f"http://127.0.0.1:{unused_port()}"}},
        "models": {"q": {"backend": "local", "name": "qwen3"}},
    }  # no villager uses q (the empty cache would miss); its model is still not checked
    path = tmp_path / "replay.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    out = tmp_path / "out"
    assert main(["run", str(path), "--out", str(out)]) == 0
    assert main(["resume", str(out), "--days", "2"]) == 0  # reopen skips the check as well
    first = RunDirectory.open(baseline)
    second = RunDirectory.open(out)
    assert second.event_log.last_tick() == 2 * 144 - 1
    assert first.event_log.last_tick() == second.event_log.last_tick()
    assert first.event_log.digest() == second.event_log.digest()
    first.close()
    second.close()


@pytest.mark.req("REQ-LLM-002")
def test_a_failure_while_opening_the_gateway_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: if the run cannot be completed after its directory exists, the directory goes."""
    import pericles.experiment.launch as launch

    def broken(*args: object, **kwargs: object) -> Gateway:
        raise LLMSetupError("boom")

    closed: list[Path] = []
    original = RunDirectory.close

    def close(self: RunDirectory) -> None:
        closed.append(self.path)
        original(self)

    monkeypatch.setattr(launch, "open_gateway", broken)
    monkeypatch.setattr(RunDirectory, "close", close)
    experiment = load_experiment(experiment_file(tmp_path, GOOD))
    out = tmp_path / "out"
    with pytest.raises(LLMSetupError, match="boom"):
        start(experiment, out)
    assert not out.exists()
    assert closed == [out]
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(LLMSetupError, match="boom"):
        start(experiment, existing)
    assert existing.is_dir() and list(existing.iterdir()) == []


def plan_rows(gateway: Gateway) -> list[tuple[Any, ...]]:
    """The generation calls without timings, for comparing two runs. Embed rows are left
    out: vectors are not saved, so a resumed run that records re-embeds what it recalls."""
    return [
        (r.tick, r.villager, r.kind, r.attempt, r.prompt_hash, r.valid, r.template, r.raw)
        for r in calls_of(gateway)
        if r.kind != "embed"
    ]


@pytest.mark.req("REQ-AGT-001")
def test_villagers_with_a_model_plan_through_the_gateway(tmp_path: Path) -> None:
    """AC1/AC3: a started run with a model villager logs plan_made events with triggers."""
    out = tmp_path / "out"
    replies = [{"kind": "plan", "replies": [REST]}, *THOUGHTS]
    path = experiment_file(tmp_path, replies)
    session = start(load_experiment(path), out)
    advance(session, days=1)
    rows = calls_of(session.gateway)
    session.close()
    run_dir = RunDirectory.open(out)
    events = list(run_dir.event_log.events())
    run_dir.close()
    made = [e for e in events if e.kind == "plan_made"]
    assert made and made[0].tick == 0
    assert made[0].data["triggers"] == ["idle"] and made[0].data["model"] == "m"
    assert {e.data["actor"] for e in made} == {"a", "b"}
    assert not [e for e in events if e.kind in ("plan_invalid", "mind_fallback")]
    versions = {"plan": "plan.v7", "reflection": "reflect.v1"}
    assert rows and all(r.template == versions[r.kind] for r in rows)
    assert {r.kind for r in rows} == {"plan", "reflection"}
    assert [e.data["actor"] for e in events if e.kind == "reflected"] == ["a", "b"]
    assert all(r.valid for r in rows)


@pytest.mark.req("REQ-AGT-003")
def test_launch_passes_the_enum_limit_to_the_plan_minds_and_dialogues(tmp_path: Path) -> None:
    """AC3: llm.max_enum_values reaches every plan mind and the dialogue runner."""
    path = experiment_file(tmp_path, GOOD, max_enum_values=7)
    session = start(load_experiment(path), tmp_path / "out")
    controller = session.controller
    session.close()
    assert controller.dialogues is not None and controller.dialogues.max_enum_values == 7
    assert [m.max_enum_values for m in controller.minds.values()] == [7]  # type: ignore[attr-defined]


@pytest.mark.req("REQ-LLM-010")
def test_launch_passes_roles_to_the_gateway(tmp_path: Path) -> None:
    """AC1: llm.roles reaches the gateway, so a plan call is served by the role's model."""
    path = experiment_file(
        tmp_path,
        GOOD,
        models={
            "m": {"backend": "f", "name": "fake-m"},
            "p": {"backend": "f", "name": "fake-p"},
        },
        roles={"plan": "p"},
    )
    session = start(load_experiment(path), tmp_path / "out")
    assert session.gateway.roles == {"plan": "p"}
    advance(session, days=1)
    rows = calls_of(session.gateway)
    session.close()
    assert {r.model for r in rows if r.kind == "plan"} == {"p"}
    assert {r.model for r in rows if r.kind == "reflection"} == {"m"}


@pytest.mark.req("REQ-LLM-010")
def test_meta_records_roles_only_when_set(tmp_path: Path) -> None:
    """AC2: meta.json lists llm_roles when roles are set, and has no such key otherwise."""
    models = {"m": {"backend": "f", "name": "fake-m"}, "p": {"backend": "f", "name": "fake-p"}}
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    roled = start(
        load_experiment(experiment_file(tmp_path / "a", GOOD, models=models, roles={"plan": "p"})),
        tmp_path / "a" / "out",
    )
    plain = start(load_experiment(experiment_file(tmp_path / "b", GOOD)), tmp_path / "b" / "out")
    metas = [json.loads((s.run_dir.path / "meta.json").read_text()) for s in (roled, plain)]
    roled.close()
    plain.close()
    assert metas[0]["llm_roles"] == {"plan": "p"}
    assert "llm_roles" not in metas[1]


@pytest.mark.req("REQ-AGT-010")
def test_template_version_is_in_meta_json(tmp_path: Path) -> None:
    """AC2: the template version is recorded in meta.json and each LLM call."""
    out = tmp_path / "out"
    session = start(load_experiment(experiment_file(tmp_path, GOOD)), out)
    session.close()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["templates"] == {
        "plan": "plan.v7",
        "reflect": "reflect.v1",
        "dialogue": "dialogue.v5",
    }
    assert meta["llm_mode"] == "wait"  # the gateway's run metadata stays


def test_resume_mid_plan_continues_without_a_new_call(tmp_path: Path) -> None:
    """Review Focus 2: stop mid-plan, reopen, continue; the event log equals an
    uninterrupted run's and the reopened backend gets no plan call until a trigger fires."""
    replies = [{"kind": "plan", "replies": [LONG_REST]}, *THOUGHTS]
    path = experiment_file(tmp_path, replies, **EMBEDDER)
    whole = start(load_experiment(path), tmp_path / "a")
    advance(whole, days=2)
    expected_rows = plan_rows(whole.gateway)
    expected = whole.run_dir.event_log.digest()
    whole.close()

    first = start(load_experiment(path), tmp_path / "b")
    advance(first, days=1)
    first.close()
    again = reopen(tmp_path / "b")
    assert again.state.tick == 144
    advance(again, days=2)
    rows = plan_rows(again.gateway)
    digest = again.run_dir.event_log.digest()
    events = list(again.run_dir.event_log.events())
    again.close()
    assert rows == expected_rows  # the same prompts: memories, opinions and goals restored
    assert digest == expected
    assert any(e.kind == "plan_made" and e.tick > 144 for e in events)
    assert not [e for e in events if e.kind == "mind_fallback"]


# Intent mode (ADR-0026): Ana keeps a six-hour watch whenever asked; Bram's replies never
# parse, so each LLM failure rests him in place. Earlier sleep thresholds make tiredness cut
# Ana's watch short before the day-1 snapshot.
WATCH = json.dumps({"kind": "keep_watch", "hours": "6", "reason": "quiet"})
INTENT_SCRIPT = [
    {"kind": "plan", "villager": "a", "replies": [WATCH]},
    {"kind": "plan", "villager": "b", "replies": ["not json"]},
    *THOUGHTS,
]
INTENT_AGENTS = {
    "mind_mode": "intent",
    "act_at": {"eat": 50, "sleep": 40, "shelter": 60},
    "urgent_at": {"eat": 85, "sleep": 62, "shelter": 85},
}


@pytest.mark.req("REQ-EXP-003")
def test_resume_mid_intention_continues_as_an_uninterrupted_run(tmp_path: Path) -> None:
    """AC3: an intent-mode run resumed from a snapshot taken mid-intention (Ana's watch cut
    short by tiredness, with its hours still running; Bram resting after a failed ask)
    restores every IntentMind field as the uninterrupted run had it, makes the same calls
    and logs the same events (ADR-0018 §7, ADR-0026)."""
    path = experiment_file(tmp_path, INTENT_SCRIPT, **EMBEDDER)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["agents"] = INTENT_AGENTS
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    whole = start(load_experiment(path), tmp_path / "a")
    advance(whole, days=1)
    saved = cast(Any, whole.controller).minds["m"].to_dict()
    advance(whole, days=2)
    expected_rows = plan_rows(whole.gateway)
    expected = whole.run_dir.event_log.digest()
    whole.close()

    first = start(load_experiment(path), tmp_path / "b")
    advance(first, days=1)
    first.close()
    again = reopen(tmp_path / "b")
    tick = again.state.tick
    assert tick == 144
    mind = cast(Any, again.controller).minds["m"]
    assert mind.to_dict() == saved
    ana, bram = mind.records["a"], mind.records["b"]
    # Ana sleeps (the scorer's relief); her interrupted watch waits with its hours running
    assert ana.intent is not None and ana.intent.kind == "sleep" and not ana.llm_intent
    assert ana.interrupted is not None and ana.interrupted.kind == "keep_watch"
    assert ana.until is not None and ana.until > tick
    assert bram.rest_until > tick  # resting after a failed ask
    advance(again, days=2)
    rows = plan_rows(again.gateway)
    digest = again.run_dir.event_log.digest()
    again.close()
    assert rows == expected_rows
    assert digest == expected


@pytest.mark.req("REQ-LLM-002")
def test_a_failure_building_the_minds_closes_the_gateway_and_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: start undoes its directory and reopen closes it; both close the gateway."""
    import pericles.experiment.launch as launch

    experiment = load_experiment(experiment_file(tmp_path, [{"replies": [REST]}]))
    made = tmp_path / "made"
    start(experiment, made).close()
    closed: list[str] = []
    gateway_close, dir_close = Gateway.close, RunDirectory.close

    def close_gateway(self: Gateway) -> None:
        closed.append("gateway")
        gateway_close(self)

    def close_dir(self: RunDirectory) -> None:
        closed.append("run_dir")
        dir_close(self)

    def broken(*args: object, **kwargs: object) -> dict[str, Any]:
        raise RuntimeError("no minds")

    monkeypatch.setattr(launch, "plan_minds", broken)
    monkeypatch.setattr(Gateway, "close", close_gateway)
    monkeypatch.setattr(RunDirectory, "close", close_dir)
    out = tmp_path / "out"
    with pytest.raises(RuntimeError, match="no minds"):
        start(experiment, out)
    assert not out.exists()
    assert closed == ["gateway", "run_dir"]
    closed.clear()
    with pytest.raises(RuntimeError, match="no minds"):
        reopen(made)
    assert closed == ["gateway", "run_dir"]


@pytest.mark.req("REQ-AGT-006")
@pytest.mark.req("REQ-AGT-007")
def test_runs_with_an_embedder_log_embed_calls_and_meta_lists_reflect(tmp_path: Path) -> None:
    """REQ-AGT-006 AC1: memories are stored with an embedding from the configured embedder,
    and the embed calls are logged. REQ-AGT-007 AC1: the daily reflection lands in the
    controller's own Social, and meta.json names the reflect template."""
    out = tmp_path / "out"
    path = experiment_file(tmp_path, [{"kind": "plan", "replies": [REST]}, *THOUGHTS], **EMBEDDER)
    session = start(load_experiment(path), out)
    advance(session, days=1)
    social = session.controller.social
    minds = session.controller.minds
    rows = calls_of(session.gateway)
    session.close()
    assert [cast(Any, mind).social for mind in minds.values()] == [social]
    assert cast(Any, minds["m"]).social is social
    held = [m.text for vid in ("a", "b") for m in social.memories.of(vid)]
    assert "I worked beside B." in held and "I worked beside A." in held
    assert set(held) <= set(social.vectors)
    assert social.opinions.of("a")["b"].trust > 0 and social.goals["a"] == ("store food",)
    embeds = [r for r in rows if r.kind == "embed"]
    assert embeds and all(r.valid and r.backend_model == "fake-embed" for r in embeds)
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["templates"] == {
        "plan": "plan.v7",
        "reflect": "reflect.v1",
        "dialogue": "dialogue.v5",
    }


@pytest.mark.req("REQ-NFR-001")
def test_resume_restores_social_state_and_replays_identically(tmp_path: Path) -> None:
    """AC1: a replay run resumed from its day-1 snapshot gives the uninterrupted run's
    event log and social state, with no generation call reaching the backend."""
    replies = [URGENT_EAT, {"kind": "plan", "replies": [LONG_REST]}, *THOUGHTS]
    path = experiment_file(tmp_path, replies, **EMBEDDER)
    whole = start(load_experiment(path), tmp_path / "whole")
    advance(whole, days=2)
    expected = whole.run_dir.event_log.digest()
    expected_social = whole.controller.social.to_dict()
    whole.close()
    assert expected_social["memories"] and expected_social["opinions"]

    replay = experiment_file(tmp_path, replies, cache="replay", cache_from="whole", **EMBEDDER)
    first = start(load_experiment(replay), tmp_path / "b")
    advance(first, days=1)
    first.close()
    again = reopen(tmp_path / "b")
    assert again.state.tick == 144
    advance(again, days=2)
    backend = cast(FakeBackend, again.gateway.backends["f"])
    social = again.controller.social
    dialogues = again.controller.dialogues
    assert dialogues is not None and dialogues.social is social
    assert all(cast(Any, mind).social is social for mind in again.controller.minds.values())
    digest = again.run_dir.event_log.digest()
    events = list(again.run_dir.event_log.events())
    again.close()
    assert backend.calls == []
    assert any(e.kind == "reflected" and e.tick > 144 for e in events)
    assert digest == expected
    assert social.to_dict() == expected_social


@pytest.mark.req("REQ-AGT-006")
def test_start_checks_the_embedder_before_creating_the_run(tmp_path: Path) -> None:
    """AC1: an embedder no backend can serve fails setup, and no directory is left."""
    path = experiment_file(
        tmp_path,
        GOOD,
        backends={"f": {"kind": "fake", "replies": "replies.yaml"}, "x": {"kind": "mlx"}},
        embedder={"backend": "x", "name": "some-embedder"},
    )
    out = tmp_path / "out"
    with pytest.raises(LLMSetupError, match="does not support embeddings"):
        start(load_experiment(path), out)
    assert not out.exists()


def test_llm_village_example_declares_the_embedder() -> None:
    """The example runs with memory relevance: an embedder on its local Ollama backend."""
    example = Path(__file__).parents[2] / "experiments" / "llm-village.yaml"
    llm = load_experiment(example).llm
    assert llm.embedder == EmbedderSpec("local", "nomic-embed-text")
    assert llm.backends["local"].kind == "ollama"


def turn(say: str, intent: str, **extra: Any) -> str:
    return json.dumps({"say": say, "intent": intent, "terms": None, **extra})


def said(villager: str, n: int, reply: str) -> dict[str, Any]:
    return {
        "kind": "dialogue",
        "villager": villager,
        "pattern": f"Turn {n} of",
        "replies": [reply],
    }


def talking_to_b(then_rest: int = 0) -> str:
    steps: list[dict[str, Any]] = [{"action": "talk", "target": "b"}]
    if then_rest:
        steps.insert(0, {"action": "rest", "qty": then_rest})
    return json.dumps({"goal": "talk", "steps": steps, "reason": "r"})


def dialogue_file(
    tmp_path: Path, rules: list[dict[str, Any]], inventories: dict[str, dict[str, int]]
) -> Path:
    """Two villagers: a asks b to talk once, then rests; `rules` script the dialogue."""
    asks = {"kind": "plan", "villager": "a", "replies": [rules[0]["plan"], REST]}
    replies = [asks, *rules[1:], {"kind": "plan", "replies": [REST]}, *THOUGHTS]
    path = experiment_file(tmp_path, replies, **EMBEDDER)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for spec in data["population"]:
        spec["inventory"] = inventories[spec["id"]]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


TRADE = [
    {"plan": talking_to_b()},
    said(
        "a",
        1,
        turn("wood for berries", "offer", terms={"give": {"berries": 2}, "get": {"wood": 1}}),
    ),
    said("b", 2, turn("agreed", "accept")),
    said("a", 3, turn("goodbye", "leave")),
]
PROMISE = [
    {"plan": talking_to_b(then_rest=2)},
    said(
        "a",
        1,
        turn("berries by tomorrow", "promise", terms={"give": {"berries": 2}, "due_days": 1}),
    ),
    said("b", 2, turn("agreed", "accept")),
    said("a", 3, turn("goodbye", "leave")),
]


@pytest.mark.req("REQ-SOC-001")
def test_runs_with_dialogue_log_dialogue_calls_and_meta_lists_it(tmp_path: Path) -> None:
    """AC4: a run with model villagers can talk: the transcript is events, every turn is a
    logged dialogue call, and meta.json names the dialogue template."""
    out = tmp_path / "out"
    path = dialogue_file(tmp_path, TRADE, {"a": {"berries": 4}, "b": {"wood": 2}})
    session = start(load_experiment(path), out)
    advance(session, days=1)
    rows = [r for r in calls_of(session.gateway) if r.kind == "dialogue"]
    session.close()
    run_dir = RunDirectory.open(out)
    events = list(run_dir.event_log.events())
    run_dir.close()
    turns = [e for e in events if e.kind == "dialogue_turn"]
    assert [e.data["speaker"] for e in turns] == ["a", "b", "a"]
    assert [e.data["intent"] for e in turns] == ["offer", "accept", "leave"]
    assert len(rows) == 3 and all(r.valid and r.template == "dialogue.v5" for r in rows)
    (trade,) = [e for e in events if e.kind == "trade_executed"]
    assert trade.data["dialogue"] == turns[0].data["dialogue"]
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["templates"] == {
        "plan": "plan.v7",
        "reflect": "reflect.v1",
        "dialogue": "dialogue.v5",
    }


@pytest.mark.req("REQ-SOC-002")
@pytest.mark.req("REQ-NFR-001")
def test_resume_judges_open_promises_identically(tmp_path: Path) -> None:
    """SOC-002 AC2 / NFR-001 AC1: a promise made on day 0 and open at the day-1 snapshot is
    judged at the same tick, with the same event log, as in an uninterrupted run."""
    path = dialogue_file(tmp_path, PROMISE, {"a": {"berries": 4}, "b": {}})
    whole = start(load_experiment(path), tmp_path / "whole")
    advance(whole, days=2)
    expected = whole.run_dir.event_log.digest()
    judged = [e for e in whole.run_dir.event_log.events() if e.kind.startswith("promise_")]
    whole.close()
    assert [e.kind for e in judged] == ["promise_made", "promise_broken"]
    assert judged[0].tick < 144 < judged[1].tick

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["llm"].update({"cache": "replay", "cache_from": "whole"})
    replay = tmp_path / "replay.yaml"
    replay.write_text(yaml.safe_dump(data), encoding="utf-8")
    first = start(load_experiment(replay), tmp_path / "b")
    advance(first, days=1)
    first.close()
    again = reopen(tmp_path / "b")
    assert again.state.tick == 144
    advance(again, days=2)
    resumed = [e for e in again.run_dir.event_log.events() if e.kind.startswith("promise_")]
    digest = again.run_dir.event_log.digest()
    again.close()
    assert [(e.kind, e.tick) for e in resumed] == [(e.kind, e.tick) for e in judged]
    assert digest == expected


@pytest.mark.req("REQ-AGT-012")
@pytest.mark.req("REQ-NFR-001")
def test_resume_mid_standing_job_replays_identically(tmp_path: Path) -> None:
    """AGT-012 AC1 / NFR-001 AC1: a snapshot taken while a standing job runs carries the last
    LLM plan and the routine count, and the resumed run equals an uninterrupted one."""
    job = json.dumps(
        {
            "goal": "food",
            "steps": [{"action": "gather", "target": "berries", "qty": 1}],
            "reason": "stock up",
        }
    )
    path = experiment_file(tmp_path, [{"kind": "plan", "replies": [job]}, *THOUGHTS], **EMBEDDER)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.setdefault("agents", {})["routine"] = {"repeatable": ["gather", "craft"]}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    whole = start(load_experiment(path), tmp_path / "whole")
    advance(whole, days=2)
    expected = whole.run_dir.event_log.digest()
    routines = [e for e in whole.run_dir.event_log.events() if e.kind == "plan_routine"]
    whole.close()
    assert "standing_job" in {e.data["rule"] for e in routines}

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["llm"].update({"cache": "replay", "cache_from": "whole"})
    replay = tmp_path / "replay.yaml"
    replay.write_text(yaml.safe_dump(data), encoding="utf-8")
    first = start(load_experiment(replay), tmp_path / "b")
    advance(first, days=1)
    first.close()
    again = reopen(tmp_path / "b")
    records = cast(Any, again.controller).minds["m"].records
    assert any(r.last_llm_plan is not None and r.routine_in_row > 0 for r in records.values())
    advance(again, days=2)
    digest = again.run_dir.event_log.digest()
    again.close()
    assert digest == expected
