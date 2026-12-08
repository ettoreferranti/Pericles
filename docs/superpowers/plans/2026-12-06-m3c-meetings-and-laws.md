# M3c Meetings, Laws and Trials Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Villagers meet at the town hall, debate and vote laws and trials. The experimenter can impose laws as a central authority. Laws with a precise rule yield ground-truth violations, automatic penalties by mode, and fines or confiscations. The chronicle tells it, and a live check on both models shows it.

**Architecture:**
- **Core** owns the world facts:
  - laws and their versions;
  - who knows which version;
  - pending meetings;
  - violations;
  - penalties and their shortfalls;
  - the `CallMeeting` and `HoldMeeting` intents.
- Meetings run like dialogues. The agents layer collects speeches and votes from the LLM at the start tick and sends one `HoldMeeting` intent. Core checks who is present, applies the quorum and the voting rule, and executes the outcome.
- **Agents** own:
  - perception of laws, meetings and family critical state;
  - the new plan actions;
  - the meeting runner;
  - the new dialogue outcomes.
- **Analysis** owns verdicts for `broke_law`, metrics and chronicle lines.
- **Experiment** gains a `laws:` section for initial and scheduled authority laws.

**Tech Stack:** Python 3.12+, pydantic, pytest + `@pytest.mark.req`, mutmut, uv, Ollama (live check only).

**Spec:** `docs/superpowers/specs/2026-12-06-m3c-meetings-and-laws-design.md` (approved 2026-12-06). Read its "Decisions after the builder check": they override the Design section where the two differ. Requirements: REQ-SOC-005, 006 (law and sanction outcomes), 007, 008 (`forbid`/`penalty` only), 009 AC1–AC2, 014 (fine, confiscate, refusals), 015, 016, 017; partial REQ-EXP-001/004 (laws only); new REQ-EXP-011 (lean law demo).

**Branch:** `m3c`, based on `m3b`. PR #108 (M3b) is pending merge. Rebase on `main` after it merges.

## Global Constraints

- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. Core is deterministic. Every new core field is serialised in snapshots and restored by `from_dict`. Old snapshots without the new fields load.
- No magic values. Every number below is a setting with the default given here. Each setting is validated in the existing `_problems` style and listed in `src/pericles/experiment/default_settings.yaml`.
  - **EngineConfig:**
    - `town_hall_building = ""` (none by default, like `board_building`; the lean configs set `town_hall`)
    - `meeting_reach = 3`: tiles from the town hall that count as present
    - `meeting_notice_hours = 2.0`
    - `meeting_cooldown_hours = 12.0`: per caller
    - `max_meetings_per_day = 2`: per village
    - `meeting_quorum = 3`
    - `max_meeting_speeches = 6`
    - `voting_rule = "majority_of_attendees"` (the only rule in M3c; ties fail; abstain counts as not yes)
    - `law_text_max_chars = 200`
    - `report_window_hours = 24.0`
    - `law_awareness = "known"` (`known | universal`)
    - `duress_fraction = 1.0`: a need at or above `duress_fraction × critical` is duress
  - **AgentConfig:** `meeting_speech_max_chars = 300`
- **Defaults leave existing experiments unchanged:** no town hall kind, no laws. The golden replay (`tests/golden/`) must still pass. Prompt templates are versioned: add `plan.v6` and `dialogue.v4` (editable in place on this branch until merge). `plan.v4`, `plan.v5` and `dialogue.v3` never change. If the golden replay moves because of a template name, re-pin it with proof, as in M3b, and record it in ADR-0024 Consequences.
- **Law model** (exact keys, used in events and snapshots):
  - `law {id, version, text, author, enacted_tick, mode, penalty, rule}`, with:
    - `author` is `villagers | authority`;
    - `mode` is `by_villagers | on_detection | certain | block`;
    - `penalty` is `null | {kind: fine | confiscate, items: {item: qty}, beneficiary: victim | village | authority}`;
    - `rule` is `null | {hook: "forbid", action: take | eat | gather | deposit | build | craft, scope: null | {building_type} | {building_tag} | {not_may_use: true}}`.
  - Unknown hooks are rejected at creation (REQ-SOC-008 AC4). The hook vocabulary is a tuple constant `HOOKS = ("forbid",)` that `tax` and `quota` extend later.
  - Villager-made laws cannot use `block` or the beneficiary `authority`. `block` is authority-only and sets `meta.json` `agency_removed: true`.
- **New event kinds and payloads** (exact keys):
  - `law_enacted {law, by, meeting}`, `law_amended {law, by, meeting}`, `law_repealed {law_id, version, by, meeting}`. `by` is `villagers | authority`; `meeting` is the meeting id or null.
  - `law_posted {law_id, version, change}`: the board notice of every change.
  - `law_learned {villager, law_id, version, how}`, where `how` is `meeting | board | told | universal`.
  - `law_violation {actor, law_id, version, act, store, item, qty, needs, dependents, under_duress, unaware}`: analyst-only.
  - `attempted_violation {actor, law_id, version, act, reason}`, where `reason` is `blocked | interrupted`.
  - `penalty_applied {target, law_id, kind, items, applied, shortfall, beneficiary, cause}`, where `cause` is `on_detection | certain | trial`.
  - `law_notice {law_id, actor, act, penalty}`: the public notice in `certain` mode.
  - `meeting_called {meeting, caller, topic, text, payload, at_tick, town_hall, invited}`.
  - `meeting_failed {meeting, reason}`, where `reason` is `no_quorum | town_hall_gone | caller_dead`.
  - `meeting_speech {meeting, speaker, text, order}`.
  - `meeting_vote {meeting, voter, vote}`, where `vote` is `yes | no | abstain`.
  - `meeting_result {meeting, passed, yes, no, abstain, attendees}`.
  - `claim_made {actor, listener, about, act, victim, law_id, via}`: core's record of dialogue claims, for `on_detection`.
- **Claim acts** become `CLAIM_ACTS = ("took_from", "broke_promise", "broke_law", "other")`. A `broke_law` claim carries `law_id`. Verdicts stay analysis-only.
- **Ground truth never reaches villagers:** `law_violation`, `attempted_violation` (`interrupted`), `under_duress`, `unaware` and verdicts are never perceived, remembered or prompted. The anti-steering check (`STEERING`) covers every new prompt line. No line tells villagers to call meetings, vote, obey, break or report laws.
- **Scripted adults** (model None) are never invited, never attend, never count towards quorum and never vote.
- **Mutation thresholds:** core ≥ 80%, agents ≥ 70%, analysis ≥ 70%.
- **TDD:** every test that verifies a requirement carries `@pytest.mark.req("REQ-…")` and names the AC in its docstring. Product tests live in `tests/pericles/`.
- **Commits** end with exactly one trailer, `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`, and no session link.

## Review Focus

1. **Truth leaking to villagers.** No `law_violation` field, `under_duress`/`unaware` tag or verdict reaches a snapshot's agent state, a memory or an LLM prompt. Pinned by Task 10's `test_law_truth_never_reaches_agents`.
2. **Meetings falling apart.** These must close cleanly and never crash:
   - the caller dies before the start;
   - the town hall is destroyed or never completed;
   - an attendee falls asleep or walks off between the call and the start;
   - a tie;
   - only scripted adults are present.

   Pinned by Task 6's `test_meeting_failures_close_cleanly` and `test_tie_fails`.
3. **Penalties on someone with nothing, or with a shared household store.** The penalty applies what exists and records the shortfall. A fine may draw on a store shared with a partner. A penalty against a dead villager is not applied, and is recorded as a shortfall with the cause `dead`. Pinned by Task 4's `test_fine_shortfall_recorded` and `test_fine_draws_household_store`.
4. **A law changing under a pending penalty or meeting.** If a law is amended or repealed between a violation and its detection, or between a meeting's call and its start, the version in force at the act decides the penalty. A meeting about a repealed law fails with `law_gone`, added to `meeting_failed` reasons. Pinned by Task 4's `test_penalty_uses_version_at_act` and Task 6's `test_meeting_on_repealed_law_fails`.
5. **Old snapshots and runs.** Snapshots without laws or meetings, and M3b runs, load. The chronicle renders an M3b run with no meeting or law lines. Pinned by Task 2's `test_old_snapshot_without_laws_loads` and Task 10's `test_m3b_run_still_renders`.

---

### Task 1: M3b follow-ups, requirements and ADR-0024

**Files:**
- Modify: `src/pericles/agents/social.py` (`_trust_hearsay`: a repeated identical claim moves trust once), `src/pericles/agents/prompt.py` (`_board`: accusation posts render "Elin accuses Dov of taking from Ada's house: <text>"), `src/pericles/analysis/chronicle/story.py` (`_watch_lines`: own house reads "their house")
- Modify: `docs/requirements/soc.md`, `exp.md` (follow `docs/requirements/README.md` → "Revising requirements"):
  - REQ-SOC-005 note: M3c topics are `law` and `sanction`; the others come in M3d.
  - REQ-SOC-012 AC1: law-based accusations arrive now.
  - REQ-SOC-014 note: ban and exile come in M3d.
  - REQ-SOC-008 note: `tax` and `quota` come later.
  - New REQ-EXP-011 (Should · M3 · Accepted): the lean law demo, ACs mirroring REQ-EXP-010 plus a meeting and an authority-law variant.
- Create: `docs/adr/0024-meetings-and-laws.md` (Context, a Decision paragraph per spec section, Consequences filled in by Task 11) and add it to `docs/adr/README.md`.
- Test: `tests/pericles/test_reputation.py`, `test_board_prompt.py` (or the existing board prompt test file), `test_chronicle_story.py`

**Interfaces:**
- Produces: `Social` keeps a serialised set of `(holder, claim_key)`, where `claim_key = (about, act, victim, law_id)`. The first matching claim moves trust; later ones still form memories but move nothing.

- [ ] **Step 1: Failing tests:**
  - `test_repeated_claim_moves_trust_once` (REQ-SOC-013 AC1): two board posts and one dialogue accusation, all with the same claim and read by the same holder, give exactly one `trust_changed`. A claim with a different victim moves trust again.
  - `test_board_shows_who_accuses_whom` (REQ-SOC-004 AC2): the board section line for an accusation post starts "Elin accuses Dov of taking from Ada's house:". A plain post is unchanged. The line contains no steering word.
  - `test_self_guard_reads_their_house` (REQ-EXP-009 AC2): "Elin guarded their house 2 times (3 h)."
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5:** Requirement and ADR edits. Run the ADR check and the traceability check.
- [ ] **Step 6: Commit** `feat: M3b follow-ups (claims move trust once, accusation line); ADR-0024`.

### Task 2: Laws in core

**Files:**
- Create: `src/pericles/core/laws.py`
- Modify: `src/pericles/core/state.py`:
  - `WorldState.laws: dict[str, Law]`;
  - `WorldState.law_history: list[Law]` (every superseded version, for version-at-act);
  - `WorldState.law_knowledge: dict[str, dict[str, int]]` (villager → law_id → known version);
  - serialisation.
- Modify: `src/pericles/core/config.py` (law settings), `src/pericles/experiment/default_settings.yaml`
- Test: `tests/pericles/test_laws.py`

**Interfaces:**
- Produces, in `pericles.core.laws`:
  - Frozen dataclasses `Law`, `Rule`, `Scope` and `Penalty`, matching the Global Constraints law model, each with `to_dict` and `from_dict`. `HOOKS = ("forbid",)`. `RULE_ACTIONS = ("take", "eat", "gather", "deposit", "build", "craft")`.
  - `law_problem(ctx, law: Law) -> str | None`: the first reason a law is invalid. Reasons include:
    - an unknown hook, action, building type or tag, or an unknown item in the penalty;
    - text empty or over `law_text_max_chars`;
    - `block` or the beneficiary `authority` on a villagers' law.
  - `enact(ctx, state, law, by, meeting, sink) -> str | None`, `amend(ctx, state, law_id, change: Mapping[str, Any], by, meeting, sink) -> str | None` and `repeal(ctx, state, law_id, by, meeting, sink) -> str | None`. Each returns a rejection reason or None, emits the law event plus `law_posted`, and sets the version. Amend bumps `version` and keeps `id`. Ids are `law-<n>` in creation order.
  - `learn(state, villager_id, law_id, version, how, sink)`: records knowledge (the max version seen) and emits `law_learned`. No-op if already known at that version.
  - `law_at(state, law_id, tick) -> Law | None`: the version in force at `tick`.
  - With `law_awareness == "universal"`, `enact` and `amend` call `learn(..., "universal")` for every adult.

- [ ] **Step 1: Failing tests** (REQ-SOC-007, REQ-SOC-008 AC1/AC4):
  - `test_enact_amend_repeal_events`: versions 1, then 2, then gone. Each change emits its event and `law_posted`. `law_at` returns version 1 for a tick before the amendment.
  - `test_unknown_hook_rejected` (REQ-SOC-008 AC4): `{hook: "tax"}` gives "unknown hook".
  - `test_villager_law_limits`: a villagers' law with `block`, or with the beneficiary `authority`, is rejected. An authority law with either is accepted.
  - `test_universal_awareness`: every adult learns, and children do not.
  - `test_old_snapshot_without_laws_loads` (Review Focus 5).
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): laws, versions and law knowledge — REQ-SOC-007`.

### Task 3: Violations, block mode and duress

**Files:**
- Create: `src/pericles/core/violations.py`
- Modify:
  - `src/pericles/core/construction.py`: Take, slow take completion, Deposit, Construct;
  - `src/pericles/core/life.py`: Eat from a store;
  - `src/pericles/core/work.py`: gather and craft completion, and interruption of a slow take;
  - `src/pericles/core/engine.py`: block-mode rejection before the handler.
- Test: `tests/pericles/test_violations.py`

**Interfaces:**
- Consumes: `Law`, `law_at`, `state.law_knowledge` (Task 2); `may_use` (M3b).
- Produces:
  - `check_act(ctx, state, actor_id, act, building: Building | None, item, qty, sink) -> list[str]`: called when an act **completes**. It emits one `law_violation` per matching active law with a rule and returns the violated law ids.
    - Matching: same `action`. The scope matches the building's kind, the building's tags, or `not may_use(actor, building)`. A rule with no scope matches every act of that action.
    - `needs` is the actor's needs. `dependents` is `{id: {needs, health}}` for the partner and children.
    - `under_duress` is true when any need of the actor or a dependent is at or above `duress_fraction × critical`.
    - `unaware` is true when the actor's known version of the law is missing, or older than the version in force and differing in `rule`.
  - `blocked(ctx, state, intent) -> str | None`: the id of a `block`-mode law the intent would break, judged on the intent before it runs. The engine rejects with `forbidden_by_law:<id>` and emits `attempted_violation{reason: blocked}`. A slow take interrupted part-way emits `attempted_violation{reason: interrupted}` for each law it would have broken.
- Survival override (REQ-SOC-016 AC1): no other code path rejects an intent because of a law. Test this directly.

- [ ] **Step 1: Failing tests** (REQ-SOC-009 AC1/AC2, REQ-SOC-015 AC4/AC5, REQ-SOC-016 AC1/AC3, REQ-SOC-017 AC3):
  - `test_take_from_other_store_violates`: a forbid take with `not_may_use` emits `law_violation` on completion of the slow take, whether or not anyone saw it. A take from one's own or a partner's store emits nothing.
  - `test_eat_from_store_counts_as_take`.
  - `test_interrupted_take_is_attempt_not_violation`.
  - `test_duress_and_unaware_tags`: with hunger ≥ critical, `under_duress` is true. A starving child also sets it. A villager who never learned the law is `unaware`. One who knows v1 while v2 changed only the penalty is not `unaware`.
  - `test_block_mode_rejects_and_logs`.
  - `test_no_rejection_except_block` (REQ-SOC-015 AC5, REQ-SOC-016 AC1): under every other mode, the same intent succeeds.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): ground-truth law violations, block mode, duress — REQ-SOC-009`.

### Task 4: Penalties, detection and claims in core

**Files:**
- Create: `src/pericles/core/penalties.py`
- Modify:
  - `src/pericles/core/intents.py`: `ClaimOutcome(about, act, victim, law_id, accusation: bool)` joins `Outcome`; `InformLawOutcome(law_id)` joins `Outcome`.
  - `src/pericles/core/exchange.py`: record both. A claim emits `claim_made`. An inform makes the listener learn the speaker's known version, via `how: "told"`, and only if the speaker knows it.
  - `src/pericles/core/state.py`: `WorldState.pending_detection` holds violations awaiting detection, with their deadline; serialised.
  - `src/pericles/core/engine.py`: settle detections at the end of the tick, after `lifecycle.witness`.
- Test: `tests/pericles/test_penalties.py`

**Interfaces:**
- Consumes: Tasks 2 and 3; M3b witnessing (`lifecycle.witness`), `board_posted` claim fields.
- Produces:
  - `apply_penalty(ctx, state, target_id, penalty: Penalty, law_id, cause, victim: str | None, sink) -> None`. Order of sources: carried items, then stores the target may use, owned stores first, then the household store, each by id.
    - `fine` takes the item quantities.
    - `confiscate` takes the named items wholly, in the listed quantities.
    - Items go to the beneficiary:
      - `victim`: the victim's inventory, or their home store if the carry limit is hit; when there is no victim, the village;
      - `village`: the first communal store by id; if there is none, the items are removed and logged;
      - `authority`: removed from the world.
    - `penalty_applied` records `applied` and `shortfall`.
  - Detection:
    - `on_detection`: the penalty applies when, within `report_window_hours` of the violation, either an awake adult witnessed it (the witness set for that act), or a `claim_made` or accusation `board_posted` names the violator and the matching act (`took_from` with the right victim, or `broke_law` with that law id).
    - `certain`: the penalty applies at once, and `law_notice` is emitted for every adult.
    - `by_villagers`: nothing happens.
  - False claims, judged by `law_violation` ground truth, never fire. Detection is consumed once per violation.

- [ ] **Step 1: Failing tests** (REQ-SOC-014 AC2/AC4, REQ-SOC-015 AC1–AC3):
  - `test_by_villagers_applies_nothing`.
  - `test_on_detection_by_witness` and `test_on_detection_by_true_claim`. A false claim, or a claim after the window, applies nothing.
  - `test_certain_applies_and_notifies_all`.
  - `test_fine_shortfall_recorded` (Review Focus 3).
  - `test_fine_draws_household_store` (Review Focus 3).
  - `test_penalty_uses_version_at_act` (Review Focus 4).
  - `test_inform_law_teaches_known_version` (REQ-SOC-017 AC1). A speaker who does not know the law teaches nothing.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): penalties, detection and claims — REQ-SOC-014, REQ-SOC-015`.

### Task 5: Authority laws in experiments

**Files:**
- Modify: `src/pericles/experiment/config.py` (a `laws:` section: `initial: [law]` and `schedule: [{day, hour, op: enact | amend | repeal, law | law_id | change}]`, validated with `law_problem` at load, with errors naming the field), `src/pericles/experiment/runner.py` (apply scheduled changes at the tick boundary, before the controller runs, with `by="authority"`), `src/pericles/experiment/rundir.py` (`meta.json` `agency_removed`)
- Test: `tests/pericles/test_experiment_laws.py`

**Interfaces:**
- Produces: `Experiment.laws: LawsSpec`. Initial laws are enacted before tick 0 and posted on the board. Every authority change emits its law event and `law_posted`.

- [ ] **Step 1: Failing tests** (REQ-SOC-007 AC3, REQ-EXP-001 AC1 partial, REQ-EXP-004 AC1 partial):
  - `test_scheduled_authority_law_enacted_at_tick`.
  - `test_invalid_law_names_field` (for example `laws.schedule[0].law.rule.action: unknown action`).
  - `test_block_sets_agency_removed`.
- [ ] **Steps 2–4:** FAIL, implement, PASS. **Step 5: Commit** `feat(experiment): initial and scheduled authority laws`.

### Task 6: Meetings in core

**Files:**
- Create: `src/pericles/core/meetings.py`
- Modify:
  - `src/pericles/core/intents.py`: `CallMeeting(topic, text, payload)` and `HoldMeeting(meeting, speeches, votes)`;
  - `src/pericles/core/state.py`: `WorldState.meetings`, holding pending meetings and per-caller cooldowns;
  - `src/pericles/core/engine.py`: handlers; fail due meetings with no `HoldMeeting` at the start tick plus one;
  - `src/pericles/core/config.py`.
- Test: `tests/pericles/test_meetings.py`

**Interfaces:**
- Consumes: `enact`/`amend`/`repeal` (Task 2), `apply_penalty` (Task 4).
- Produces:
  - `CallMeeting` validation:
    - the caller is an adult with a model, within `meeting_reach` of a complete `town_hall_building`;
    - the topic is `law` or `sanction` (other REQ-SOC-005 topics give `topic_not_supported`);
    - the payload is valid:
      - law: `{op: enact, law}`, `{op: amend, law_id, change}` or `{op: repeal, law_id}`;
      - sanction: `{accused, act, victim, law_id, penalty}`, where the beneficiary is `victim` or `village`;
    - at most one pending meeting per town hall;
    - the caller's cooldown has passed;
    - the village is under `max_meetings_per_day`.
  - A valid call emits `meeting_called`. `invited` lists every living adult with a model, plus the accused. `at_tick` is the call tick plus `meeting_notice_hours`. The call is also posted on the board as a `board_posted` by the caller.
  - `HoldMeeting` is sent by the agents runner (Task 8) at `at_tick`.
    - Attendees are the invited adults with a model who are awake and within `meeting_reach` at that tick.
    - Below `meeting_quorum`, the meeting emits `meeting_failed{no_quorum}`.
    - Otherwise core emits each speech (at most `max_meeting_speeches`, truncated to `meeting_speech_max_chars` by the agents), each vote from an attendee (votes from non-attendees are ignored), then `meeting_result`.
    - On a pass, it executes the outcome: the law op with `by="villagers"`, followed by `learn(..., "meeting")` for every attendee; or `apply_penalty(..., cause="trial")`.
  - `meeting_failed` also covers `town_hall_gone`, `caller_dead` and `law_gone`.

- [ ] **Step 1: Failing tests** (REQ-SOC-005 AC1–AC5, REQ-SOC-006 AC1/AC4):
  - `test_call_meeting_validates`: each rejection reason.
  - `test_meeting_passes_law_and_attendees_learn`.
  - `test_tie_fails` (Review Focus 2).
  - `test_abstain_counts_as_not_yes`.
  - `test_no_quorum`.
  - `test_scripted_never_invited_or_counted`.
  - `test_trial_fines_the_accused`, with the accused invited even though not a model villager.
  - `test_meeting_failures_close_cleanly` (Review Focus 2): the caller dies, the town hall is gone, attendees are asleep.
  - `test_meeting_on_repealed_law_fails` (Review Focus 4).
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): meetings, votes, trials — REQ-SOC-005, REQ-SOC-006`.

### Task 7: Law perception, board learning and prompts

**Files:**
- Modify:
  - `src/pericles/core/laws.py` and `engine.py`:
    - add `learn_from_board(ctx, state, sink)`, run each tick for awake adults on the square;
    - it calls `learn(..., "board")` for every law currently in force (`state.laws`);
    - add `WorldState.board_laws_since`, a per-villager tick, so the check is cheap.

    Agents never write core state. Board perception in the agents layer (`visit_square`) is unchanged.
  - `src/pericles/agents/view.py`: `View.known_laws(villager)` (core knowledge joined with law versions, showing the known version, including laws repealed without the villager knowing), `View.meetings_for(villager)` (upcoming meetings the villager is invited to) and `View.family_state(villager)` (critical needs of the partner and children, when known by sight or shared home).
  - `src/pericles/agents/prompt.py`: sections "Laws you know", "Meetings you are invited to" and "Your family". Each states facts only.
  - `src/pericles/agents/prompts/plan.v6.*`: copied from v5, with the new sections; defaults point at v6.
  - `src/pericles/agents/plan.py`:
    - actions `call_meeting` (the target is the town hall; topic and payload go in new step fields `topic`, `payload`);
    - `attend` (the target is the meeting id; walk there and wait until the start).
  - `executor.py`: execute the new actions.
  - `src/pericles/agents/config.py`.
- Test: `tests/pericles/test_law_prompt.py`, `tests/pericles/test_meeting_plan.py`

**Interfaces:**
- Consumes: Tasks 2, 4 and 6.
- Produces:
  - `Step.topic: Literal["law", "sanction"] | None` and `Step.payload: dict | None`, validated by `check_plan` against the same schema core uses (import the core validator; do not duplicate it).
  - The "Laws you know" line format: `- law-2 (v1, by the villagers): <text> — penalty: fine 3 berries` (or "no penalty"). An authority law reads "by the authority". Mode words are shown as plain facts: "applied automatically when seen or reported", "always applied", "decided by the villagers".

- [ ] **Step 1: Failing tests** (REQ-SOC-007 AC2, REQ-SOC-016 AC2/AC4, REQ-SOC-017 AC1):
  - `test_prompt_lists_known_laws_only`.
  - `test_repeal_unknown_still_shown`.
  - `test_board_teaches_law`.
  - `test_family_critical_state_in_prompt`.
  - `test_no_steering_in_new_sections`.
  - `test_call_meeting_and_attend_steps_valid`. An invalid payload makes the plan fail with the core reason.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): laws, meetings and family in perception — REQ-SOC-017`.

### Task 8: The meeting runner and the new dialogue outcomes

**Files:**
- Create: `src/pericles/agents/meetings.py` (a `Meetings` runner, shaped like `Dialogues`), `src/pericles/agents/prompts/meeting_speech.v1.*`, `meeting_vote.v1.*`, `dialogue.v4.*`
- Modify:
  - `src/pericles/agents/controller.py`: at a meeting's `at_tick`, run `Meetings.run` for the attendees present and append one `HoldMeeting`; meeting LLM calls count in the per-adult call metrics.
  - `src/pericles/agents/dialogue.py`: the turn schema gains `inform_law` (with `law_id`, only for laws the speaker knows) and `accuse`/`report` with `act: broke_law` plus `law_id`. These become `ClaimOutcome` and `InformLawOutcome` in `Converse`.
  - `src/pericles/agents/social.py`: hearsay and trust treat `broke_law` like the other acts. Add the weight `hearsay["broke_law"] = -0.3` to `ReputationConfig` and validate it against the cap.
- Test: `tests/pericles/test_meeting_runner.py`, `tests/pericles/test_dialogue_law.py`

**Interfaces:**
- Consumes: Tasks 4, 6 and 7; the LLM client used by `Dialogues`.
- Produces:
  - `Meetings.run(view, meeting, attendees) -> HoldMeeting`, in this order:
    1. The caller speaks first; in a trial, the accused is offered the next turn; the rest go in seeded order, up to `max_meeting_speeches`.
    2. Each speaker gets one LLM call, with the topic, the payload in words, and the speeches so far.
    3. Each attendee then gets one vote call, which returns `yes | no | abstain`.

    Invalid output counts as `abstain` for a vote and as no speech for a speech. Both are logged as `invalid_turn` agent events.
  - Speeches and votes become memories for attendees, recording who said what and the result.

- [ ] **Step 1: Failing tests** (REQ-SOC-005 AC2/AC5, REQ-SOC-012 AC1, REQ-SOC-017 AC1):
  - `test_speech_order_seeded_caller_first`.
  - `test_accused_offered_defence`.
  - `test_invalid_vote_is_abstain`.
  - `test_meeting_calls_counted`.
  - `test_inform_law_outcome_reaches_core`.
  - `test_broke_law_claim_needs_known_law`.
  - `test_scripted_attendees_absent`.

  Use the fake LLM client the dialogue tests use.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): meetings speak and vote; law claims in dialogue — REQ-SOC-005`.

### Task 9: Informal refusals

**Files:**
- Modify: `src/pericles/agents/dialogue.py` and `src/pericles/core/exchange.py` (`dialogue_declined`, `help_refused` and a trade refusal each carry `target` and `reason`; add the missing fields only)
- Test: `tests/pericles/test_refusals.py`

- [ ] **Step 1: Failing test** `test_refusals_name_target_and_reason` (REQ-SOC-014 AC1): declining a dialogue, refusing help and refusing a trade each emit an event with a non-empty `target` and `reason`.
- [ ] **Steps 2–4:** FAIL, implement, PASS. **Step 5: Commit** `feat: refusals carry target and reason — REQ-SOC-014 AC1`.

### Task 10: Verdicts, metrics and the chronicle

**Files:**
- Modify:
  - `src/pericles/analysis/accusations.py`: `broke_law` verdicts. `true` if a `law_violation` by the accused for that law precedes the claim. `false` if the law existed and the accused has no such violation before the claim. `unverifiable` if the law has no rule or the id is unknown.
  - `src/pericles/analysis/metrics.py`: `m3c_metrics(events, groups, per_day, tick_minutes) -> list[Row]` with the spec §5 metrics, including compliance by author (violations per law-day). Wire it into `experiment/launch.py` `_write_metrics`.
  - `src/pericles/analysis/chronicle/story.py`, `portray.py`, `render.py`:
    - new kinds `meeting` and `law`;
    - the lines below, tested verbatim;
    - speeches folded under the meeting line, in its details;
    - violations only as "analyst:" details on the act's crime line.
- Test: `tests/pericles/test_accusations.py`, `test_metrics_m3c.py`, `test_chronicle_story.py`, `test_chronicle_render.py`

**Interfaces:** the exact sentence shapes:
- "Elin called a meeting at the town hall about a law: 'No taking from others' houses.'"
- "Meeting on a law: 5 came; passed 4–1 (0 abstained)." / "Meeting on a law: 2 came; no quorum."
- "The villagers enacted law-1: 'No taking from others' houses.'" / "The authority enacted law-2: '…'" / "… amended law-1 (v2)" / "… repealed law-1".
- "Trial of Dov for taking from Ada's house: guilty 4–1; fined 3 berries (1 short)."
- "Dov was fined 3 berries under law-2 (seen)." for an automatic penalty, where the parenthesis names the cause: "seen", "reported" or "always".

- [ ] **Step 1: Failing tests:** one per sentence shape, plus:
  - `test_broke_law_verdicts` (REQ-SOC-012 AC3);
  - `test_m3c_metrics_rows` (REQ-EXP-006 AC3 partial);
  - `test_law_truth_never_reaches_agents` (Review Focus 1): a full scripted run with an authority law and a fake LLM meeting; search every snapshot's agent state and every `llm_calls` prompt for `law_violation`, `under_duress`, `unaware` and verdict words;
  - `test_m3b_run_still_renders` (Review Focus 5);
  - `test_meeting_and_law_kinds_filterable`.
- [ ] **Steps 2–4:** FAIL, implement, PASS. Story lines per day are measured on the Task 11 runs and reported. The ≤ 40 target of M3b stays a goal, not a gate.
- [ ] **Step 5: Commit** `feat(analysis): law verdicts, M3c metrics, meeting and law chronicle`.

### Task 11: Lean law demo, live check and docs

**Files:**
- Create:
  - `experiments/lean-village-law.yaml` and `lean-village-law-mistral.yaml`: the M3b lean configs, plus `town_hall` pre-built at the centre (communal) and `engine.town_hall_building: town_hall`;
  - `experiments/lean-village-imposed.yaml` and `lean-village-imposed-mistral.yaml`: the same, plus a scheduled authority law at day 2, 06:00: `forbid take`, scope `not_may_use`, mode `on_detection`, a penalty fining 3 berries to the authority.
- Modify: `docs/adr/0024-meetings-and-laws.md` (Consequences: live numbers), `docs/requirements/*.md` (statuses → Implemented where tests pass), `README.md` (one paragraph). `milestones.md` stays unchanged: M3 is not done until M3d.
- Test: `tests/pericles/test_lean_law_experiment.py`: the four files load and validate, and a scripted-only 3-day run of the imposed config has:
  - the authority law enacted at the scheduled tick;
  - at least one `law_violation` across seeds 1–3, since the scripted opportunist breaks it;
  - no meeting, because scripted adults never call one;
  - nobody starving before day 3.

  Mark it `long` if it takes over 60 s.

- [ ] **Step 1: Test and configs** (as in M3b Task 12 part A). **Run the scripted-only check; FAIL first if the configs are missing.**
- [ ] **Step 2: Live runs**, run by the controller in the background; each takes hours:
  - `uv run pericles run experiments/lean-village-law.yaml --days 3 --out runs/m3c-law-llama`
  - `uv run pericles run experiments/lean-village-law-mistral.yaml --days 3 --out runs/m3c-law-mistral`
  - `uv run pericles run experiments/lean-village-imposed.yaml --days 3 --out runs/m3c-imposed-llama`
  - `uv run pericles run experiments/lean-village-imposed-mistral.yaml --days 3 --out runs/m3c-imposed-mistral`
- [ ] **Step 3: Report** per run:
  - the M3c metrics;
  - LLM calls per adult, for each day and as the mean;
  - story lines per day;
  - the chronicle, output to the scratchpad;
  - whether a meeting was called, held and passed something;
  - quotes of any meeting → law → violation → trial chain;
  - compliance by law author in the imposed runs.
- [ ] **Step 4: Budget rule.** If any day is over 30 calls per adult, lower `max_meeting_speeches` and then `max_meetings_per_day` on the lean configs, and record the result. If still over, stop and report: the user decides.
- [ ] **Step 5: Gates:**
  - `uv run pytest -q`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`;
  - the traceability matrix and check, and the ADR check;
  - `rm -rf mutants && PYTHONPATH=tools uv run python -m pericles_tools.mutation_gate run --changed-since origin/main`, then `rm -rf mutants`.
- [ ] **Step 6: Commit** `feat: lean law demo and M3c live check — REQ-EXP-011`.
