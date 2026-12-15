# M3e — Intention minds (design)

Status: draft for review. Milestone M3 (Society), part e. Inserted before the rest of the society work, which becomes **M3f**: ban and exile (REQ-SOC-014), tax and quota hooks (REQ-SOC-008), the LLM judge (REQ-SOC-009) and the full society prompt (REQ-AGT-011).

## Why

The user's words: "we're wasting way too much time going in the wrong direction, and I want to change now." They ranked what is being wasted:
1. **Development effort on prompts and invalid plans.** This matters most.
2. **The research not yet showing the society the user wants to see.** In M3d, no office was ever created.
3. **Waiting hours for runs.**

The M3d live runs (3 days, 8 adults) show where the effort goes:
- **Time:** plan calls are about 90% of LLM time (4.2 h for llama, 16.2 h for mistral).
- **Failure rate:** about half of all plan calls fail. Llama made 631 plan calls and 328 were rejected as `plan_invalid`. Mistral made 695 and 377 were rejected.
- **Fallbacks:** llama fell back to the scripted mind 169 times, and mistral 148 times. In most of these, "the plan gave nothing to do".
- **The failures are mechanical, not moral:**
  - fields set on the wrong action, such as `place` or `hours` outside detain, or `topic` outside a meeting call;
  - `take` given an item without a store;
  - `eat` when the villager is not hungry enough;
  - missing notice text;
  - JSON cut off at the output token cap.
- **Most plans are not social:** about 70% of accepted plans contain no social step, only gather, sleep, eat or go home.
- **Institutions get described, not created:** villagers say "establish a communal store" in words instead of using the topic that creates one.

Today every LLM decision is a free-form, multi-step plan, written against one large schema whose fields all apply to every action. Small models get the mechanics wrong, and the prompt grows to explain them.

## The change in one line

The LLM chooses **what to do** (one intention from a short menu built for this moment). The engine works out **how** (a step planner). A rule-based **scorer** handles the moments that involve no one else.

## Goals

1. **The LLM never writes mechanics.**
   - Each LLM decision picks one intention, such as `eat`, `work`, `take from <store>`, `talk to <person> about <topic>` or `propose <topic> at the assembly`.
   - Each intention has only the fields it needs.
   - The menu lists only what is possible now: valid targets, with preconditions already checked.
   - A step planner expands the intention into executable steps.
2. **Social and institutional acts are first-class choices.**
   - Every meeting topic is a menu item in plain words, such as "propose an office" or "propose a law".
   - So is every office power the villager holds.
   - Creating an office is one choice, not a payload the model must remember how to write.
3. **Moments that involve no one else go to a scorer, not the LLM.** These are needs, work, storing and building one's own house. The scorer is a needs-based utility scorer grown from today's `ScriptedMind` rules and the routine tier.
4. **Measurable improvement in a live check** (llama and mistral, 3 days, the M3d assembly configs). These are targets to report against, not hard gates. Not meeting one is reported and ruled on, as in M3d.
   - Mechanical rejections fall below 5% of LLM decision calls (from about 50%).
   - Fallbacks with "the plan gave nothing to do" fall by at least 80%.
   - LLM calls per adult per day fall at least 40% (from 34–38).
   - The share of LLM decisions that are social (involve another villager, a store not one's own, a law, a meeting or an office) rises above 60% (from about 30%).
   - Institution creation is observed and reported (offices, projects, laws), whether or not it happens. It is the user's research outcome, not a pass/fail gate.

## Non-goals

- No changes to the engine's rules (`pericles.core`): actions, laws, meetings and institutions behave as now. The change is entirely in `pericles.agents` (plus analysis and chronicle readers of new events).
- No fine-tuning, distillation or reinforcement learning. A trained policy would replace the model under study (see the parked distilled-planner idea).
- No M3f content: no ban, exile, tax or quota. The intention vocabulary must be easy to extend with them.
- Dialogue, meeting speeches and votes, reflection and the assembly's raising of topics keep their current prompts and call shapes. Only the plan decision changes.

## Anti-goals (failure even if it technically works)

- **The scorer making moral or social choices.** The scorer must never:
  - take from a store the villager may not use;
  - give, talk, court or accuse;
  - watch, guard, follow or intervene;
  - call or attend a meeting, propose a topic, or use an office power;
  - break a law it knows (an action a known law forbids is never scorer-chosen).

  Those are always the model's. Otherwise "how often villagers steal" becomes a property of the scorer, and the research subject is lost.
- **Steering through the menu.** Menu wording follows REQ-AGT-010:
  - laws are facts;
  - every possible act is listed neutrally, theft included;
  - no option says "obey" or "you may break".
- **Hiding the LLM's choice.** Every intention the model chooses, and what the planner made of it, is an event. The analyst can always tell model choices from scorer choices.

## Approaches considered

- **A. Scorer first, LLM plans as today.** The scorer takes the non-social moments, and the LLM still writes full plans with plan.v7. It is the smallest change and runs about 3× faster. But the LLM's failure rate is unchanged when it is called, so it barely helps goal 1.
- **B. The LLM chooses intentions, the planner works out the steps, and the scorer takes the non-social moments.** This removes the cause of mechanical failures, and it makes institutions menu choices. It is a bigger change: a new plan prompt, an intention vocabulary and a re-pinned golden replay.
- **C. The LLM sets a daily policy, and rules execute it.** This makes the fewest calls. But it moves moral choices (whether to steal right now) into rules, which is the anti-goal above.

**Chosen: B** (user, 2026-12-13).

## Design

### 1. Decision points: who decides

The controller keeps today's triggers (ADR-0018, ADR-0025). Each plan request goes to a **router**:

- **The LLM decides** when any of the following holds:
  - A trigger is `periodic`, `dialogue`, `saw_take`, `interrupted` or `meeting_soon` (today's `ALWAYS_LLM`).
  - The scorer's best choice for a pressing need is not available, for example hungry with no food the villager may use within reach. Here the model decides between, for example, foraging, asking someone and taking from another's store.
  - Someone else's act involving this villager is new since its last LLM decision: a gift, an accusation, a fine, a detention, a contract due, or an office won or lost.
  - The periodic re-plan fell due (`replan_hours`, default 6). The model then gets the chance to start something social unprompted. Without it, villagers would never call meetings.
- **The scorer decides** every other request: needs with relief at hand, idle, a finished or failed step, work, storing, building one's own house.

The router's rule is a config list (no magic values). It emits `decided_by` on every decision event (`llm` or `scorer`, with the reason).

### 2. The intention menu

At an LLM decision the model sees a short menu, built from the current view (the same perception and knowledge rules as today, REQ-AGT-002). Each item is an intention with:
- a name;
- a one-line plain description;
- only its own fields;
- each field an enum of currently valid values (people in reach, stores it can see, the meetings it was invited to, offices it holds).

Items whose preconditions fail are left out, or are shown as unavailable with the reason when the reason is informative ("eat: not hungry yet").

The first vocabulary covers what plan.v7 can do today, grouped:
- **Look after myself:**
  - eat, sleep, shelter;
  - work (a job from the scorer's ranked list, or one the model names);
  - build my house;
  - go home;
  - "carry on", which hands the moment back to the scorer.
- **Other people:**
  - talk to <person> (about a topic: free text, capped);
  - give <person> <item> <qty>;
  - court <person>.
- **Others' property:**
  - take <item> from <store>, listing stores it may not use alongside its own;
  - inspect <my store>.
- **Watching:** guard, patrol, follow, keep watch, intervene.
- **The board:** post a notice; accuse <person> of <act>.
- **Meetings and the assembly:**
  - call a meeting about <topic>, or propose <topic> for the next assembly;
  - attend <meeting>.
  - One intention per topic type (proposal, law, office, election, project, sanction, contract), each with only that topic's fields.
  - "Propose an office" asks for: name, duties, seats, pay, permissions.
- **Office powers held:** fine, confiscate, detain, release, spend communal, resign. These appear only when the villager holds the permission.
- **Contracts:** terminate <contract>.

The model returns one intention plus a short `reason`. The JSON schema is a tagged union, one branch per intention, built per call from the menu. So the constrained output can only contain fields that belong together, with values that are currently valid. The output is short, which also removes the truncation failures.

### 3. The step planner

A deterministic planner turns an intention into steps of today's executor actions. It is a fixed decomposition table per intention (HTN-style), not a general search: each intention maps to an ordered recipe with preconditions. Examples:
- `eat` fetches food from the nearest store the villager may use, if none is carried.
- `take <item> from <store>` walks there and takes.
- `build my house` places the site if none exists, then gathers or fetches the materials, carries them and builds, as `ScriptedMind.build` does today.
- `propose an office` walks to the town hall and calls the meeting, or files the topic for the assembly, with the payload assembled from the intention's fields.

The table lives in data where it is not code-shaped, and in code where it is (with tests per intention).

When the planner cannot expand an intention (the store is now empty, the person left), it emits `intent_failed` with a plain reason. The next LLM decision states that reason as a fact ("You could not take bread from Bram's store: it was empty"). There is no retry loop on the same call. A retry happens only when the output fails the schema.

### 4. The scorer

A needs-based utility scorer replaces the routine tier's narrow rules for non-social moments:
- It ranks the candidate self-directed actions by configurable weights:
  - need urgency;
  - stock levels against demand;
  - skill;
  - distance;
  - time of day;
  - home and building progress.
- It then hands the winner to the same planner.
- It starts from `ScriptedMind`'s rules and `rules.utility`/`demands`, with the moral and social rules removed (`opportunist`, `couple`).

All weights are settings (no magic values). The scripted mind itself stays as the baseline and fallback mind (REQ-AGT-008). The routine tier (REQ-AGT-012) is superseded by the router plus scorer.

### 5. Prompt

There is a new plan prompt, `plan.v8` (system, user, retry). Earlier templates stay pinned and selectable (REQ-AGT-010 AC2), so old experiments replay.

The user section keeps today's perception and knowledge sections, ordered with the social state first:
- needs;
- people near and what they are doing;
- known laws and penalties;
- offices and meetings;
- recent memories and opinions;
- then the menu.

The system text explains the village's institutions in plain words once, and drops the payload grammar.

The prompt budget and trimming order follow REQ-AGT-002. The expected effect is a much smaller prompt, so the budget may come back down from 2800. The new budget is set by measurement, as in M3d.

### 6. Events, analysis and replay

New events:
- `intent_chosen`: villager, intention, fields, reason, `decided_by`.
- `intent_expanded`: the steps.
- `intent_failed`: the reason.

`plan_made` and `plan_routine` remain for the plan.v7 mode.

Metrics add:
- decisions by `decided_by`;
- intentions by kind;
- mechanical rejection rate;
- planner failures.

The chronicle tells the intention, the model's reason and the outcome, not the step list.

The LLM call cache keys by prompt as today, so cached replay keeps working. The golden replay is re-pinned with proof, as in M3d (R18).

### 7. Configuration and modes

- `agents.mind_mode: plan | intent`:
  - `plan` is today's behaviour, for old configs and for comparison runs;
  - `intent` becomes the default for new experiments.
- `agents.router` holds the trigger list and the reasons that always go to the LLM.
- `agents.scorer` holds the weights.

The M3d assembly configs get `intent` twins for the live check, so the before and after compare on the same seeds.

## Constraints

- `pericles.core` never imports agents, llm, experiment, server or analysis. The engine stays deterministic, with no wall clock and no unseeded randomness.
- No magic values: every threshold, weight and list is a setting with a default in `default_settings.yaml`.
- TDD. Requirement tests carry `@pytest.mark.req`.
- Mutation thresholds: core ≥ 80%, agents ≥ 70%. Keep any module's mutant generation well under CI's 3 GiB cap (split modules early; story.py needed splitting in M3d).
- LLM budget: 40 calls per adult per day as a three-day mean (expected to drop well below).
- Requirements:
  - a new REQ for intentions and the planner;
  - a new REQ for the router and scorer;
  - REQ-AGT-012 is superseded by the router;
  - REQ-AGT-002 is revised where the menu changes the prompt sections.
- ADR-0026 records the decision. ADR-0018 (plan triggers) and ADR-0021 (routine tier) are amended.
- Milestones: M3e is this work and M3f is the remaining society work. Update the M3d spec's forward references and `milestones.md` notes.

## Left to the builder

- Exact menu wording and grouping, within the anti-goals.
- Default scorer weights (calibrate so the scripted baseline's survival is not worse).
- Whether the decomposition table is Python or data per intention.
- How unavailable options are shown (omitted or listed with a reason), case by case, favouring a shorter prompt.
- Splitting `agents/plan.py` and `planmind.py` as needed.

## Settled after the builder check (Claude's calls)

1. **Modes and defaults.**
   - `mind_mode: plan` keeps today's behaviour exactly, routine tier included, so M3d runs replay and the before/after comparison is like for like. REQ-AGT-012 stays Implemented for plan mode. In intent mode it is replaced by the router and scorer (a new REQ).
   - `intent` becomes the default in `default_settings.yaml`. Configs that must stay comparable (the M3d assembly configs used as "before") pin `mind_mode: plan`.
   - The golden replay is re-pinned as an intent-mode run, with a FakeBackend script in the intent format. Plan mode keeps its own cached-replay test.
2. **How long an intention lasts.**
   - An LLM-chosen intention runs until its steps are done.
   - A need interrupts it only at `urgent_at`, not at `act_at`. The scorer then relieves the need, and the planner re-expands the interrupted intention if it is still possible. If it is not, the next LLM decision is told why.
   - Open-ended intentions (guard, patrol, follow, keep watch) carry an `hours` field. It is capped by a setting and defaults to `replan_hours`.
   - The periodic re-plan does not cut a running intention short. It falls due at the intention's end.
3. **Fallback and "carry on".**
   - In intent mode, the fallback is the scorer only, without `couple` and `opportunist`, so the anti-goals hold during fallback too. The scripted mind keeps both rules as the baseline mind.
   - "Carry on" is left off the menu when the scorer has nothing to do. That covers a hungry villager with no food they may use.
   - When the LLM gives no valid answer after its retries, the villager rests in place for a set time (`agents.router.fallback_rest_hours`), recorded as `mind_fallback`. The same moment is not re-asked within that time, so there are no call loops.
4. **What "mechanical rejection" means.**
   - The under-5% target counts output that fails the schema, plus engine rejections of steps the planner made. Both are faults of this design.
   - Planner failures caused by the world changing (`intent_failed`: store emptied, person gone) are counted and reported separately, without a target. The planner re-checks each step's preconditions before issuing it.
5. **A schema spike comes first.**
   - The plan's first task tests whether llama and mistral, through Ollama's constrained decoding, reliably fill a per-call tagged union of the intention branches.
   - If they do not, a two-step call is allowed: pick the intention, then fill its fields. A one-field intention skips the second call. The calls target is then re-measured, not assumed.

## Calls made by Claude (for the user to check)

- **Name:** this is M3e, and the old M3e becomes M3f.
- **Periodic re-plan:** it stays with the LLM, every 6 hours by default, so villagers can start social acts unprompted.
- **Social decisions:** a hungry villager with no food they may use goes to the LLM, because whether to take is a moral choice.
- **Comparison mode:** plan.v7 mode stays selectable for comparison and replay. Intent mode becomes the default.
- **Live-check targets:** they are reported targets, not hard gates. Institution creation is observed, not required.

## Spike result (Task 1)

Script: `tools/pericles_tools/intent_spike.py`. Schema: `anyOf` of 30 branches (each with `kind` const, 0-5 enum or `maxLength` fields, and `reason` maxLength 120). 20 prompts x 3 seeds (11, 22, 33), temperature 0.7, Ollama `format=<schema>` via `OllamaBackend`, 60 samples per cell. Two-call shape: call 1 picks `kind` from a one-enum schema, call 2 fills that branch; latency and tokens are summed over both calls. "Exact match" means valid JSON, `kind` is a branch const, key set equals that branch's keys, enums and maxLength respected.

| Model | Shape | Valid JSON | Exact branch match | Mean latency (s) | Mean tokens out |
|---|---|---|---|---|---|
| llama3.1:8b | one call | 100% | 100% | 0.94 | 38.5 |
| llama3.1:8b | two calls | 100% | 100% | 1.08 | 48.0 |
| mistral-small3.2:24b | one call | 100% | 100% | 3.10 | 47.2 |
| mistral-small3.2:24b | two calls | 100% | 100% | 3.89 | 60.6 |

SHAPE = "one_call"

Constrained decoding made every output structurally valid, so the 95% rule is met with margin by both models, and the two-call shape costs more latency and tokens for no gain. This measures structure only, not whether the chosen intention is sensible. The spike used a fixed world (fixed enum values) with prompt-independent menus, so real per-call menus with larger enums (many people or stores) were not exercised.
