# M3b-0 Hybrid Minds Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut LLM calls per adult per day under budget, for any model, by:
- answering obvious decisions with rule-made plans;
- constraining each call's output schema to the values valid right now;
- letting each kind of call use its own model.

**Architecture:**
- A pure `routine()` function in `pericles.agents` runs inside `PlanMind.prepare`, before a plan request is batched. When it returns a `Plan`, that plan is adopted without an LLM call and logged as `plan_routine`.
- Per-call JSON schemas are built from the existing `Catalog` and passed on `Request.schema`. The gateway sends them instead of the static pydantic schema.
- `llm.roles` is resolved in the gateway's model lookup.
- Nothing changes in `pericles.core`.

**Tech Stack:** Python 3.12+, pydantic v2, pytest, Ollama JSON-schema `format`.

**Spec:** `docs/superpowers/specs/2026-11-29-hybrid-minds-design.md`, plus ADR-0021, REQ-AGT-012, REQ-LLM-010 and REQ-AGT-003 AC3.

## Global Constraints

- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. The engine stays deterministic.
- Every routine decision is a pure function of world state, the plan record and config: no clock, no unseeded randomness.
- No magic values. Every new parameter lives in a config dataclass and in `src/pericles/experiment/default_settings.yaml`.
- TDD. Each test that verifies a requirement carries `@pytest.mark.req("REQ-…")` and names the AC in its docstring.
- Mutation thresholds: core ≥80%, agents and llm ≥70%. `experiment` is not gated, so its tests must fail on a broken implementation.
- Prompt template text is not changed. A template version pins its text (ADR-0018 §8). The per-call schema is not template text.
- Commit messages end with exactly `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Nothing else: no `Claude-Session` line.
- User decisions (2026-11-29):
  - `agents.routine.enabled` defaults to true;
  - `llm.roles` is built now and defaults to empty;
  - the second live-check model is mistral-small3.2:24b.

## Review Focus

1. **Routine loop with no progress.**
   - A standing job whose step finishes at once, for example a gather with a full carry, must not cycle routine plans every tick.
   - The repeat plan is `[work step, store]`, and `routine.max_in_row` consecutive routine plans force an LLM ask.
   - Pinned by Task 2's `test_standing_job_repeats_work_then_store` and `test_max_in_row_forces_an_llm_ask`.
2. **Routine must never decide anything social.**
   - A last LLM plan ending in `talk`, `give` or `court` is not a standing job.
   - `periodic` and `dialogue` triggers always go to the LLM.
   - Pinned by Task 2's `test_social_and_periodic_go_to_the_llm`.
3. **Routine off must be today's behaviour exactly.**
   - With `routine.enabled: false`, a scripted-fake run's events and call log equal those of a run without the tier.
   - Pinned by Task 3's `test_routine_off_matches_pre_routine_run`.
4. **Resume across routine state.**
   - `Record.last_llm_plan` and `Record.routine_in_row` round-trip.
   - A run resumed mid-standing-job replays identically.
   - Pinned by Task 3's `test_resume_mid_standing_job_replays_identically`.
5. **Enum schemas that are too big, or empty.**
   - Over `llm.max_enum_values`, a field falls back to a plain string.
   - An empty valid set still yields a schema the backend accepts: an enum with only `null` for optional fields.
   - Pinned by Task 4's `test_schema_falls_back_above_limit` and `test_empty_target_set_allows_only_null`.

---

### Task 1: Settings and ADR wording

**Files:**
- Modify `src/pericles/agents/config.py`:
  - add a `RoutineConfig` dataclass;
  - add `AgentConfig.routine`;
  - add validation.
- Modify `src/pericles/llm/config.py`: add `LlmConfig.roles` and `LlmConfig.max_enum_values`, plus validation.
- Modify `src/pericles/experiment/default_settings.yaml`: `agents.routine`, `llm.roles: {}` and `llm.max_enum_values`.
- Modify `src/pericles/experiment/config.py` (or wherever `agents:` and `llm:` YAML are parsed) so it parses the nested `routine` block and `roles`.
- Modify `docs/adr/0021-hybrid-minds.md` §1 and `docs/requirements/agt.md` REQ-AGT-012 AC1, as an amendment:
  - the standing job is bounded by the periodic re-plan (`replan_hours`) and by `routine.max_in_row`, not by `repeat_hours`;
  - routine decisions are rule-made plans, not scripted-mind decisions.
- Test: `tests/pericles/test_agent_config.py`, `tests/pericles/test_llm_config.py`, and the settings-loading test that covers `default_settings.yaml`.

**Interfaces (Produces):**

```python
@dataclass(frozen=True)
class RoutineConfig:
    enabled: bool = True
    needs: tuple[str, ...] = ("eat", "sleep")          # subset of RELIEFS
    repeatable: tuple[str, ...] = ("gather", "craft")  # plan actions a standing job may repeat
    max_in_row: int = 4                                # routine plans before an LLM ask is forced
```

- `AgentConfig.routine: RoutineConfig`.
- `LlmConfig.roles: Mapping[str, str]`: call kind → model key. Valid kinds are `("plan", "dialogue", "reflection")`, exported as `ROLE_KINDS` from `pericles.llm.config`.
- `LlmConfig.max_enum_values: int = 64`.

- [ ] **Step 1: Write failing tests:**
  - `test_routine_defaults_and_validation`:
    - the defaults above;
    - `needs` outside `RELIEFS` is rejected with a message naming `routine.needs`;
    - `repeatable` outside the plan actions is rejected;
    - `max_in_row < 1` is rejected.
  - `test_roles_and_enum_limit_validation`:
    - an unknown kind gives `roles.<kind>: unknown call kind`;
    - an unknown model gives `roles.<kind>: unknown model`;
    - `max_enum_values < 1` is rejected.
  - A settings test showing that `default_settings.yaml` loads these values. Mark the routine tests `REQ-AGT-012` and the roles tests `REQ-LLM-010`.
- [ ] **Step 2: Run them** with `uv run pytest tests/pericles/test_agent_config.py tests/pericles/test_llm_config.py -q`. Expected: FAIL, with the attributes missing.
- [ ] **Step 3: Implement** the dataclasses, the validation, the YAML parsing and the defaults. Amend the ADR and REQ wording as described under Files.
- [ ] **Step 4: Run** `uv run pytest -q`, then `PYTHONPATH=tools uv run python -m pericles_tools.adr check`, then `PYTHONPATH=tools uv run python -m pericles_tools.traceability check`. Expected: PASS.
- [ ] **Step 5: Commit** as `feat(agents,llm): routine, roles and enum-limit settings`.

### Task 2: The routine function

**Files:**
- Create `src/pericles/agents/routine.py`.
- Modify `src/pericles/agents/executor.py`: export a constant `FULL_CARRY = "no room to carry more"` and use it in `_gather`'s failure text, so routine can recognise that failure without a copied string.
- Test: `tests/pericles/test_routine.py`.

**Interfaces:**
- Consumes:
  - `Catalog` and `Plan`/`Step` from `agents/plan.py`;
  - `View.level(villager, need)`;
  - `AgentConfig.act_at`;
  - `RoutineConfig`;
  - trigger names from `agents/config.py` (`TRIGGERS`).
- Produces:

```python
@dataclass(frozen=True)
class Routine:
    plan: Plan
    rule: str  # "need" | "standing_job" | "full_carry"

def routine(
    view: View,
    villager: Villager,
    triggers: tuple[str, ...],
    catalog: Catalog,
    last_llm_plan: Plan | None,
    failure: str | None,
    in_row: int,
) -> Routine | None: ...
```

**Rules, in order.** The first one that matches wins. Return None when none matches.
1. **Hand off to the LLM.** Return None when any of these holds:
   - `view.config.routine.enabled` is false;
   - `in_row >= max_in_row`;
   - `"periodic"` or `"dialogue"` is in `triggers`.
2. **Need.**
   - Applies when `"need"` is in `triggers`, or when the villager is idle with a need past `act_at`.
   - Take the need in `routine.needs` with the highest `level - act_at` that is ≥ 0. Ties break by `RELIEFS` order.
   - If that need's relief action is not in `catalog.unavailable`, return `Plan(goal=f"relieve {need}", steps=(Step(action=need),), reason="routine")` with rule `"need"`.
   - The relief action is the need's name: `eat` and `sleep` are plan actions.
3. **Full carry.**
   - Applies when `"step_failed"` is in `triggers` and `failure` starts with `FULL_CARRY`.
   - Return `[store]`: `Step(action="store")`, where target None means any.
   - The goal is the last LLM plan's goal, or `"make room"`. The rule is `"full_carry"`.
4. **Standing job.**
   - Applies when `triggers` holds only `"idle"` and/or `"step_completed"`, `last_llm_plan` is not None, and its last step's action is in `routine.repeatable`.
   - That step's target must still be in `catalog.targets[action]`, and its action must not be in `catalog.unavailable`.
   - Return `Plan(goal=last.goal, steps=(last_step, Step(action="store", target=<output item>)), reason="routine")` with rule `"standing_job"`.
   - The output item is the gather target for `gather`. For `craft`, it is the recipe's output item from `view.ctx.registry.recipes`. If a recipe has several outputs, use `store` with no target.

- [ ] **Step 1: Write failing tests**, each marked `REQ-AGT-012` and naming its AC:
  - `test_need_with_relief_gives_one_step_plan`: hunger past act_at gives `[eat]`. Sleep beats eat when its excess is larger.
  - `test_need_relief_unavailable_goes_to_llm`: eat is unavailable, so the result is None.
  - `test_full_carry_failure_gives_store`.
  - `test_standing_job_repeats_work_then_store`: the last LLM plan was `[gather wood]`, so the result is `[gather wood, store wood]`. For a craft, the store target is the recipe output.
  - `test_standing_job_needs_a_still_valid_target`: the wood target is no longer in the catalog, so the result is None.
  - `test_social_and_periodic_go_to_the_llm`:
    - a last step of `talk`, `give` or `court` gives None;
    - a `periodic` trigger gives None even with hunger;
    - a `dialogue` trigger gives None.
  - `test_max_in_row_forces_an_llm_ask`: `in_row == max_in_row` gives None.
  - `test_routine_disabled_always_none`.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_routine.py -q`. Expected: FAIL, with the module missing.
- [ ] **Step 3: Implement** `routine.py` following the rules above.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** as `feat(agents): routine decisions as rule-made plans`.

### Task 3: PlanMind uses routine

**Files:**
- Modify `src/pericles/agents/planmind.py`:
  - add the `Record` fields;
  - make `prepare` call routine;
  - emit `plan_routine`.
- Modify `src/pericles/agents/memories.py` or `social.py` only if `plan_routine` must be ignored there. It must not create memories.
- Test: `tests/pericles/test_planmind.py`, and `tests/pericles/test_llm_launch.py` for resume.

**Interfaces:**
- `Record.last_llm_plan: Plan | None = None` and `Record.routine_in_row: int = 0`, both saved in `to_dict` and `from_dict`.
- The event is `plan_routine` with `{actor, triggers, rule, goal, steps}`.

**Behaviour:**
- In `prepare`, compute `fired` for each villager (`fired and not stalled`), and build its `Catalog` with `catalog_for` as `_plan` does.
- Call `routine(...)`.
- On a match, the routine plan is adopted:
  - set `record.plan` and `index` to 0;
  - clear `pending` and `failure`;
  - leave `record.planned_tick` unchanged, so the periodic re-plan still counts from the last LLM plan;
  - `routine_in_row += 1`;
  - then `_start`/`_run` as `_plan` does for an adopted plan.
- Villagers routine answers are left out of `asks`.
- Adopting an LLM plan sets `last_llm_plan = plan` and `routine_in_row = 0`.

- [ ] **Step 1: Write failing tests:**
  - `test_routine_answers_without_an_llm_call`: scripted fake completion, a hungry idle villager. There is no request for that villager, and a `plan_routine` event with rule `need`. (`REQ-AGT-012` AC1)
  - `test_standing_job_then_periodic_asks_llm`:
    - after an LLM `[gather wood]` plan completes, the next plan is routine;
    - once `replan_hours` have passed since the LLM plan, a request is made. (AC1/AC2)
  - `test_routine_off_matches_pre_routine_run`: run the same short scripted-fake village twice, once with `routine.enabled: false` and once with the tier code bypassed. The event streams and the request lists are equal. (AC3)
    - To bypass the tier, compare against the recorded outputs of a run on `main`'s behaviour. The simplest form: assert that with routine disabled `routine()` is never consulted and the request sequence equals the one a fixture lists. Pick whichever is robust, and state the choice in the report.
  - `test_record_round_trips_routine_fields`.
  - `test_resume_mid_standing_job_replays_identically`: in `test_llm_launch.py`, follow the pattern of `test_resume_judges_open_promises_identically`.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_planmind.py tests/pericles/test_llm_launch.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the behaviour described above.
- [ ] **Step 4: Re-pin the golden run.** Run `uv run pytest -q`. The golden replay is expected to change, because routine answers some asks. Run `PERICLES_UPDATE_GOLDEN=1 uv run pytest tests/golden -q`. Remove the scripted replies in `tests/golden/plans.yaml` that are now unused, if the fake complains about them. Then run the plain suite again. Expected: PASS. Explain the re-pin in the commit body.
- [ ] **Step 5: Run the mutation gate** with `rm -rf mutants && PYTHONPATH=tools uv run python -m pericles_tools.mutation_gate run --changed-since origin/main`. Expected: agents ≥70%.
- [ ] **Step 6: Commit** as `feat(agents): plan minds answer routine decisions without an LLM call`.

### Task 4: Per-call enum schemas

**Files:**
- Modify `src/pericles/llm/types.py`: add `Request.schema: Mapping[str, Any] | None = None`.
- Modify `src/pericles/llm/gateway.py`: `_call` uses `request.schema` when it is set, and `schema_of(request.output)` otherwise.
- Modify `src/pericles/agents/plan.py`: add `plan_schema(catalog: Catalog, limit: int) -> dict[str, Any]`.
- Modify `src/pericles/agents/dialogue.py`: add `turn_schema(items: Sequence[str], about: Sequence[str], limit: int) -> dict[str, Any]`, and pass it on dialogue requests.
- Modify `src/pericles/agents/planmind.py`: pass `schema=plan_schema(...)` on plan requests.
- Test: `tests/pericles/test_plan.py`, `tests/pericles/test_dialogue_prompt.py` and `tests/pericles/test_gateway.py`, or wherever `_call` is tested.

**Schema rules:**
- Start from `Plan.model_json_schema()` (and `Turn.model_json_schema()`), deep-copied.
- **Plan:**
  - `Step.target` becomes `{"anyOf": [{"enum": sorted(union of catalog.targets values)}, {"type": "null"}]}`.
  - `Step.item` becomes the same with `catalog.items`.
  - `action` stays the existing Literal enum.
- **Turn:**
  - `Terms.give` and `Terms.get` become `{"type": "object", "properties": {item: {"type": "integer", "minimum": 1} for item in items}, "additionalProperties": false}`;
  - `about` becomes `{"anyOf": [{"enum": about}, {"type": "null"}]}`. Here `about` is the speaker's known knowledge ids plus the ids of living villagers, sorted.
- **Limits:**
  - A field whose value list is longer than `limit` keeps its original schema.
  - An empty list yields `{"type": "null"}` for target, item and about, and an object with no properties for give and get.
- The pydantic model stays the validator. `check_plan` and `check_turn` stay the authority.
- The gateway cache key already includes the schema (`llm/cache.py`), so nothing changes there.

- [ ] **Step 1: Write failing tests**, marked `REQ-AGT-003` AC3:
  - `test_plan_schema_lists_valid_targets_and_items`;
  - `test_schema_falls_back_above_limit`;
  - `test_empty_target_set_allows_only_null`;
  - `test_turn_schema_restricts_terms_items_and_about`;
  - `test_gateway_sends_request_schema_over_output_schema`: a fake backend records `BackendCall.schema`;
  - `test_plan_requests_carry_the_catalog_schema`, at the planmind level.
- [ ] **Step 2: Run** the new tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q` and the mutation gate as in Task 3. Expected: PASS, with agents and llm ≥70%.
- [ ] **Step 5: Commit** as `feat(agents,llm): each plan and dialogue call sends its valid values as enums`.

### Task 5: Model roles and per-role metrics

**Files:**
- Modify `src/pericles/llm/gateway.py`:
  - `Gateway` takes `roles: Mapping[str, str]` from `LlmConfig`;
  - `_spec`, and everything that logs the model key, uses `roles.get(request.kind, request.model)`.
- Modify `src/pericles/experiment/launch.py` (or wherever the Gateway is built) to pass `roles`.
- Modify `src/pericles/analysis/metrics.py`:
  - `llm_usage` also emits `llm_calls.<kind>` rows per day, for each non-embed kind seen;
  - `budget_line` is unchanged.
- Test: `tests/pericles/test_gateway.py`, `tests/pericles/test_metrics_llm.py` and `tests/pericles/test_llm_launch.py`.

- [ ] **Step 1: Write failing tests:**
  - `test_roles_route_a_kind_to_its_model`: a plan request for model `a` with `roles: {plan: b}` reaches backend model `b`. The call log records `b`, and the cache key uses `b`'s spec. A dialogue request with no role uses `a`. (`REQ-LLM-010` AC1/AC2)
  - `test_metrics_report_calls_per_kind` (AC2).
  - `test_launch_passes_roles_to_the_gateway`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q` and the mutation gate. Expected: PASS, with llm ≥70%.
- [ ] **Step 5: Commit** as `feat(llm): per-kind model roles and per-kind call metrics`.

### Task 6: Live check on two models, and docs

**Files:**
- Create `experiments/llm-village-mistral.yaml`: identical to `experiments/llm-village.yaml` except `llm.models.llama.name: "mistral-small3.2:24b"`, with a header comment saying it is the second live-check model (ADR-0021 §4).
- Delete the untracked `experiments/_cmp-mistral.yaml` if it is present.
- Modify `README.md`: one paragraph on routine decisions, enum schemas, `llm.roles`, and the two-model live check.
- Modify `docs/requirements/agt.md` and `llm.md`: set REQ-AGT-012, REQ-LLM-010 and REQ-AGT-003 to Implemented once their tests pass. Regenerate the matrix with `PYTHONPATH=tools uv run python -m pericles_tools.traceability matrix`.
- Modify `docs/adr/0021-hybrid-minds.md`: add the live numbers under Consequences.

- [ ] **Step 1: Live runs.**
  - Run `uv run pericles run experiments/llm-village.yaml --out runs/m3b0-llama`, then `uv run pericles run experiments/llm-village-mistral.yaml --out runs/m3b0-mistral`, one after the other in the background.
  - The baselines are `runs/m3a-cmp-llama` and `runs/m3a-cmp-mistral`.
  - Collect for each run:
    - the budget line;
    - calls per kind;
    - the `plan_routine` count per rule;
    - `plan_invalid` and `dialogue_turn_invalid` counts;
    - trades, promises and lessons;
    - deaths.
- [ ] **Step 2: Apply the stop rule.**
  - If either model is over budget, or either model gets clearly worse than its baseline, do not tune. Report the numbers instead. "Clearly worse" means more deaths, or fewer trades plus promises.
- [ ] **Step 3: Update the docs** listed above with the numbers. Run all gates: pytest, mypy, ruff check, ruff format check, the traceability check, the adr check, and the mutation gate.
- [ ] **Step 4: Commit** as `docs: M3b-0 done — routine decisions, enum schemas and model roles`.
