# ADR-0021: Hybrid minds — routine decisions, per-call schemas and model roles

- **Status:** Accepted, amended by [ADR-0026](0026-intention-minds.md)
- **Date:** 2026-11-29
- **Spec:** [Hybrid minds](../superpowers/specs/2026-11-29-hybrid-minds-design.md)
- **Builds on:** ADR-0017 (LLM gateway), ADR-0018 (plan minds), ADR-0020 (dialogue and exchange)

## Context

The M3a live runs went over the LLM budget (REQ-NFR-004: 20 calls per adult per day) on two models: llama3.1:8b made 22.8 and mistral-small3.2:24b made about the same per tick.

In the llama comparison run:
- 198 of 261 plans were asked for only because the previous plan had ended, and 84 because a step failed.
- The most common goals were relieving hunger or fatigue and repeating the same work.
- The remaining 71 rejected plans were well-formed JSON with wrong values, such as unknown ids, display names and the string `'null'`. The backend already constrains output to the schema.

The budget problem is about where LLM calls go, not about which model answers them. Tuning prompts to one model is a risk the user wants to avoid.

## Decision

**Amended by ADR-0026 (intent mode).** In intent mode the routine tier is replaced by the router and the scorer (REQ-AGT-014). The routine tier remains in plan mode.

1. **Routine tier.**
   - Before an adult's plan request is sent, a pure function `routine(view, villager, triggers)` may answer it with the scripted mind (REQ-AGT-008) instead. It answers in three cases:
     - **Pressing need with an obvious relief:** the need is past `act_at` and its relief is at hand, such as food carried or fetchable, or sleep.
     - **Standing job:** the last LLM plan ended on a repeatable work step (gather, craft or build) that is still possible. The villager repeats it until `routine.repeat_hours` have passed since that LLM plan.
     - **Mechanical step failure:** a depleted node or a full carry. The scripted mind picks the nearest equivalent target, and the LLM is asked only if that fails too.
   - The LLM is always asked:
     - on `periodic` and `dialogue` triggers;
     - when idle with no standing job;
     - for any choice involving another villager (talk, give, court).
   - Routine decisions emit `plan_routine` with the triggers and the chosen action, so metrics can split routine from LLM plans.
   - Settings live under `agents.routine` (`enabled`, `repeat_hours`, `needs`). *Amended below: see the amendment at the end of this section.* `enabled` defaults to **true**, and setting it to false is the ablation switch for pure-LLM runs.
   - The tier is deterministic: it reads only state and config.
2. **Per-call output schemas.** *Amended: see Amendment 3 for what the schemas actually restrict.*
   - The plan schema sent to the backend is built for each call from the villager's `Catalog`. `action`, `target` and `item` become JSON-schema `enum`s of the values valid now.
   - Dialogue turns do the same for `about`, the items in `terms`, and the partner ids.
   - Above `llm.max_enum_values` values, a field falls back to a plain string.
   - `check_plan` and `check_turn` remain the authority for rules that span steps. The template text is unchanged: the schema is not part of the template (ADR-0018 §8 amendment).
   - The cache key already covers the schema.
3. **Model roles.**
   - `llm.roles` maps a call kind (`plan`, `dialogue`, `reflection`) to a model key, overriding a villager's assigned model for that kind.
   - With no entry, the villager's model is used, as today. The default is no roles.
   - The call log records the model actually used (REQ-LLM-006 AC2), and metrics report calls per role.
4. **Live checks on two models.**
   - A milestone's live check runs the LLM village on llama3.1:8b and on mistral-small3.2:24b, and reports calls per adult per day, invalid shares and outcome counts for each.
   - A prompt or routing change is accepted only if neither model gets clearly worse.

### Amendment 1 (M3b-0 plan): what bounds a standing job

- The standing job is bounded by the periodic re-plan (`replan_hours`, which always asks the LLM) and by `agents.routine.max_in_row`, the number of routine plans in a row before an LLM ask is forced. There is no `repeat_hours`; the §1 text above is kept for history.
- Routine decisions are rule-made plans (a `Plan` built from state and config), not scripted-mind decisions.
- Settings under `agents.routine` are `enabled`, `needs`, `repeatable` and `max_in_row`.

### Amendment 2 (M3b-0 live check, 2026-11-30): standing job off by default, budget 30

- **The standing job is off by default.** `agents.routine.repeatable` defaults to `[]`, so no standing job is made; setting it to `[gather, craft]` turns the rule back on for cheaper runs. Needs and full-carry routines stay on.
- **The budget (`llm.budget_per_adult_day`, REQ-NFR-004) is 30**, up from 20. The 20 was set in M2, before dialogue existed.
- Why: on mistral-small3.2:24b the standing job cut trading. "I finished, what now?" is when a model decides to go and talk; answering it with "keep working" halved the plans with a `talk` step and with them the trades. Four mistral runs on the same code (`runs/m3b0-mistral-2`, `-noroutine`, `-nostanding`, plus the M3a baseline) isolated it:

  | mistral | talk plans | dialogues | offers / accepts | trades (failed) | plan / dialogue calls | calls per adult-day |
  |---|---|---|---|---|---|---|
  | M3a baseline (`m3a-cmp-mistral`) | – | 21 | 23 / 10 | 7 (2) | 600 / 138 | 31.5 |
  | full routine (`m3b0-mistral-2`) | 21 | 18 | 13 / 2 | 1 (1) | 345 / 116 | 20.0 |
  | standing job off (`m3b0-mistral-nostanding`) | 35 | 29 | 22 / 9 | 4 (2) | 441 / 199 | 27.4 |
  | routine off (`m3b0-mistral-noroutine`) | 38 | 32 | 36 / 12 | 8 (2) | 385 / 220 | 26.0 |

  Most of what the routine tier saved was dialogue calls, not plan calls: a trading village costs about 26-27 calls per adult per day on mistral. The social side is the point of the simulation, so it gets the budget. A separate run with the pre-M3b-0 free dialogue schema (`m3b0-mistral-freeturns`: 0 trades, 37 invalid turns, 21.0) showed the per-call turn enums are not the cause and do help, so they stay.

### Amendment 3 (final review): what the schemas restrict

The §2 bullets above overstate the schemas. What the code sends:

- The plan schema (`plan_schema`) limits a step's `target` to one list of the targets valid now across all actions, and `item` to the known items. `action` is the fixed action list, not limited to the villager's currently valid actions.
- The dialogue turn schema (`turn_schema`) limits the trade items (`terms.give` and `terms.get`) and `about`. There is no partner enum.
- Above `llm.max_enum_values` values a field stays a plain string. `check_plan` and `check_turn` remain the authority on which action takes which target and on who may be addressed.
- REQ-AGT-003 AC3 is reworded to match (a clarification; status stays Implemented).

## Consequences

- Fewer LLM calls on the decisions that need none. Social and work choices stay with the LLM.
- Per-call enums make most invalid plans impossible for any model, so retries fall. *Not borne out by the M3b-0 live checks: `plan_invalid` rose from 107 to 131 on llama and from 97 to 117 on mistral (confounded by the other changes on the branch). The union target enum does not stop a valid target being used with the wrong action.*
- Villagers on routine look more scripted. `replan_hours` and `routine.max_in_row` bound a standing job (Amendment 1), and `routine.enabled: false` keeps the pure-LLM case available for research.
- The golden replay (NFR-001) is re-pinned for this ADR: once when routine decisions replaced some scripted LLM replies, and once more in the final review, when the eat routine began to require food at hand (31 routine plans became 15).
- Live checks take longer: the 24B model is about 3× slower per plan call.
- Live check (M3b-0, 3 days, 8 villagers at day 3, final defaults: routine on with needs and full carry, standing job off, per-call enums, no roles, budget 30):
  - llama3.1:8b (`runs/m3b0-llama-2`): 22.9 calls per adult per day (M3a baseline `m3a-cmp-llama` 22.8). Calls: 381 plan, 151 dialogue, 18 reflection. 250 plans made and 29 routine (27 need, 2 full carry); 131 `plan_invalid`, 15 `dialogue_turn_invalid`. 24 dialogues (baseline 26), 4 offers, 0 trades (baseline 0), 0 promises and lessons, 27 gifts, 4 couples, 0 deaths.
  - mistral-small3.2:24b (`runs/m3b0-mistral-nostanding`): 27.4 calls per adult per day (baseline 31.5). Calls: 441 plan, 199 dialogue, 18 reflection. 29 routine plans (25 need, 4 full carry); 117 `plan_invalid`, 80 `dialogue_turn_invalid` (mostly same-item offers, now refused, see ADR-0020). 29 dialogues, 22 offers, 9 accepts, 4 trades executed and 2 failed (baseline 7 and 2), 0 promises and lessons, 104 gifts, 4 couples, 0 deaths.
  - Both are under the budget of 30. The full-routine runs (`m3b0-llama` 19.0, `m3b0-mistral-2` 20.0) stayed under 20 but cut talking and trading (Amendment 2). Remaining invalid plans are mostly per-action target errors from the union target enum; a per-action schema (one `oneOf` branch per action) is the follow-up.
  - The ADR-0021 §4 stop rule tripped on mistral: 4 trades executed against 7 at baseline. The user accepted the trade-off after the A/B runs (Amendment 2).
  - Follow-ups: an A/B of plan enums on vs off, to see whether they help or hurt `plan_invalid`; and per-action target enums (one `oneOf` branch per action).
