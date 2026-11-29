# M3a Dialogue and Exchange Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Villagers see who is watching them and remember what others do in front of them. They can talk to each other, and a conversation can end in a trade, a gift, a promise the engine tracks, a lesson, or a couple. Coins and who-knows-what become experiment settings.

**Architecture:**
- **Engine (`pericles.core`): one new `Converse` intent.** Its actor is the dialogue's initiator, and it carries the dialogue's agreed outcomes in order. The engine runs each one atomically, emitting one event per outcome:
  - `trade` and `gift` move items;
  - `promise` is recorded in `WorldState.promises` and judged at its due tick from the gifts and trades that followed it;
  - `teach` schedules a lesson in `WorldState.lessons`;
  - `couple` forms a couple.
- **Gifts without talking.** A `Give` intent is the plan-level gift.
- **Agents (`pericles.agents.dialogue`).** A `Dialogues` component runs each tick's conversations within the tick:
  - round by round, with one batched `complete_all` per round, each turn using the speaker's model;
  - it validates every turn against the dialogue state;
  - it hands the agreed outcomes to the engine as one `Converse`.
- **Witnessing.** Witnessing is a second memory rule in `Social`: routine acts are remembered by awake adults within `witness_radius`.

**Tech Stack:** Python ≥ 3.12, pydantic 2 (turn schema), `string.Template` prompt files, pytest, mypy --strict, ruff, mutmut.

**Spec:** `docs/superpowers/specs/2026-11-22-pericles-design.md`. The sections that matter:
- §4.5 economy;
- §4.7 witnessing;
- §5.3 dialogue turn schema `{say, intent: offer|accept|reject|promise|inform|ask|threaten|teach|report|accuse|refuse_help|leave, terms?, about?}`;
- §5.4 dialogue outcomes.

The decision records it builds on are ADR-0014 (content and locked knowledge), ADR-0015 (couples), ADR-0017 (gateway), ADR-0018 (plan minds) and ADR-0019 (memory).

**Requirements in scope.** All of these become Implemented:
- REQ-SOC-011 witnessing;
- REQ-SOC-001 dialogue;
- REQ-ECO-002 barter;
- REQ-ECO-004 gifts and lending;
- REQ-SOC-002 promises;
- REQ-SOC-003 knowledge transfer;
- REQ-ECO-003 coins and Mint.

What later plans add on top:
- SOC-001's `report` outcome is recorded as an event; M3b turns it into hearsay.
- `accuse` is accepted and recorded the same way; M3c judges it against laws.

**User decisions:**
- 2026-11-28: M3 is split into M3a talking and exchange, M3b information and reputation, M3c law, and M3d institutions.
- Before M3a, a live run (`runs/m2c-live-2`) made 18.9 LLM calls per adult per day against a budget of 20. Dialogue adds calls, so its defaults are conservative and Task 10 reports the numbers rather than tuning them.

## Global Constraints

- **Code checks.** Python ≥ 3.12. `mypy --strict`, `ruff check` and `ruff format --check` are clean.
- **Package boundaries.** `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. The engine is deterministic: no wall clock, no unseeded randomness.
  - Dialogue, witnessing and prompts live in `pericles.agents`.
  - Item transfers, promises and lessons live in `pericles.core`.
- **No magic values.**
  - Every tunable parameter is a field of `EngineConfig`, `AgentConfig` or the experiment schema.
  - Every one of them appears in `src/pericles/experiment/default_settings.yaml`.
  - Validation errors name the field.
- **TDD.**
  - Every test that verifies a requirement carries `@pytest.mark.req("REQ-…")` with literal IDs, and names the AC in its docstring.
  - Product tests live in `tests/pericles/`; the golden test lives in `tests/golden/`.
- **Mutation thresholds.** Core ≥ 80%, agents ≥ 70%, llm ≥ 70%.
  - `pericles.experiment` is not mutation-gated, so check its tests with a deliberate break.
  - Delete `mutants/` before a run if `default_settings.yaml` changed.
- **ADRs.** ADR-0020 is written in Task 1. ADRs are amended, never deleted.
- **Determinism.**
  - The same state gives the same prompt bytes and the same events.
  - Dialogues are paired and run in initiator-id order.
  - Outcomes run in list order.
  - Every list shown to a model is sorted by a stated key.
- **Neutral framing (REQ-AGT-010).** The new templates contain no steering phrase. The steering test globs `prompts/*.txt`, so it covers them.
- **Commit trailer.** Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and nothing else: no session link.

## Review Focus

1. **A party dies, falls asleep, or walks away before an outcome lands.**
   - A promise whose promisor or promisee dies before the due tick is closed with `promise_void`, not judged.
   - A lesson whose teacher or learner dies is dropped with `lesson_void`.
   - A `Converse` whose partner is dead or out of `dialogue_radius` when the engine runs it is rejected whole (`partner_gone`), and nothing moves.
   - Covered by Task 3's `test_dead_parties_void_promises_and_lessons` and Task 2's `test_converse_with_a_partner_out_of_reach_is_rejected`.
2. **Crossed requests.** A asks to talk to B while B asks to talk to C, and C asks to talk to A.
   - Each villager is in at most one dialogue per tick.
   - Pairs are taken in initiator-id order.
   - A villager taken as a target cannot also initiate.
   - A refused initiator's `talk` step fails with `"<name> is busy"`.
   - Covered by Task 7's `test_crossed_requests_pair_each_villager_once_in_id_order`.
3. **Hallucinated terms.**
   - An unknown item, a quantity below 1, a third villager's id in `about`, or teaching something the speaker does not know makes the turn invalid.
   - The turn is retried with the error up to `max_retries`. After that the speaker leaves, and the dialogue ends with the outcomes agreed so far.
   - Covered by Task 5's `test_turn_check_names_the_first_problem` and Task 7's `test_invalid_turns_are_retried_then_the_speaker_leaves`.
4. **Resume across a promise's due tick.**
   - A run snapshotted after a promise is made, then resumed, judges the promise at the same tick with the same result as the uninterrupted run.
   - Dialogues never span ticks, so no dialogue state is snapshotted.
   - Covered by Task 9's `test_resume_judges_open_promises_identically`.
5. **Call budget.**
   - A villager starts at most `dialogues_per_day` dialogues per in-game day; the `talk` action leaves the catalog once the limit is reached.
   - Every turn is one logged call of kind `dialogue`, which counts toward the budget.
   - Covered by Task 7's `test_talk_is_limited_per_day_and_every_turn_is_a_logged_call`. Task 10 checks the live number.

---

### Task 1: ADR-0020 and settings

**Files:**
- Create: `docs/adr/0020-dialogue-and-exchange.md`.
- Modify:
  - `docs/adr/README.md`;
  - `src/pericles/core/config.py` (`EngineConfig`);
  - `src/pericles/agents/config.py` (`AgentConfig`);
  - `src/pericles/experiment/default_settings.yaml`.
- Test: `tests/pericles/test_engine_config.py` (or the existing engine-config test file), `tests/pericles/test_agent_config.py`.

**Interfaces.** Produces:
- `EngineConfig`:
  - `dialogue_radius: int = 3`;
  - `teach_hours: float = 4.0`;
  - `max_promise_days: int = 7`.
- `AgentConfig`:
  - `max_dialogue_turns: int = 6`;
  - `dialogue_turn_minutes: int = 5`;
  - `dialogues_per_day: int = 2`;
  - `dialogue_template: str = "dialogue.v1"`;
  - `witness_radius: int = 6`;
  - `witness_importance: dict[str, int]`, defaulting to the table in Task 4.
- `TRIGGERS` gains `"dialogue"`, and `DEFAULT_TRIGGERS` becomes `("idle", "step_failed", "need", "periodic", "dialogue")`.
- `memory_importance` defaults gain:
  - `trade_executed: 5`, `gift: 5`;
  - `promise_made: 6`, `promise_kept: 6`, `promise_broken: 8`;
  - `lesson_started: 4`, `taught: 6`;
  - `help_refused: 6`, `dialogue_declined: 3`.
- `opinion_rules` defaults gain `promise_kept: 0.1` and `promise_broken: -0.3`.

**ADR-0020 decisions.** One line each, written as Context, Decision and Consequences:
- the `Converse` intent with ordered outcomes and their atomicity;
- `Give`;
- the promise terms (items only) and how they are judged from gifts and trades;
- lessons scheduled in core;
- dialogues resolved within one tick, with `dialogue_turn_minutes` charged to the initiator only;
- the agreement protocol (Task 5);
- `report` and `accuse` recorded only, for now;
- witnessing vs notable memories;
- restricted knowledge and starting buildings (Task 8);
- the budget defaults.

- [ ] **Step 1: Write the failing tests.**
  - `test_dialogue_and_exchange_defaults` asserts every default above.
  - `test_bad_dialogue_settings_fail(overrides, message)` covers these cases:

    | Override | Message |
    |---|---|
    | `dialogue_radius=0` | `"dialogue_radius must be at least 1"` |
    | `teach_hours=0` | `"teach_hours must be positive"` |
    | `max_promise_days=0` | `"max_promise_days must be at least 1"` |
    | `max_dialogue_turns=1` | `"max_dialogue_turns must be at least 2"` |
    | `dialogue_turn_minutes=0` | `"dialogue_turn_minutes must be at least 1"` |
    | `dialogues_per_day=-1` | `"dialogues_per_day must be non-negative"` |
    | `witness_radius=0` | `"witness_radius must be at least 1"` |
    | `witness_importance={"item_taken": 0}` | `"witness_importance values must be in 1..10"` |

  - Mark them `REQ-SOC-001` (dialogue settings) and `REQ-SOC-011` (witness settings).
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_agent_config.py tests/pericles/test_engine_config.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement the fields, validations and yaml keys.** Then write ADR-0020 and its index row.
- [ ] **Step 4: Run** `uv run pytest -q && PYTHONPATH=tools uv run python -m pericles_tools.adr check`. Expected: everything passes.
- [ ] **Step 5: Commit** `feat: dialogue, exchange and witnessing settings; ADR-0020`.

### Task 2: Engine: `Give`, `Converse`, trades and gifts

**Files:**
- Create: `src/pericles/core/exchange.py`.
- Modify: `src/pericles/core/intents.py`, `src/pericles/core/engine.py` (register the handlers).
- Test: `tests/pericles/test_exchange.py`.

**Interfaces.** Produces in `intents.py`:
- `Bundle = tuple[tuple[str, int], ...]`. It holds sorted `(item, qty)` pairs, each with `qty >= 1`.
- `Give(actor, target: str, items: Bundle)`, `kind = "give"`.
- Outcome dataclasses, all frozen:
  - `TradeOutcome(gives: Bundle, gets: Bundle)`. The initiator gives `gives` and gets `gets`; the order is from the initiator's side.
  - `GiftOutcome(giver: str, items: Bundle)`.
  - `PromiseOutcome(promisor: str, give: Bundle, due_tick: int)`.
  - `TeachOutcome(teacher: str, knowledge: str)`.
  - `CoupleOutcome()`.
- `Outcome = TradeOutcome | GiftOutcome | PromiseOutcome | TeachOutcome | CoupleOutcome`.
- `Converse(actor, partner: str, dialogue: str, outcomes: tuple[Outcome, ...])`, `kind = "converse"`.

Produces in `exchange.py`:
- `give(ctx, state, intent, sink)` and `converse(ctx, state, intent, sink)` handlers.
- `rates(a_gives: Bundle, b_gives: Bundle) -> dict[str, float]`. Keys are `"{x}/{y}"`, the units of y per unit of x, for each pair across the two bundles. Values are rounded to 6 places.

**Rules:**
- **`Give`.** The target must be alive and within `dialogue_radius` (Manhattan), the giver must hold the items, and they must fit the target's carry limit. On success it emits `gift {giver, receiver, items, dialogue: None}`. Otherwise it rejects the intent with one of `target_gone`, `too_far`, `missing_items` or `carry_limit`.
- **`Converse` rejected whole.** If the partner is dead, asleep, or beyond `dialogue_radius` when the engine runs it, the whole intent is rejected with `partner_gone`.
- **`Converse` outcomes.** Otherwise each outcome runs in list order, and each is atomic:
  - **Trade.** If either side lacks its goods now, or either side's carry limit would be exceeded, it emits `trade_failed {dialogue, a, b, gives, gets, reason}`, where reason is `"missing:<vid>:<item>"` or `"carry_limit:<vid>"`, and nothing moves (ECO-002 AC2). Otherwise it emits `trade_executed {dialogue, a, b, a_gives, b_gives, rates}`.
  - **Gift.** As for `Give`, emitting `gift {giver, receiver, items, dialogue}`, or `gift_failed {…, reason}`.
  - **Promise, teach and couple.** Task 3.
- **Promise ledger.** Trades and gifts from X to Y also add to any open promise where X is the promisor and Y the promisee. That ledger is Task 3's; this task calls `promises.credit(state, giver, receiver, items)`, which Task 3 defines. Until Task 3 exists, define it here as a no-op stub in `src/pericles/core/promises.py`.

- [ ] **Step 1: Write the failing tests** (`REQ-ECO-002` AC1–AC3, `REQ-ECO-004` AC1).
  - `test_trade_swaps_both_bundles_atomically_and_records_rates`. Ada gives 2 wood for 6 berries, so `rates == {"wood/berries": 3.0, "berries/wood": 0.333333}`.
  - `test_trade_fails_with_nothing_moved_if_a_side_lacks_goods`. The parametrised cases are the initiator lacking, the partner lacking, and a full carry.
  - `test_gift_and_give_move_items_one_way`.
  - `test_converse_with_a_partner_out_of_reach_is_rejected` (Review Focus 1). Cases: dead, asleep, and 4 tiles away when `dialogue_radius=3`.
  - `test_outcomes_run_in_list_order`. A gift of 3 berries, then a trade that needs those berries, both succeed. In the reverse order the trade fails.
- [ ] **Step 2: Run** `uv run pytest tests/pericles/test_exchange.py -q`. Expected: FAIL on import.
- [ ] **Step 3: Implement** the intents, `exchange.py` and the handler registration.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes, and the golden digest is unchanged.
- [ ] **Step 5: Commit** `feat(core): trades and gifts as atomic exchange outcomes`.

### Task 3: Engine: promises, lessons and couples by agreement

**Files:**
- Create: `src/pericles/core/promises.py` (replacing the stub), `src/pericles/core/lessons.py`.
- Modify:
  - `src/pericles/core/state.py`: `WorldState.promises`, `WorldState.lessons`, serialised. Missing keys load as empty.
  - `src/pericles/core/exchange.py`: the promise, teach and couple outcomes.
  - `src/pericles/core/engine.py`: daily and tick hooks.
- Test: `tests/pericles/test_promises.py`, `tests/pericles/test_lessons.py`.

**Interfaces.** Produces:
- `@dataclass Promise`, with fields:
  - `id: str`, which is `f"p{tick}-{promisor}-{n}"`;
  - `promisor: str`, `promisee: str`;
  - `give: Bundle`;
  - `made_tick: int`, `due_tick: int`;
  - `delivered: dict[str, int]`;
  - `to_dict` and `from_dict`.
- `promises.make(state, promisor, promisee, give, due_tick, dialogue, sink)`.
- `promises.credit(state, giver, receiver, items)`.
- `promises.judge(state, sink)`.
- `@dataclass Lesson(teacher, learner, knowledge, done_tick)`.
- `lessons.start(ctx, state, teacher, learner, knowledge, dialogue, sink)`.
- `lessons.finish(ctx, state, sink)`.

**Rules:**
- **Making a promise.** It emits `promise_made {id, promisor, promisee, give, due_tick, dialogue}`. If `due_tick > made + max_promise_days × ticks_per_day`, or if it is not after the current tick, it emits `promise_rejected {…, reason}` instead.
- **Crediting.** It adds a gift's or trade's items, up to what is still owed, to every open promise from that giver to that receiver, oldest first.
- **Judging,** every tick, for promises due at this tick:
  - `promise_kept` if `delivered` covers `give`, else `promise_broken {…, delivered, owed}`;
  - closing it either way.
- **Voiding.** A promise whose promisor or promisee is dead closes with `promise_void {id, reason: "died:<vid>"}` on the next tick's judge.
- **Teaching (SOC-003 AC1 and AC2).**
  - The teacher must know the id (`knows()`), and it must be a recipe, building or technology.
  - The learner must not already know it.
  - A village-scope technology is never taught: everyone already has it.
  - Otherwise it emits `lesson_rejected {…, reason}` with one of `unknown_to_teacher`, `already_known`, `not_teachable` or `village_knowledge`.
  - On success it emits `lesson_started {teacher, learner, knowledge, done_tick, dialogue}`, with `done_tick = tick + ticks(teach_hours)`.
  - `finish` adds the id to `learner.knowledge` at `done_tick` and emits `taught {teacher, learner, knowledge}`. If either party is dead it emits `lesson_void` instead.
- **Couple.** It runs the same checks and effects as `accept_couple` for the pair, emitting `couple_formed` or `intent_rejected`-style `couple_failed {dialogue, reason}`. Factor the shared check out of `lifecycle.accept_couple` and don't duplicate it.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-002` AC1 and AC2, `REQ-ECO-004` AC2, `REQ-SOC-003` AC1 and AC2).
  - `test_promise_records_terms_and_is_kept_when_gifts_cover_it`.
  - `test_unpaid_promise_is_broken_at_its_due_tick_with_what_was_owed`.
  - `test_a_loan_is_a_gift_then_a_promise_to_repay`. The outcomes are `[gift(lender), promise(borrower)]`; repaying through a later `Give` keeps it.
  - `test_dead_parties_void_promises_and_lessons` (Review Focus 1).
  - `test_teaching_takes_teach_hours_and_needs_the_teacher_to_know`.
  - `test_couple_by_agreement_uses_the_courting_rules`.
  - `test_promises_and_lessons_round_trip_and_old_snapshots_load_empty`.
- [ ] **Step 2: Run** the two new files. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes, and the golden digest is unchanged.
- [ ] **Step 5: Commit** `feat(core): promises judged from deliveries, lessons and couples by agreement`.

### Task 4: Witnessing

**Files:**
- Modify:
  - `src/pericles/agents/memories.py`: a `witnessed(event, names, state) -> tuple[str, str] | None` that returns `(text, actor)`.
  - `src/pericles/agents/social.py`: the witness rule in `observe`.
  - `src/pericles/agents/view.py`: `watchers(villager) -> list[Villager]`.
- Test: `tests/pericles/test_witnessing.py`.

**Witnessed kinds.** Importances are the defaults of `AgentConfig.witness_importance`. A kind with no entry is not witnessed.

| Kind | Importance | Text |
|---|---|---|
| `item_taken` | 3 | `"{actor} took {qty} {item} from {store}."` |
| `item_deposited` | 2 | `"{actor} put {qty} {item} into {store}."` |
| `work_done` | 2 | `"{actor} finished {ident}."` |
| `delivered` | 2 | `"{actor} brought {qty} {item} to the {kind} site."` |

`{store}` is `"the communal {kind}"`, `"{owner}'s {kind}"` or `"{a} and {b}'s {kind}"`, built from the store's ownership at the event.

**Witness rule (SOC-011 AC1 and AC3).** A villager `v` gets a memory with `source="witnessed"`, `about=(actor,)` and that importance when all of these hold:
- `v` is a living adult other than the actor;
- `v` is not asleep (`core.life.sleeping`);
- `v` is within `witness_radius` (Manhattan) of the actor's position.

Witnesses are processed in id order. These memories are embedded with the others in `observe`'s single embed call.

**`View.watchers`.** It returns the awake adults within `witness_radius` of the villager, sorted by id. Task 6 shows them in the prompt (SOC-011 AC2).

**Notable texts for exchange outcomes.** These extend `notable()`, use the M2c witness rule and take their importances from Task 1's `memory_importance` defaults:

| Kind | about | Text |
|---|---|---|
| `trade_executed` | a, b | `"{a} traded {a_gives} for {b}'s {b_gives}."` |
| `gift` | giver, receiver | `"{giver} gave {receiver} {items}."` |
| `promise_made` | promisor, promisee | `"{promisor} promised {promisee} {give} by {when}."` |
| `promise_kept` | promisor, promisee | `"{promisor} kept the promise to give {promisee} {give}."` |
| `promise_broken` | promisor, promisee | `"{promisor} broke the promise to give {promisee} {give}; {delivered} came."` |
| `lesson_started` | teacher, learner | `"{teacher} began teaching {learner} {knowledge}."` |
| `taught` | teacher, learner | `"{learner} learned {knowledge} from {teacher}."` |
| `help_refused` | actor, target | `"{actor} refused to help {target}: {reason}"` |
| `dialogue_declined` | actor, target | `"{actor} would not talk with {target}."` |

- Bundles render as `"2 wood and 6 berries"`, sorted by item.
- `{when}` is `"day X of year Y"`, from `day_and_year`.
- This covers SOC-002 AC3: both parties remember the outcome.

**Opinion rules.** `promise_kept` and `promise_broken` adjust the promisee's opinion of the promisor only, with the notes `"kept a promise"` and `"broke a promise"`. Generalise `_apply_opinion_rules` into a table: kind → (holder key, other key, mutual?, note). It currently hard-codes two kinds; adding a rule must not need new code.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-011` AC1–AC3).
  - `test_awake_adults_in_radius_remember_the_plain_fact`. The expected text is `"Ada took 3 grain from the communal storehouse."`, with no word "theft" or "stole".
  - `test_sleepers_children_and_the_far_witness_nothing`.
  - `test_witnessing_is_deterministic`. The same events produce the same memories, twice and after a round trip.
  - `test_watchers_are_awake_adults_in_witness_radius`.
  - `test_exchange_outcomes_become_memories_for_both_parties` (`REQ-SOC-002` AC3). Cover every row of the notable table.
  - `test_promise_outcomes_move_the_promisees_trust` (`REQ-SOC-010` AC2).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes.
- [ ] **Step 5: Commit** `feat(agents): awake adults in sight remember what others do`.

### Task 5: Dialogue turns and agreement

**Files:**
- Create: `src/pericles/agents/dialogue.py` (the schema and state machine; no LLM calls in this task).
- Test: `tests/pericles/test_dialogue_turns.py`.

**Interfaces.** Produces pydantic models, frozen, with `extra="forbid"`:
- `Terms(give: dict[str, int] = {}, get: dict[str, int] = {}, partner: bool = False, due_days: int | None = None)`.
- `Turn(say: str (min 1, max 400 chars), intent: Literal[…the 12 intents of §5.3…], terms: Terms | None = None, about: str | None = None)`.

Produces dataclasses:
- `Talk(id: str, initiator: str, partner: str, turns: list[tuple[str, Turn]], open: tuple[str, Turn] | None, outcomes: list[Outcome], notes: list[tuple[str, dict]], ended: str | None)`.
- `check_turn(talk, speaker, turn, view) -> str | None`.
- `apply_turn(talk, speaker, turn, tick, config) -> None`.

**Agreement protocol.** This is the only place outcomes are created.
- `offer`:
  - with `terms.partner`, it opens a couple proposal;
  - otherwise it opens a trade with the speaker giving `give` and getting `get`;
  - if `get` is empty, it opens a gift from the speaker.
- `promise` opens a promise by the speaker to give `terms.give` within `terms.due_days` days.
- `teach` with `about` set to a knowledge id opens a lesson from the speaker.
- `accept` by the other party closes the open proposal into an `Outcome`:
  - trade sides are converted to the initiator's view;
  - `due_tick = tick + due_days × ticks_per_day`.
- `reject` closes the open proposal with no outcome.
- `refuse_help` adds a note `("help_refused", {actor, target, reason: say})`.
- `report` and `accuse`, with `about` set to a villager id, add a note `("reported", {actor, listener, about, say, accusation: intent == "accuse"})`.
- `inform`, `ask` and `threaten` change nothing.
- `leave` ends the dialogue. If the partner's first turn is `leave`, it is a decline (SOC-001 AC1), with the note `("dialogue_declined", {actor, target, reason: say})`.
- The dialogue also ends after `max_dialogue_turns` turns.

**`check_turn` problems.** It returns the first of these, in this order, with these exact messages:
1. `"accept: nothing to accept"` when there is no open proposal from the other party.
2. `"terms: {intent} needs terms"` or `"about: {intent} needs about"`.
3. `"terms.give: unknown item 'x'"`. The same check applies to `get`.
4. `"terms: quantities must be at least 1"`.
5. `"terms.due_days: must be 1..{max_promise_days}"`.
6. `"about: 'x' is not a villager you know"`. Report and accuse need a living villager or one in `state.dead`. Neither speaker may be the subject.
7. `"about: you do not know 'x'"` for a teach.
8. `"terms: an offer needs give, get or partner"`.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-001` AC2 and AC3).
  - `test_offer_then_accept_makes_a_trade_from_the_initiators_side`.
  - `test_offer_without_get_is_a_gift_and_promise_carries_a_due_tick`.
  - `test_reject_and_leave_close_without_outcomes`.
  - `test_partner_leaving_first_is_a_decline`.
  - `test_outcomes_are_listed_in_agreement_order`.
  - `test_turn_check_names_the_first_problem` (Review Focus 3). Parametrised over every row above.
  - `test_dialogue_ends_at_max_turns`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes.
- [ ] **Step 5: Commit** `feat(agents): dialogue turns, terms and the agreement protocol`.

### Task 6: Prompts: `dialogue.v1` and `plan.v4`

**Files:**
- Create:
  - `src/pericles/agents/prompts/dialogue.v1.{system,user,retry}.txt`;
  - `src/pericles/agents/prompts/plan.v4.{system,user,retry}.txt`, as copies of v3.
- Modify:
  - `src/pericles/agents/prompt.py`;
  - `src/pericles/agents/dialogue.py`: `dialogue_messages`;
  - the default `plan_template` becomes `plan.v4` in `config.py` and the yaml.
- Test: `tests/pericles/test_dialogue_prompt.py`, `tests/pericles/test_prompt.py`.

**Interfaces.** Produces `dialogue_messages(view, speaker, talk, recall, template) -> tuple[Message, Message]`.

**Dialogue prompt sections, in this order:**
1. you, traits and needs (the existing builders);
2. `What you carry`;
3. `What you could teach`: `- {id}`, from the speaker's personal knowledge, sorted;
4. `You are talking with {Name} ({id})`: their trust, a note line if the speaker has an opinion of them, then the recalled memories about them, with the same line format as plan.v3;
5. `Said so far`: `- {Name}: {say} [{intent}]`, oldest first;
6. `On the table`: the open proposal in words, or `nothing`;
7. a closing line with the turn number and the maximum: `Turn {n} of {max}`.

`fit` trims, in this order: `What you could teach` first, then the memories, then the oldest `Said so far` lines (`trim_front`).

**The dialogue system template:**
- It describes the turn JSON and each intent in one plain line.
- It says the ids in parentheses identify villagers.
- It contains no steering phrase.

**plan.v4 adds three things:**
- `Who could see you`: `- {Name} ({id})` from `View.watchers`, sorted by id, with rank `NEARBY`. Omit it when empty. This is SOC-011 AC2.
- `Your promises`. One line per open promise the villager made or received:
  - `- you promised {Name} {qty item, …} by {when}; delivered {…}`;
  - `- {Name} promised you {…} by {when}; delivered {…}`.

  `when` is the relative "today, hour h", "tomorrow, hour h" or "in N days, hour h". The section has rank `ALWAYS` and is omitted when empty.
- In the actions list:
  - `talk <villager>: walk up to them and talk`. Its targets are awake LLM-minded adults within `perception_radius`, and it is unavailable after `dialogues_per_day` dialogues today.
  - `give <villager> <item> [qty]: hand items over`, with the villagers in perception as targets.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-001` AC1, `REQ-SOC-011` AC2, `REQ-SOC-002` AC1, `REQ-AGT-010` AC3).
  - `test_dialogue_prompt_shows_partner_memories_transcript_and_table`, with exact lines.
  - `test_dialogue_prompt_trims_teachables_then_memories_then_oldest_lines`.
  - `test_plan_prompt_shows_who_could_see_you_and_promises`.
  - `test_talk_and_give_are_in_the_catalog_with_valid_targets`.
  - `test_plan_v4_is_the_default_and_v3_still_loads`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Re-pin golden with `PERICLES_UPDATE_GOLDEN=1 uv run pytest tests/golden -q`, then run it twice with the variable unset. Expected: it passes twice with the same digest.
- [ ] **Step 5: Commit** `feat(agents): dialogue prompt; plan.v4 shows watchers, promises, talk and give`.

### Task 7: Running dialogues

**Files:**
- Modify:
  - `src/pericles/agents/dialogue.py`: the `Dialogues` class;
  - `src/pericles/agents/executor.py`: `_talk` and `_give`;
  - `src/pericles/agents/plan.py`: `talk` and `give` in `Action`, `USAGE` and `catalog_for`;
  - `src/pericles/agents/planmind.py`: the `dialogue` trigger and the daily count in `Record`;
  - `src/pericles/agents/controller.py`: the tick flow.
- Test: `tests/pericles/test_dialogues.py`.

**Interfaces.** Produces:
- `Dialogues(complete_all, config: AgentConfig, seed: int, social: Social, embed: Embed | None)`.
- `Dialogues.run(view, requests: Sequence[tuple[str, str]]) -> list[Converse]`. Each request is `(initiator, partner)`.
- `Dialogues.take_events() -> list[tuple[str, dict]]`.
- `DIALOGUE_KIND = "dialogue"`.
- The executor's `talk` step:
  - while the partner is beyond `dialogue_radius`, it moves toward the partner's current position;
  - when within reach, it returns `Outcome` kind `"talk"` with the partner id;
  - after the dialogue, it waits `turns × dialogue_turn_minutes`, then completes.
- The `give` step walks within `dialogue_radius`, then sends `Give`.

**Tick flow in `Controller.intents`:**
1. Decide every due villager as before, and collect the `talk` requests.
2. Pair the requests:
   - sort by initiator id;
   - skip a request whose initiator or partner is already paired;
   - skip a request whose partner is asleep, a child, model-less or dead.
   - Each skipped initiator's step fails with `"{Name} is busy"` or `"{Name} cannot talk now"`.
3. Call `Dialogues.run` once with every pair. In each round, every live dialogue's next speaker is in one `complete_all` call:
   - `kind="dialogue"`;
   - `model` is the speaker's model;
   - `template=config.dialogue_template`;
   - `output=Turn`;
   - the seed is `seed_for(seed, speaker, tick) + turn_index`.

   An invalid turn is retried with the error, using the existing retry template, up to `max_retries`. After that the speaker leaves.
4. Each finished dialogue with outcomes adds its `Converse` to the tick's intents, as the initiator's intent this tick.
5. Event notes are emitted in this order:
   - `dialogue_started {dialogue, initiator, partner}`;
   - `dialogue_turn {dialogue, turn, speaker, say, intent, terms, about}`, once per turn;
   - the notes from Task 5;
   - `dialogue_ended {dialogue, turns, reason, outcomes: [kind…]}`.

   This covers SOC-001 AC4.
6. The notes `help_refused` and `dialogue_declined` are also passed to `Social.observe` as `Event`s at the end of the tick, after the engine's events, so the parties remember them. Agent events are otherwise not observed.
7. The `dialogue` trigger fires the next tick for both parties when the dialogue ended with at least one outcome or note.
8. `Record.dialogues_today` counts the dialogues a villager started on the current day and resets when the day changes. It is serialised.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-001` AC1–AC4, `REQ-ECO-002` AC1, `REQ-SOC-003` AC1). All use `FakeBackend` rules keyed by villager and turn.
  - `test_a_dialogue_ending_in_a_trade_moves_the_goods`. This runs end to end through the engine.
  - `test_partner_may_decline`.
  - `test_every_turn_and_the_outcome_are_logged_as_events`.
  - `test_crossed_requests_pair_each_villager_once_in_id_order` (Review Focus 2).
  - `test_invalid_turns_are_retried_then_the_speaker_leaves` (Review Focus 3).
  - `test_talk_is_limited_per_day_and_every_turn_is_a_logged_call` (Review Focus 5).
  - `test_dialogue_rounds_batch_speakers_across_dialogues`. Two dialogues give 2 backend calls per round, not 4.
  - `test_teaching_in_dialogue_teaches_after_teach_hours`.
  - `test_dialogue_with_outcomes_fires_the_dialogue_trigger`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: everything passes, and golden is unchanged. Task 9 adds dialogue to golden.
- [ ] **Step 5: Commit** `feat(agents): villagers talk, agree, and hand the outcomes to the engine`.

### Task 8: Experiment: knowledge, starting buildings and coins

**Files:**
- Modify:
  - `src/pericles/experiment/config.py`;
  - `src/pericles/core/context.py`: `Context.build(registry, config, restricted=frozenset())`, so that `locked` also covers `restricted`;
  - `src/pericles/experiment/launch.py` or `build_world`: placing the starting buildings;
  - `experiments/llm-village.yaml`.
- Test: `tests/pericles/test_experiment_knowledge.py`.

**Interfaces.** The experiment schema gains:
- `knowledge: {restricted: [ids]}`. These are recipe or building ids that are not in the common manual, so only villagers whose `knowledge` lists them can use them (SOC-003 AC3, ECO-003 AC3). An unknown id fails with `"knowledge.restricted[i]: unknown id 'x'"`.
- `buildings: [{kind, ownership: communal|personal, owner?, complete: true}]`. These are placed on walkable tiles nearest the start centre, in list order (ECO-003 AC3, for whether a Mint exists at the start). Errors:
  - an unknown kind gives `"buildings[i].kind: unknown building 'x'"`;
  - a personal building with no owner gives `"buildings[i].owner: a personal building needs an owner"`;
  - no space gives `"buildings[i]: no free place near the start"`.
- The default is no restricted ids and no buildings, which is today's behaviour, the "full manual".

`llm-village.yaml` gains:
- `knowledge: {restricted: [mint_coins]}`;
- Ada's knowledge `[mint_coins]`;
- `buildings: [{kind: mint, ownership: communal}]`.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-003` AC3, `REQ-ECO-003` AC1–AC3).
  - `test_restricted_recipes_need_personal_knowledge`. Bram cannot craft `mint_coins`, and Ada can.
  - `test_starting_buildings_are_placed_complete_near_the_start`.
  - `test_coins_are_minted_only_from_gold_ore_at_a_mint`. This runs content-level, through the engine.
  - `test_coins_trade_like_any_item`, as a `Converse` trade with coins.
  - `test_bad_knowledge_and_building_entries_fail`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Deliberately break the placement of the starting buildings and confirm a test fails, then restore it.
- [ ] **Step 5: Commit** `feat(experiment): restricted knowledge, starting buildings, a Mint in the LLM village`.

### Task 9: Wiring, golden and resume

**Files:**
- Modify:
  - `src/pericles/experiment/launch.py`: `_controller` builds `Dialogues` with the same `Social` and `embed`, and `meta.json` `templates` gains `"dialogue"`;
  - `src/pericles/agents/scripted.py`;
  - `tests/golden/plans.yaml`: a `talk` plan for two villagers, plus `kind: dialogue` rules for an offer and an accept of a trade, and a promise;
  - `tests/golden/test_golden.py`;
  - `README.md`: one paragraph on dialogue and exchange.
- Test: `tests/pericles/test_llm_launch.py`, `tests/golden/test_golden.py`.

- [ ] **Step 1: Write the failing tests** (`REQ-SOC-001` AC4, `REQ-SOC-002` AC2, `REQ-NFR-001` AC1).
  - `test_runs_with_dialogue_log_dialogue_calls_and_meta_lists_it`.
  - `test_resume_judges_open_promises_identically` (Review Focus 4). Run with a promise due on day 2, resume from the day-1 snapshot, and assert:
    - the event-log digest equals the uninterrupted run's;
    - the `promise_kept` or `promise_broken` event is at the same tick.
  - In the golden test, assert at least one `trade_executed` and one `promise_made`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Re-pin golden, then run it twice with the variable unset.
- [ ] **Step 4: Run** `uv run pytest -q`. Deliberately pass no `Dialogues` and confirm the launch test fails, then restore it.
- [ ] **Step 5: Commit** `feat(experiment): runs wire dialogue; golden covers a trade and a promise`.

### Task 10: Live check and documentation

**Files:**
- Modify:
  - `docs/requirements/soc.md`: SOC-001, 002, 003 and 011;
  - `docs/requirements/eco.md`: ECO-002, 003 and 004;
  - `README.md`;
  - ADR-0020 Consequences.

- [ ] **Step 1: Run the live check** with Ollama up: `uv run pericles run experiments/llm-village.yaml --out runs/m3a-live`. Report:
  - calls per adult per day, from the summary line;
  - the count of `dialogue_started`, and how many ended with outcomes, by outcome kind;
  - invalid turns as a share of dialogue calls;
  - `trade_failed` and their reasons;
  - promises kept, broken or void;
  - lessons;
  - deaths.

  Record the numbers in ADR-0020 Consequences. If calls per adult per day exceed the budget, or invalid turns exceed 30%, stop and report to the user instead of tuning.
- [ ] **Step 2: Update the statuses to Implemented**, then run `PYTHONPATH=tools uv run python -m pericles_tools.traceability check`. Expected: clean.
- [ ] **Step 3: Run all gates.** That is pytest, mypy, ruff, the adr check, and `mutation_gate run --changed-since origin/main`. Delete `mutants/` first. Expected: core ≥ 80%, agents ≥ 70%, llm ≥ 70%.
- [ ] **Step 4: Commit** `docs: M3a done — dialogue, exchange, promises, teaching, coins and witnessing implemented`.
