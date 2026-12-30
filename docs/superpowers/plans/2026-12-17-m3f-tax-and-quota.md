# M3f Tax and Quota Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Villagers can vote in a `tax` law that takes a share of what they gather or craft into the village storehouse, and a `quota` law on daily takes. A tax scenario gives them a communal mill to build from the storehouse, and a live check on llama and mistral shows whether a tax passes and collects.

**Architecture:**
- **Core** (`pericles.core`): the `Rule` format gains `tax` and `quota`. A new module `core/taxes.py` collects taxes at the end of every finished gather and craft. Quota tallies ride the existing ground-truth path in `core/violations.py`. New state is serialised only when non-empty, so old snapshots and the golden digests do not change.
- **Agents** (`pericles.agents`): two civic menu kinds (`propose_tax`, `propose_quota`), one new intention (`work_on_project`), law lines in plain words, the attendance fix, and the scorer's quota check.
- **Experiment and analysis**: an unfinished starting site and a starting goal in the experiment config, the tax scenario twins, `metrics_m3f` and a chronicle module for taxes.

**Tech Stack:** Python 3.12+, pydantic, pytest + `@pytest.mark.req`, mutmut, uv, Ollama (live check only).

**Spec:** `docs/superpowers/specs/2026-12-17-m3f-tax-and-quota-design.md` (approved 2026-12-17, commit a83d45a). Its "Settled after the builder check" section overrides the Design section where they differ.

**Branch:** `m3f`, from `main` at 9263217 (M3e merged).

## Global Constraints

- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. The engine stays deterministic: no wall clock, no unseeded randomness.
- **No magic values.** Every number is a setting with the default given here, validated in the existing `_problems` style, listed with a comment in `src/pericles/experiment/default_settings.yaml`, and `default_*_config() == *Config()` holds.
  - `EngineConfig.max_tax_pct: int = 50` (1..100).
  - `AgentConfig.intent_tax_pcts: tuple[int, ...] = (5, 10, 20)` (each 1..`max_tax_pct`, ascending, no repeats).
  - `AgentConfig.intent_quota_per_day: tuple[int, ...] = (2, 5, 10)` (each ≥ 1, ascending, no repeats).
  - `AgentConfig.project_work_hours: float = 2.0` (> 0).
- **Rule formats** (exact keys; `Rule.to_dict` writes a key only when set, so stored `forbid` rules serialise exactly as today):
  - `forbid`: `{hook: "forbid", action, scope}` — unchanged.
  - `tax`: `{hook: "tax", action: "gather"|"craft", item: str|None, pct: int, beneficiary: "village"|"office", office: str|None, scope}`.
  - `quota`: `{hook: "quota", action: "take", item: str, per_day: int, scope}`.
- **Hooks:** `core.laws.HOOKS = ("forbid", "tax", "quota")`. `TAX_SOURCES = ("gather", "craft")`, `TAX_BENEFICIARIES = ("village", "office")`.
- **New events** (core): `tax_collected {law_id, version, payer, item, qty, beneficiary, to, carry, shortfall}`. `to` is the receiving store or villager id, or `null` when nothing could be received.
- **New intention kinds:** civic `propose_tax`, `propose_quota`; non-civic, non-SELF `work_on_project`.
- **Templates:** `plan.v1`–`plan.v8` never change. The menu lines come from code (`CIVIC_TEXT`, `INTENT_TEXT`). If a template change proves necessary, create `plan.v9`, switch `intent_template` and say so in the ADR; do not edit v8.
- **Golden digests** (`tests/golden/village.digest`, `village-intent.digest`) must not change. If a task finds they must, stop and report why instead of re-pinning.
- **Neutrality** (REQ-AGT-010, REQ-SOC-024 AC5): no prompt or menu text tells villagers to tax, pay, fill the treasury or work on the project. Option texts say what an act is, never whether it is good. The STEERING phrase test stays green.
- TDD. Tests carry `@pytest.mark.req("REQ-…")` with literal ids and name the AC in the docstring. Product tests in `tests/pericles/`.
- Mutation: core ≥ 80%, agents/llm ≥ 70%. New analysis and chronicle code goes in new modules (story.py is at its mutmut memory limit).
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (no session link).

## Review Focus

1. **An old run directory or snapshot** (M3e or earlier) loads and replays unchanged: no `tax_carry`/`quota_taken` keys, `forbid` rules without the new keys. — Tasks 1–3 each add a round-trip test from a pre-M3f dict.
2. **A tax whose beneficiary store is full, or an office with no holder**: the share stays with the payer, `shortfall` is recorded, nothing is lost or created. — Task 2.
3. **Two tax laws on the same output** never take more than the villager holds of it, and the order is law-id order. — Task 2.
4. **The day boundary for a quota**: a take at the last tick of a day and one at the first tick of the next count in different days. — Task 3.
5. **A villager hungry with only taxed food**: a tax of the maximum pct on berries still leaves the payer the rest; the live check reports max hunger and deaths. — Task 2 (unit) and Task 9 (live).

---

### Task 1: Tax and quota rule formats and validation

**Files:**
- Modify: `src/pericles/core/laws.py` (Rule, HOOKS, `_rule_problem`, `enact`, `amend`)
- Modify: `src/pericles/core/config.py` (`max_tax_pct`), `src/pericles/experiment/default_settings.yaml`
- Modify: `docs/requirements/soc.md` (REQ-SOC-008 note: M3f builds tax and quota)
- Test: `tests/pericles/test_law_hooks.py`

**Interfaces:**
- Produces:
  - `Rule(hook: str, action: str, scope: Scope | None = None, item: str | None = None, pct: int | None = None, beneficiary: str | None = None, office: str | None = None, per_day: int | None = None)`; `to_dict` omits unset new keys.
  - `laws.HOOKS`, `laws.TAX_SOURCES`, `laws.TAX_BENEFICIARIES`.
  - `laws.state_problem(ctx: Context, state: WorldState, law: Law) -> str | None`: problems that need the world (a `village` tax with `buildings.village_store(ctx, state) is None`; an `office` tax naming an office not in `state.offices`). `enact` and `amend` call it after `law_problem`.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-SOC-008")`)
  - `test_tax_and_quota_rules_round_trip` (AC1): a tax rule with every key and a quota rule survive `to_dict`/`from_dict`; `Rule("forbid", "take").to_dict() == {"hook": "forbid", "action": "take", "scope": None}`.
  - `test_pre_m3f_law_dict_loads_unchanged` (AC1): a stored law dict with a forbid rule from an M3e snapshot loads and re-serialises byte-identical.
  - `test_tax_rule_problems` (AC1, AC4): rejected with a reason each — action `take`; pct 0; pct `max_tax_pct + 1`; beneficiary `"victim"`; `office` beneficiary without `office`; `office` set with `village`; unknown item; `per_day` set on a tax; a scope on a gather tax (`"a gather tax cannot have a scope"`); mode `block` on a tax law.
  - `test_quota_rule_problems` (AC1, AC4): rejected — action other than `take`; no item; per_day 0; pct set on a quota.
  - `test_craft_tax_may_be_scoped` (AC1): a craft tax with `scope.building_type` passes.
  - `test_unknown_hook_still_rejected` (AC4).
  - `test_village_tax_without_a_village_store_is_rejected` (AC4): `enact` returns a reason and enacts nothing when `village_store` is None; with a complete communal storehouse it enacts.
  - `test_amend_into_a_bad_tax_is_rejected` (AC4).
  - `test_max_tax_pct_is_validated`: 0 and 101 are config problems.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_law_hooks.py -v` — FAIL.
- [ ] **Step 3: Implement** the Rule fields, `_rule_problem` per hook (fields that belong to another hook are a problem), `state_problem`, `max_tax_pct`.
- [ ] **Step 4: Run** the new tests and `uv run pytest tests/pericles/test_laws.py tests/golden -q` — PASS, digests unchanged.
- [ ] **Step 5: Commit** `feat(core): tax and quota rule formats — REQ-SOC-008`.

### Task 2: Collecting a tax

**Files:**
- Create: `src/pericles/core/taxes.py`
- Modify: `src/pericles/core/work.py` (`_finish_action`, `_finish_recipe`: call `taxes.collect` after `violations.check_act`)
- Modify: `src/pericles/core/state.py` (`tax_carry`)
- Test: `tests/pericles/test_taxes.py`

**Interfaces:**
- Consumes: Task 1's `Rule` and `HOOKS`.
- Produces:
  - `WorldState.tax_carry: dict[str, dict[str, dict[str, int]]]` — payer → law id → item → carried hundredths (an int, `qty * pct` summed, so no float). Written to the snapshot only when non-empty; absent loads as `{}`.
  - `taxes.collect(ctx: Context, state: WorldState, payer_id: str, act: str, building: Building | None, created: Mapping[str, int], sink: EventSink) -> None`.
  - `taxes.matching(ctx, state, act, building, item) -> list[Law]`: tax laws in force for that output, by `(len(id), id)` like `violations._matching`.

Collection rule (spec §2): for each created item and each matching law in order, `carry += qty * pct`; `due = carry // 100`; `move = min(due, still held of the created qty)`; `carry -= move * 100` only for what moved into the receiver; what the receiver cannot hold stays with the payer and is `shortfall`. A `village` receiver is `buildings.village_store`; an `office` receiver is the office's first holder in seat order (hands, then their home store); with no holder, `to` is null and the whole `due` is `shortfall`. Every application emits `tax_collected`, including `qty: 0`.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-SOC-008")`)
  - `test_gather_tax_moves_its_share_into_the_village_store` (AC3): pct 20, gathering 5 berries moves 1 to the storehouse, the payer keeps 4, one `tax_collected` with `qty 1, carry 0`.
  - `test_fractions_carry_until_a_whole_item` (AC3): pct 10, three gathers of 3 berries move 0, 0, 0 then a fourth moves 1 (carry 120 → 20); the events show the carry.
  - `test_item_narrows_the_tax` (AC3): a berries tax takes nothing from wood gathered, and emits nothing.
  - `test_craft_tax_scoped_to_its_workplace` (AC3).
  - `test_two_taxes_never_take_more_than_was_made` (AC3, Review Focus 3).
  - `test_full_store_leaves_the_share_with_the_payer_as_shortfall` (AC3, Review Focus 2).
  - `test_office_tax_goes_to_the_first_holder_and_without_a_holder_is_shortfall` (AC3, Review Focus 2).
  - `test_tax_is_collected_in_every_mode_and_is_never_a_violation` (AC3): modes by_villagers, on_detection, certain; no `law_violation`, no penalty.
  - `test_max_pct_tax_on_food_leaves_the_rest` (Review Focus 5): pct `max_tax_pct` on 2 berries leaves the payer at least 1.
  - `test_tax_carry_round_trips_and_old_snapshots_load_empty` (Review Focus 1).
  - `test_taxed_payer_and_holder_remember_it`: the payer (and an office holder) gets a memory of the collection, through the same path other events reach memory (find it in `agents`' memory intake; if memories are built agent-side from events, add `tax_collected` there and test it in `tests/pericles/test_taxes_memory.py`).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `core/taxes.py`, the `work.py` calls and `tax_carry`.
- [ ] **Step 4: Run** the tests, `uv run pytest tests/golden -q` — digests unchanged.
- [ ] **Step 5: Commit** `feat(core): collect taxes on gathering and crafting — REQ-SOC-008`.

### Task 3: Quotas as violations

**Files:**
- Modify: `src/pericles/core/violations.py` (`_rule_matches` gets the take's item and the villager's tally; `check_act`, `blocked`, `note_interrupted_take`)
- Modify: `src/pericles/core/state.py` (`quota_taken`)
- Test: `tests/pericles/test_quotas.py`

**Interfaces:**
- Produces:
  - `WorldState.quota_taken: dict[str, dict[str, list[int]]]` — villager → law id → `[day, qty]`, where `day = tick // ticks_per_day`; a different day restarts at 0. Serialised only when non-empty.
  - `violations.quota_over(ctx, state, villager, law, store, item, qty) -> bool`: whether taking `qty` more of `item` at `store` takes the villager over the law's `per_day` today. Public, so the scorer (Task 4) uses it instead of a private name.
  - `check_act` for `take` adds the qty to every matching quota tally, then a quota is broken when the new total exceeds `per_day`.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-SOC-008")` and `"REQ-SOC-009"` where ground truth is asserted)
  - `test_take_past_the_quota_is_a_violation` (SOC-008 AC2, SOC-009 AC1): per_day 5; takes of 3 and 2 are fine; a third of 1 emits `law_violation` with needs, `under_duress`, `unaware`.
  - `test_every_later_take_that_day_is_a_violation`.
  - `test_quota_counts_per_day` (Review Focus 4): the last tick of day 0 and the first of day 1.
  - `test_quota_does_not_block_except_in_block_mode` (SOC-008 AC2): by_villagers lets the take happen; an authority law in block mode refuses it with `forbidden_by_law:<id>` and `attempted_violation`.
  - `test_quota_scope_and_item`: another item, or a store outside the scope, does not count.
  - `test_interrupted_take_over_quota_is_an_attempt`: `attempted_violation` (interrupted), tally unchanged.
  - `test_quota_penalty_follows_the_mode`: on_detection with a witness applies the penalty, as for forbid.
  - `test_quota_taken_round_trips_and_old_snapshots_load_empty` (Review Focus 1).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Eating from a store is already a take (`_rule_matches` docstring), so it is counted with no extra path.
- [ ] **Step 4: Run** the tests, `tests/pericles/test_violations.py`, golden — PASS, digests unchanged.
- [ ] **Step 5: Commit** `feat(core): quota laws count daily takes as violations — REQ-SOC-008`.

### Task 4: Proposing taxes and quotas; laws in plain words; the scorer's quota check

**Files:**
- Modify: `src/pericles/agents/intents_civic.py` (`CIVIC_KINDS`, `CIVIC_TEXT`, `TOPIC_OF`, `civic_fields`)
- Modify: `src/pericles/agents/expand_civic.py` (`_tax`, `_quota` recipes)
- Modify: `src/pericles/agents/config.py`, `default_settings.yaml` (`intent_tax_pcts`, `intent_quota_per_day`)
- Modify: `src/pericles/agents/prompt.py` (`_law_line` states a tax or quota's terms)
- Modify: `src/pericles/agents/scorer.py` (a take a known quota would make a violation is not chosen, via `violations.quota_over`)
- Modify: `src/pericles/agents/meetings.py` (`_rule` describes a tax or quota draft in the same words as `_law_line`, so speakers and voters see what a tax takes; today it says every rule "forbids")
- Modify: `src/pericles/analysis/chronicle/intent_vocab.py` (mirror the new kinds; the cross-check test enforces it)
- Test: `tests/pericles/test_intents_tax.py`

**Interfaces:**
- Consumes: Task 1 formats, Task 3 `quota_over`.
- Produces: menu kinds with these fields, in this order:
  - `propose_tax`: `where`, `text` (law text), `source` ∈ `TAX_SOURCES`, `item` ∈ items + `none`, `pct` ∈ `intent_tax_pcts`, `beneficiary` ∈ `TAX_BENEFICIARIES` (`office` only offered when an office exists), `office` ∈ offices + `none`.
  - `propose_quota`: `where`, `text`, `item` ∈ items, `per_day` ∈ `intent_quota_per_day`, `store` ∈ store building kinds + `none` (sets `scope.building_type`), `mode` ∈ `LAW_MODES`, `penalty`, `penalty_item`, `penalty_qty`, `beneficiary` (as `propose_law`).
  - Both expand to a `law` topic `{op: "enact", law: {text, mode, penalty, rule}}`; a tax's mode is `by_villagers` and its penalty none. A draft `laws.law_problem` would refuse is `Unexpandable` with core's reason.
  - `CIVIC_TEXT["propose_tax"] = "put a law to a meeting or to the next assembly that takes a share of what villagers gather or craft for the village or an office"`; `CIVIC_TEXT["propose_quota"] = "put a law to a meeting or to the next assembly that limits how much of an item each villager takes from a store each day"`.
  - `_law_line` wording: tax — `"takes {pct}% of {item or 'everything'} {gathered|crafted} for {the village store|<office name>}"`; quota — `"at most {per_day} {item} a day from {store kind or 'any store'}"`, appended after the law text.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-SOC-008")`; menu tests also `"REQ-AGT-013"`)
  - `test_propose_tax_expands_to_a_law_topic_core_accepts` (SOC-008 AC1; AGT-013): the payload passes `core.meetings.payload_problem`, the rule is `{hook: tax, action: gather, item: berries, pct: 10, beneficiary: village, office: None}`.
  - `test_propose_quota_expands_with_its_scope`.
  - `test_tax_office_needs_an_office`: `beneficiary office` with `office none` is unexpandable with a reason.
  - `test_tax_menu_offers_only_configured_pcts` and `..._per_day`.
  - `test_menu_lists_tax_and_quota_only_where_a_law_topic_can_be_put` (AGT-013 AC1).
  - `test_law_line_states_tax_and_quota_terms` (AGT-011 is M3g; mark `"REQ-SOC-007"` AC2).
  - `test_meeting_prompt_describes_a_tax_draft` (`"REQ-SOC-005"`): a law topic with a tax rule reads "takes 10% of berries gathered for the village store", not "forbids".
  - `test_scorer_does_not_take_past_a_known_quota` (`"REQ-AGT-014"`): with a known per_day 2 berries quota already reached, the scorer's eat or work choice does not plan a take of berries from that store; with an unknown quota it does.
  - `test_new_option_texts_are_neutral` (`"REQ-AGT-010"` AC3): the STEERING list does not match the new texts.
  - `test_settings_validated`: `intent_tax_pcts` above `max_tax_pct`, unsorted or empty, and `intent_quota_per_day` with 0, are problems.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `tests/pericles/test_intents*.py`, golden — PASS, digests unchanged.
- [ ] **Step 5: Commit** `feat(agents): propose tax and quota laws; laws in plain words — REQ-SOC-008, REQ-AGT-013`.

### Task 5: Working on the village project

**Files:**
- Modify: `src/pericles/agents/intents.py` (`INTENT_KINDS` after `build_my_house`, `INTENT_TEXT`, `ACTIONS_OF["work_on_project"] = ("build",)`, fields)
- Modify: `src/pericles/agents/expand.py` (`_work_on_project`)
- Modify: `src/pericles/agents/executor.py` (`_build` with `step.hours`)
- Modify: `src/pericles/agents/plan.py` (`check_plan` accepts `hours` on `build`)
- Modify: `src/pericles/agents/prompt.py` (communal sites the villager knows, with what each still needs, in the goals section)
- Modify: `src/pericles/agents/config.py`, `default_settings.yaml` (`project_work_hours`)
- Modify: `src/pericles/analysis/chronicle/intent_vocab.py`
- Modify: `docs/requirements/agt.md` (REQ-AGT-013: new AC for `work_on_project`)
- Test: `tests/pericles/test_work_on_project.py`

**Interfaces:**
- Produces:
  - Kind `work_on_project`, one field `site` ∈ ids of unfinished communal sites in `view.sites()` the villager does not avoid. Not in `SELF_INTENTS`; the scorer never returns it.
  - `INTENT_TEXT["work_on_project"] = "bring materials to a village building site and work on it"`.
  - Expansion: `_fetch(job, remaining_cost(site), whole=False)` then `Step(action="build", target=<site kind>, hours=config.project_work_hours)`. Unexpandable when nothing it needs is in hand, in a usable store or gatherable (`_fetch`'s reason), or the site is complete.
  - Executor `_build`, when `step.hours` is set: deliver what is carried; if materials still remain, the step is DONE (it delivered what it could) instead of failing; if none remain, construct for `hours` then DONE. With `hours` unset, behaviour is exactly today's.
  - `check_plan` accepts `hours` on `build` (a positive number); plan-mode JSON schemas (v1–v8) are unchanged, so plan mode cannot produce it.
- Ruling for the spec's "project_placed" note: the executor's `build` already finds the first site of the kind the villager does not avoid; `site` names it so the menu is honest, and the step targets its kind.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-AGT-013")`)
  - `test_work_on_project_takes_from_the_storehouse_delivers_and_builds`: a communal mill site needing wood 12, stone 6; the storehouse holds 4 wood; the plan takes 4 wood, then build with hours; run through the executor: 4 wood delivered, the step ends DONE, no `intent_failed`.
  - `test_work_on_project_builds_for_the_configured_hours_when_nothing_is_missing`.
  - `test_build_without_hours_still_fails_when_materials_are_missing` (plan mode unchanged).
  - `test_work_on_project_is_offered_only_with_an_unfinished_communal_site_and_something_to_bring`.
  - `test_takes_for_the_project_are_judged_by_laws` (`"REQ-SOC-009"`): a forbid-take law on the storehouse makes the take a `law_violation`.
  - `test_scorer_never_chooses_work_on_project` (`"REQ-AGT-014"`).
  - `test_prompt_shows_known_communal_sites_and_their_needs` (`"REQ-AGT-002"`).
  - `test_project_work_hours_validated`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `tests/pericles/test_executor*.py`, `test_plan*.py`, golden — PASS, digests unchanged.
- [ ] **Step 5: Commit** `feat(agents): work on the village project — REQ-AGT-013`.

### Task 6: Meeting calls reach resting villagers

**Files:**
- Modify: `src/pericles/agents/intentmind.py` (the rest guard near the `routed.by == LLM and view.tick < record.rest_until` branch), `src/pericles/agents/planmind.py` (`meeting_soon_due` only if the intent path needs it; plan mode must not change)
- Modify: `docs/requirements/agt.md` (REQ-AGT-014 note)
- Test: `tests/pericles/test_meeting_soon_rest.py`

**Interfaces:**
- Behaviour (intent mode only): when the LLM route's reason is `meeting_soon`, the decision is asked even inside `rest_until` or `fallback_until`; the rest ends. A `meeting_soon` that cannot be asked now (the villager is asleep) stays in `record.pending` until the next decision, as today, and is not dropped by the rest guard. Sleepers are not woken.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-AGT-014")`)
  - `test_meeting_soon_cuts_a_fallback_rest`: a villager in a fallback rest with a meeting due within `meeting_soon_hours` is asked, with reason `meeting_soon`.
  - `test_meeting_soon_cuts_a_scorer_rest`.
  - `test_meeting_soon_does_not_wake_a_sleeper_and_is_kept`: asleep → not asked; after waking, the next decision is asked with `meeting_soon`.
  - `test_plan_mode_meeting_soon_unchanged`: the same situation in plan mode behaves as before (compare against the current behaviour).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `tests/pericles/test_intentmind*.py`, golden — PASS, digests unchanged.
- [ ] **Step 5: Commit** `fix(agents): meeting calls reach villagers in a rest — REQ-AGT-014`.

### Task 7: The tax scenario

**Files:**
- Modify: `src/pericles/experiment/config.py` (`BuildingSpec.complete: bool = True`; `Experiment.goals: tuple[str, ...] = ()`; `_place_buildings`)
- Create: `experiments/lean-village-tax.yaml`, `experiments/lean-village-tax-mistral.yaml`
- Modify: `docs/requirements/exp.md` (new REQ-EXP-014: the tax scenario twins, M3)
- Test: `tests/pericles/test_tax_scenario.py`

**Interfaces:**
- `BuildingSpec.complete: false` places an unfinished site: `work_done=0.0`, `complete=False`, no delivered materials; `stock` must be empty for it (config error otherwise). Communal only (config error for personal).
- `goals:` (top-level list of strings) become `Goal(id=f"goal-{n}", text, meeting="scenario", tick=0)` in `state.goals`, with `next_goal` advanced. Goals are already shown to every villager in the prompt.
- Ruling: the spec's settled note asks for the site to be recorded as a placed project with a board notice too. No event sink exists while the experiment builds the starting state, so the starting site is recorded by the site itself and the goal; `project_placed` stays a meeting event. Analysis finds the project as the scenario's unfinished communal site. Record this in the ADR.
- The twins are copies of `lean-village-assembly-intent[-mistral].yaml` with only: header comment, the mill (`{kind: mill, ownership: communal, complete: false}`) appended to `buildings`, and `goals: ["Build the mill"]`.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-EXP-014")`)
  - `test_unfinished_starting_site_is_placed_with_nothing_delivered`.
  - `test_unfinished_site_must_be_communal_and_unstocked` (config errors).
  - `test_scenario_goals_are_in_state_and_round_trip`.
  - `test_tax_twins_differ_from_the_intent_twins_only_by_the_mill_and_the_goal`: load both pairs as dicts, remove `buildings[-1]` and `goals` and comments, assert equal; assert the mill's cost (from the registry) exceeds `carry_limit` worth of items, so no one villager can carry it all.
  - `test_existing_experiments_load_unchanged`: every existing experiment yaml builds the same initial state hash as on main (no `complete` or `goals` keys).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `tests/pericles/test_experiment*.py`, golden — PASS.
- [ ] **Step 5: Commit** `feat(experiment): the tax scenario with a communal mill site — REQ-EXP-014`.

### Task 8: Metrics and chronicle

**Files:**
- Create: `src/pericles/analysis/metrics_m3f.py`, `src/pericles/analysis/chronicle/taxes.py`
- Modify: the analysis entry points that list metric modules and chronicle line producers (follow how `metrics_m3e` and `chronicle/intents.py` are registered); chronicle classification of `tax_collected`
- Test: `tests/pericles/test_metrics_m3f.py`, `tests/pericles/test_chronicle_taxes.py`

**Interfaces:**
- `metrics_m3f` rows (per run): `tax_laws_proposed`, `tax_laws_enacted`, `tax_laws_repealed`, `tax_collected.<law_id>.<item>` (total qty), `tax_shortfall` (total), `quota_laws_enacted`, `quota_violations`, `project_contributions.<villager>` (deliveries to the scenario's communal site, by `Deliver` events), `project_complete` (0/1), `assembly_attendance.<meeting>` (adults who sat).
- Chronicle: one line per enacted tax or quota law in plain words (by author, as law lines are), and a daily line "the village store received N items in tax"; `tax_collected` events are not one line each.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.req("REQ-EXP-006")` for metrics, `"REQ-SOC-008"` for the tax rows)
  - one test per row family above, from a hand-built event list;
  - `test_chronicle_tax_lines` and `test_every_event_kind_has_one_place` stays green with `tax_collected`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Measure mutant generation memory for the new chronicle module with `mutation_gate probe` and keep it well under the limit.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): tax, quota and project metrics and chronicle — REQ-SOC-008, REQ-EXP-006`.

### Task 9: Live check, ADR and requirement status

**Files:**
- Create: `docs/adr/0027-tax-and-quota.md` (and the ADR index)
- Modify: `docs/requirements/soc.md`, `agt.md`, `exp.md`, `milestones.md`, `docs/requirements/traceability.md` (regenerated)

This task is run by the controller (the runs take hours).

- [ ] **Step 1:** Run both twins in the background: `uv run pericles run experiments/lean-village-tax.yaml --out runs/m3f-tax-llama` and the mistral twin to `runs/m3f-tax-mistral`, each logging to `runs-m3f-tax-<model>.log`. Wait on each PID (never a `pgrep -f` loop).
- [ ] **Step 2:** Analyse with `metrics_m3f` and the event DB. Pass (spec §8): at least one model has a `law_enacted` with a `tax` rule from a meeting, and that law has a `tax_collected` with `qty ≥ 1`; no `died` events in either run; calls per adult per day within `budget_per_adult_day`.
- [ ] **Step 3:** If it fails, write where it stopped (never proposed / proposed but failed the vote / passed but collected nothing) into the ADR and stop: the next step is decided with the user.
- [ ] **Step 4:** Write ADR-0027: the hook formats, the collection rule (whole items, carry in hundredths, shortfall), quota counting by day, `work_on_project`, the attendance fix, the starting-site ruling (Task 7), and the live-check table (tax proposals, votes, collections per law, project deliveries and completion, attendance, quota violations, deaths, max hunger, calls per adult per day) for llama and mistral.
- [ ] **Step 5:** On a pass: REQ-SOC-008 → Implemented; REQ-EXP-014 → Implemented; milestones.md: M3f done, M3 not (M3g remains: ban and exile, the LLM judge, the sanctions section of the prompt). Regenerate traceability; run `traceability check` and `adr check`.
- [ ] **Step 6:** Full gates: `uv run pytest`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`.
- [ ] **Step 7: Commit** `docs: M3f live check and ADR-0027 — REQ-SOC-008, REQ-EXP-014`.
