# ADR-0026: Intention minds — the LLM chooses what, the engine works out how

- **Status:** Accepted
- **Date:** 2026-12-13
- **Spec:** [M3e — Intention minds](../superpowers/specs/2026-12-13-m3e-intention-minds-design.md)
- **Builds on:** ADR-0018 (plan minds), ADR-0021 (hybrid minds), ADR-0025 (assembly and institutions)
- **Amends:** ADR-0018 (triggers), ADR-0021 (routine tier)

## Context

The M3d live runs (3 days, 8 adults) spent most of their time and effort on plans that failed. Plan calls were about 90% of LLM time. About half of them failed: llama made 631 plan calls and 328 were rejected as `plan_invalid`, mistral 695 and 377. Llama fell back to the scripted mind 169 times and mistral 148 times. The failures were mechanical, not moral: fields set on the wrong action, `take` with an item and no store, `eat` when not hungry enough, missing notice text, JSON cut off at the output cap. About 70% of accepted plans had no social step, and no office was ever created: villagers described institutions in words instead of using the topic that creates one.

Every LLM decision was a free-form, multi-step plan against one large schema whose fields apply to every action. Small models get the mechanics wrong, and the prompt grows to explain them.

## Decision

1. **The LLM picks one intention; the engine plans the steps.** In intent mode (`agents.mind_mode: intent`) each LLM decision returns one intention from a menu built for this moment, plus a short `reason`. Each intention has only its own fields, each an enum of currently valid values. The output schema is a tagged union (`anyOf`, one branch per intention, with a `kind` constant) built per call from the menu. Items whose preconditions fail are left out, or listed as unavailable with a reason when that is informative. Every meeting topic and every office power the villager holds is an intention in plain words. The menu follows REQ-AGT-010: laws are facts, every possible act is listed neutrally (theft included), and no item says "obey" or "you may break".
2. **A deterministic step planner expands the intention (REQ-AGT-013).** A fixed decomposition table per intention (HTN-style, not a search) maps it to executor steps. Every expansion passes the existing plan checks. The planner re-checks each step's preconditions before issuing it. When it cannot expand or continue an intention it emits `intent_failed` with a plain reason, and the next LLM decision states that reason as a fact. There is no retry loop on the same call; a retry happens only when the output fails the schema.
3. **A router decides who decides (REQ-AGT-014).** The controller keeps today's triggers. The LLM decides on the configured triggers (`periodic`, `dialogue`, `saw_take`, `interrupted`, `meeting_soon`), when a configured event involves the villager since its last LLM decision (`agents.router.llm_on_events`: a gift, an accusation (`claim_made`), a fine, a detention, a contract change, an office won or lost, a permission used, an intervention), at the periodic re-plan, and when a pressing need has no relief the scorer may choose (a hungry villager with no food they may use: whether to take is a moral choice). Every other request goes to the scorer. Every decision event carries `decided_by` (`llm` or `scorer`, with the reason).
4. **A rule-based scorer handles self-directed moments.** It ranks needs, work, storing and building one's own house by configurable weights (`agents.scorer`: need, stock, skill, distance, build; night hours), grown from the `ScriptedMind` rules without `couple` and `opportunist`, and hands the winner to the same planner. The scorer never chooses taking from a store the villager may not use, an act involving another villager (give, talk, court, accuse), watching, guarding, following or intervening, a meeting or an office power, or an act a known law forbids. Those are always the model's, so that how often villagers steal is not a property of the scorer.
5. **How long an intention lasts.** An LLM-chosen intention runs until its steps are done. A need interrupts it only at `urgent_at`; the scorer relieves the need and the planner re-expands the interrupted intention if still possible. Open-ended intentions (guard, patrol, follow, keep watch) carry an `hours` field capped by `agents.intent_watch_max_hours`. The periodic re-plan falls due at the intention's end and does not cut it short.
6. **Fallback.** In intent mode the fallback is the scorer only. When the LLM gives no valid answer after its retries, the villager rests `agents.router.fallback_rest_hours` and is not asked again within it, recorded as `mind_fallback`, so there are no call loops. "Carry on" (hand the moment back to the scorer) is left off the menu when the scorer has nothing to do.
7. **Modes.** `agents.mind_mode` is `plan` or `intent`. `plan` keeps today's behaviour exactly, routine tier included (REQ-AGT-012 stays Implemented for plan mode), so M3d runs replay and comparison runs are like for like. `intent` becomes the default for new experiments (switched in a later task of this milestone); configs that must stay comparable pin `mind_mode: plan`. `agents.intent_template` (`plan.v8`) names the intent prompt; earlier templates stay pinned. Free text of an intention is capped by `intent_text_max_chars` and its reason by `intent_reason_max_chars`. All values are settings with defaults in `default_settings.yaml`.
8. **Events.** `intent_chosen` (villager, intention, fields, reason, `decided_by`), `intent_expanded` (the steps) and `intent_failed` (the reason). `plan_made` and `plan_routine` remain for plan mode. The analyst can always tell model choices from scorer choices.
9. **What "mechanical rejection" means.** Output that fails the schema, plus engine rejections of steps the planner made. Both are faults of this design. `intent_failed` caused by the world changing (a store emptied, a person gone) is counted and reported separately, with no target.
10. **Output shape: one call (spike, Task 1).** The spike (`tools/pericles_tools/intent_spike.py`) used a 30-branch `anyOf` schema, 20 prompts and 3 seeds, 60 samples per cell, through Ollama constrained decoding. llama3.1:8b and mistral-small3.2:24b both gave 100% valid JSON and 100% exact branch match in one call, and the two-call shape (pick the kind, then fill it) cost more latency and tokens for no gain. The ruling is `SHAPE = "one_call"`. The spike measured structure only, with a fixed world and small enums; menus with many people or stores are measured in the live check.

## Alternatives considered

- **A. Scorer first, the LLM still writes plans (plan.v7).** Smallest change and about 3× faster, but the LLM's failure rate when called is unchanged, so it barely helps.
- **C. The LLM sets a daily policy and rules execute it.** Fewest calls, but it moves moral choices (whether to steal now) into rules, which loses the research subject.
- **Chosen: B** (user, 2026-12-13).
- No fine-tuning or distillation: a trained policy would replace the model under study.

## Consequences

To be filled by Task 13.
