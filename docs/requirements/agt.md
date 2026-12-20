# AGT: Agent Minds

### REQ-AGT-001: Decision triggers
Must · M2 · Implemented
- AC1: An adult's mind requests an LLM plan only on these triggers: plan step completed, plan step failed, need over threshold, conversation request, meeting call, law change, god event within radius, idle, periodic re-plan.
- AC2: No LLM call happens on a tick where none of the triggers fired for that villager.
- AC3: The trigger kind is recorded with each decision event.

### REQ-AGT-002: Prompt builder
Must · M2 · Implemented
- AC1: The prompt contains identity and traits, needs, inventory and property, the critical state of family members when known, perception, known recipes and costs, retrieved memories (including hearsay), opinions of the villagers involved, and current goals and plan. The society sections (laws, sanctions, witnesses, board) are REQ-AGT-011.
- AC2: Perception is limited to `perception_radius` plus the village store summary. No hidden state is leaked.
- AC3: The prompt stays under a configured token budget (default 2800; it was 2000 before plan.v7, see ADR-0025) by trimming lower-priority sections in a documented order.
- AC4: Prompts are deterministic for a given state (same state → same prompt bytes).
- Note (M3e): intent prompts carry the menu in place of the action list; the same perception, budget and determinism rules apply.

### REQ-AGT-003: Plan output
Must · M2 · Implemented
- AC1: A plan is `{goal, steps:[{action, target, qty}], reason}`, validated against its schema.
- AC2: Every step's action exists in the valid-action catalog given in the prompt. Otherwise the output is invalid.
- AC3: The output schema sent with each plan or dialogue call limits ids to the values valid for that villager now, as enums up to `llm.max_enum_values` per field: a plan step's `target` (one list of the targets valid now across all actions) and `item` (the known items); a dialogue turn's trade items and `about`. Actions are the fixed action list; there is no partner enum.

### REQ-AGT-004: Executor
Must · M2 · Implemented
- AC1: The executor turns each plan step into engine intents (pathfind, act, haul) without LLM calls.
- AC2: A step that the engine rejects, or that becomes impossible, marks the step failed with a reason and fires the `step_failed` trigger.
- AC3: A completed plan fires the `idle` trigger.

### REQ-AGT-005: Invalid output handling
Must · M2 · Implemented
- AC1: Invalid output (unparseable, schema-invalid, invalid action) is retried up to `max_retries` (default 2), with the validation error included in the retry prompt.
- AC2: After the retries are exhausted, the utility-AI fallback produces the next action.
- AC3: Every invalid output, retry and fallback is logged with model and reason.

### REQ-AGT-006: Memory
Must · M2 · Implemented
- AC1: Notable events involving or perceived by a villager are stored as memories with tick, text, importance and embedding.
- AC2: Retrieval returns the top-K memories by a documented score combining recency, importance and relevance.
- AC3: Memory retrieval works with a deterministic fake embedder in tests.

### REQ-AGT-007: Reflection
Must · M2 · Implemented
- AC1: Once per in-game day (parameter), each adult performs a reflection call producing durable memories, opinion updates and goal revisions.
- AC2: Reflection outputs are validated and applied atomically. Invalid reflection is skipped and logged.

### REQ-AGT-008: Scripted behaviour
Must · M1 · Implemented
- AC1: A utility-AI behaviour exists that keeps a villager alive (eat when hungry, sleep when tired, work by skill otherwise).
- AC2: It is used for children, as the LLM fallback, and for an all-scripted baseline experiment.
- AC3: An optional opportunist rule (`agents.scripted.opportunist`, off by default; scripted adults only) takes food from the nearest private store when the villager is hungry, has no food at hand and no usable store holding food, and only when no other awake adult is within `witness_radius` of that store. Its plans are labelled `template: "opportunist"` so analysis and chronicle can tell them apart.

### REQ-AGT-009: Personality
Must · M2 · Implemented
- AC1: Each villager has traits from the content pack, assigned per config or drawn with the seeded RNG, and they are included in prompts.
- AC2: The base pack includes traits that bear on rule-following and cooperation (e.g. greedy, rebellious, dutiful, altruistic, fearful), so motive for violations comes from personality and need pressure, not from prompt framing.

### REQ-AGT-010: Neutral prompt framing
Must · M2 · Implemented
- AC1: The system prompt and templates neither instruct villagers to obey laws nor invite them to break them. Laws are presented as facts about the village ("The village has decided: …"), together with their known penalties.
- AC2: Prompt templates are versioned files. The template version is recorded in `meta.json` and in each LLM call event.
- AC3: A test asserts that templates contain none of a configurable list of steering phrases (e.g. "you must obey", "you may break").

### REQ-AGT-011: Society in the prompt
Must · M3 · Accepted
- AC1: The prompt contains the active laws the villager knows and their known penalties, active sanctions against the villager, recent board posts, and, within perception, who could witness the villager.
- AC2: These sections follow REQ-AGT-002 AC2–AC4: limited to what the villager perceives or knows, inside the token budget in a documented trimming order, and deterministic.

### REQ-AGT-012: Routine decisions
Must · M3 · Implemented
- AC1: When `agents.routine.enabled` is true, an adult's plan request is answered by a rule-made plan, without an LLM call, when it is a pressing need with its relief at hand, a standing job, or a step that failed for a mechanical reason. A standing job is bounded by the periodic re-plan (`replan_hours`) and by `routine.max_in_row` routine plans in a row, not by a separate `repeat_hours`. A standing job repeats only actions listed in `routine.repeatable`, which is empty by default, so by default no standing job is made. Routine decisions are rule-made plans, not scripted-mind decisions. Each such decision emits `plan_routine`.
- AC2: A decision involving another villager (talk, give, court), and every `periodic` or `dialogue` trigger, always goes to the LLM.
- AC3: With `agents.routine.enabled` false, the villager's decisions and LLM calls equal those of a run without the routine tier.
- Note (M3e): Plan mode only; intent mode uses REQ-AGT-014 (M3e).

### REQ-AGT-013: Intentions and step planner
Must · M3 · Implemented
- AC1: The LLM decision in intent mode is one intention from a menu of currently possible intentions, each with only its own fields and valid values.
- AC2: A deterministic planner expands the intention into steps, and every expansion passes the plan checks.
- AC3: When an intention cannot be expanded or continued, the villager gets `intent_failed` with a reason, and the next prompt states it.
- AC4: Every intention chosen, its expansion and any failure is an event, with `decided_by`.
- AC5: `work_on_project` names an unfinished communal site; it is offered only while a site the villager does not avoid exists and something it needs can be brought. Its steps bring what the site needs from the villager's hands and the stores they may use, deliver it, and build for `project_work_hours`; materials that remain do not fail the step. Plan mode is unchanged.
- Note (M3e live check): the menu still offers some intentions that are not possible (`go_home` without a home, `store` with nothing to store, `eat` without room to carry); see ADR-0026 Consequences.
- Note (M3e Task 14): the menu now asks the step planner; `eat` makes room under a full load. Accepted until the second live check confirms AC1.
- Note (M3e second live check): AC1 still does not hold in practice. `go_home`, `store` and `eat` gaps are gone, but the menu offers meeting proposals the engine refuses (`meeting_pending`, `daily_limit`, `cooldown`), gather jobs with no source in reach, and unfiltered multi-field values (`give` items). Stays Accepted until the menu checks these; see ADR-0026 "Second live check".
- Note (M3e third live check, after Task 15): meeting proposals, gather jobs and `give` values now hold live (0 refused proposals, 0 same-tick gather failures). One gap remains: `take` store and item values are not filtered to what the prompt shows (ruling I3), which gave 1 same-tick failure in 148 LLM decisions. Stays Accepted until `take`'s values are narrowed like `give`'s; see ADR-0026 "Third live check".
- Note (M3e Task 15d): `take` now lists only the visible stores that hold an item, and only items a listed store holds. Rebuilt over exact replays of the third check, the inconsistent `take` values fall to 0 (from 183 of 485 store values and 956 of 1105 item values for llama, and 162 of 359 and 686 of 799 for mistral). AC1 holds; Implemented. See ADR-0026 "Task 15d".

### REQ-AGT-014: Router and scorer
Must · M3 · Implemented
- AC1: Intent mode routes each decision to the LLM on the configured triggers, on the configured events involving the villager, at the periodic re-plan, and when a pressing need has no relief the scorer may choose. Otherwise the decision goes to the scorer.
- AC2: The scorer chooses only self-directed intentions. It never chooses taking from a store the villager may not use, an act involving another villager, or an act a known law forbids.
- AC3: On LLM failure the villager rests `fallback_rest_hours` and is not asked again within it.
- AC4: With `mind_mode: plan`, decisions equal those of a run without this requirement.
- Note (M3e live check): `no relief` routing fires only when the scorer has no choice at all, so a hungry villager whose scorer can still work never reaches the LLM; see ADR-0026 Consequences.
- Note (M3e Task 14): `no relief` now fires whenever a pressing need has no relief the scorer may choose. Accepted until the second live check confirms AC1.
- Note (M3e second live check): AC1 holds in practice. Every pressing need with no relief the scorer may choose went to the LLM (46 `no relief: eat` decisions), except as Settled 2 and 3 allow; no villager starved. See ADR-0026 "Second live check".
- Note (M3f Task 6): the rest in AC3 (the agent-side `Record.rest_until`, not the controller's `Memory.idle_until`) does not hold against a meeting call. A `meeting_soon` that fires for an awake villager in the rest is asked of the LLM and ends the rest; a sleeper is not woken, and the call is kept until their next decision. Plan mode is unchanged.
