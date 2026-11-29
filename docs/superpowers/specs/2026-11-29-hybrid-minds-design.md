# Hybrid minds: fewer, better-placed LLM calls

Status: **approved** (2026-11-29). Decided: routine decisions on by default; the roles mechanism built now with no default roles; mistral-small3.2:24b as the second live-check model. Recorded as ADR-0021, REQ-AGT-012, REQ-LLM-010 and REQ-AGT-003 AC3; implemented as plan M3b-0.

## Problem

The M3a live runs are over the LLM budget (REQ-NFR-004: at most 20 calls per adult per day) on both models tried, and the extra calls go to decisions that need no judgement.

The comparison run `runs/m3a-cmp-llama` (llama3.1:8b, 3 days, 6 LLM adults), after every leniency fix, made:

| | count |
|---|---|
| Plans made | 261 |
| Plan retries (rejected plans) | 71 |
| Dialogue turns | 160 |
| Reflections | 18 |
| Reported calls per adult per day | 22.8 |

What started each plan:

| Trigger | Plans |
|---|---|
| `idle` (the last plan ended) | 198 |
| `step_failed` | 84 |
| `need` | 37 |
| `periodic` | 9 |
| `dialogue` | 3 |

The most common goals are "relieve hunger", "relieve fatigue" and "gather more stone and wood". These are decisions the scripted mind (REQ-AGT-008) already makes well, and asking an LLM for them costs calls without adding behaviour.

The mistral-small3.2:24b run reaches real trades with the same code, so the dialogue design works. Calls per tick are about the same, though, so the budget problem is structural and not about the model.

Constrained decoding is already on: the Ollama backend sends the JSON schema as `format`. llama's rejected plans are therefore well-formed JSON with wrong values, such as a building name where an item is expected, the string `'null'`, or ids that aren't valid.

## Goals

- Cut LLM calls per adult per day well under budget without making villagers dumber where it matters (social choices, work choices, dialogue).
- Make the system less sensitive to which model runs it, so we stop tuning prompts to one model.
- Keep every run deterministic and replayable (ADR-0017/0018): the routing rules are pure functions of state and config.

## Proposal

### 1. A routine tier: decisions with an obvious answer use no LLM

Before a villager's plan request goes to the LLM, a pure `routine(view, villager, trigger)` function decides whether the scripted mind can answer instead. It answers when one of these holds:

- **Pressing need with an obvious relief.** A need is past `act_at` and its relief is available: eat food the villager carries or can fetch, or sleep when tired and at night or home. The scripted mind's need handling is reused.
- **Standing job.** The last LLM plan's goal is still being pursued: its last step was a repeatable work action (gather, craft or build) and the goal hasn't been met or invalidated. The villager repeats it for up to `routine_repeat_hours` before an LLM is asked again.
- **Step failed for a mechanical reason**, such as a depleted node or a full carry. The scripted mind picks the nearest equivalent target. The LLM is asked again only when that fails too.

The LLM is still asked:
- when a villager is idle with no standing job;
- on `periodic` and `dialogue` triggers;
- whenever any choice involves another villager (talk, give, court).

Routine decisions are logged as `plan_routine` events, so the metrics show the split.

New settings, under `agents.routine`:
- `enabled` (on by default, off for ablation runs);
- `repeat_hours`;
- the list of needs it may handle.

### 2. Per-call output schemas that list the valid values

The plan schema sent to the backend is built per call, with `action`, `target` and `item` as JSON-schema `enum`s of the values valid for this villager right now. These come from the `Catalog`, which `check_plan` already builds. Constrained decoding then cannot produce an unknown id, a display name or `'null'`. Most remaining `plan_invalid` retries disappear for any model.

The same applies to dialogue turns: `about`, the items in `terms`, and partner ids. `check_plan`/`check_turn` stay as the authority, because some rules span steps and enums can't express them.

### 3. A model per kind of call (optional, configurable)

Today a villager's `model` key picks one model for all its calls. The proposal adds `llm.roles`, a map from call kind (`plan`, `dialogue`, `reflection`) to a model key, which overrides the villager's model for that kind.

Example: plans on a small fast model, dialogue and reflection on a bigger one. Without a `roles` entry, behaviour is unchanged. The call log already records the model per call, so the metrics can split the budget by role.

### 4. Model-agnostic live checks

- The live check at the end of each milestone runs two models, for example llama3.1:8b and mistral-small3.2:24b, or one mixed village. It reports calls per adult per day, invalid shares and outcome counts for each.
- A prompt change is accepted only if neither model gets worse.
- `experiments/` gains a mixed-model village.

## What this is not

- No fine-tuning and no new model downloads.
- No change to the engine: everything sits in `agents` and `llm`.
- No change to dialogue mechanics.

## Requirement changes (proposed)

- **New REQ-AGT-0xx, routine decisions.**
  - AC1: a decision the routine tier covers makes no LLM call and emits `plan_routine`.
  - AC2: with routine off, behaviour equals today's.
  - AC3: anything involving another villager always goes to the LLM.
- **New REQ-LLM-0xx, roles.** AC1: `llm.roles` routes each call kind to its model, and the call log and metrics report per role.
- **REQ-LLM-009 or AGT-003 (plan validation) gains an AC:** the output schema lists the valid values for that call.
- **REQ-NFR-004 unchanged** (budget 20). Its live evidence must hold on two models.

## Expected effect

Rough numbers, from the llama run above:
- The routine tier should absorb most of the 37 `need` plans, most `step_failed` plans, and a good share of the 198 `idle` plans.
- Per-call enums should remove most of the 71 retries.

I'd expect well under 15 calls per adult per day. The first live run of the new plan will tell.

## Risks

- **Villagers look more scripted.** Mitigations:
  - the routine tier never decides anything social;
  - `routine.enabled: false` is an ablation switch for the "pure LLM" research case;
  - `repeat_hours` bounds how long a standing job runs before the LLM is asked again.
- **Per-call schemas get large** for villagers who know many items or targets. They are bounded by the catalog, which is already in the prompt. If needed, fall back to no enum above a configured size.

## Open questions for you

1. Should routine decisions be on by default? I recommend yes, with the off switch for ablations.
2. Should roles (part 3) be in the first plan, or wait until we have a reason to mix models in one village? I recommend building the mechanism now and leaving the default unset.
3. Which second model for live checks? I recommend mistral-small3.2:24b, since it's installed and showed trades. It's slower, about 16.5 s per plan call against llama's 5.6 s.
