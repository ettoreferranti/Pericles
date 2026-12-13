# M3e Intention Minds Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** LLM villagers choose one intention from a short menu of what is possible now. A deterministic step planner turns it into the existing plan steps, and a rule-based scorer decides the moments that involve no one else. A live check on llama and mistral measures the change against M3d.

**Architecture:**
- **Everything is in `pericles.agents`** (plus analysis and experiment wiring). `pericles.core` does not change.
- **The planner reuses today's plan steps.**
  - The step planner turns an `Intent` into today's `Plan` of `Step`s.
  - Everything downstream is reused unchanged: `check_plan`, the executor's `advance`, `PlanMind._run`, the triggers, the fallback window, and the events `plan_step` and `rejected`.
  - An expansion that fails `check_plan` is a planner bug, not a model error. Tests assert that every expansion passes it.
- **`IntentMind` subclasses `PlanMind`.** It overrides the two decision paths:
  - `_routine` becomes router plus scorer;
  - `_plan` becomes menu, schema, parse and expand.

  Plan mode (`PlanMind`) is untouched, so M3d configs replay.
- **The menu is built from the existing `Catalog`.** The catalog already holds each action's valid targets, unavailable actions with their reasons, and `payload_check` for meeting payloads.

**Tech Stack:** Python 3.12+, pydantic, pytest + `@pytest.mark.req`, mutmut, uv, and Ollama (spike and live check only).

**Spec:** `docs/superpowers/specs/2026-12-13-m3e-intention-minds-design.md` (approved 2026-12-13). Its section "Settled after the builder check" overrides the Design section where the two differ.
- **New requirements:**
  - REQ-AGT-013: intentions and the step planner.
  - REQ-AGT-014: the router and the scorer.
  - REQ-EXP-013: the intent live-check configs.
- **Revised requirements:**
  - REQ-AGT-012 gets a note: plan mode only.
  - REQ-AGT-002 AC2: the menu section replaces the action list in intent prompts.
  - REQ-EXP-006 metrics add the M3e rows.
- **Milestone notes:** M3e is this work. The rest of M3 becomes M3f.

**Branch:** `m3e`, from `main` (M3d merged as #111). The spec is committed as 9004112.

## Global Constraints

- `pericles.core` is not modified. `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`, and the engine stays deterministic: no wall clock and no unseeded randomness. Agent-side randomness, if any, uses `seed_for`.
- **No magic values.** Every number, weight and list below is an `AgentConfig` field with the default given here. Each is validated in the `_problems` style, listed in `src/pericles/experiment/default_settings.yaml` with a comment, and `default_agent_config() == AgentConfig()` holds.
- **New `AgentConfig` settings:**
  - `mind_mode: str = "plan"`, one of `MIND_MODES = ("plan", "intent")`. Task 11 switches the default to `"intent"`, and until then it stays `"plan"`.
  - `intent_template: str = "plan.v8"`
  - `router: RouterConfig`:
    - `llm_triggers = ("periodic", "dialogue", "saw_take", "interrupted", "meeting_soon")`
    - `llm_on_events = ("given", "accused", "penalty_applied", "detained", "released", "contract_made", "contract_breached", "contract_terminated", "office_seated", "office_vacated", "permission_used", "intervened")`: event kinds naming this villager as target, victim, party or holder that send its next decision to the LLM.
    - `fallback_rest_hours = 1.0`
  - `scorer: ScorerConfig`:
    - `w_need = 1.0`, `w_stock = 0.5`, `w_skill = 0.2`, `w_distance = 0.05`, `w_build = 0.3`
    - `night_from = 21`, `night_to = 6`
  - `intent_watch_max_hours = 8.0`
  - `intent_text_max_chars = 200`
  - `intent_reason_max_chars = 120`
- **Templates:**
  - `plan.v1`–`plan.v7` never change.
  - New: `plan.v8.system.txt`, `plan.v8.user.txt`, `plan.v8.retry.txt`, editable in place on this branch until merge.
  - The STEERING phrase test (REQ-AGT-010 AC3) covers v8.
- **Intention record shape** (events and snapshots):
  - `intent {kind, fields: {name: value}, reason}`
  - `kind` is one of `INTENT_KINDS` (Task 3 and Task 4 fix the list).
  - `fields` holds only that kind's fields: flat scalars, enums or lists of enums. No nested objects ever reach the model.
- **New events:**
  - `intent_chosen {actor, kind, fields, reason, decided_by, why, triggers}`, where `decided_by` is `"llm"` or `"scorer"` and `why` is the router's reason string.
  - `intent_expanded {actor, kind, steps}`
  - `intent_failed {actor, kind, fields, reason}`
  - `mind_fallback` keeps its shape and gains `mode`.
- **Anti-goals (tested, not just reviewed):**
  - The scorer only ever returns intents in `SELF_INTENTS`.
  - The scorer never returns an intent whose expansion contains `take` from a store the villager may not use.
  - The scorer never returns an action that a law the villager knows forbids.
  - Menu text contains none of the STEERING phrases.
  - `take` from others' stores is listed with the same neutral wording as one's own.
- **Plan mode unchanged:** with `mind_mode: plan`, every existing test, the golden digest `tests/golden/village.digest` and the M3d cached replays still pass. No existing test may be deleted or loosened to make intent mode pass.
- **Mutation:** agents ≥ 70%, analysis ≥ 70%. Keep each new module small: mutant generation must stay well under CI's 3 GiB per process (`story.py` needed about 3.9 GiB in M3d). Measure any module over about 600 lines with the local probe in Task 12.
- **Budget:** 40 LLM calls per adult per day as a three-day mean, unchanged.
- **Commits end with exactly** `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **The world changes between choosing and doing.** A store empties, a person walks away or dies, or a meeting is cancelled. The planner re-checks preconditions before each step. The villager gets `intent_failed` with a plain reason, and its next LLM prompt states that reason. Nothing crashes, and the planner never retries the same call. Pinned in Task 9 (`test_intent_fails_when_target_store_empties`).
2. **A hungry villager with no food they may use.** The router sends this to the LLM, and "carry on" is not on the menu. If the model fails every retry, the villager rests `fallback_rest_hours` and is not asked again in that window, so no call loop is possible. Pinned in Task 10 (`test_no_reask_inside_fallback_rest`).
3. **An urgent need during a long intention** (guarding, or walking to the hall). The scorer relieves the need, then the interrupted intention is re-expanded and resumed if still possible. A watch ends after its `hours`. Pinned in Task 10 (`test_urgent_need_interrupts_then_resumes`, `test_watch_ends_after_hours`).
4. **A snapshot taken mid-intention.** Restoring it gives the same remaining steps and the same interrupted intention, and the run continues identically. Pinned in Task 10 (`test_record_round_trips_intent_fields`) and by the intent golden in Task 11.
5. **Old runs and configs.** M3d run directories and plan-mode configs still load, replay and render the chronicle, even though they have no intent events and no `mind_mode` key. Pinned in Task 11 (`test_m3d_config_without_mind_mode_still_runs_plan_mode`) and Task 12 (`test_metrics_of_a_plan_mode_run_have_zero_intent_rows`).

---

### Task 1: Schema spike, one call against two

This decides whether one call can carry a union of about 30 intention branches. It produces evidence, not product code.

**Files:**
- Create: `tools/pericles_tools/intent_spike.py`. This is tooling, not product code, and has no mutation gate.
- Modify: the spec, appending a section "Spike result (Task 1)".

- [ ] **Step 1: Build the spike's input.** Write a throwaway JSON schema shaped like spec §2:
  - `anyOf` of 30 object branches;
  - each branch has `kind` as a `const` and 1–5 fields;
  - fields are enums of 2–8 values, or strings with `maxLength`.

  Also write 20 short prompts that each describe a situation and the menu.
- [ ] **Step 2: Run both models.**
  - Each prompt goes to `llama3.1:8b` and `mistral-small3.2:24b` through `pericles.llm.ollama` with `format=<schema>` at temperature 0.7, 3 seeds per prompt.
  - Record:
    - valid JSON;
    - output matches one branch exactly, with no extra keys and values in their enums;
    - mean latency;
    - mean tokens out.
  - Run the same prompts as two steps: pick `kind` from a one-enum schema, then fill that branch.
- [ ] **Step 3: Record the decision in the spec.**
  - Add the table: model × shape (one call, two calls) × the four measures.
  - Ruling: if one call matches a branch exactly in ≥ 95% of outputs for both models, the plan uses one call. Otherwise it uses two calls, and a one-field intent skips the second.
  - Write the ruling as `SHAPE = "one_call" | "two_call"` and quote it in the Task 10 dispatch.
- [ ] **Step 4: Commit** `docs: M3e schema spike result` (the spike script plus the spec section).

### Task 2: Settings, requirements, ADR

**Files:**
- Modify: `src/pericles/agents/config.py`, `src/pericles/experiment/default_settings.yaml`
- Modify: `docs/requirements/agt.md`, `docs/requirements/exp.md`, `docs/requirements/milestones.md` (notes only)
- Modify: `docs/superpowers/specs/2026-12-08-m3d-institutions-design.md` (its forward references to M3e become M3f)
- Create: `docs/adr/0026-intention-minds.md`, and add it to `docs/adr/README.md`
- Modify: `docs/adr/0018-*.md` and `docs/adr/0021-*.md` (an amendment line each)
- Test: `tests/pericles/test_settings.py`, `tests/pericles/test_intent_config.py`

**Interfaces:**
- Produces:
  - `MIND_MODES: tuple[str, ...]`
  - `RouterConfig(frozen dataclass)`
  - `ScorerConfig(frozen dataclass)`
  - the `AgentConfig` fields listed under Global Constraints
  - `AgentConfig.router`, `AgentConfig.scorer`

- [ ] **Step 1: Write the failing tests.**
  - `test_default_settings_list_every_agent_parameter` already exists. It must pass with the new fields.
  - New, in `tests/pericles/test_intent_config.py`:
    - `test_unknown_mind_mode_is_a_field_error`: `mind_mode: dream` yields an error naming `agents.mind_mode`.
    - `test_router_triggers_must_be_known`: `router.llm_triggers: [nap]` is an error naming the field.
    - `test_scorer_weights_must_be_non_negative`: `w_need: -1` is an error.
    - `test_watch_hours_and_fallback_rest_must_be_positive`.
  - Mark each test `@pytest.mark.req("REQ-AGT-014")`.
- [ ] **Step 2: Run them to make sure they fail.** Run `uv run pytest tests/pericles/test_intent_config.py -v`. Expect FAIL.
- [ ] **Step 3: Add the settings with the defaults above.** `mind_mode` stays `"plan"` here.
- [ ] **Step 4: Write the requirements.**
  - **REQ-AGT-013 "Intentions and step planner"**, Must · M3 · Accepted:
    - AC1: The LLM decision in intent mode is one intention from a menu of currently possible intentions, each with only its own fields and valid values.
    - AC2: A deterministic planner expands the intention into steps, and every expansion passes the plan checks.
    - AC3: When an intention cannot be expanded or continued, the villager gets `intent_failed` with a reason, and the next prompt states it.
    - AC4: Every intention chosen, its expansion and any failure is an event, with `decided_by`.
  - **REQ-AGT-014 "Router and scorer"**, Must · M3 · Accepted:
    - AC1: Intent mode routes each decision to the LLM on the configured triggers, on the configured events involving the villager, at the periodic re-plan, and when a pressing need has no relief the scorer may choose. Otherwise the decision goes to the scorer.
    - AC2: The scorer chooses only self-directed intentions. It never chooses taking from a store the villager may not use, an act involving another villager, or an act a known law forbids.
    - AC3: On LLM failure the villager rests `fallback_rest_hours` and is not asked again within it.
    - AC4: With `mind_mode: plan`, decisions equal those of a run without this requirement.
  - **REQ-EXP-013 "Intent live check"**, Should · M3 · Accepted:
    - AC1: Intent twins of the M3d assembly configs exist, differing only in `mind_mode`.
  - **REQ-AGT-012:** add the note "Plan mode only; intent mode uses REQ-AGT-014 (M3e)."
  - **REQ-AGT-002:** add the note "(M3e) intent prompts carry the menu in place of the action list; the same perception, budget and determinism rules apply."
- [ ] **Step 5: Write ADR-0026 from the spec's Design and settled calls.** Leave its Consequences as "to be filled by Task 13". In ADR-0018 and ADR-0021, add "Amended by ADR-0026 (intent mode)".
- [ ] **Step 6: Run all checks.**
  - `uv run pytest tests/pericles/test_settings.py tests/pericles/test_intent_config.py`
  - `PYTHONPATH=tools uv run python -m pericles_tools.traceability check`
  - `PYTHONPATH=tools uv run python -m pericles_tools.adr check`
  - `uv run mypy && uv run ruff check .`
  - Expect all to pass.
- [ ] **Step 7: Commit** `feat(agents): M3e settings, REQ-AGT-013/014, ADR-0026 — REQ-AGT-014`.

### Task 3: Intent vocabulary and menu, self and people

**Files:**
- Create: `src/pericles/agents/intents.py`
- Test: `tests/pericles/test_intents.py`

**Interfaces:**
- Consumes: `Catalog`, `catalog_for` (`agents/plan.py`), `View`, `Villager`, `AgentConfig`.
- Produces:
  - `INTENT_KINDS: tuple[str, ...]`
  - `SELF_INTENTS: frozenset[str]`
  - `CARRY_ON = "carry_on"`
  - `@dataclass(frozen=True) class Field: name: str; values: tuple[str, ...] | None; max_chars: int | None; many: bool = False`. `values=None` means free text capped at `max_chars`; `many=True` means a list of `values`.
  - `@dataclass(frozen=True) class Option: kind: str; text: str; fields: tuple[Field, ...]`
  - `@dataclass(frozen=True) class Menu: options: tuple[Option, ...]; unavailable: Mapping[str, str]`
  - `class Intent(BaseModel, frozen=True, extra="forbid"): kind: str; fields: dict[str, Any] = {}; reason: str = ""`
  - `menu_for(view: View, villager: Villager, catalog: Catalog, *, carry_on: bool) -> Menu`
  - `menu_schema(menu: Menu, max_enum: int) -> dict[str, Any]`, a tagged union with one branch per option. The branch is `{"kind": {"const": kind}, <its fields>, "reason": {"type": "string", "maxLength": intent_reason_max_chars}}`, with `additionalProperties: false` and all of its fields required.
  - `kind_schema(menu: Menu) -> dict[str, Any]` and `branch_schema(option: Option, max_enum: int) -> dict[str, Any]`, for `SHAPE = "two_call"`.
  - `parse_intent(data: Mapping[str, Any], menu: Menu) -> Intent | str`. A string return is the error.

This task covers the kinds in `SELF_INTENTS` plus the people, property, watching and board groups. The meeting and office groups come in Task 4.

| kind | fields (from the catalog) | group |
|---|---|---|
| `eat` | none | self |
| `sleep` | none | self |
| `shelter` | none | self |
| `go_home` | none | self |
| `work` | `job`: the catalog's `gather` targets and `craft` recipes | self |
| `build_my_house` | none | self |
| `store` | none | self |
| `carry_on` | none, listed only if `carry_on=True` | self |
| `talk` | `person`, `about` (text) | people |
| `give` | `person`, `item`, `qty` (enum `"1".."10"`) | people |
| `court` | `person` | people |
| `take` | `store`, `item` | property |
| `inspect` | `store` (own stores) | property |
| `guard`, `patrol` | `building`, `hours` (enum of whole hours `1..intent_watch_max_hours`) | watching |
| `follow` | `person`, `hours` | watching |
| `keep_watch` | `hours` | watching |
| `intervene` | `person` | watching |
| `post` | `text` | board |
| `accuse` | `person`, `act` (took_from, broke_promise, broke_law, other), `victim`, `law` | board |

`SELF_INTENTS = {"eat","sleep","shelter","go_home","work","build_my_house","store","carry_on"}`.

Option text is one plain line per kind. It is neutral (REQ-AGT-010) and states facts, for example `take: take an item from a store you can see` and `eat: eat food you carry or have in a store you may use`. An option with a required field that has no valid values is left out. An action in `catalog.unavailable` is left out and goes to `Menu.unavailable` with the catalog's reason.

- [ ] **Step 1: Write the failing tests** (each marked `@pytest.mark.req("REQ-AGT-013")`):
  - `test_menu_lists_only_valid_targets`: with Bram in reach and Cora out of reach, `talk.person.values == ("bram",)`.
  - `test_option_without_values_is_left_out`: with no store in sight, there is no `take` option.
  - `test_unavailable_action_reported_with_reason`: when not hungry, `"eat" not in kinds` and `menu.unavailable["eat"]` starts with `"eat is not possible now"`.
  - `test_carry_on_only_when_allowed`
  - `test_schema_branch_has_only_its_fields`: the `talk` branch's property keys are `{"kind","person","about","reason"}`.
  - `test_parse_rejects_field_of_other_kind`: `{"kind":"talk","person":"bram","about":"x","item":"axe","reason":""}` gives an error naming `item`.
  - `test_parse_rejects_value_not_in_menu`
  - `test_parse_accepts_valid_intent`
  - `test_take_lists_others_stores_with_neutral_text`: the `take` option includes a store the villager may not use, and its text contains no STEERING phrase.
  - `test_menu_is_deterministic`: two builds from equal views give equal menus.
- [ ] **Step 2: Run them to make sure they fail.** Run `uv run pytest tests/pericles/test_intents.py -v`. Expect FAIL with an import error.
- [ ] **Step 3: Implement `intents.py`.** Values come from `catalog.targets[...]`, `catalog.stores`, `catalog.items` and so on, never from fresh world queries, so the menu agrees with `check_plan`.
- [ ] **Step 4: Run them to make sure they pass.** Run `uv run pytest tests/pericles/test_intents.py -v`, then `uv run mypy && uv run ruff check .`.
- [ ] **Step 5: Commit** `feat(agents): intent vocabulary and menu — REQ-AGT-013`.

### Task 4: Meeting, assembly, office and contract intentions

**Files:**
- Modify: `src/pericles/agents/intents.py`. If it passes about 500 lines, move the institution kinds to `src/pericles/agents/intents_civic.py`, which `intents.py` registers.
- Test: `tests/pericles/test_intents_civic.py`

**Interfaces:**
- Consumes: Task 3's types, `Catalog.topics()`, `catalog.seats`, `catalog.contracts`, `catalog.places`, `catalog.laws`, and `RULE_ACTIONS`.
- Produces these kinds, with flat fields only:

| kind | fields |
|---|---|
| `attend` | `meeting` |
| `propose_resolution` | `where` (meeting/assembly), `text` |
| `propose_law` | `where`, `text`, `forbid` (`RULE_ACTIONS` + `"none"`), `mode` (by_villagers, on_detection, certain), `penalty` (none, fine, confiscate), `penalty_item`, `penalty_qty`, `beneficiary` (victim, village) |
| `amend_law` | `where`, `law`, `text` |
| `repeal_law` | `where`, `law` |
| `propose_office` | `where`, `name`, `duties`, `seats` (`"1".."3"`), `pay_item` (items + `"none"`), `pay_qty`, `pay_every_days`, `permissions` (many of fine, confiscate, detain, spend_communal) |
| `elect` | `where`, `office`, `person` |
| `propose_project` | `where`, `building`, `text` |
| `propose_sanction` | `where`, `person`, `act`, `victim`, `law`, `penalty`, `penalty_item`, `penalty_qty` |
| `propose_contract` | `where`, `person`, `give_item`, `give_qty`, `get_item`, `get_qty`, `every_days` |
| `fine` | `person`, `item`, `qty` (only with the permission) |
| `confiscate` | `person`, `item`, `qty` (only with the permission) |
| `detain` | `person`, `place`, `hours` (only with the permission) |
| `release` | `person` (only with the permission) |
| `spend_communal` | `target`, `item`, `qty` (only with the permission) |
| `resign` | `office` |
| `terminate_contract` | `contract` |

`where` is the enum `("meeting", "assembly")`. `meeting` means calling an ad-hoc meeting at a town hall, and `assembly` means proposing the topic for the next assembly. A value is offered only when that venue exists (a town hall; the assembly enabled).

- [ ] **Step 1: Write the failing tests** (marked `@pytest.mark.req("REQ-AGT-013")`):
  - `test_office_powers_only_with_permission`
  - `test_where_assembly_only_when_enabled`
  - `test_propose_office_fields_are_flat`: no field in any civic branch has `type: object`.
  - `test_every_topic_type_has_an_intention`: the civic kinds cover each of `TOPIC_NAMES`.
  - `test_no_steering_in_civic_options`
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them to make sure they pass.** Also run Task 3's tests, mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): civic intentions — REQ-AGT-013`.

### Task 5: Step planner

**Files:**
- Create: `src/pericles/agents/expand.py`
- Test: `tests/pericles/test_expand.py`

**Interfaces:**
- Consumes: `Intent`, `Catalog`, `Plan`, `Step`, `check_plan`, `normalised`, `resolved`, the `rules` helpers (`first_reachable`, `jobs`, `wanted_building`), `catalog.payload_check`.
- Produces:
  - `@dataclass(frozen=True) class Unexpandable: reason: str`
  - `expand(view: View, villager: Villager, intent: Intent, catalog: Catalog, config: AgentConfig) -> Plan | Unexpandable`. The plan's `goal` is the intent kind and its `reason` is `intent.reason`.
  - `still_possible(view: View, villager: Villager, intent: Intent, catalog: Catalog) -> str | None`. It returns a reason when the intent can no longer be done. Task 10 uses it to resume an interrupted intention.
- **Decomposition, one recipe per kind** (a code table `RECIPES: Mapping[str, Callable[..., Plan | Unexpandable]]`):
  - `eat` → `[eat]`. Without carried food, `[eat target=<nearest store the villager may use with food> item=<that food>]`. Otherwise `Unexpandable("no food you may use within reach")`.
  - `work` → `[gather|craft <job>, store <output>]`
  - `build_my_house` → like `rules.build`: place or continue the site, plus fetching materials.
  - `take` → `[take target=store item=item]`
  - watching kinds → the watch action with `hours`.
  - `propose_*` / `elect` / `amend_law` / `repeal_law`:
    - `where=meeting` → `[call_meeting target=<town hall> topic=… text=… payload=…]`;
    - `where=assembly` → `[propose_topic topic=… text=… payload=…]`.
    - The payload is assembled to core's topic format, for example `propose_law` → `{"op":"enact","law":{"text","mode","penalty","rule"}}`.
  - office powers → the matching action with its fields.
  - `carry_on` → `Unexpandable("carry on")`. Task 10 hands that moment to the scorer.

- [ ] **Step 1: Write the failing tests** (marked `@pytest.mark.req("REQ-AGT-013")`):
  - `test_every_expansion_passes_check_plan`: for each kind in a fixture world where all options are offered, take the first menu value of every field. `expand` gives a `Plan` and `check_plan(plan, catalog, config.max_plan_steps) is None`. This test is the "no mechanical errors" guarantee.
  - `test_eat_fetches_from_own_store_when_none_carried`
  - `test_eat_without_food_is_unexpandable`
  - `test_propose_law_payload_passes_core_check`: `catalog.payload_check("law", payload) is None`.
  - `test_propose_office_assembles_permissions`: `permissions=["fine","detain"]` gives `[{"kind":"fine"},{"kind":"detain","max_hours":<config default>}]`.
  - `test_assembly_venue_uses_propose_topic`
  - `test_still_possible_reports_emptied_store`
  - `test_expand_is_deterministic`
- [ ] **Step 2: Run them to make sure they fail.** Run `uv run pytest tests/pericles/test_expand.py -v`. Expect FAIL.
- [ ] **Step 3: Implement `expand.py`.** Where a field leaves a choice (which store to eat from), pick the nearest, then the lowest id.
- [ ] **Step 4: Run them to make sure they pass.** Also run mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): step planner — REQ-AGT-013`.

### Task 6: Scorer

**Files:**
- Create: `src/pericles/agents/scorer.py`
- Test: `tests/pericles/test_scorer.py`

**Interfaces:**
- Consumes: `ScorerConfig`, `rules.demands`, `rules.utility`, `rules.skill_score`, `rules.jobs`, `rules.wanted_building`, `View.level`, `AgentConfig.act_at`, `AgentConfig.urgent_at`, `expand`, the laws the villager knows (`view` gives them).
- Produces: `score(view: View, villager: Villager, catalog: Catalog, config: AgentConfig) -> Intent | None`. It returns the highest-scoring intent in `SELF_INTENTS` that expands to a plan containing no step a known law forbids, or `None` when nothing qualifies.
- **Scoring:**
  - A need relief scores `w_need × (level − act_at)` when `level ≥ act_at`.
  - A work job scores `w_stock × demand + w_skill × skill − w_distance × distance`.
  - `build_my_house` scores `w_build` when the villager has no home and a house is wanted.
  - `sleep` adds `w_need` during night hours.
  - Ties break by `INTENT_KINDS` order, then by field values.
  - The intent's reason is `"scorer"`.

- [ ] **Step 1: Write the failing tests** (marked `@pytest.mark.req("REQ-AGT-014")`):
  - `test_scorer_relieves_the_most_pressing_need`
  - `test_scorer_works_when_nothing_presses`
  - `test_scorer_returns_none_when_hungry_and_no_food_it_may_use`
  - `test_scorer_only_returns_self_intents`: over 200 seeded random fixture worlds (stores of others full of food, people near, laws), every result is `None` or has `kind in SELF_INTENTS`.
  - `test_scorer_never_takes_from_others_stores`: in the same worlds, no expansion contains a `take`, or an `eat` targeting a store the villager may not use.
  - `test_scorer_skips_forbidden_actions`: with a known law forbidding `gather` and gather as the best job, the result is not gather.
  - `test_scorer_is_deterministic`
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement `scorer.py`.**
- [ ] **Step 4: Run them to make sure they pass.** Also run mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): needs-based scorer — REQ-AGT-014`.

### Task 7: Router

**Files:**
- Create: `src/pericles/agents/router.py`
- Test: `tests/pericles/test_router.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Route: by: str; why: str`, where `by` is `"llm"` or `"scorer"`.
  - `involving(events: Sequence[Event], vid: str, kinds: Sequence[str]) -> bool`. True when an event of a listed kind names `vid` in any of `target`, `victim`, `about`, `parties`, `holder`, `to`, `villager` (other than as `actor`).
  - `route(fired: tuple[str, ...], involved: bool, periodic_due: bool, scorer_choice: Intent | None, pressing: bool, config: RouterConfig) -> Route`

| condition, first that holds | Route |
|---|---|
| a fired trigger is in `llm_triggers` | `llm`, `"trigger:<name>"` |
| `involved` | `llm`, `"involved"` |
| `periodic_due` | `llm`, `"periodic"` |
| `pressing and scorer_choice is None` | `llm`, `"no relief"` |
| `scorer_choice is None` | `llm`, `"nothing to do"` |
| otherwise | `scorer`, `"self"` |

- [ ] **Step 1: Write the failing tests** (marked `@pytest.mark.req("REQ-AGT-014")`). Write one test per table row, in order of precedence. Add `test_involving_ignores_own_acts`: a `given` event with `actor == vid` is not involving.
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement `router.py`.**
- [ ] **Step 4: Run them to make sure they pass.** Also run mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): decision router — REQ-AGT-014`.

### Task 8: The plan.v8 prompt

**Files:**
- Create: `src/pericles/agents/prompts/plan.v8.system.txt`, `plan.v8.user.txt`, `plan.v8.retry.txt`
- Create: `src/pericles/agents/intent_prompt.py`
- Test: `tests/pericles/test_intent_prompt.py`. Also modify the existing steering test so its template list includes v8.

**Interfaces:**
- Consumes: `sections` and `fit`/`render` from `agents/prompt.py`, `Situation`, `Menu`, and `Template` with `load_template`.
- Produces:
  - `intent_messages(view: View, villager: Villager, situation: Situation, menu: Menu, failed: str | None, template: Template) -> tuple[Message, Message]`, the system and user messages.
  - `menu_lines(menu: Menu) -> list[str]`
- **Content:**
  - **System:** who the villager is, plus a plain explanation of the village's institutions (meetings, the assembly, laws as facts, offices, contracts) in at most about 2,000 characters. Choose one intention from the menu; give a short reason.
  - **User:** today's `sections(...)` with the action-list section replaced by `menu_lines`, ordered with the social state first (needs, people near, known laws and penalties, offices and meetings, memories and opinions, then the menu). When `failed` is given, it opens with `You could not <kind>: <reason>.`
  - **Retry:** `Your answer was not valid: $error. Choose one option from the menu.`
  - The `fit` trimming order keeps the menu, as the action list is kept today.

- [ ] **Step 1: Write the failing tests:**
  - `test_menu_replaces_action_list` (`REQ-AGT-002`)
  - `test_failed_intent_is_stated_first` (`REQ-AGT-013`)
  - `test_v8_has_no_steering_phrases` (`REQ-AGT-010`)
  - `test_intent_prompt_is_deterministic` (`REQ-AGT-002`)
  - `test_prompt_fits_budget_keeping_menu`: at `prompt_budget_tokens=2800`, memories are trimmed before the menu.
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Write the templates and `intent_prompt.py`.**
- [ ] **Step 4: Run them to make sure they pass.** Also run mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): plan.v8 intent prompt — REQ-AGT-013`.

### Task 9: IntentMind, the scorer path and events

**Files:**
- Create: `src/pericles/agents/intentmind.py`, with `class IntentMind(PlanMind)`
- Modify: `src/pericles/agents/planmind.py`. Only extract the hooks `IntentMind` overrides. Plan-mode behaviour must not change.
- Test: `tests/pericles/test_intentmind.py`

**Interfaces:**
- Consumes: Tasks 3–8.
- Produces:
  - `IntentMind` with the `PlanMind` constructor. Its `template` is `intent_template`.
  - `Record` gains `intent: Intent | None`, `interrupted: Intent | None`, `failed_intent: str | None` and `rest_until: int`. All are serialised in `Record.to_dict` and default when missing from older snapshots.
  - `IntentMind._routine(view, villager, record, fired) -> bool`:
    1. Call `route` with `scorer_choice = score(...)`.
    2. On `by == "scorer"`, expand the choice, adopt it as `record.plan`, and emit `intent_chosen` with `decided_by="scorer"` followed by `intent_expanded`. Return True.
    3. On `by == "llm"`, keep `why` for the LLM path and return False.

- [ ] **Step 1: Write the failing tests** (marked `@pytest.mark.req("REQ-AGT-014")` or `REQ-AGT-013` as named):
  - `test_scorer_decision_emits_chosen_and_expanded` (014)
  - `test_scorer_decision_makes_no_llm_call`: a FakeBackend that fails on any call, plus a hungry villager with food at hand, gives no call (014).
  - `test_involving_event_sends_next_decision_to_llm`: after a `given` event naming the villager, the next ask carries `why="involved"` (014).
  - `test_intent_fails_when_target_store_empties`: the store is emptied between expand and the `take` step, which gives `intent_failed` with a reason containing `"empty"`. The next prompt contains it (013).
  - `test_plan_mode_unchanged`: the plan-mode golden test (`tests/golden/test_golden.py`) still passes with `village.digest` unchanged (014 AC4).
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement the scorer path, the events and the record fields.** `intent_failed` is emitted from the step-failure path when the failed step belongs to an intent plan. It sets `record.failed_intent` to `"<kind>: <reason>"` for the next prompt.
- [ ] **Step 4: Run them to make sure they pass.** Also run `uv run pytest tests/pericles -q`, mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): IntentMind scorer path and intent events — REQ-AGT-013, REQ-AGT-014`.

### Task 10: IntentMind, the LLM path, interruption and fallback

**Files:**
- Modify: `src/pericles/agents/intentmind.py`
- Test: `tests/pericles/test_intentmind_llm.py`

**Interfaces:**
- `IntentMind._plan(view, asks)` overrides `PlanMind._plan`. For each ask:
  1. Build the menu with `carry_on = score(...) is not None`.
  2. Build the messages with `intent_messages(..., failed=record.failed_intent)`, then one request with `output=None` and `schema=menu_schema(...)`, or the two-call pair when `SHAPE == "two_call"` (Task 1's ruling).
  3. Parse with `parse_intent`.
  4. A string error goes to a retry with the v8 retry template, up to `max_retries`, with `plan_invalid` noted as today.
  5. A valid intent emits `intent_chosen` with `decided_by="llm"`, `why`, and `triggers`.
  6. Call `expand`. A `Plan` is adopted and emits `intent_expanded`. `Unexpandable("carry on")` hands the moment to the scorer path. Any other `Unexpandable` emits `intent_failed`, sets `failed_intent`, and starts the fallback rest.
  7. After the retries, call `_fall_back` with the rest of `router.fallback_rest_hours` and `mode="intent"`. No ask happens before `rest_until`.
- **Interruption:**
  - When `NEED` fires with a need at `urgent_at` while an LLM intent runs, `record.interrupted = record.intent`, and the scorer's relief is adopted.
  - When that relief plan ends, `still_possible(interrupted)` decides. On `None`, re-expand and adopt it, emitting `intent_expanded` again. Otherwise set `failed_intent` and leave the next decision to the router.
  - The periodic re-plan does not fire while an LLM intent runs: `planned_tick` is set when the intention ends.
- **Watches:** `hours` is capped by `intent_watch_max_hours`. The watch step ends after it, as the executor's `rest`/watch duration does today.

- [ ] **Step 1: Write the failing tests** (marked as named):
  - `test_llm_intent_is_expanded_and_run` (013)
  - `test_invalid_output_retries_then_rests` (014 AC3)
  - `test_no_reask_inside_fallback_rest`: the FakeBackend counts calls. A hungry villager with no food gets exactly `max_retries + 1` calls, then none until `rest_until` (014 AC3).
  - `test_carry_on_hands_to_scorer` (014)
  - `test_carry_on_absent_when_scorer_has_nothing` (014)
  - `test_urgent_need_interrupts_then_resumes`: guarding for 4 h, hunger crosses `urgent_at` at 1 h, then eat, then guard resumes. `intent_expanded` appears twice for guard (013).
  - `test_watch_ends_after_hours` (013)
  - `test_record_round_trips_intent_fields`: `Record.from_dict(r.to_dict()) == r` with intent, interrupted, failed_intent and rest_until set. A dict without them loads with defaults (013).
  - `test_periodic_waits_for_running_intent` (014)
  - `test_two_call_shape_when_configured`, only if `SHAPE == "two_call"`: there are two requests, and a one-field kind makes one.
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them to make sure they pass.** Run `uv run pytest tests/pericles -q`, then mypy and ruff.
- [ ] **Step 5: Commit** `feat(agents): IntentMind LLM path, interruption and fallback — REQ-AGT-013, REQ-AGT-014`.

### Task 11: Wiring, default switch, golden

**Files:**
- Modify: `src/pericles/agents/planmind.py` (`plan_minds`) or `src/pericles/experiment/launch.py`, so that `mind_mode == "intent"` builds an `IntentMind` per model key.
- Modify: `AgentConfig.mind_mode` default and `default_settings.yaml`, both to `"intent"`.
- Modify: each existing experiment under `experiments/` gets `agents: {mind_mode: plan}`, with a comment that it keeps its M2–M3d comparability.
- Modify: `tests/golden/village.yaml` gets `mind_mode: plan`. Its digest must not change.
- Modify: test fixtures that drive plan-format fake replies, pinning `mind_mode: plan`. Only the pin may change in them.
- Create: `tests/golden/village-intent.yaml`, `tests/golden/intents.yaml` (FakeBackend replies in the intent format) and `tests/golden/village-intent.digest`.
- Test: `tests/golden/test_golden.py` gains an intent leg, and `tests/pericles/test_intent_wiring.py` is new.

- [ ] **Step 1: Write the failing tests:**
  - `test_intent_mode_builds_intent_minds` (`REQ-AGT-013`)
  - `test_m3d_config_without_mind_mode_still_runs_plan_mode`: a config read from the M3d run's `meta.json` resolved config, which has no `mind_mode` key, resolves to `plan` (`REQ-AGT-014`). Implement it as: the loader treats a resolved config written before M3e as `plan`, so recorded runs replay. Detect this from the absence of `mind_mode` in a run's stored resolved config, not in user YAML.
  - In `tests/golden/test_golden.py`, `test_intent_golden_digest_is_pinned_and_replay_reproduces_it` (`REQ-NFR-001`).
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Wire it, switch the default, pin the old configs, and record the intent golden** with `PERICLES_UPDATE_GOLDEN=1` locally, once. The plan golden's digest is unchanged: prove it with `git diff --exit-code tests/golden/village.digest`.
- [ ] **Step 4: Run the full suite.** Run `uv run pytest` (plain, so the golden runs), mypy, ruff, the traceability check and the ADR check.
- [ ] **Step 5: Commit** `feat(experiment): intent mode is the default; plan configs pinned; intent golden — REQ-AGT-013, REQ-NFR-001`.

### Task 12: Metrics and chronicle

**Files:**
- Modify: `src/pericles/analysis/metrics.py`. If it nears its mutant-generation limit, move the new rows to `src/pericles/analysis/metrics_m3e.py`. `metrics.py` already needs about 1.2 GiB.
- Modify: `src/pericles/analysis/chronicle/common.py` (kind sets) and add the intent lines to `src/pericles/analysis/chronicle/story.py`, or a new `chronicle/intents.py` if `story.py` grows past about 1,300 lines.
- Test: `tests/pericles/test_metrics_m3e.py`, plus additions to `tests/pericles/test_chronicle_story.py`

**Interfaces:**
- **Metric rows (REQ-EXP-006):**
  - `decisions.llm`, `decisions.scorer`
  - `intents.<kind>`
  - `mechanical_rejections`: `plan_invalid` in intent mode plus engine rejections of steps from intent plans (`plan_step` with status failed and an engine reason).
  - `planner_failures`: `intent_failed`.
  - `social_share`: LLM intents not in `SELF_INTENTS` divided by LLM intents.
- **Chronicle:**
  - An LLM `intent_chosen` reads "<Name> decided to <kind words>: "<reason>"".
  - A scorer choice is routine, counted in the daily summary.
  - `intent_failed` reads "<Name> could not <kind words>: <reason>".
  - `intent_expanded` is ignored: its steps already appear as `plan_step`.
- **Memory probe:** `tools/pericles_tools/mutation_gate.py` gains `probe <file>`. It prints the peak memory of mutmut's mutant generation for one file, which is the measurement from the M3d CI fix.

- [ ] **Step 1: Write the failing tests:**
  - `test_m3e_metrics_rows` (`REQ-EXP-006`)
  - `test_metrics_of_a_plan_mode_run_have_zero_intent_rows` (`REQ-EXP-006`)
  - `test_intent_lines_in_chronicle` (`REQ-EXP-009`)
  - The existing `test_every_event_kind_has_one_place_in_the_chronicle` must pass with the three new kinds classified.
  - `test_probe_reports_peak` (tooling test, in `tests/tools/`)
- [ ] **Step 2: Run them to make sure they fail.** Expect FAIL.
- [ ] **Step 3: Implement.** Then probe every module this branch created or grew. Each must be ≤ 1.7 GiB locally, or split it.
- [ ] **Step 4: Run them to make sure they pass.** Run `uv run pytest`, mypy and ruff.
- [ ] **Step 5: Commit** `feat(analysis): M3e metrics and chronicle lines — REQ-EXP-006, REQ-EXP-009`.

### Task 13: Live check, budget and docs

**Files:**
- Create: `experiments/lean-village-assembly-intent.yaml` and `experiments/lean-village-assembly-intent-mistral.yaml`. They are copies of the M3d assembly configs with `mind_mode: intent` and nothing else changed.
- Modify: `docs/adr/0026-intention-minds.md` (Consequences), `docs/requirements/*.md` (statuses), and `docs/requirements/traceability.md` (regenerate).
- Test: `tests/pericles/test_experiment_configs.py` gets `test_intent_twins_differ_only_in_mind_mode` (`REQ-EXP-013`).

- [ ] **Step 1: Write the failing twin test, then the twins.**
- [ ] **Step 2: Measure the prompt budget by cached replay.**
  - Use the M3d method: run with `cache: replay` from a short live run, and monkeypatch `prompt.fit` to record trimming.
  - Set `prompt_budget_tokens` to the smallest multiple of 200 at which no memory or opinion is trimmed in ≥ 95% of v8 prompts.
  - Record the value in ADR-0026.
- [ ] **Step 3: Run the live check.**
  - Run both twins for 3 days: `uv run pericles run experiments/lean-village-assembly-intent.yaml --out runs/m3e-intent-llama` and the mistral twin.
  - Wait on the PID, never `pgrep -f "<run name>"`, which matches the wait loop's own command line.
  - Compare against `runs/m3d-assembly-llama` and `runs/m3d-assembly-mistral` on every spec Goal 4 target, reading the numbers from `events.sqlite` and `llm_calls.sqlite`, never from memory:
    - mechanical rejections;
    - "gave nothing to do" fallbacks;
    - calls per adult per day;
    - social share;
    - offices, projects and laws created.
- [ ] **Step 4: Write ADR-0026's Consequences.**
  - Include the table of measures, M3d against M3e, per model.
  - Note any target missed, with a ruling.
  - Note the institutions observed.
  - Set REQ-AGT-013, REQ-AGT-014 and REQ-EXP-013 to Implemented if their tests pass.
  - Regenerate the traceability matrix.
- [ ] **Step 5: Run every gate:**
  - `uv run pytest`
  - `uv run mypy && uv run ruff check . && uv run ruff format --check .`
  - the traceability check
  - the ADR check
- [ ] **Step 6: Commit** `docs: M3e live check and ADR-0026 consequences — REQ-EXP-013`.
