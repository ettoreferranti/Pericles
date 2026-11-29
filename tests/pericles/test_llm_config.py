import math
from dataclasses import replace

import pytest

from pericles.llm.config import BACKEND_KINDS, BackendSpec, EmbedderSpec, LLMConfig
from pericles.llm.types import ModelSpec, Sampling

OLLAMA = BackendSpec("ollama", 1, 300.0, url="http://localhost:11434")
QWEN = ModelSpec("local", "qwen3:latest", Sampling(0.7, 0.9, 512))


def config(**changes: object) -> LLMConfig:
    values: dict[str, object] = {
        "backends": {"local": OLLAMA},
        "models": {"qwen": QWEN},
        "assign": {"qwen": 1.0},
    }
    values.update(changes)
    return replace(LLMConfig(), **values)  # type: ignore[arg-type]


@pytest.mark.req("REQ-LLM-006")
def test_a_complete_config_is_valid_and_frozen() -> None:
    """AC1: backends, models with sampling, and an assignment split."""
    made = config()
    assert made.models["qwen"].sampling.temperature == 0.7
    assert BACKEND_KINDS == ("ollama", "mlx", "fake")
    with pytest.raises(TypeError):
        made.models["other"] = QWEN  # type: ignore[index]


@pytest.mark.req("REQ-LLM-006")
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"mode": "fast"}, "mode must be one of"),
        ({"cache": "always"}, "cache must be one of"),
        ({"cache": "replay"}, "cache 'replay' needs cache_from"),
        ({"cache_from": "runs/a"}, "cache_from is only used with cache 'replay'"),
        ({"cache": "off", "cache_from": "runs/a"}, "cache_from is only used with cache 'replay'"),
        ({"backoff_base_s": 0.0}, "backoff_base_s must be positive"),
        ({"backoff_base_s": math.nan}, "backoff_base_s must be positive"),
        ({"backoff_factor": math.nan}, "backoff_factor must be at least 1"),
        ({"backoff_max_s": math.nan}, "backoff_max_s must be at least backoff_base_s"),
        ({"timeout_s": math.nan}, "timeout_s must be positive"),
        (
            {"backends": {"local": BackendSpec("fake", 1, math.nan)}},
            "backends.local.timeout_s: must be positive",
        ),
        ({"backoff_factor": 0.5}, "backoff_factor must be at least 1"),
        ({"backoff_max_s": 0.5}, "backoff_max_s must be at least backoff_base_s"),
        ({"max_backend_failures": 0}, "max_backend_failures must be at least 1"),
        ({"temperature": -0.1}, "temperature must be finite and non-negative"),
        ({"temperature": math.nan}, "temperature must be finite and non-negative"),
        ({"top_p": 0.0}, "top_p must be in"),
        ({"top_p": 1.5}, "top_p must be in"),
        ({"max_tokens": 0}, "max_tokens must be at least 1"),
        ({"concurrency": 0}, "concurrency must be at least 1"),
        ({"timeout_s": 0.0}, "timeout_s must be positive"),
        (
            {"backends": {"local": BackendSpec("vllm", 1, 1.0)}},
            "backends.local.kind: must be one of",
        ),
        (
            {"backends": {"local": BackendSpec("ollama", 1, 1.0)}},
            "backends.local.url: an ollama backend needs a url",
        ),
        (
            {"backends": {"local": BackendSpec("fake", 0, 1.0)}},
            "backends.local.concurrency: must be at least 1",
        ),
        (
            {"backends": {"local": BackendSpec("fake", 1, 0.0)}},
            "backends.local.timeout_s: must be positive",
        ),
        (
            {"models": {"qwen": replace(QWEN, backend="cloud")}},
            "models.qwen.backend: unknown backend 'cloud'",
        ),
        (
            {"models": {"qwen": replace(QWEN, sampling=Sampling(0.7, 0.9, 0))}},
            "models.qwen.max_tokens: must be at least 1",
        ),
        (
            {"models": {"qwen": replace(QWEN, sampling=Sampling(-1.0, 0.9, 5))}},
            "models.qwen.temperature",
        ),
        ({"models": {"qwen": replace(QWEN, sampling=Sampling(0.5, 2.0, 5))}}, "models.qwen.top_p"),
        ({"assign": {"llama": 1.0}}, "assign.llama: unknown model"),
        ({"assign": {"qwen": 0.0}}, "assign.qwen: ratio must be finite and positive"),
        ({"assign": {"qwen": math.inf}}, "assign.qwen: ratio must be finite and positive"),
    ],
)
def test_invalid_configs_name_the_field(changes: dict[str, object], message: str) -> None:
    """AC1: every part of the model configuration is checked."""
    with pytest.raises(ValueError, match=message):
        config(**changes)


@pytest.mark.req("REQ-LLM-006")
def test_boundary_values_are_valid() -> None:
    """AC1: the limits themselves are allowed."""
    made = config(
        backoff_base_s=0.5,
        backoff_factor=1.0,
        backoff_max_s=0.5,
        max_backend_failures=1,
        top_p=1.0,
        max_tokens=1,
        concurrency=1,
        timeout_s=0.5,
        backends={"local": BackendSpec("fake", 1, 0.5)},
    )
    assert made.max_backend_failures == 1


@pytest.mark.req("REQ-LLM-006")
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"cache": "replay"}, "cache 'replay' needs cache_from"),
        ({"backoff_base_s": 0.0}, "backoff_base_s must be positive"),
        ({"backoff_factor": 0.5}, "backoff_factor must be at least 1"),
        ({"backoff_max_s": 0.5}, "backoff_max_s must be at least backoff_base_s"),
        ({"max_backend_failures": 0}, "max_backend_failures must be at least 1"),
        ({"concurrency": 0}, "concurrency must be at least 1"),
        ({"timeout_s": 0.0}, "timeout_s must be positive"),
        ({"max_tokens": 0}, "max_tokens must be at least 1"),
        ({"top_p": 0.0}, "top_p must be in (0, 1]"),
    ],
)
def test_error_messages_are_exact(changes: dict[str, object], message: str) -> None:
    """AC1: the message is the bare field message, with no stray text."""
    with pytest.raises(ValueError) as caught:
        config(**changes)
    assert str(caught.value) == message


@pytest.mark.req("REQ-LLM-006")
def test_model_keys_containing_must_keep_the_message_intact() -> None:
    """AC1: the key is user-chosen text and is never rewritten."""
    bad = replace(QWEN, sampling=Sampling(-1.0, 0.9, 5))
    with pytest.raises(ValueError) as caught:
        config(models={"x must": bad}, assign={"x must": 1.0})
    assert str(caught.value) == "models.x must.temperature: must be finite and non-negative"


@pytest.mark.req("REQ-LLM-006")
def test_cache_from_is_rejected_unless_replaying() -> None:
    """AC1: a cache_from that would be ignored is an error, not a silent no-op."""
    with pytest.raises(ValueError) as caught:
        config(cache="record", cache_from="runs/a")
    assert str(caught.value) == "cache_from is only used with cache 'replay'"
    assert config(cache="replay", cache_from="runs/a").cache_from == "runs/a"


@pytest.mark.req("REQ-AGT-006")
@pytest.mark.req("REQ-NFR-004")
def test_embedder_and_budget() -> None:
    """REQ-AGT-006 AC1 (an embedder is configured), REQ-NFR-004 AC1 (a per-adult-day budget)."""
    from pericles.experiment.settings import SettingsError, llm_config_from_mapping

    assert LLMConfig().embedder is None
    assert LLMConfig().budget_per_adult_day == 20.0
    raw = {
        "backends": {"local": {"kind": "ollama", "url": "http://localhost:11434"}},
        "embedder": {"backend": "local", "name": "nomic-embed-text"},
        "budget_per_adult_day": 20.0,
    }
    parsed = llm_config_from_mapping(raw)
    assert parsed.embedder == EmbedderSpec("local", "nomic-embed-text")
    assert parsed.budget_per_adult_day == 20.0
    assert llm_config_from_mapping({"embedder": None}).embedder is None
    bad_backend = {"backend": "x", "name": "nomic-embed-text"}
    with pytest.raises(ValueError, match=r"embedder.backend: unknown backend 'x'"):
        config(embedder=EmbedderSpec("x", "nomic-embed-text"))
    with pytest.raises(SettingsError, match=r"embedder.backend: unknown backend 'x'"):
        llm_config_from_mapping({**raw, "embedder": bad_backend})
    with pytest.raises(ValueError, match=r"embedder.name: must not be empty"):
        config(embedder=EmbedderSpec("local", ""))
    with pytest.raises(ValueError, match="budget_per_adult_day must be positive"):
        config(budget_per_adult_day=0)
    with pytest.raises(ValueError, match="budget_per_adult_day must be positive"):
        config(budget_per_adult_day=math.nan)


@pytest.mark.req("REQ-LLM-010")
def test_roles_and_enum_limit_validation() -> None:
    """AC1: roles map a call kind to a known model; the enum limit is positive."""
    from pericles.llm.config import ROLE_KINDS

    assert ROLE_KINDS == ("plan", "dialogue", "reflection")
    assert LLMConfig().roles == {}
    assert LLMConfig().max_enum_values == 64
    made = config(roles={"plan": "qwen"})
    assert made.roles["plan"] == "qwen"
    with pytest.raises(TypeError):
        made.roles["dialogue"] = "qwen"  # type: ignore[index]
    with pytest.raises(ValueError, match=r"roles\.chat: unknown call kind"):
        config(roles={"chat": "qwen"})
    with pytest.raises(ValueError, match=r"roles\.plan: unknown model"):
        config(roles={"plan": "nope"})
    with pytest.raises(ValueError, match="max_enum_values must be at least 1"):
        config(max_enum_values=0)
