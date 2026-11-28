import math
from pathlib import Path
from typing import Any

import pytest

from pericles.llm.backend import BackendError, LLMSetupError
from pericles.llm.cache import CacheMiss, ResponseCache
from pericles.llm.calls import CallLog
from pericles.llm.config import EmbedderSpec
from pericles.llm.fake import FAKE_EMBED_DIM, FakeBackend
from pericles.llm.gateway import FailurePolicy, Gateway, check_models
from pericles.llm.mlx import MLXBackend
from pericles.llm.ollama import OllamaBackend
from pericles.llm.types import EmbedRequest, ModelSpec, Sampling

POLICY = FailurePolicy("wait", 2.0, 3.0, 10.0, 4)
EMBEDDER = EmbedderSpec("f", "fake-embed")


class CountingFake(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.embed_calls: list[tuple[str, tuple[str, ...]]] = []

    def embed(self, model: str, texts: Any) -> Any:
        self.embed_calls.append((model, tuple(texts)))
        return super().embed(model, texts)


def make_gateway(
    backend: FakeBackend,
    tmp_path: Path,
    *,
    mode: str = "record",
    embedder: EmbedderSpec | None = EMBEDDER,
) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-m", Sampling(0.7, 0.9, 64))},
        {"f": backend},
        ResponseCache(tmp_path / "responses.sqlite", mode),
        POLICY,
        CallLog(tmp_path / f"calls-{mode}.sqlite"),
        embedder=embedder,
        sleep=lambda _s: None,
    )


@pytest.mark.req("REQ-AGT-006")
def test_fake_embeddings_are_deterministic_normalised_and_word_based() -> None:
    """AC1: embeddings exist; the fake's are stable, unit length and word-based."""
    backend = FakeBackend()
    [a, b, c, empty] = backend.embed("m", ["Bram died", "Bram died", "bram DIED!", ""])
    assert len(a) == FAKE_EMBED_DIM
    assert a == b == c
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, abs_tol=1e-9)
    assert empty == (0.0,) * FAKE_EMBED_DIM
    [other] = backend.embed("m", ["grain harvest"])
    assert other != a


@pytest.mark.req("REQ-AGT-006")
@pytest.mark.req("REQ-LLM-005")
def test_embed_all_uses_one_backend_call_and_the_cache(tmp_path: Path) -> None:
    """AC1/AC2: one deduplicated backend call, results in order, then served from cache."""
    backend = CountingFake()
    gw = make_gateway(backend, tmp_path)
    requests = [
        EmbedRequest("ada", 4, "grain is low"),
        EmbedRequest("bram", 4, "Bram died"),
        EmbedRequest("cora", 5, "grain is low"),
    ]
    vectors = gw.embed_all(requests)
    assert backend.embed_calls == [("fake-embed", ("grain is low", "Bram died"))]
    assert vectors[0] == vectors[2] != vectors[1]
    assert vectors[1] == FakeBackend().embed("x", ["Bram died"])[0]
    assert len(backend.embed_calls) == 1
    gw.close()
    replay = make_gateway(backend, tmp_path, mode="replay")  # the cache serves in replay mode
    assert replay.embed_all(requests) == vectors
    assert len(backend.embed_calls) == 1
    rows = [r for r in CallLog(tmp_path / "calls-record.sqlite").records() if r.kind == "embed"]
    assert len(rows) == 1
    assert rows[0].tokens_in == 2 and rows[0].tokens_out == 0
    assert rows[0].villager == "" and rows[0].tick == 4 and rows[0].valid
    assert rows[0].backend == "fake" and rows[0].backend_model == "fake-embed"


@pytest.mark.req("REQ-LLM-005")
def test_replay_miss_on_embed_raises_cache_miss(tmp_path: Path) -> None:
    """AC2: in replay mode an uncached embedding is a CacheMiss naming embed."""
    gw = make_gateway(CountingFake(), tmp_path, mode="replay")
    with pytest.raises(CacheMiss, match="embed"):
        gw.embed_all([EmbedRequest("ada", 1, "never seen")])


@pytest.mark.req("REQ-AGT-006")
def test_embed_all_without_embedder_is_an_error(tmp_path: Path) -> None:
    """AC1: embedding needs a configured embedder."""
    gw = make_gateway(FakeBackend(), tmp_path, embedder=None)
    assert gw.embedder is None
    with pytest.raises(ValueError, match="embedder"):
        gw.embed_all([EmbedRequest("ada", 1, "x")])


@pytest.mark.req("REQ-AGT-006")
def test_embed_failures_follow_the_failure_policy(tmp_path: Path) -> None:
    """AC1: a failing embedder retries in wait mode and raises in live mode."""

    class Flaky(FakeBackend):
        def embed(self, model: str, texts: Any) -> Any:
            raise BackendError("down")

    from pericles.llm.gateway import BackendUnavailable

    gw = make_gateway(Flaky(), tmp_path)
    with pytest.raises(BackendUnavailable, match="down"):
        gw.embed_all([EmbedRequest("ada", 1, "x")])
    live = Gateway(
        gw.models,
        gw.backends,
        ResponseCache(None, "off"),
        FailurePolicy("live", 2.0, 3.0, 10.0, 4),
        embedder=EMBEDDER,
    )
    with pytest.raises(BackendError, match="down"):
        live.embed_all([EmbedRequest("ada", 1, "x")])


@pytest.mark.req("REQ-AGT-006")
def test_unknown_embedder_backend_is_rejected(tmp_path: Path) -> None:
    """AC1: the embedder's backend must be configured."""
    with pytest.raises(ValueError, match="embedder"):
        make_gateway(FakeBackend(), tmp_path, embedder=EmbedderSpec("nope", "x"))


@pytest.mark.req("REQ-AGT-006")
def test_mlx_embedder_fails_setup() -> None:
    """AC1: MLX cannot embed, so an MLX embedder is a setup error; embed itself refuses."""
    mlx = MLXBackend()
    with pytest.raises(BackendError, match="embeddings are not supported"):
        mlx.embed("m", ["x"])
    with pytest.raises(LLMSetupError, match="mlx"):
        check_models({}, {"l": mlx}, EmbedderSpec("l", "nomic-embed-text"))


@pytest.mark.req("REQ-AGT-006")
def test_check_models_checks_the_embedder_model() -> None:
    """AC1: a missing embedder model is a setup error; callers without one are unaffected."""
    backend = FakeBackend(models=["fake-m"])
    models = {"m": ModelSpec("f", "fake-m", Sampling(0.7, 0.9, 64))}
    check_models(models, {"f": backend})
    with pytest.raises(LLMSetupError, match="fake-embed"):
        check_models(models, {"f": backend}, EMBEDDER)


@pytest.mark.req("REQ-AGT-006")
def test_ollama_embed_parses_and_rejects_bad_replies() -> None:
    """AC1: /api/embed replies parse to vectors; any other shape is a BackendError."""
    seen: list[tuple[str, str, dict[str, Any] | None]] = []
    reply: dict[str, Any] = {"embeddings": [[1, 2], [3.5, 4]]}

    def transport(
        method: str, url: str, body: dict[str, Any] | None, timeout_s: float
    ) -> dict[str, Any]:
        seen.append((method, url, body))
        return reply

    backend = OllamaBackend("http://x/", 5.0, 1, transport)
    assert backend.embed("nomic", ["a", "b"]) == [(1.0, 2.0), (3.5, 4.0)]
    assert seen == [("POST", "http://x/api/embed", {"model": "nomic", "input": ["a", "b"]})]
    reply = {"embeddings": [[1, 2]]}
    with pytest.raises(BackendError, match="unexpected reply"):
        backend.embed("nomic", ["a", "b"])
    for bad in ({}, {"embeddings": "no"}, {"embeddings": [["x"]]}, {"embeddings": [[True]]}):
        reply = bad
        with pytest.raises(BackendError, match="unexpected reply"):
            backend.embed("nomic", ["a"])
