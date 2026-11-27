# M2c Memory, Reflection and Opinions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Villagers remember notable events they took part in or saw, recall the most relevant memories when they plan, reflect once a day into lasting memories, opinions of others and goals, and the run reports LLM calls per adult per day against a budget.

**Architecture:**
- **One shared store for social state.** A `Social` object owned by the `Controller` holds every villager's memories, opinions and goals. It is fed from the engine's events in `Controller.observe` and saved in the controller's snapshot blob.
- **Planning reads it.** Plan minds read `Social` to build the new prompt sections: goals, memories and opinions.
- **Reflection writes to it.** Once per in-game day at `reflection_hour`, each plan mind sends one batched reflection call for all its living adults, then applies each valid answer to `Social` atomically.
- **Embeddings go through the gateway.** Relevance uses embeddings from a new `Gateway.embed_all`, which is cached like completions so replays stay exact. Snapshots store memory text only; vectors are fetched again, from the cache, on resume.

**Tech Stack:**
- Python ≥ 3.12, pydantic 2 (reflection schema), `string.Template` prompt files
- Ollama `/api/embed` with `nomic-embed-text`
- pytest, mypy --strict, ruff, mutmut

**Spec:** `docs/superpowers/specs/2026-11-22-pericles-design.md`.
- §5.2 covers prompt context: top-K memories scored by recency × importance × relevance, using `nomic-embed-text`, with reputation memories about the villagers involved prioritised.
- §5.3 gives the reflection output schema.
- §4.4 says children are seeded with childhood memories.
- ADR-0017 is the gateway and ADR-0018 is plan minds.

**Requirements in scope (all go to Implemented):**
- REQ-AGT-002: AC1 without the society sections, which are now REQ-AGT-011 (M3).
- REQ-AGT-006: memory.
- REQ-AGT-007: reflection.
- REQ-SOC-010: opinions. AC2's built-in event rules come from config. The promise rules arrive with M3 dialogue as new config entries.
- REQ-NFR-004: LLM budget.

When they are done, M2 is done in `milestones.md`.

**User decisions:**
- **2026-11-27:**
  1. Embeddings come from Ollama `nomic-embed-text` through the gateway and are cached.
  2. REQ-AGT-002 is split (done in PR #98).
  3. The urgent-need policy stays: an urgent need re-plans, with no scripted reflex. Revisit after M2c.
- **2026-11-28:** M2c starts after the third live run. That run made 16.2 calls per adult per day with plan minds only.

## Global Constraints

- Python ≥ 3.12. `mypy --strict`, `ruff check` and `ruff format --check` are clean.
- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. The engine stays deterministic, with no wall clock and no unseeded randomness. Memory, opinions and reflection live in `pericles.agents`, never in `core`.
- **No magic values.** Every tunable parameter is a field of `AgentConfig` or `LLMConfig` and appears in `src/pericles/experiment/default_settings.yaml`. Validation errors name the field.
- **TDD.** Every test that verifies a requirement carries `@pytest.mark.req("REQ-…")`, with literal IDs, and names the AC in its docstring. Product tests live in `tests/pericles/`, and the golden test lives in `tests/golden/`.
- **Mutation thresholds:** core ≥ 80%, agents ≥ 70%, llm ≥ 70%. `pericles.experiment` and `pericles.analysis` are not mutation-gated, so their tests must fail on a broken implementation; check with a deliberate break.
- **ADRs:** ADR-0019 is written in Task 1. ADRs are amended, never deleted.
- **Determinism:** the same state gives the same prompt bytes. Every list shown to a model, or iterated to change state, is sorted by a stated key, and ties are broken by tick and then text or id.
- **Commit messages** end with:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01K3QfPmiNyMBLZ6s8bRnsHa
  ```

## Review Focus

1. **Resume.** A run resumed from a mid-day snapshot recalls the same memories and opinions and makes no extra generation calls; a resumed replay gives the same digest. Covered by Task 8: `test_resume_restores_social_state_and_replays_identically`.
2. **Backend down mid-tick.** If the embedder fails during a tick in wait mode, `BackendUnavailable` propagates. Memories formed that tick are not half-applied: `Social.observe` embeds before it mutates. Covered by Task 4: `test_embed_failure_leaves_the_store_unchanged`.
3. **Death.** A dead villager's own memories, opinions and goals are pruned. Others keep their memories of them. A reflection update about a dead villager is dropped, not treated as invalid; an update about an id that never existed makes the reflection invalid. Covered by Tasks 3 and 7: `test_dead_villagers_are_pruned_but_remembered` and `test_reflection_about_the_dead_drops_that_update`.
4. **Coming of age.** A child keeps the memories formed while a child and reflects from its first adult evening. Covered by Task 7: `test_child_memories_survive_coming_of_age_and_it_reflects`.
5. **Prompt budget.** With 200 memories and 30 opinions the prompt still fits the budget, trims lowest-scored memories first, and gives identical bytes twice. Covered by Task 6: `test_many_memories_and_opinions_fit_the_budget_deterministically`.

---

### Task 1: ADR-0019 and settings

**Files:**
- Create: `docs/adr/0019-memory-reflection-opinions.md`
- Modify: `docs/adr/README.md` (index row)
- Modify: `src/pericles/agents/config.py`, `src/pericles/llm/config.py`, `src/pericles/experiment/default_settings.yaml`, `src/pericles/experiment/config.py` (parse `llm.embedder`, `llm.budget_per_adult_day`)
- Test: `tests/pericles/test_agent_config.py`, `tests/pericles/test_llm_config.py`

**Interfaces:**
- **Produces in `AgentConfig`:** the fields below, with their defaults:
  - `memory_top_k: int = 5`, `memory_max: int = 200`
  - `memory_recency_decay_per_hour: float = 0.995`
  - `memory_w_recency: float = 1.0`, `memory_w_importance: float = 1.0`, `memory_w_relevance: float = 1.0`
  - `memory_reputation_boost: float = 0.5`
  - `memory_importance: dict[str, int]`, defaulting to the table in Task 3
  - `reflection_hour: int = 21`, `reflection_template: str = "reflect.v1"`, `reflection_recent: int = 20`
  - `reflection_max_memories: int = 3`, `reflection_max_goals: int = 3`
  - `opinion_max_delta: float = 0.3`, `opinion_note_chars: int = 120`
  - `opinion_rules: dict[str, float]`, defaulting to `{"couple_formed": 0.3, "couple_proposal_expired": -0.1}`
- **Produces in `pericles.llm.config`:**
  - `EmbedderSpec(backend: str, name: str)`, a frozen dataclass.
  - `LLMConfig.embedder: EmbedderSpec | None = None`.
  - `LLMConfig.budget_per_adult_day: float = 20.0`.
- **YAML shape:** `llm: {embedder: {backend: local, name: nomic-embed-text}, budget_per_adult_day: 20.0}`. `default_settings.yaml` has `embedder: null`.

**ADR-0019 content** (Context, Decision, Consequences). Record each decision of Tasks 2–9 in one line:
- **Notable events:** the kinds and importances in Task 3's table, and the witness rule.
- **Score:** the formula from Task 4.
- **Storage:** vectors are never in snapshots.
- **Embeddings in the call log:** one row per backend batch with `kind = "embed"`. These rows are excluded from the budget.
- **Without an embedder,** relevance is 0.
- **Reflection:**
  - Its schedule.
  - No retries: invalid output is skipped and logged.
  - A `trust_delta` beyond the cap is clamped.
  - Updates about the dead are dropped; unknown ids make the reflection invalid.
- **Opinion rules:** config-driven.
- **Prompt:** `plan.v3` sections and their trimming ranks.
- **Budget:** counted on every `calls` row whose kind is not `embed`, cached or not, so a replay reports the same number.

- [ ] **Step 1: Write the failing tests.** In `test_agent_config.py`, add `test_memory_and_reflection_defaults`, which asserts every default above. Add a parametrised `test_bad_memory_settings_fail(overrides, message)` with these cases:

  | Overrides | Message |
  |---|---|
  | `memory_top_k=0` | `"memory_top_k must be at least 1"` |
  | `memory_max=0` | `"memory_max must be at least 1"` |
  | `memory_recency_decay_per_hour=0.0` | `"memory_recency_decay_per_hour must be in (0, 1]"` |
  | `memory_recency_decay_per_hour=1.5` | `"memory_recency_decay_per_hour must be in (0, 1]"` |
  | `memory_w_relevance=-1.0` | `"memory weights must be finite and non-negative"` |
  | `memory_importance={"died": 11}` | `"memory_importance values must be in 1..10"` |
  | `reflection_hour=24` | `"reflection_hour must be in 0..23"` |
  | `opinion_max_delta=0.0` | `"opinion_max_delta must be in (0, 2]"` |
  | `opinion_rules={"died": 3.0}` | `"opinion_rules values must be in [-1, 1]"` |
  | `reflection_max_memories=-1` | `"reflection limits must be non-negative"` |

  In `test_llm_config.py`, add `test_embedder_and_budget`. It checks that the YAML shape above parses to `EmbedderSpec("local", "nomic-embed-text")` and that a budget of 20.0 parses. It also checks these failures:
  - an unknown embedder backend fails with `"embedder.backend: unknown backend 'x'"`;
  - an empty embedder name fails with `"embedder.name: must not be empty"`;
  - `budget_per_adult_day=0` fails with `"budget_per_adult_day must be positive"`.

  Mark these tests `@pytest.mark.req("REQ-NFR-004")` and `REQ-AGT-006` where they configure those requirements.
- [ ] **Step 2: Run.** `uv run pytest tests/pericles/test_agent_config.py tests/pericles/test_llm_config.py -q`. Expected: the new tests fail with `TypeError` or `AttributeError`.
- [ ] **Step 3: Implement the fields and validations, and add every key to `default_settings.yaml`.** Then write ADR-0019 and its index row.
- [ ] **Step 4: Run.** `uv run pytest -q && PYTHONPATH=tools uv run python -m pericles_tools.adr check`. Expected: everything passes. `plan_template` stays `plan.v2` until Task 6.
- [ ] **Step 5: Commit** `feat(agents): memory, reflection and opinion settings; ADR-0019`.

### Task 2: Embeddings through the gateway

**Files:**
- Modify: `src/pericles/llm/types.py`, `backend.py`, `ollama.py`, `fake.py`, `mlx.py`, `gateway.py`, `cache.py`
- Test: `tests/pericles/test_llm_embed.py`, and a slow contract test in `tests/pericles/test_ollama_contract.py` (marked `slow`, as the existing contract tests are)

**Interfaces:**
- **Produces in `types.py`:**
  - `Vector = tuple[float, ...]`
  - `@dataclass(frozen=True) class EmbedRequest: villager: str; tick: int; text: str`
- **Produces in the `Backend` protocol:** `embed(self, model: str, texts: Sequence[str]) -> list[Vector]`, which raises `BackendError` the same way `complete` does.
- **Ollama:** `POST {url}/api/embed` with body `{"model": model, "input": [texts…]}`. The reply carries `embeddings: list[list[float]]`, one per text. A reply of any other shape raises `BackendError("…: unexpected reply …")`.
- **Fake:** `FakeBackend.embed` is deterministic. It lowercases the text, splits it on `[a-z0-9]+`, and maps each token to index `int.from_bytes(sha256(token).digest()[:4], "big") % FAKE_EMBED_DIM`. The sign is `+1` if `digest[4]` is even, else `-1`. It sums these into the vector and L2-normalises it; text with no tokens gives the zero vector. Put `FAKE_EMBED_DIM = 64` as a module constant with a comment.
- **MLX:** `embed` raises `BackendError("mlx: embeddings are not supported")`. `check_models` raises `LLMSetupError` when the embedder's backend is MLX.
- **Gateway:**
  - `Gateway(..., embedder: EmbedderSpec | None = None)`, with property `embedder`.
  - `embed_all(self, requests: Sequence[EmbedRequest]) -> list[Vector]`. It raises `ValueError` when `embedder` is `None`.
  - Cache key: `embed_key(model: str, text: str) -> str` in `cache.py`, the sha256 of `"embed\0" + model + "\0" + text`, where model is `"{kind}:{name}"`.
  - Cached value: `Completion(text=json.dumps(list(vector)), tokens_in=0, tokens_out=0)`.
  - Misses are de-duplicated by text, then sent in one backend call per `embed_all`, through the same `_Health`/`FailurePolicy` retry loop as completions.
  - In replay mode, a miss raises `CacheMiss` naming `embed`.
  - Each backend call writes one `CallRecord`: `kind="embed"`, `villager=""`, `tick=` the first request's tick, `prompt_hash=` the sha256 of the joined texts, `tokens_in=len(texts)`, `tokens_out=0`, `raw=""`, `valid=True`, `template=None`.

- [ ] **Step 1: Write the failing tests** in `test_llm_embed.py`. Mark them `REQ-AGT-006` (AC1: embeddings exist), and mark the last test `REQ-LLM-005` as well (AC2: the cache applies to embeddings).
  - `test_fake_embeddings_are_deterministic_normalised_and_word_based`: the same text gives the same vector. The norm is 1 ± 1e-9. `"Bram died"` and `"bram DIED!"` give the same vector, and `""` gives all zeros.
  - `test_embed_all_uses_one_backend_call_and_the_cache`: `embed_all` is called with three requests, two of them with the same text. The backend sees one call with two texts, and the results are returned in request order. A second `embed_all` with the same texts makes no backend call. The call log has exactly one `kind == "embed"` row with `tokens_in == 2`.
  - `test_replay_miss_on_embed_raises_cache_miss`.
  - `test_embed_all_without_embedder_is_an_error`.
  - `test_mlx_embedder_fails_setup`.
  - `test_ollama_embed_parses_and_rejects_bad_replies`: use the transport stub the existing Ollama tests use. A good reply parses to vectors. `{"embeddings": [[1, 2]]}` with two texts raises `BackendError`, and so does `{}`.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_llm_embed.py -q`. Expected: FAIL on import or `AttributeError`.
- [ ] **Step 3: Implement.** The protocol method, the three backends, `embed_key`, `Gateway.embed_all` and the `embedder` parameter.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes. Also run `uv run pytest -m slow tests/pericles/test_ollama_contract.py -q` with Ollama up, where the new `test_ollama_embeds_with_nomic` passes. That test asserts the vectors are 768-dimensional and the same for the same text. Report it as skipped if Ollama is down.
- [ ] **Step 5: Commit** `feat(llm): embeddings through the gateway, cached and logged`.

### Task 3: Memory formation

**Files:**
- Create: `src/pericles/agents/memories.py`, `src/pericles/agents/social.py`
- Modify: `src/pericles/agents/controller.py` (owns `Social`; `observe` forwards to it; `intents` refreshes positions; `to_dict`/`load` under the key `"social"`)
- Test: `tests/pericles/test_memories.py`

**Interfaces:**
- **Produces in `memories.py`:**
  - `@dataclass(frozen=True) class MemoryItem: tick: int; text: str; importance: int; about: tuple[str, ...]; source: str`. Sources are `SOURCES = ("witnessed", "reflection", "hearsay")`. `about` holds sorted villager ids. It has `to_dict` and `from_dict`.
  - `notable(event: Event, names: Mapping[str, str]) -> tuple[str, tuple[str, ...]] | None`, which returns `(text, about)` for the kinds in the table, else `None`.
  - `class MemoryStore` with:
    - `items: dict[str, list[MemoryItem]]`
    - `add(self, vid: str, item: MemoryItem, cap: int) -> None`
    - `of(self, vid: str) -> list[MemoryItem]`
    - `prune(self, alive: Collection[str]) -> None`
    - `to_dict` and `from_dict`
- **Produces in `social.py`:**
  - `class Social` with:
    - `memories: MemoryStore`
    - `opinions` (Task 5)
    - `goals: dict[str, tuple[str, ...]]`
    - `positions: dict[str, Coord]`
  - `see(self, state: WorldState) -> None` records every living villager's position. It is called at the start of `Controller.intents`.
  - `observe(self, state: WorldState, events: Sequence[Event], config: AgentConfig) -> list[tuple[str, MemoryItem]]` forms memories for this tick's events and returns what it added, in order. Task 4 adds embedding to it.
  - `to_dict` and `from_dict`. A missing `"social"` key in an M2b snapshot loads as empty.

**Notable kinds.** The default importance comes from `AgentConfig.memory_importance`. Texts use names, falling back to the id; the controller passes `names` built from `state.villagers` plus `state.dead`.

| Kind | about (data keys) | importance | text |
|---|---|---|---|
| died | villager | 9 | `"{villager} died ({cause})."` |
| born | child, mother, father | 7 | `"{child} was born to {mother} and {father}."` |
| couple_formed | villagers | 7 | `"{a} and {b} became partners."` |
| couple_proposed | actor, target | 5 | `"{actor} asked {target} to be partners."` |
| couple_proposal_expired | actor, target | 4 | `"{target} did not answer {actor}'s proposal."` |
| conceived | mother, father | 6 | `"{mother} is expecting a child with {father}."` |
| pregnancy_lost | mother, father | 8 | `"{mother} lost the child she was expecting with {father}."` |
| came_of_age | villager | 5 | `"{villager} came of age."` |
| building_completed | (none) | 4 | `"A {kind} was finished."` |
| technology_learned | actor | 5 | `"{actor} learned {technology}."` |
| moved_in | actor | 4 | `"{actor} moved into a house."` |
| inherited | from, to | 5 | `"{to} inherited {qty} {item} from {from}."` |
| need_critical | actor | 6 | `"{actor}'s {need} became critical."` |
| tool_broken | actor | 3 | `"{actor}'s {item} broke."` |

`couple_proposal_expired` emits `actor` (the proposer) and `target`.

**Witness rule.** A living villager `v` gets a `witnessed` memory of an event in any of these cases:
- `v` is in `about`;
- `v` is the partner, a parent or a child (by `parents`) of someone in `about`;
- `v` is within `perception_radius` (Manhattan) of the last-known position of someone in `about`. Use `Social.positions`, which still has the position of someone who died this tick.

`building_completed` is witnessed within that radius of the building's tile. `need_critical` and `tool_broken` are only remembered by their actor. Children form memories too: they are seeded for adulthood (§4.4).

- [ ] **Step 1: Write the failing tests** (`REQ-AGT-006` AC1). For each kind with a test, assert its text and importance.
  - `test_notable_events_become_memories_with_text_and_importance`: died, born, couple_formed, building_completed, need_critical.
  - `test_witnesses_are_the_involved_their_family_and_those_in_sight`: one villager is involved, one is the dead villager's partner 30 tiles away, one is 5 tiles away and one is 20 tiles away. Only the first three remember the death.
  - `test_need_critical_is_only_remembered_by_its_actor`.
  - `test_children_form_memories`.
  - `test_memory_cap_drops_lowest_importance_then_oldest`: with `memory_max=3` and four memories of importance 5, 3, 3 and 9, the remaining items are the 5, the newer 3 and the 9.
  - `test_dead_villagers_are_pruned_but_remembered` (Review Focus 3).
  - `test_social_round_trips_and_m2b_snapshots_load_empty`: `Controller.to_dict()` has a `"social"` key, and loading a dict without it gives an empty `Social`.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_memories.py -q`. Expected: FAIL on import.
- [ ] **Step 3: Implement** `memories.py` and `social.py`, and wire them into `Controller`.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes. The golden digest is unchanged, because memories are not events.
- [ ] **Step 5: Commit** `feat(agents): villagers remember notable events they took part in or saw`.

### Task 4: Recall: scoring and top-K

**Files:**
- Modify: `src/pericles/agents/memories.py`, `src/pericles/agents/social.py`
- Test: `tests/pericles/test_recall.py`

**Interfaces:**
- **Consumes:** `EmbedRequest`, `Vector` and `Gateway.embed_all` from Task 2; `MemoryItem` and `Social` from Task 3.
- **Produces:**
  - `Embed = Callable[[Sequence[EmbedRequest]], list[Vector]]`.
  - `Social.vectors: dict[str, Vector]`, keyed by memory text. It is not saved in snapshots.
  - `Social.observe(state, events, config, embed: Embed | None)`. It embeds every new memory text in one call before adding anything. If `embed` raises, the store is unchanged.
  - `Social.ensure_vectors(self, texts: Iterable[str], tick: int, embed: Embed | None) -> None` fetches missing vectors in one call. On resume this is all cache hits.
  - `score(item: MemoryItem, tick: int, query: Vector | None, vector: Vector | None, involved: frozenset[str], config: AgentConfig, ticks_per_hour: int) -> float`.
  - `recall(social: Social, vid: str, tick: int, query: Vector | None, involved: frozenset[str], config: AgentConfig, ticks_per_hour: int) -> list[MemoryItem]` returns the top `memory_top_k`. It sorts by score descending, then tick descending, then text.

**The score:**
```
recency    = decay ** ((tick - item.tick) / ticks_per_hour)
importance = item.importance / 10
relevance  = (cos(query, vector) + 1) / 2   if query and vector are both present and nonzero, else 0
score      = w_recency*recency + w_importance*importance + w_relevance*relevance
             + (reputation_boost if set(item.about) & involved else 0)
```

- [ ] **Step 1: Write the failing tests** (`REQ-AGT-006` AC2 and AC3). All use the fake embedder through a `FakeBackend`-backed `Gateway`.
  - `test_score_combines_recency_importance_and_relevance`: hand-computed values for three items, to 1e-9.
  - `test_recall_returns_top_k_by_score_with_deterministic_ties`.
  - `test_relevant_memories_win_with_the_fake_embedder`: the query is `"bread bakery"`. Among equal-age, equal-importance memories, `"Hugo baked bread at the bakery."` ranks first.
  - `test_reputation_memories_about_involved_villagers_are_boosted`.
  - `test_without_an_embedder_relevance_is_zero`.
  - `test_embed_failure_leaves_the_store_unchanged` (Review Focus 2): the embed function raises `BackendUnavailable`, and `Social.memories` is the same before and after.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_recall.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes.
- [ ] **Step 5: Commit** `feat(agents): recall the top memories by recency, importance and relevance`.

### Task 5: Opinions and event rules

**Files:**
- Create: `src/pericles/agents/opinions.py`
- Modify: `src/pericles/agents/social.py` (`opinions` field, applies rules in `observe`, prunes on death, serialisation)
- Test: `tests/pericles/test_opinions.py`

**Interfaces:**
- **Produces in `opinions.py`:**
  - `@dataclass(frozen=True) class Opinion: trust: float; note: str`.
  - `class Opinions` with:
    - `of(self, holder: str) -> dict[str, Opinion]`
    - `get(self, holder: str, other: str) -> Opinion | None`
    - `adjust(self, holder: str, other: str, delta: float, note: str | None, config: AgentConfig) -> None`. The delta is clamped to ±`opinion_max_delta` and trust to [-1, 1]. The note is cut to `opinion_note_chars`; when the note is `None` the old note is kept, and a new opinion starts at trust 0 with note `""`.
    - `prune(self, alive: Collection[str]) -> None` drops the dead as holders and keeps opinions about them.
    - `to_dict` and `from_dict`.
- **Event rules:** for each event whose kind is in `opinion_rules`, both villagers named by the event adjust their opinion of each other by the rule's value. For `couple_proposal_expired`, only the proposer adjusts its opinion of the target. The notes are `"partners since day {d}"` and `"ignored my proposal"`.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-010` AC1 and AC2).
  - `test_trust_is_clamped_to_the_unit_interval_and_deltas_to_the_cap`.
  - `test_notes_are_short_and_kept_when_not_given`.
  - `test_couple_formed_raises_mutual_trust`.
  - `test_ignored_proposal_lowers_the_proposers_trust_only`.
  - `test_rules_come_from_config`: with `opinion_rules={}`, nothing changes.
  - `test_opinions_round_trip_and_holders_are_pruned_on_death`.
- [ ] **Step 2: Run** the new file. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes.
- [ ] **Step 5: Commit** `feat(agents): opinions with trust and notes; event rules from config`.

### Task 6: plan.v3 prompt: goals, memories and opinions

**Files:**
- Create: `src/pericles/agents/prompts/plan.v3.{system,user,retry}.txt` (copies of v2)
- Modify: `src/pericles/agents/prompt.py`, `src/pericles/agents/planmind.py`, `src/pericles/agents/config.py` and `default_settings.yaml` (default `plan.v3`)
- Test: `tests/pericles/test_prompt_recall.py`

**Interfaces:**
- **Consumes:** `Social`, `recall`, `Social.ensure_vectors` and `Embed` from Tasks 3–5.
- **Produces:**
  - `@dataclass(frozen=True) class Recall` in `prompt.py`, with fields:
    - `goals: tuple[str, ...] = ()`
    - `memories: tuple[MemoryItem, ...] = ()`, in score order
    - `opinions: tuple[tuple[str, str, Opinion], ...] = ()`, holding `(id, name, opinion)` sorted by id
  - `Situation` gains `recall: Recall = Recall()`.
  - `involved(view: View, villager: Villager, plan: Plan | None, radius: int) -> frozenset[str]` returns the villagers in perception, family, and villager targets named in the current plan.
  - `query_text(villager: Villager, situation: Situation) -> str` is the current goal and the triggers, plus the involved villagers' names.
  - `PlanMind(..., social: Social, embed: Embed | None)`. `plan_minds(...)` gains the same two arguments.
  - In `PlanMind._plan`, all asking villagers' query texts and their candidate memory texts are embedded in one `embed_all` call (through `ensure_vectors`) before the prompts are built.

**New sections:**

| Section | Lines | Rank |
|---|---|---|
| `Your goals` | `- {goal}` | `ALWAYS` |
| `What you remember` | `- day {d}, hour {h}: {text}`, with ` (heard)` appended for `hearsay` and ` (your thought)` for `reflection` | `MEMORIES = 3` |
| `What you think of others` | `- {name} ({id}): trust {trust:+.1f}; {note}` | `OPINIONS = 4` |

Each section is omitted when it has no lines. The order is: you, traits, needs, goals, plan, memories, opinions, belongings, family, nearby, stores, recipes, actions. The trimming ranks become `RECIPES 1, NEARBY 2, MEMORIES 3, OPINIONS 4, STORES 5, FAMILY 6, BELONGINGS 7`. Memories are trimmed lowest-scored first: they are listed in score order, and `fit` drops last lines.

- [ ] **Step 1: Write the failing tests** (`REQ-AGT-002` AC1, AC3 and AC4).
  - `test_prompt_shows_goals_memories_and_opinions`: exact lines for one goal, one witnessed memory, one hearsay memory and one opinion.
  - `test_memories_are_trimmed_lowest_scored_first`.
  - `test_involved_villagers_are_in_sight_family_or_plan_targets`.
  - `test_plan_mind_embeds_queries_and_memories_in_one_call`: three asking villagers cause exactly one embed backend call.
  - `test_many_memories_and_opinions_fit_the_budget_deterministically` (Review Focus 5).
  - `test_plan_v3_is_the_default_and_v2_still_loads`.
- [ ] **Step 2: Run** the new file. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Tests that pin `plan.v2` move to `plan.v3`. The golden digest changes, because the prompts change; re-pin it with `PERICLES_UPDATE_GOLDEN=1 uv run pytest tests/golden -q`. Then run it twice with the variable unset. Expected: it passes twice with the same digest.
- [ ] **Step 5: Commit** `feat(agents): plan.v3 prompt recalls goals, memories and opinions`.

### Task 7: Daily reflection

**Files:**
- Create: `src/pericles/agents/reflection.py`, `src/pericles/agents/prompts/reflect.v1.system.txt`, `src/pericles/agents/prompts/reflect.v1.user.txt`
- Modify:
  - `src/pericles/agents/prompt.py`: `load_template(version, parts=PARTS)`; reflection loads `("system", "user")`.
  - `src/pericles/agents/planmind.py`: `reflect` method.
  - `src/pericles/agents/controller.py`: the schedule.
  - The steering test also covers the reflect templates.
- Test: `tests/pericles/test_reflection.py`

**Interfaces:**
- **Produces in `reflection.py`:**
  - pydantic models that forbid extra fields:
    - `NewMemory(text: str (min 1), importance: int (1..10))`
    - `OpinionUpdate(villager: str, trust_delta: float, note: str)`
    - `Reflection(memories: tuple[NewMemory, ...], opinion_updates: tuple[OpinionUpdate, ...], goals: tuple[str, ...])`
  - `reflection_messages(view: View, villager: Villager, social: Social, template: Template) -> tuple[Message, Message]`. The sections are:
    - you, traits and needs;
    - "Since your last reflection": the `reflection_recent` most recent memories, oldest first;
    - "What you think of others": all opinions;
    - "Your goals".
  - `check_reflection(value: Reflection, villager: Villager, state: WorldState, config: AgentConfig) -> str | None` returns `None`, or the first problem among these:
    - more than `reflection_max_memories` memories or `reflection_max_goals` goals;
    - an update about the villager themselves;
    - an update about an id that is neither in `state.villagers` nor in `state.dead`.
  - `apply_reflection(value: Reflection, vid: str, tick: int, social: Social, state: WorldState, config: AgentConfig, embed: Embed | None) -> None`:
    - It embeds the new memory texts first; if that raises, nothing is applied.
    - It adds the memories with `source="reflection"`, `about=()` and `tick=tick`.
    - It applies the opinion updates through `Opinions.adjust`, dropping updates about the dead.
    - It replaces the goals with `value.goals`, de-duplicated in order.
  - `REFLECT_KIND = "reflection"`.
- **Produces in `PlanMind`:**
  - `reflect(self, view: View, villagers: Sequence[Villager]) -> None` makes one `complete_all` call, with one `Request` per villager: `kind="reflection"`, `output=Reflection`, `template=config.reflection_template` and seed `seed_for(seed, vid, tick)`. There are no retries.
  - A valid answer is applied, and `("reflected", {actor, model, memories: n, opinion_updates: n, goals: [...]})` is noted.
  - An invalid one is noted as `("reflection_invalid", {actor, model, error})`.
  - The events come out through `take_events` like the plan events.
- **Controller:** at ticks where `tick % ticks_per_day == reflection_hour * ticks_per_hour`, before the planners prepare, call each planner's `reflect` with all living adults whose `model` is that planner's key, in id order. It doesn't matter whether they are due or in a fallback window.

- [ ] **Step 1: Write the failing tests** (`REQ-AGT-007` AC1 and AC2; `REQ-SOC-010` AC2 for the update tests).
  - `test_each_adult_reflects_once_a_day_at_the_reflection_hour`: over 2 days with 2 adults and 1 child, there are exactly 4 reflection requests, in 2 batches.
  - `test_valid_reflection_is_applied_atomically`: memories, opinions and goals all change, and the `reflected` event carries the counts.
  - `test_invalid_reflection_is_skipped_and_logged`: an unknown villager id, too many goals, or "not json" leave `Social` unchanged and log `reflection_invalid` with the error.
  - `test_reflection_about_the_dead_drops_that_update` (Review Focus 3).
  - `test_trust_delta_beyond_the_cap_is_clamped`.
  - `test_child_memories_survive_coming_of_age_and_it_reflects` (Review Focus 4).
  - `test_reflect_templates_contain_no_steering_phrases`.
- [ ] **Step 2: Run** the new file. Expected: FAIL.
- [ ] **Step 3: Implement.** Write `reflect.v1` as neutral framing: "Think back over your day…". It asks for JSON in the schema with at most `$max_memories` memories and `$max_goals` goals, and it contains no steering phrases.
- [ ] **Step 4: Run** `uv run pytest -q`. Re-pin golden, adding one reflection reply rule per villager to `tests/golden/plans.yaml` (`kind: reflection`). Then run golden twice. Expected: it passes twice, and the test also asserts at least one `reflected` event.
- [ ] **Step 5: Commit** `feat(agents): daily reflection into memories, opinions and goals`.

### Task 8: Experiment wiring and resume

**Files:**
- Modify:
  - `src/pericles/experiment/launch.py`: the gateway gets `embedder`; the controller gets `Social` and `embed`; `meta.json` `templates` gains `"reflect"`.
  - `src/pericles/experiment/config.py` and `experiments/llm-village.yaml`: add `embedder: {backend: local, name: nomic-embed-text}`.
  - `README.md`: one paragraph on memory and reflection.
- Test: `tests/pericles/test_llm_launch.py`, `tests/golden/test_golden.py`

**Interfaces:**
- **Consumes:** everything above.
- **Produces:**
  - `_controller(experiment, engine, gateway)` passes `social=controller.social` and `embed=gateway.embed_all if gateway.embedder else None` to `plan_minds`. There is one `Social` per controller, shared by all plan minds.
  - `Session` resume calls `social.ensure_vectors` lazily; prepare already does this, so there's no explicit warm-up.

- [ ] **Step 1: Write the failing tests** (`REQ-AGT-006` AC1, `REQ-AGT-007` AC1, `REQ-NFR-001` AC1).
  - `test_runs_with_an_embedder_log_embed_calls_and_meta_lists_reflect`.
  - `test_resume_restores_social_state_and_replays_identically` (Review Focus 1): run 2 days with the fake backend and fake embedder, then resume from the day-1 snapshot to day 2. Assert:
    - the event-log digest equals the uninterrupted run's;
    - the resumed half makes zero generation backend calls in replay mode;
    - `Social` at day 2 equals the uninterrupted run's.
  - `test_llm_village_example_declares_the_embedder`.
- [ ] **Step 2: Run** these tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes. Deliberately break `_controller` (pass `embed=None`) and confirm the first test fails, then restore it.
- [ ] **Step 5: Commit** `feat(experiment): runs wire memory, reflection and embeddings; resume keeps social state`.

### Task 9: LLM budget metric

**Files:**
- Modify:
  - `src/pericles/analysis/metrics.py`
  - `src/pericles/experiment/launch.py` (`_write_metrics` passes the call log)
  - the `pericles run`/`resume` CLI end-of-run summary: one line
- Test: `tests/pericles/test_metrics_llm.py`

**Interfaces:**
- **Produces:**
  - `llm_usage(rows: Sequence[Row], calls: Iterable[CallRecord], per_day: int) -> list[Row]` gives two rows per day:
    - `llm_calls`: `calls` rows with `kind != "embed"` and `tick // per_day == day`.
    - `llm_calls_per_adult`: `llm_calls` divided by that day's `adults` row, or 0 when there are no adults.
  - `budget_line(rows: Sequence[Row], budget: float) -> str` returns `"LLM calls per adult per day: {mean:.1f} (budget {budget:.0f})"`, with `" over budget"` appended when the mean over complete days is above `budget`.

- [ ] **Step 1: Write the failing tests** (`REQ-NFR-004` AC1).
  - `test_llm_calls_per_adult_per_day_excludes_embeddings_and_counts_retries`.
  - `test_cached_calls_count_so_replays_report_the_same`.
  - `test_budget_line_flags_over_budget`.
  - `test_metrics_parquet_has_llm_rows_for_a_model_run`.
  - `test_default_village_stays_within_budget`: the golden village, with default parameters and the fake backend, gives a mean `llm_calls_per_adult` of at most `LLMConfig().budget_per_adult_day`.
- [ ] **Step 2: Run** the new file. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes. Deliberately break the embed exclusion and confirm a test fails.
- [ ] **Step 5: Commit** `feat(analysis): LLM calls per adult per day in metrics, with a budget line`.

### Task 10: Live check and documentation

**Files:**
- Modify:
  - `docs/requirements/agt.md`: AGT-002, 006 and 007 become Implemented.
  - `docs/requirements/soc.md`: SOC-010.
  - `docs/requirements/nfr.md`: NFR-004.
  - `docs/requirements/milestones.md`: M2 done.
  - `README.md`: status line.
  - ADR-0019: a Consequences note with the live numbers.

- [ ] **Step 1: Run the live check.** With Ollama up, run `uv run pericles run experiments/llm-village.yaml --out runs/m2c-live`. Expected:
  - it completes 3 days;
  - the summary line shows LLM calls per adult per day of 20 or fewer;
  - `reflected` events: 6 adults × 3 days, with fewer only if villagers died;
  - `reflection_invalid` is at most 20% of the reflections.
  Record the numbers in ADR-0019 Consequences. If the call count is over budget, stop and report to the user instead of tuning.
- [ ] **Step 2: Update the statuses**, then run `PYTHONPATH=tools uv run python -m pericles_tools.traceability check`. Expected: clean, with M2 done and every M2 requirement linked to tests.
- [ ] **Step 3: Run all gates:** `uv run pytest -q`, mypy, ruff, the adr check and `mutation_gate run --changed-since origin/main`. Expected: everything passes, with agents and llm at 70% or more. Delete `mutants/` first if `default_settings.yaml` changed since the last mutation run.
- [ ] **Step 4: Commit** `docs: M2 done — memory, reflection, opinions and LLM budget implemented`.
