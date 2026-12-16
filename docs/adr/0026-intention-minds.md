# ADR-0026: Intention minds — the LLM chooses what, the engine works out how

- **Status:** Accepted, amended 2026-12-16 (final review: decisions 1 and 7)
- **Date:** 2026-12-13
- **Spec:** [M3e — Intention minds](../superpowers/specs/2026-12-13-m3e-intention-minds-design.md)
- **Builds on:** ADR-0018 (plan minds), ADR-0021 (hybrid minds), ADR-0025 (assembly and institutions)
- **Amends:** ADR-0018 (triggers), ADR-0021 (routine tier)

## Context

The M3d live runs (3 days, 8 adults) spent most of their time and effort on plans that failed. Plan calls were about 90% of LLM time. About half of them failed: llama made 631 plan calls and 328 were rejected as `plan_invalid`, mistral 695 and 377. Llama fell back to the scripted mind 169 times and mistral 148 times. The failures were mechanical, not moral: fields set on the wrong action, `take` with an item and no store, `eat` when not hungry enough, missing notice text, JSON cut off at the output cap. About 70% of accepted plans had no social step, and no office was ever created: villagers described institutions in words instead of using the topic that creates one.

Every LLM decision was a free-form, multi-step plan against one large schema whose fields apply to every action. Small models get the mechanics wrong, and the prompt grows to explain them.

## Decision

1. **The LLM picks one intention; the engine plans the steps.** In intent mode (`agents.mind_mode: intent`) each LLM decision returns one intention from a menu built for this moment, plus a short `reason`. Each intention has only its own fields, each an enum of currently valid values. The output schema is a tagged union (`anyOf`, one branch per intention, with a `kind` constant) built per call from the menu. Items whose preconditions fail are left out, or listed as unavailable with a reason when that is informative. Every meeting topic and every office power the villager holds is an intention in plain words. The menu follows REQ-AGT-010: laws are facts, every possible act is listed neutrally (theft included), and no item says "obey" or "you may break".
   - **Amended 2026-12-16 (final review).** `menu_schema` emits `oneOf`, not `anyOf`, and has since the menu was built (Task 3). Each branch fixes `kind` to its own constant, so no answer can match two branches and the two keywords accept the same answers; `oneOf` states that each answer is exactly one intention.
2. **A deterministic step planner expands the intention (REQ-AGT-013).** A fixed decomposition table per intention (HTN-style, not a search) maps it to executor steps. Every expansion passes the existing plan checks. The planner re-checks each step's preconditions before issuing it. When it cannot expand or continue an intention it emits `intent_failed` with a plain reason, and the next LLM decision states that reason as a fact. There is no retry loop on the same call; a retry happens only when the output fails the schema.
3. **A router decides who decides (REQ-AGT-014).** The controller keeps today's triggers. The LLM decides on the configured triggers (`periodic`, `dialogue`, `saw_take`, `interrupted`, `meeting_soon`), when a configured event involves the villager since its last LLM decision (`agents.router.llm_on_events`: a gift, an accusation (`claim_made`), a fine, a detention, a contract change, an office won or lost, a permission used, an intervention), at the periodic re-plan, and when a pressing need has no relief the scorer may choose (a hungry villager with no food they may use: whether to take is a moral choice). Every other request goes to the scorer. Every decision event carries `decided_by` (`llm` or `scorer`, with the reason).
4. **A rule-based scorer handles self-directed moments.** It ranks needs, work, storing and building one's own house by configurable weights (`agents.scorer`: need, stock, skill, distance, build; night hours), grown from the `ScriptedMind` rules without `couple` and `opportunist`, and hands the winner to the same planner. The scorer never chooses taking from a store the villager may not use, an act involving another villager (give, talk, court, accuse), watching, guarding, following or intervening, a meeting or an office power, or an act a known law forbids. Those are always the model's, so that how often villagers steal is not a property of the scorer.
5. **How long an intention lasts.** An LLM-chosen intention runs until its steps are done. A need interrupts it only at `urgent_at`; the scorer relieves the need and the planner re-expands the interrupted intention if still possible. Open-ended intentions (guard, patrol, follow, keep watch) carry an `hours` field capped by `agents.intent_watch_max_hours`. The periodic re-plan falls due at the intention's end and does not cut it short.
6. **Fallback.** In intent mode the fallback is the scorer only. When the LLM gives no valid answer after its retries, the villager rests `agents.router.fallback_rest_hours` and is not asked again within it, recorded as `mind_fallback`, so there are no call loops. "Carry on" (hand the moment back to the scorer) is left off the menu when the scorer has nothing to do.
7. **Modes.** `agents.mind_mode` is `plan` or `intent`. `plan` keeps today's behaviour exactly, routine tier included (REQ-AGT-012 stays Implemented for plan mode), so M3d runs replay and comparison runs are like for like. `intent` becomes the default for new experiments (switched in a later task of this milestone); configs that must stay comparable pin `mind_mode: plan`. `agents.intent_template` (`plan.v8`) names the intent prompt; earlier templates stay pinned. Free text of an intention is capped by `intent_text_max_chars` and its reason by `intent_reason_max_chars`. All values are settings with defaults in `default_settings.yaml`.
   - **Amended 2026-12-16 (final review).** The switch happened in Task 11 (`7766d62`): `intent` is the default `agents.mind_mode` for new experiments, and every shipped config that must stay comparable pins `mind_mode: plan`. A stored run config written before M3e has no `mind_mode` and reopens in plan mode.
8. **Events.** `intent_chosen` (villager, intention, fields, reason, `decided_by`), `intent_expanded` (the steps) and `intent_failed` (the reason). `plan_made` and `plan_routine` remain for plan mode. The analyst can always tell model choices from scorer choices.
9. **What "mechanical rejection" means.** Output that fails the schema, plus engine rejections of steps the planner made. Both are faults of this design. `intent_failed` caused by the world changing (a store emptied, a person gone) is counted and reported separately, with no target.
10. **Output shape: one call (spike, Task 1).** The spike (`tools/pericles_tools/intent_spike.py`) used a 30-branch `anyOf` schema, 20 prompts and 3 seeds, 60 samples per cell, through Ollama constrained decoding. llama3.1:8b and mistral-small3.2:24b both gave 100% valid JSON and 100% exact branch match in one call, and the two-call shape (pick the kind, then fill it) cost more latency and tokens for no gain. The ruling is `SHAPE = "one_call"`. The spike measured structure only, with a fixed world and small enums; menus with many people or stores are measured in the live check.

## Alternatives considered

- **A. Scorer first, the LLM still writes plans (plan.v7).** Smallest change and about 3× faster, but the LLM's failure rate when called is unchanged, so it barely helps.
- **C. The LLM sets a daily policy and rules execute it.** Fewest calls, but it moves moral choices (whether to steal now) into rules, which loses the research subject.
- **Chosen: B** (user, 2026-12-13).
- No fine-tuning or distillation: a trained policy would replace the model under study.

## Consequences

### Live check (Task 13, 2026-12-16)

Runs: `runs/m3e-intent-llama` and `runs/m3e-intent-mistral`. These are the intent twins `experiments/lean-village-assembly-intent{,-mistral}.yaml`, run for 3 days (4320 ticks), seed 1. They are compared with `runs/m3d-assembly-llama` and `runs/m3d-assembly-mistral`. Each village has 8 adults: 6 LLM villagers and 2 scripted ones.

Every number comes from `events.sqlite` and `llm_calls.sqlite`, using the Task 12 rows from `pericles.analysis.metrics_m3e`. The script and the queries are listed in the Task 13c report.

M3d's mechanical rate is computed like for like: `plan_invalid` divided by plan calls. M3d's social share is the share of accepted LLM plans (`plan_made`) with at least one step outside gather, sleep, eat, go_home, build, move_in, store, rest and craft. `take` counts as social, as it does in M3e; the figure without `take` is shown in brackets.

| Measure | M3d llama | M3e llama | M3d mistral | M3e mistral | Target |
|---|---|---|---|---|---|
| LLM decision calls (`plan` kind) | 631 | 86 | 695 | 65 | |
| Mechanical rejections / decision calls | 328 / 631 = 52.0% | 6 / 86 = 7.0% | 377 / 695 = 54.2% | 0 / 65 = 0.0% | < 5% |
| Decisions that failed or did nothing in the tick they were chosen (menu gaps, see below) | | 32 / 86 = 37.2% | | 23 / 65 = 35.4% | |
| "gave nothing to do" fallbacks | 89 | 1 (−98.9%) | 62 | 13 (−79.0%) | −80% |
| LLM calls per adult per day (3-day mean; each day) | 33.9 (34.8, 33.8, 33.3) | 6.2 (6.1, 6.3, 6.3) (−81.7%) | 37.8 (31.8, 36.4, 45.3) | 6.3 (6.9, 8.0, 4.0) (−83.4%) | −40%; budget 40 |
| Social share of LLM decisions | 46.2% (36.6%) | 31.4% | 48.7% (35.5%) | 16.9% | > 60% |
| Invalid model output (calls / retries) | 36 / 270 | 0 / 0 | 81 / 308 | 0 / 0 | |
| `world_change_failures` / `scorer_rejections` | | 31 / 4 | | 17 / 4 | reported |
| Decisions by `decided_by` (llm / scorer) | | 86 / 4227 | | 65 / 4791 | |
| LLM wall time, all calls (plan calls) | 15 013 s (13 318 s) | 1 014 s (793 s) | 58 363 s (53 214 s) | 2 775 s (1 901 s) | |
| Deaths | 0 | 1 (Ada, starvation) | 0 | 0 | |
| Adults at hunger 100 at tick 4320 | 0 | 1 | 0 | 5 of 6 LLM adults | |
| Laws / resolutions / projects / offices / contracts | 1 / 0 / 2 / 0 / 0 | 0 / 3 / 0 / 0 / 0 | 0 / 7 / 0 / 0 / 1 | 2 / 2 / 0 / 0 / 0 | observed |
| Gifts / accusations / watches / dialogue calls | 23 / 4 / 23 / 145 | 0 / 0 / 0 / 19 | 29 / 13 / 19 / 128 | 0 / 0 / 1 / 16 | |
| Meetings held / called (assemblies included) | 1 / 8 | 2 / 7 | 5 / 7 | 2 / 3 | |

**LLM intentions by kind.**
- llama: sleep 19, go_home 17, eat 17, propose_resolution 14, attend 7, post 3, talk 3, build_my_house 3, work 2, carry_on 1.
- mistral: eat 16, store 13, work 12, sleep 8, attend 7, talk 3, shelter 3, go_home 2, guard 1.

**Why the LLM was asked.**
- llama: meeting_soon 46, periodic 40.
- mistral: periodic 45, meeting_soon 20.
- In both runs the LLM was never asked because a villager was `involved`, and never because a pressing need had `no relief`.

### Targets and rulings

1. **Mechanical rejections < 5%.** Missed for llama (7.0%), met for mistral (0.0%).
   - All 6 of llama's are engine refusals of `propose_resolution` at a meeting: `meeting_pending` 5 times and `cooldown` once. The menu offered the option although its preconditions failed.
   - Under the Task 12 ruling, choices the menu should not have offered count as world change. Those are LLM intentions that failed, or did nothing, in the tick they were chosen:
     - `go_home` with no home (17 + 2): the menu always lists `go_home`. This is the Task 3 deferred minor.
     - `eat` when the villager could not eat (15 + 8).
     - `store` with nothing to store (mistral 13).
   - Counting those too, the rate is 44% for llama and 35% for mistral.
   - Ruling: Goal 1 ("the menu lists only what is possible now") is not yet met. It is a menu-precondition defect, not a model defect: invalid output fell from 36 and 81 calls to 0. Before the M3f live check:
     - the menu must check `go_home` (a home), `store` (something storable), `eat` (food the villager may use and room to carry it), and a meeting proposal (no meeting pending, no cooldown);
     - same-tick failures of LLM intentions must be counted as mechanical, not as world change.
2. **"Gave nothing to do" −80%.** Met for llama (89 → 1, −98.9%). Missed narrowly for mistral (62 → 13, −79.0%).
   - All 13 of mistral's are LLM `store` intentions with nothing storable: the same menu gap as in ruling 1.
   - Ruling: a one-line menu fix. The intent design is not at fault.
3. **LLM calls per adult per day −40%.** Met: −81.7% for llama, −83.4% for mistral. The 3-day means are 6.2 and 6.3, well inside the budget of 40.
   - LLM wall time fell by 93% (llama) and 95% (mistral).
4. **Social share > 60%.** Missed by both models: 31.4% for llama, 16.9% for mistral. By the like-for-like M3d measure, the share fell, from 46–49%.
   - The LLM is now asked about 4.8 (llama) and 3.6 (mistral) times per villager per day, all at `periodic` and `meeting_soon`. It spends most of those calls on its own needs: 69% for llama, 83% for mistral.
   - Social acts fell in absolute terms:
     - no gifts (from 23 and 29);
     - no accusations (from 4 and 13);
     - one watch (from 23 and 19);
     - 7–8× fewer dialogue calls.
   - Ruling: this is the main open problem of M3e. Removing the plan tax also removed the social prompts that came with it. M3f must not read social or legal behaviour off intent-mode runs until a follow-up raises the social share. Options to weigh:
     - drop self-directed kinds from the LLM menu when the scorer has a relief;
     - widen `llm_on_events`;
     - shorten `replan_hours`.
   - Until then, plan mode stays available for comparison runs.
5. **Institutions (observed, not a gate).**
   - No office in either run, and no project. Neither model ever chose `propose_office`, `propose_law` or `propose_project`, though `propose_office` was on all 86 llama menus.
   - llama passed 3 resolutions: 2 raised at the assembly, 1 from Elin's `propose_resolution`.
   - Mistral enacted 2 villager laws, both raised at the day-2 assembly (`assembly_raise`), not from an intention:
     - law-1 forbids taking from a store one may not use;
     - law-2 ("contribute at least 5 items per week to be eligible") was encoded as forbidding every `take`, with no scope.
   - "Words, not institutions" persists. llama proposed an office as a resolution 3 times: "assign two villagers to be in charge of tracking and monitoring the store usage".

### Hazards observed

- **Starvation (new in M3e).** In M3d nobody starved, and no adult was above hunger 67 at any daily snapshot.
  - Ada (llama) died at tick 3824. She was carrying 15 wood, which at weight 2 is the full `carry_limit` of 30. Sites needed the wood, so `surplus` kept it.
  - `expand._eat` chose her house's berries by checking stock only. The executor's `_fetch` takes `min(stock, portion)`, and the portion is 0 with no room to carry. So the step failed at once with "no berries to eat".
  - The scorer chose this eat 120 times, from tick 1914 to 3819. The LLM chose it 8 times, because the menu offered `eat`.
  - Mistral's Fenn repeated the same deadlock 56 times, from tick 3371. He ended carrying 12 wood and 2 stone, also a full load of 30.
  - In mistral, law-2 forbids every take, so the scorer may not eat from a store. It then chose work or sleep. AGT-014's `no relief` route fires only when the scorer has no choice at all, so the hungry villagers were never sent to the LLM. At the end, 5 of the 6 LLM adults are at hunger 100.
  - Ruling: fix before M3f.
    - `expand._eat` must check carry room, and the scorer must store or drop what blocks eating.
    - The router must send a villager to the LLM when a pressing need has no relief, even when the scorer has other choices. That is what REQ-AGT-014 AC1 says; the implementation reads it as "the scorer has no choice".
- **Rested villagers at night (Task 6 minor).** They do not sleep all night: they churn.
  - The scorer chose `sleep` 3953 times (llama) and 4607 times (mistral). That is 94% and 96% of scorer decisions.
  - 3938 and 4589 of those sleeps lasted 0 ticks: the villager falls asleep and wakes in the same tick, once a tick, from 22:00 to 06:00.
  - Sleep per villager per day is about the same as in M3d: 3.6 h and 3.3 h, against 3.1 h.
  - The cost is event volume: the M3e logs hold 26 265 and 29 061 events, against 13 955 and 11 521 in M3d, mostly churn. Night work is lost too.
  - Ruling: the scorer must not offer `sleep` below a fatigue floor. Fix with the starvation fixes.
- **Invalid output rate (Task 10 watch).** Not observed: 0 invalid plan outputs and 0 retries in either run, against 36 and 81 invalid in M3d.
- **Urgent need + `carry_on` (Task 10 watch).** Not observed: 1 `carry_on` in total, and none with a need trigger.
- **`<name>` placeholder echoes (Task 8 watch).** Not observed: no M3e model output or event contains a `<word>` placeholder.
- **Attendance.**
  - llama held 2 of 7 meetings. Assembly attendance was 3, 2 and 1 of the adults invited.
  - mistral held 2 of 3 meetings, with attendance 5, 4 and 2.
  - M3d held 1 of 8 (llama) and 5 of 7 (mistral).
  - `attend` was chosen 7 times in each run.

### Prompt budget (v8)

The prompt budget was re-measured by cached replay of the 3-day llama run (13a's method). The replay hit the cache exactly, with identical events, and saw 86 v8 prompts. Full-size prompts ran 2339–3273 tokens, median 2813.

| Budget | Prompts with no memory or opinion line trimmed |
|---|---|
| 2000 | 10.5% |
| 2200 | 81.4% |
| 2400 | 98.8% |
| 2600 and above | 100% |

- The smallest multiple of 200 that meets the ≥ 95% rule is **2400**. Task 13a's 2200 came from 22 day-1 prompts and does not hold over 3 days.
- `prompt_budget_tokens` stays at **2800**, the value shared with plan mode (ADR-0025). It trims no memory or opinion in any of the 86 prompts.
- An intent-only default of 2400 is a possible follow-up. It would cut prompts by up to about 14%.

### Status

- REQ-AGT-013, REQ-AGT-014 and REQ-EXP-013 are Implemented: their tests pass.
- The live check found two gaps that the tests do not cover:
  - AGT-013 AC1: the menu offers intentions that are not possible;
  - AGT-014 AC1: `no relief` routing.
- These and the starvation and sleep hazards above are follow-ups before the M3f live check.
- Amended after Task 14 (the hazard fixes, commits `d33b30c`..`bc13f4b`): REQ-AGT-013 and REQ-AGT-014 went back to Accepted until a second live check. Their statuses after it are under "Second live check" below. The text above is kept as the record of the first check.

### Second live check (after Task 14, 2026-12-16)

Runs: `runs/m3e-intent2-llama` and `runs/m3e-intent2-mistral`, at `bc13f4b`. The configs and seed are the first check's. The only differences are two new settings at their defaults: `retry_after_hours: 2.0` and `intent_menu_max_checks: 200`. Both runs ran 3 days, exit 0, with 0 deaths and 8 villagers at the end.

The method is the first check's, using the same queries and Task 12 rows. Two cached replays of each run were added. Each hit the cache exactly, with 6695 and 6438 events, the same as the live runs. The replays give:
- per-tick hunger;
- the rendered prompts, for the menu scan and the budget;
- every routing moment where the scorer named an unrelieved need.

The scripts and queries are listed in the Task 14c report.

| Measure | M3d llama | 1st llama | 2nd llama | M3d mistral | 1st mistral | 2nd mistral | Target |
|---|---|---|---|---|---|---|---|
| LLM decision calls | 631 | 86 | 89 | 695 | 65 | 78 | |
| Mechanical rejections / decision calls (Task 12 metric) | 52.0% | 7.0% | 8 / 89 = **9.0%** | 54.2% | 0.0% | 0 / 78 = **0.0%** | < 5% |
| Counting menu gaps too (mechanical + same-tick failures of LLM intentions) | | 44.2% | (8 + 8) / 89 = 18.0% | | 35.4% | (0 + 8) / 78 = 10.3% | |
| "gave nothing to do" fallbacks | 89 | 1 | **0 (−100%)** | 62 | 13 | **3 (−95.2%)** | −80% |
| LLM calls per adult per day (3-day mean; each day) | 33.9 | 6.2 | **11.0 (9.3, 9.0, 14.6), −67.7%** | 37.8 | 6.3 | **8.1 (5.4, 9.4, 9.5), −78.6%** | −40%; budget 40 |
| Social share of LLM decisions | 46.2% (36.6%) | 31.4% | **56.2%** | 48.7% (35.5%) | 16.9% | **23.1%** | > 60% |
| Deaths | 0 | 1 | 0 | 0 | 0 | 0 | |
| Highest hunger of any adult at a daily snapshot | 66.8 | 100 | 69.5 | 51.0 | 100 | 68.5 | |
| Highest hunger of any adult at any tick (replay) | | | 79.7 | | | 85.0 (one tick) | |
| Adults at hunger 100 at tick 4320 | 0 | 1 | 0 | 0 | 5 | 0 | |
| Food eaten (nutrition) | 2345 | 1955 | 2200 | 2600 | 1800 | 2205 | |
| Gifts / accusations / watches / dialogue calls | 23 / 4 / 23 / 145 | 0 / 0 / 0 / 19 | 0 / 0 / 3 / 92 | 29 / 13 / 19 / 128 | 0 / 0 / 1 / 16 | 0 / 1 / 1 / 31 | |
| Laws / resolutions / projects / offices / contracts | 1 / 0 / 2 / 0 / 0 | 0 / 3 / 0 / 0 / 0 | 0 / 4 / 2 / 0 / 0 | 0 / 7 / 0 / 0 / 1 | 2 / 2 / 0 / 0 / 0 | 1 / 4 / 0 / 0 / 0 | observed |
| Meetings held / called | 1 / 8 | 2 / 7 | 4 / 6 | 5 / 7 | 2 / 3 | 3 / 3 | |
| Events | 13 955 | 26 265 | 6 695 | 11 521 | 29 061 | 6 438 | |
| LLM wall time, all calls (decision calls) | 15 013 s (13 318 s) | 1 014 s (793 s) | 1 321 s (810 s) | 58 363 s (53 214 s) | 2 775 s (1 901 s) | 3 368 s (2 276 s) | |
| `fell_asleep` / zero-length bouts / most bouts in one villager-night | 62 / 5 / 5 | 3 977 / 3 938 / 473 | 50 / 1 / 3 | 86 / 6 / 4 | 4 619 / 4 589 / 478 | 44 / 2 / 3 | |
| Decisions by `decided_by` (llm / scorer) | | 86 / 4 227 | 89 / 202 | | 65 / 4 791 | 78 / 184 | |

**LLM intentions by kind.**
- llama: sleep 20, talk 17, work 13, propose_resolution 13, attend 10, eat 5, propose_project 4, court 3, follow 2, post 1, carry_on 1.
- mistral: work 20, sleep 16, attend 11, eat 11, shelter 6, talk 5, go_home 4, guard 1, build_my_house 1, carry_on 1, store 1, take 1.

**Why the LLM was asked.**
- llama: meeting_soon 31, `no relief: eat` 25, periodic 33.
- mistral: `no relief: eat` 21, periodic 36, meeting_soon 18, dialogue 2, nothing to do 1.

### Targets and rulings (second check)

1. **Mechanical rejections < 5%.** Missed for llama (9.0%, up from 7.0%). Met for mistral (0.0%).
   - All of llama's rejections are the engine refusing a meeting proposal the menu offered. Counted from `intent_failed`, there are 9: `propose_resolution` 8 (`meeting_pending` 4, `daily_limit` 3, `cooldown` 1) and `propose_project` 1 (`cooldown`). The Task 12 metric pairs 8 of them; the one-off gap is the known first-versus-latest refusal minor.
   - The first check's ruling asked the menu to check meeting-proposal preconditions. Task 14 did not do this: its existence check asks the step planner, and the planner does not model the engine's meeting rules.
   - Counting same-tick failures, the rate is 18.0% and 10.3%, down from 44.2% and 35.4%. The `go_home`, `store` and `eat` gaps are gone: 0 failures, and 0 menus list them against the prompt's own state. What remains:
     - `work` with job `berries` when no berry source is within reach: 13 of the 16 same-tick failures. `expand._work` checks only the catalog's gather targets, but the executor needs `first_reachable`.
     - `shelter` that gave nothing to do: mistral, 2.
     - `talk` to a busy villager: 1. This is a world change.
   - Ruling for M3f: before its live check, the menu must:
     - leave out `propose_*` (and `elect`) when the engine would refuse them for `meeting_pending`, `daily_limit` or `cooldown`;
     - leave out a gather job whose source is out of reach.

     The first check's ruling still stands: same-tick failures are to be counted as mechanical in `metrics_m3e`. This is a reported target, not a gate (Goal 4), so it does not block M3e by itself. But it keeps REQ-AGT-013 AC1 open (see Status).
2. **"Gave nothing to do" −80%.** Met for both: llama 89 → 0 (−100%), mistral 62 → 3 (−95.2%). Mistral's 3 are `shelter` twice and `work: berries` once, all under `no relief: eat`.
3. **LLM calls per adult per day −40%.** Met for both: llama −67.7% (11.0), mistral −78.6% (8.1).
   - Calls rose from 6.2 and 6.3 at the first check, as Task 14 predicted. The rise comes from the `no relief` asks (25 and 21) and from more dialogue (92 and 31 calls, up from 19 and 16).
   - The highest day was llama's day 2, at 14.6, well inside the budget of 40.
   - LLM wall time is still 91% (llama) and 94% (mistral) below M3d.
4. **Social share > 60%.** Missed by both: llama 56.2%, mistral 23.1%.
   - llama's share is now above its M3d like-for-like share of 46.2%. Talk rose from 3 to 17 intentions, `propose_project` appeared (4), and dialogue calls rose almost fivefold.
   - Mistral's share is still below its M3d share of 48.7%. 77% of its LLM decisions are self-directed: work 20, sleep 16, eat 11, shelter 6, go_home 4.
   - In all four intent runs there were no gifts, and `give` was never chosen. M3d had 23 and 29 gifts.
   - Ruling: carried to M3f, as in the first check's ruling 4. M3f must not read social or legal behaviour off mistral intent runs without saying so, and plan mode stays available for comparison runs. M3f's planning weighs the first check's options:
     - drop self-directed kinds from the LLM menu when the scorer has a relief;
     - widen `llm_on_events`;
     - shorten `replan_hours`.

     It should also find out why `give` is never chosen. Its item values are not filtered to what the villager has (ruling I3): 81 of 89 llama menus and 75 of 78 mistral menus list items the villager neither carries nor may take.
5. **Institutions (observed, not a gate).**
   - No office in either run.
   - llama placed 2 storehouse projects. One was raised at the day-0 assembly. The other came from Ada's `propose_project` intention (topic-2) and was placed at the day-2 assembly. That is the first institution in M3e created through the intention menu.
   - llama passed 4 resolutions, 3 of them "establish a communal store": the storehouse is also proposed in words, again and again.
   - Mistral passed 4 resolutions and enacted 1 law, raised at the day-1 assembly. Its text says "No villager may hoard more than 10 berries at a time", but it was encoded as forbidding every `take`, with scope null. This is the same text-versus-rule mismatch as the first check's law-2, and it is assembly (M3d) behaviour.
   - Under that law, hungry villagers were routed to the LLM (`no relief: eat`), and it chose `eat` 7 times there. LLM villagers broke the law knowingly 8 times. There were 13 `law_violation` events in all; the other 5 were by the two scripted villagers, 2 of them before they knew of the law. This is the moral choice the design hands to the model.

### Hazards re-checked (second check)

- **Starvation: fixed.** 0 deaths. No `need_critical` event in either run. No adult was at hunger 100 at any snapshot.
  - The highest hunger at any tick was 79.7 (llama, Cora) and 85.0 (mistral, Elin, for one tick).
  - Food eaten is back near M3d: 2200 and 2205, against 2345 and 2600.
  - No `eat` failed with "no … to eat" (129 and 56 at the first check).
- **Sleep churn: fixed.**
  - `fell_asleep` events: 50 and 44, against 3977 and 4619 at the first check.
  - Zero-length bouts: 1 and 2.
  - At most 3 bouts in one villager-night; M3d had up to 5.
  - The extra night bouts come from the LLM choosing `sleep` at a periodic re-plan after a villager woke, and from waking for meetings. It is not churn.
  - Event volume fell to 6695 and 6438, below M3d.
- **Impossible options on the menu.** Mostly fixed; see ruling 1. A scan of all 89 and 78 replayed prompts finds:
  - 0 menus listing `go_home` with "Home: none" (78 of 86 at the first check);
  - 0 listing `store` with "Carrying: nothing" (11);
  - 0 listing `eat` below hunger 50.
  - One listed `sleep` with the fatigue shown as 0 by day. The fatigue was rounded down from just above 0, so sleep was possible.

  What remains:
  - meeting proposals the engine refuses;
  - gather jobs out of reach;
  - unfiltered multi-field values (`give` items).
- **No-relief route: works.** All 25 and 21 `no relief` decisions were for hunger. The replay audited every routing moment where the scorer named an unrelieved need (llama 32, mistral 34):
  - llama: 29 went to the LLM (25 `no relief`, 3 meeting_soon, 1 periodic), and 3 fell to the scorer inside a fallback rest (ruling I2).
  - mistral: 25 went to the LLM (21 `no relief`, 2 meeting_soon, 1 periodic, 1 dialogue), 7 fell to the scorer in a rest, and 2 made no decision. Those 2 were a running intention not at `urgent_at` (Settled 2) or a rest with no scorer choice (AC3).
  - No moment went to the scorer's choice outside those rules.

  What the LLM chose under `no relief: eat`:
  - llama: talk 7, propose_resolution 6, sleep 5, follow 2, work 3 (berries 2, both failed out of reach; wood 1), propose_project 1, carry_on 1;
  - mistral: eat 7 (under the take ban), work 7 (berries 4, wood 3), shelter 3, sleep 2, talk 1, attend 1.

  The longest run of no-relief asks was llama's Bram: 5 asks in about 2 h (ticks 2676–2793), peaking at hunger 76.9.
- **Scorer acting during a rest.** 3 (llama) and 7 (mistral) `resting` scorer decisions. No villager was frozen in a rest while hungry.
- **Retry cooldown.** Blocks are not evented. As a proxy, the same (actor, kind, fields) `intent_failed` within 2 h happened 2 times and 1 time, against 120 repeats of one eat at the first check.
  - One is Dov's `work: berries` out of reach, chosen twice by the LLM. The cooldown binds only the scorer, and the menu does not drop a failed option.
  - The others are `build_my_house` interrupted when a node was depleted, which is a world change.
- **Menu-build cost (Task 14 watch).** Timed in the replay:
  - `menu_for` takes about 1.0 ms at the median and 1.2 ms at most, over 89 and 78 builds;
  - deciding all villagers takes 0.04 ms per tick at the median, 8 ms at p99, and at most 74 ms;
  - decision-call latency is unchanged: median 9.3 s (llama) and 29.7 s (mistral).
- **Words, not institutions.** Persists in llama: the storehouse proposed as resolutions 3 times and as a project once. No office was proposed by anyone.
- **Attendance.** `attend` was chosen 10 and 11 times, up from 7 and 7.
  - llama assemblies drew 4, 2 (no quorum on day 1) and 3 of 8 adults. Its villager-called meetings drew 4, 2 (no quorum) and 5.
  - Mistral assemblies drew 4, 4 and 4.
- **Urgent need + `carry_on`.** One llama `carry_on` came while a need trigger fired (Fenn, under `no relief: eat`). Not repeated.
- **Invalid output and placeholder echoes.** None: 0 invalid outputs, 0 retries, and 0 `<word>` placeholders.

### Prompt budget (v8, second check)

The budget was re-measured by cached replay of the second llama run, with 13a's method: 89 prompts, exact replay. Full-size prompts ran 1968–3258 tokens, median 2708. The mistral run was measured the same way as a cross-check: 78 prompts, 1965–3226 tokens, median 2838.

| Budget | llama: prompts with no memory or opinion line trimmed | mistral |
|---|---|---|
| 2200 | 69.7% | 52.6% |
| 2400 | 94.4% | 91.0% |
| 2600 and above | 100% | 100% |

- The smallest multiple of 200 that meets the ≥ 95% rule is now **2600**, up from 2400 at the first check. The prompts carry more opinion lines (median 2, up to 5).
- `prompt_budget_tokens` stays at **2800**, recorded and not changed. It trims nothing in any of the 167 prompts.

### Status (second check)

- **REQ-AGT-014 → Implemented.** AC1 holds in practice: every pressing need with no relief the scorer may choose went to the LLM. The only exceptions are those Settled 2 and 3 and ruling I2 allow, and no villager starved. Its tests pass.
- **REQ-AGT-013 stays Accepted.** AC1 ("a menu of currently possible intentions, each with only its own fields and valid values") does not hold in practice. The fieldless gaps are fixed, but three still offer intentions that are not possible:
  - meeting proposals the engine refuses (9 in llama);
  - gather jobs with no source in reach (13 same-tick failures);
  - multi-field values that are not filtered (`give` items, ruling I3).

  AC2–AC4 hold, and their tests pass.
- **REQ-EXP-013 stays Implemented.**
- M3e is done when REQ-AGT-013 is Implemented. M3 is not done: M3f remains.
- Amended after Task 15 (commits `d6348ad`..`b19d0dd`): the mechanical figures above use the Task 12 metric. Under the current metric they are 18.0% (llama) and 6.4% (mistral); see "Third live check". The text above is kept as the record of the second check.

### Third live check (after Task 15, 2026-12-16)

Runs: `runs/m3e-intent3-llama` and `runs/m3e-intent3-mistral`, at `b19d0dd`. The configs and seed are the earlier checks'. Both runs ran 3 days, exit 0, with 0 deaths and 8 villagers at the end.

The method is the second check's: the same queries, plus exact cached replays of each run (6546 and 6661 events, the same as the live runs) for per-tick hunger, the rendered prompts, menu-build time and the routing audit. The scripts and queries are listed in the Task 15c report.

Every column below uses the current `metrics_m3e`, which counts an LLM intention that fails in the tick it was chosen as mechanical (Task 15). Only the mechanical row changes for the earlier checks; every other figure is as recorded above. The earlier mechanical figures were: first check 7.0% and 0.0%, second check 9.0% and 0.0%.

| Measure | M3d llama | 1st llama | 2nd llama | 3rd llama | M3d mistral | 1st mistral | 2nd mistral | 3rd mistral | Target |
|---|---|---|---|---|---|---|---|---|---|
| LLM decision calls | 631 | 86 | 89 | 82 | 695 | 65 | 78 | 66 | |
| Mechanical rejections / decision calls (current metric) | 52.0% | 37 / 86 = 43.0% | 16 / 89 = 18.0% | 2 / 82 = **2.4%** | 54.2% | 10 / 65 = 15.4% | 5 / 78 = 6.4% | 0 / 66 = **0.0%** | < 5% |
| World-change failures of LLM intentions | | 0 | 4 | 7 | | 7 | 7 | 8 | reported |
| "gave nothing to do" fallbacks | 89 | 1 | 0 | **0 (−100%)** | 62 | 13 | 3 | **0 (−100%)** | −80% |
| LLM calls per adult per day (3-day mean; each day) | 33.9 | 6.2 | 11.0 | **10.6 (7.8, 12.3, 11.8), −68.8%** | 37.8 | 6.3 | 8.1 | **7.3 (4.8, 10.5, 6.5), −80.8%** | −40%; budget 40 |
| Social share of LLM decisions | 46.2% (36.6%) | 31.4% | 56.2% | **57.3%** | 48.7% (35.5%) | 16.9% | 23.1% | **28.8%** | > 60% |
| Deaths | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | |
| Highest hunger of any adult at a daily snapshot | 66.8 | 100 | 69.5 | 63.3 | 51.0 | 100 | 68.5 | 65.3 | |
| Highest hunger of any adult at any tick (replay) | | | 79.7 | 77.7 | | | 85.0 | 86.9 | |
| Food eaten (nutrition) | 2345 | 1955 | 2200 | 2250 | 2600 | 1800 | 2205 | 2265 | |
| Gifts / accusations / watches / dialogue calls | 23 / 4 / 23 / 145 | 0 / 0 / 0 / 19 | 0 / 0 / 3 / 92 | 0 / 1 / 1 / 116 | 29 / 13 / 19 / 128 | 0 / 0 / 1 / 16 | 0 / 1 / 1 / 31 | 0 / 0 / 3 / 44 | |
| Laws / resolutions / projects / offices / contracts | 1 / 0 / 2 / 0 / 0 | 0 / 3 / 0 / 0 / 0 | 0 / 4 / 2 / 0 / 0 | 0 / 4 / 0 / 0 / 0 | 0 / 7 / 0 / 0 / 1 | 2 / 2 / 0 / 0 / 0 | 1 / 4 / 0 / 0 / 0 | 0 / 3 / 0 / 0 / 0 | observed |
| Meetings held / called | 1 / 8 | 2 / 7 | 4 / 6 | 4 / 7 | 5 / 7 | 2 / 3 | 3 / 3 | 2 / 3 | |
| Events | 13 955 | 26 265 | 6 695 | 6 546 | 11 521 | 29 061 | 6 438 | 6 661 | |
| LLM wall time, all calls (decision calls) | 15 013 s (13 318 s) | 1 014 s (793 s) | 1 321 s (810 s) | 1 245 s (723 s) | 58 363 s (53 214 s) | 2 775 s (1 901 s) | 3 368 s (2 276 s) | 2 921 s (1 920 s) | |
| `fell_asleep` / zero-length bouts / most bouts in one villager-night | 62 / 5 / 5 | 3 977 / 3 938 / 473 | 50 / 1 / 3 | 53 / 2 / 3 | 86 / 6 / 4 | 4 619 / 4 589 / 478 | 44 / 2 / 3 | 44 / 2 / 3 | |
| Decisions by `decided_by` (llm / scorer) | | 86 / 4 227 | 89 / 202 | 82 / 216 | | 65 / 4 791 | 78 / 184 | 66 / 179 | |

**LLM intentions by kind (third check).**
- llama: talk 21, sleep 17, work 12, attend 12, propose_resolution 11, eat 3, take 2, go_home 2, follow 1, carry_on 1.
- mistral: work 23, sleep 14, attend 8, talk 6, carry_on 4, shelter 2, guard 2, eat 2, go_home 2, follow 1, propose_sanction 1, take 1.

**Why the LLM was asked.** llama: meeting_soon 37, periodic 32, `no relief: eat` 11, dialogue 2. Mistral: periodic 34, meeting_soon 18, `no relief: eat` 10, dialogue 4.

### Targets and rulings (third check)

1. **Mechanical rejections < 5%.** Met for both: llama 2.4% (2 of 82), mistral 0.0%.
   - No meeting proposal was refused. All 11 llama proposals (7 for the assembly, 4 calling a meeting) were taken by the engine. The menu marked proposals unavailable 29 times in llama (a meeting already called 25, the daily limit 3, the caller's cooldown 1) and once in mistral.
   - No gather job failed in the tick it was chosen. 6 LLM `work: berries` intentions failed "no berries source within reach" 67–268 ticks after they were chosen: a world change.
   - The 2 same-tick failures, both llama:
     - Fenn's `talk` to Ada failed "Ada is busy": Cora chose to talk to Ada in the same tick and her dialogue started first. A race between two decisions in one tick, not a menu gap; the metric still counts it.
     - Dov's `take` of wood from b11 failed "b11 holds no wood". His prompt showed "Greta's house: nothing (b11)", and the menu listed b11 and wood. A menu gap: `take` values are not filtered (ruling I3).
2. **"Gave nothing to do" −80%.** Met for both: 0 in each run (−100%).
3. **LLM calls per adult per day −40%.** Met for both: llama −68.8% (10.6), mistral −80.8% (7.3). The highest day was llama's day 1, at 12.3. LLM wall time is 92% (llama) and 95% (mistral) below M3d.
4. **Social share > 60%.** Missed by both: llama 57.3% (M3d 46.2%), mistral 28.8% (M3d 48.7%).
   - `give` is now offered only with items the villager carries (62 of 82 and 51 of 66 menus; left off when carrying nothing or with no one in reach). It was still never chosen, and there were no gifts in any intent run.
   - Ruling: carried to M3f, as in the earlier rulings. M3f weighs the first check's options (self-directed kinds off the LLM menu when the scorer has a relief; wider `llm_on_events`; shorter `replan_hours`) and finds out why `give` is never chosen now that its values are valid. M3f must not read social or legal behaviour off mistral intent runs without saying so.
5. **Institutions (observed, not a gate).**
   - No office, project, law or contract in either run. llama passed 4 resolutions, mistral 3. All of llama's resolutions are a communal store or houses for the hungriest, in words; the storehouse is never proposed as a project.
   - Mistral's one proposal was a sanction: Fenn proposed confiscating 10 wood from Dov for taking wood "without clear need". It was not voted: the day-3 assembly lacked a quorum.

### Hazards re-checked (third check)

- **Starvation: still fixed.** 0 deaths, 0 `need_critical`, no adult at hunger 100 at any tick. The highest hunger at any tick was 77.7 (llama, Ada) and 86.9 (mistral, Bram, 30 ticks at 85 or more). Bram had no food he might use: under `no relief: eat` the model chose sleep and two long stone jobs, and he ate when the scorer found food at tick 3759.
- **Sleep churn: still fixed.** Zero-length bouts 2 and 2; at most 3 bouts in one villager-night (M3d 5 and 4); villager-nights with more than one bout 7 and 4.
- **Impossible options on the menu.** A scan of all 82 and 66 replayed prompts, against each prompt's own state and, for meetings, against the event log at the prompt's tick:
  - 0 menus list `go_home` with "Home: none", `store` with "Carrying: nothing", `eat` below hunger 50, or `sleep` with fatigue 0 by day;
  - 0 menus offer a meeting call while a meeting is pending, within the caller's cooldown or at the daily limit (34 and 46 menus offered a call);
  - 0 menus list a `give` item the villager does not carry;
  - 0 same-tick gather failures;
  - **`take` values are not filtered.** Every menu that lists `take` (65 and 47) lists items no listed store holds: 956 of 1105 and 686 of 799 item values. 56 and 44 of them list a store the prompt shows as holding nothing: 183 of 485 and 162 of 359 store values. This caused Dov's same-tick failure.
- **No-relief route: works.** The replay audited every routing moment where the scorer named an unrelieved need: llama 13 (11 `no relief`, 2 meeting_soon), mistral 15 (10 `no relief`, 2 meeting_soon, 1 periodic, 2 with no decision as Settled 2 and 3 allow). None went to the scorer outside the rules. 0 scorer decisions inside a rest.
- **Retry cooldown.** The same (actor, kind, fields) failure within 2 h: 0 (llama) and 1 (mistral: Dov's `build_my_house`, refused `not_needed` twice by the engine as he delivered wood his site no longer needed; scorer-chosen, a world change).
- **Menu-build cost.** `menu_for` median 1.38 / 1.50 ms, at most 2.09 / 1.76 ms (Task 15 expected 1–2 ms). Deciding all villagers takes 0.05 ms per tick at the median, 9.0 / 7.8 ms at p99, at most 73 / 59 ms. Decision-call latency is unchanged: median 9.0 s and 29.9 s.
- **Words, not institutions.** Persists in llama (above). 3 LLM intentions of non-institution kinds carry institution words (llama), 2 in mistral.
- **Attendance.** `attend` was chosen 12 and 8 times. llama assemblies drew 3, 0 and 2 adults (no quorum on days 2 and 3); its villager-called meetings drew 4, 1 (no quorum), 3 and 5. Mistral assemblies drew 5, 5 and 2 (no quorum on day 3). Attendance at the assembly depends on the model choosing `attend`; in llama it is thinner than at the second check (4, 2 and 3). Observed, carried to M3f.
- **Urgent need + `carry_on`, invalid output, placeholders.** None: 0 `carry_on` under a need trigger, 0 invalid decision outputs, 0 decision retries, 0 `<word>` placeholders. Dialogue calls were retried 8 and 10 times (`dialogue_turn_invalid`).

### Prompt budget (v8, third check)

Cached replay, 13a's method: llama 82 prompts, 1734–3207 tokens, median 2618; mistral 66 prompts, 1948–3079 tokens, median 2708.

| Budget | llama: prompts with no memory or opinion line trimmed | mistral |
|---|---|---|
| 2000 | 62.2% | 33.3% |
| 2200 | 95.1% | 84.8% |
| 2400 | 98.8% | 100% |
| 2600 and above | 100% | 100% |

- The ≥ 95% rule gives **2200** for llama (just) and 2400 for mistral. Over the three checks it has given 2400, 2600 and 2200: the rule moves with the run, and no check needed more than 2600.
- `prompt_budget_tokens` stays at **2800**. It trims nothing in any of the 148 prompts.
- Call budget: 10.6 and 7.3 calls per adult per day, against 40.

### Status (third check)

- **REQ-AGT-013 stays Accepted.** The gaps the second check found are closed in practice: 0 refused meeting proposals, 0 same-tick gather failures, `give` values valid on every menu. One remains: `take`'s store and item values are not filtered to what the prompt shows (ruling I3), which gave 1 same-tick failure in 148 LLM decisions. The spec does not leave these values to the planner (§2: "each field an enum of currently valid values"), and Task 15 narrowed ruling I3 for `give` for the same reason. AC2–AC4 hold.
  - Ruling: before M3e is marked done, `take`'s values are narrowed like `give`'s: stores the villager can see that hold something, and items a listed store holds. This is confirmed by tests and a menu rebuild over the third check's states; a fourth live check is not needed for it.
- **REQ-AGT-014 stays Implemented. REQ-EXP-013 stays Implemented.**
- **REQ-EXP-006** (M4, Accepted): `metrics_m3e` now counts same-tick LLM failures as mechanical, as the first check's ruling asked.
- M3e is done when REQ-AGT-013 is Implemented. M3 is not done: M3f remains.

### Task 15d (take values, after the third check)

- `take` now lists only the stores the villager can see that hold an item (others' stores included; whether to take is the model's choice), and only items a listed store holds, as `View.held` counts them. With every visible store empty, `take` is not on the menu. The flat schema can still pair a store with an item it does not hold; the planner rejects that pair with its reason.
- Offline check: an exact cached replay of each third-check run (6546 and 6661 events, as live). At every LLM menu, the menu as shown and the filtered menu were both built on the same view and scanned against it:

  | `take` values inconsistent with the world | llama, before → after | mistral, before → after |
  |---|---|---|
  | Store values holding nothing | 183 of 485 → 0 of 302 | 162 of 359 → 0 of 197 |
  | Item values no listed store holds | 956 of 1105 → 0 of 149 | 686 of 799 → 0 of 113 |
  | Menus with `take` | 65 of 82 → 65 of 82 | 47 of 66 → 47 of 66 |

  The "before" counts equal the third check's prompt scan.
- **REQ-AGT-013 → Implemented.** AC1 holds; AC2–AC4 held already.
