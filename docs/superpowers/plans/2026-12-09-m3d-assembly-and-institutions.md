# M3d Assembly and Institutions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The village holds a standing assembly at the town hall with a report on the village and an agenda. Villagers can create offices, elect holders, pay them, grant them permissions, start communal projects, set goals and make contracts. The engine records every use and abuse and enforces none of the duties. A live check on both models shows whether the society acts collectively, unprompted.

**Architecture:**
- **Core** owns the institutions as world facts:
  - the village store;
  - offices and their holders, pay and terms;
  - permissions (`fine`, `confiscate`, `detain`, `release`, `spend_communal`) and detentions;
  - contracts and their periods;
  - communal goals;
  - the assembly schedule, the agenda queue, raised topics and hearings.
- The assembly is an M3c `Meeting` with an agenda. An ad-hoc meeting is a meeting with a one-item agenda. One `HoldMeeting` carries a hearing (speeches and votes) per agenda item, plus the floor topics raised. Core counts attendance once, emits the village report, and then hears and carries out each item in order.
- **Agents** own:
  - the assembly runner (the "anything to raise?" call, the report in the speech and vote prompts, per-topic hearings, speech caps);
  - perception of offices, contracts, goals, the next assembly and reports;
  - the new plan actions and their execution;
  - the contract offer in dialogue.
- **Analysis** owns the M3d metrics, abuse-of-office flags in metrics, and the chronicle lines.

**Tech Stack:** Python 3.12+, pydantic, pytest + `@pytest.mark.req`, mutmut, uv, Ollama (live check only).

**Spec:** `docs/superpowers/specs/2026-12-08-m3d-institutions-design.md` (approved 2026-12-09). Its "Decisions after the builder check" override the Design section where the two differ.
- Requirements: REQ-SOC-005 (all topics), REQ-SOC-006 AC2/AC3/AC5, REQ-SOC-017 (carry-over), REQ-SOC-018, REQ-SOC-019, REQ-SOC-020 (without `ban`), REQ-SOC-023 AC1 (deferral closed).
- New: REQ-SOC-024 (standing assembly and village report), REQ-EXP-012 (assembly demo).
- Partial: REQ-EXP-006 AC4 (abuse of office).
- Carry-overs from memory `m3c-carryover`.

**Branch:** `m3d`, from `main` (M3c merged as #110). The spec is committed as 4fb4187.

## Global Constraints

- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`, and stays deterministic.
  - Every new core field is serialised in snapshots and restored by `from_dict`.
  - Snapshots and runs from M3c, which have no new fields, load and render.
- No magic values.
  - Every number below is a setting with the default given here.
  - Settings are validated in the `_problems` style and listed in `src/pericles/experiment/default_settings.yaml` with a comment.
  - The spec's dotted names map to flat fields: `assembly.enabled` → `assembly_enabled`, and so on.
- **EngineConfig settings:**
  - `village_store_building = ""`: the kind of the village store. The village store is the first complete communal building of that kind, by id. When empty, it is the first complete communal building with storage, by id, which is M3c's rule for fines to the village.
  - `assembly_enabled = False`
  - `assembly_every_days = 2`: held on day indexes `d` with `d % every_days == every_days - 1`.
  - `assembly_hour = 19`
  - `assembly_max_topics = 3`
  - `assembly_max_speeches_total = 12`: speeches per sitting, across all topics.
  - `report_hunger_fraction = 0.5`: an adult counts as hungry when hunger ≥ fraction × critical.
  - `office_name_max_chars = 40`
  - `office_duties_max_chars = 200`
  - `proposal_text_max_chars = 200`: resolutions and goals.
  - `detain_reach = 1`: Manhattan tiles from the detention building's footprint that count as inside.
  - `max_contract_period_days = 7`
  - `max_contract_duration_days = 60`
  - `max_office_term_days = 60`
- **AgentConfig settings:**
  - `plan_template = "plan.v7"`, `dialogue_template = "dialogue.v5"`, `assembly_raise_template = "assembly_raise.v1"`.
  - `memory_importance` adds: `assembly_report: 7`, `office_seated: 7`, `office_vacated: 6`, `office_pay_short: 7`, `permission_used: 7`, `detained: 8`, `contract_made: 6`, `contract_fulfilled: 5`, `contract_breached: 7`, `contract_terminated: 6`, `penalty_applied: 7`, `trade_refused: 4`, `goal_set: 6`, `project_placed: 5`.
- **Frozen templates:**
  - `plan.v4`–`plan.v6`, `dialogue.v1`–`dialogue.v4`, `meeting_speech.v1` and `meeting_vote.v1` never change.
  - New: `plan.v7`, `dialogue.v5`, `meeting_speech.v2`, `meeting_vote.v2` (they add the report and the item) and `assembly_raise.v1`. These are editable in place on this branch until merge.
  - New versions become the defaults.
- **Defaults leave existing experiments unchanged:** assembly off, no offices, no contracts.
  - The golden replay (`tests/golden/`) must still pass. If it moves only because of a template name, re-pin it with proof, as in M3b/M3c, and record it in ADR-0025 Consequences.
- **Record shapes** (exact keys, used in events and snapshots):
  - `office {id, name, duties, seats, holders: [{villager, since_tick, term_end_tick}], pay, term_days, permissions, removal, stores, created_tick}`, where:
    - `pay` is `null | {item, qty, every_days, source}`, and `source` is `"village"` or a building id;
    - `term_days` is `null` (no term) or an int in 1..`max_office_term_days`;
    - `removal` is `"vote"` (`REMOVAL_RULES = ("vote",)`);
    - `stores` is a list of building ids;
    - `permissions` is a list of `{kind: fine}`, `{kind: confiscate}`, `{kind: detain, max_hours}` and `{kind: spend_communal, item, limit, every_days}`, with `PERMISSION_KINDS = ("fine", "confiscate", "detain", "spend_communal")`.
    - `seats` defaults to 1.
    - Ids are `office-<n>`.
  - `contract {id, parties: [a, b], gives: {a: {item: qty}, b: {item: qty}}, period_days, start_tick, end_tick, notice_days, auto_pay, delivered: {a: {...}, b: {...}}, period, made_by}`, where:
    - a party is a villager id or `"village"`, and the village is always party `b`;
    - `end_tick` is null when open-ended;
    - `notice_days` is null for at-will termination;
    - `made_by` is `"dialogue"` or a meeting id;
    - ids are `contract-<n>`.
    - A delivery to the village means a deposit into the village store, and the village's own obligations are always auto-paid.
  - `goal {id, text, meeting, tick}`, with ids `goal-<n>`.
  - `agenda item {id, proposer, topic, text, payload, raised}`. Queued items have ids `topic-<n>`; floor items get ids at the sitting.
- **New event kinds** (exact keys; analyst-only fields are marked †):
  - Offices:
    - `office_created {office, meeting}`, `office_amended {office, change, meeting}`, `office_abolished {office_id, holders, meeting}`;
    - `office_seated {office_id, villager, term_end_tick, replaces, meeting}`;
    - `office_vacated {office_id, villager, reason}`, where `reason` is `removed | term_end | resigned | died | abolished`;
    - `office_pay {office_id, holder, items, source}` and `office_pay_short {office_id, holder, owed, paid, shortfall, source}`;
    - `office_learned {villager, office_id, how}`, where `how` is `meeting | board | universal`.
  - Permissions:
    - `permission_used {holder, office_id, permission, target, reason, items, hours, to, target_had_violation†}`;
    - `detained {target, by, building, until_tick, reason}` and `released {target, by, reason}`, where the release `reason` is `time | release | died | building_gone`.
  - Contracts:
    - `contract_made {contract}`;
    - `contract_fulfilled {contract_id, party, period}`;
    - `contract_breached {contract_id, party, period, owed, delivered, shortfall}`;
    - `contract_paid {contract_id, party, items}` for each auto-payment;
    - `contract_terminated {contract_id, by, reason, early}` and `contract_ended {contract_id}`.
  - Projects and goals: `resolution_passed {meeting, item, text}`, `goal_set {goal}`, `project_placed {meeting, item, building, kind, origin}` and `project_failed {meeting, item, reason}`.
  - Assembly:
    - `topic_proposed {actor, item, topic, text, payload}` and `topic_lapsed {item, meeting, reason}`;
    - `assembly_skipped {day, reason}`;
    - `assembly_report {meeting, attendees, store, hungry, adults, losses: {count, items}, offices: [{id, name, holders}], laws: [{id, version, text, author}]}`;
    - `meeting_topic {meeting, item, proposer, topic, text, payload, raised}`.
    - `meeting_speech`, `meeting_vote` and `meeting_result` gain `item`.
    - `meeting_called` gains `assembly: bool`. An assembly's `caller` is `"village"`.
  - `intent_rejected` reasons added: `no_permission`, `not_holder`, `detained`, `hall_busy`, `topic_queued`, `out_of_reach`, `over_limit`, `unknown_office`, `unknown_contract`, `not_party`.
- **Ground truth never reaches villagers:** `target_had_violation`, `law_violation`, the duress and unaware tags, and verdicts are never perceived, remembered or prompted. The anti-steering check (`STEERING`) covers every new prompt line. No line tells villagers to propose, elect, obey, pay or punish.
- **Scripted adults** (model None) are never invited, never attend or vote, are never candidates, and never make contracts.
- **Consent:** a contract with the village must be proposed by its villager party. Only an attending adult with a model can be elected.
- **Mutation thresholds:** core ≥ 80%, agents ≥ 70%, analysis ≥ 70%. Run wide mutation gates in CI, not locally (memory `m3c-carryover`).
- **TDD:** every test that verifies a requirement carries `@pytest.mark.req("REQ-…")` and names the AC in its docstring. Product tests live in `tests/pericles/`.
- **Commits** end with exactly one trailer, `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`, and no session link.

## Review Focus

1. **An office holder dies, or the office goes away under them.** Death vacates every seat they hold (`office_vacated{died}`). Pay is never sent to a dead holder or from a missing source. Abolishing an office vacates its seats; detentions its holders made run to time. Pinned by Task 2's `test_holder_death_vacates_and_stops_pay`.
2. **No village store, a destroyed one, or a full one.**
   - Office pay from the village is all shortfall.
   - A village contract obligation is a breach with a full shortfall.
   - `spend_communal` is rejected with `no_store`.
   - Fines to the village that do not fit are removed and logged, as in M3c.
   - The report shows `store: null`.

   Pinned by Task 2's `test_no_village_store_is_shortfall` and Task 4's `test_village_breach_without_store`.
3. **An assembly that falls apart, or a topic overtaken by events.** These must close cleanly:
   - nobody comes, or fewer than the quorum;
   - the hall is gone;
   - nobody sends a `HoldMeeting`.

   A queued topic lapses with a reason when, by opening, its proposer is dead, its law or office is gone, or its candidate is dead. A floor topic beyond `max_topics` lapses. Pinned by Task 6's `test_assembly_failures_close_cleanly` and `test_queued_topic_invalidated_lapses`.
4. **Detention edge cases.**
   - The detention building is destroyed: release with `building_gone`.
   - The detainee dies: release with `died`.
   - A second detention of the same villager replaces the first and records both.
   - A detainee's needs keep rising, and they may eat what they carry or what the building stores if they may use it.

   Pinned by Task 3's `test_detention_ends_cleanly` and `test_detainee_still_hungers`.
5. **Truth leaking to villagers.** `target_had_violation` and the other analyst fields reach no snapshot agent state, memory or prompt. Pinned by Task 11's `test_institution_truth_never_reaches_agents`.

---

### Task 1: Requirements, ADR-0025 and the M3c carry-overs

**Files:**
- Modify `docs/requirements/soc.md` and `exp.md`, following `docs/requirements/README.md` → "Revising requirements":
  - REQ-SOC-005 note: M3d holds every topic.
  - REQ-SOC-014 note: `ban` and `exile` come in M3e.
  - REQ-SOC-020 AC1: `ban` moves to M3e, with a note.
  - REQ-SOC-023 AC1: the deferral closes in M3d (Task 2).
  - New REQ-SOC-024 "Standing assembly" (Must · M3 · Accepted):
    - AC1: the schedule and settings;
    - AC2: the agenda (queued and floor topics, `max_topics`, lapse events);
    - AC3: the report, heard only by attendees;
    - AC4: one attendance count per sitting, and every topic resolved within it;
    - AC5: the engine never proposes, nominates or votes.
  - New REQ-EXP-012 "Assembly demo experiment" (Should · M3 · Accepted). Its ACs mirror REQ-EXP-011, plus the stocked storehouse and the live report of institutions.
- Create `docs/adr/0025-assembly-and-institutions.md`:
  - Context;
  - a Decision paragraph per spec section, including the stocked storehouse as the user's decision;
  - Consequences, filled in by Task 12.

  Add it to `docs/adr/README.md`.
- Modify `src/pericles/core/lifecycle.py` (`come_of_age`): under `law_awareness == "universal"`, the new adult learns every law in force (`how: "universal"`).
- Modify `src/pericles/core/meetings.py` (`settle`): close a still-pending meeting at the end of its start tick, not the tick after.
  - If fewer than the quorum are present, the reason is `no_quorum`.
  - Otherwise it is the new reason `not_held`.
- Modify `src/pericles/experiment/runner.py`: the `authority` argument of `run` becomes required (no default). Update every caller.
- Modify `src/pericles/core/exchange.py` (`converse`): an outcome with a bad speaker is dropped alone with `outcome_rejected {dialogue, outcome, reason: "bad_speaker"}`; the rest of the `Converse` still applies.
- Modify `src/pericles/agents/memories.py`:
  - `penalty_applied` becomes notable for its target: "You were fined 3 berries under law-2 (1 short)." For a trial: "… by the meeting's verdict". For an office use: "… by Bram as Guard".
  - `trade_refused` becomes notable for the refused party: "Bram refused to trade with you: <reason>."
- Test files: `tests/pericles/test_carryover_m3d.py`.

- [ ] **Step 1: Failing tests:**
  - `test_new_adult_learns_laws_under_universal` (REQ-SOC-017 AC2).
  - `test_unheld_meeting_not_held` and `test_unheld_meeting_without_quorum`.
  - `test_run_requires_authority`: calling `run` without `authority` is a `TypeError`.
  - `test_bad_speaker_drops_only_that_outcome`: a gift in the same `Converse` still happens.
  - `test_fined_villager_remembers` (REQ-SOC-014 AC2): a memory with the exact text above. No `law_violation` field appears in it.
  - `test_refused_trade_remembered` (REQ-SOC-014 AC1).
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5:** Requirement and ADR edits. Run the ADR check and the traceability check. Mark REQ-SOC-017 Implemented.
- [ ] **Step 6: Commit** `feat: M3c carry-overs (universal learning at coming of age, not_held, fines remembered); ADR-0025 — REQ-SOC-017`.

### Task 2: The village store and offices in core

**Files:**
- Create `src/pericles/core/offices.py`.
- Modify `src/pericles/core/buildings.py`: add `village_store(ctx, state) -> Building | None` (the rule in Global Constraints). `penalties._deliver` uses it, with no change in behaviour when the setting is empty.
- Modify `src/pericles/core/state.py`:
  - `WorldState.offices: dict[str, Office]`;
  - `office_knowledge: dict[str, list[str]]` (villager → office ids known, sorted);
  - `next_office: int`;
  - serialisation, with old snapshots loading empty.
- Modify `src/pericles/core/intents.py`: `Resign(office: str)` (kind `resign`).
- Modify `src/pericles/core/engine.py`:
  - register `Resign`;
  - call `offices.settle(ctx, state, sink)` after `meetings.settle`;
  - in `laws.learn_from_board`, also teach the offices in force (`how: "board"`).
- Modify `src/pericles/core/lifecycle.py` (`die`): call `offices.vacate_all(state, vid, "died", sink)`.
- Modify `src/pericles/core/inspection.py`: holders of an office whose `stores` lists a building inspect it as owners do (`moved` and `inspect_store` treat them as owners). This closes the REQ-SOC-023 AC1 deferral.
- Modify `src/pericles/core/config.py` and `default_settings.yaml`.
- Test files: `tests/pericles/test_offices.py`.

**Interfaces:**
- Produces, in `pericles.core.offices`:
  - Frozen dataclasses `Office`, `Seat`, `Pay` and `Permission`, each with `to_dict` and `from_dict`, matching the record shape.
  - The constants `PERMISSION_KINDS`, `REMOVAL_RULES` and `VILLAGE = "village"`.
  - `office_problem(ctx, state, office: Office) -> str | None`. It catches:
    - an empty name or duties, or either over its cap;
    - `seats < 1`;
    - a pay item unknown, or `qty`/`every_days` < 1, or a source that is neither `village` nor an existing building with storage;
    - a term outside 1..max;
    - an unknown permission kind or bad parameters (`max_hours > 0`, `limit ≥ 1`, `every_days ≥ 1`, a known item);
    - a store that is not an existing building with storage.
  - The change functions, each returning a rejection reason or None and emitting its event:
    - `create(ctx, state, draft: Office, meeting, sink)`;
    - `amend(ctx, state, office_id, change, meeting, sink)`, with change keys `name, duties, seats, pay, term_days, permissions, stores`, refused with `seats_below_holders`;
    - `abolish(ctx, state, office_id, meeting, sink)`.
  - The seat functions:
    - `seat(ctx, state, office_id, villager, replaces, meeting, sink)`. `term_end_tick` is the seat tick plus `term_days` days, or null. Re-seating a current holder restarts their term.
    - `unseat(state, office_id, villager, reason, sink)`.
    - `vacate_all(state, villager, reason, sink)`.
  - `learn_office(state, villager, office_id, how, sink)`. It is a no-op when already known. Under `law_awareness == "universal"`, `create` teaches every adult.
  - `holds(state, villager, kind) -> list[tuple[Office, Permission]]`: the seated villager's permissions of `kind`.
  - `settle(ctx, state, sink)`:
    - Ends terms at `term_end_tick` (`office_vacated{term_end}`).
    - Pays each holder when `(tick - since_tick)` is a positive multiple of `every_days × ticks_per_day`. Pay goes from the source to the holder's inventory up to the carry limit, then to their home store. What does not fit, or is missing, stays in the source and is reported with `office_pay_short`.
    - Source stores shift owner views (`inspection.shifted`), so pay is never found later as a loss.
- `Resign` is accepted anywhere and emits `office_vacated{resigned}`. A non-holder gets `not_holder`.

- [ ] **Step 1: Failing tests** (REQ-SOC-018 AC1–AC3/AC5, REQ-SOC-023 AC1):
  - `test_office_create_amend_abolish_events`: abolish vacates the seats with `abolished`.
  - `test_office_problems`: each reason in turn.
  - `test_seat_term_and_reelection`.
  - `test_pay_each_period`.
  - `test_pay_shortfall_recorded`: the source holds 1 of the 3 owed, so 1 is paid and 2 are short.
  - `test_no_village_store_is_shortfall` (Review Focus 2).
  - `test_holder_death_vacates_and_stops_pay` (Review Focus 1).
  - `test_resign`.
  - `test_universal_awareness_teaches_offices`.
  - `test_board_teaches_offices`.
  - `test_holder_discovers_communal_loss`: the holder of an office with `stores: [storehouse id]` gets `loss_discovered` on their next use or inspection after a theft.
  - `test_old_snapshot_without_offices_loads`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): offices, pay, terms and the village store — REQ-SOC-018`.

### Task 3: Permissions and detention in core

**Files:**
- Create `src/pericles/core/permissions.py`.
- Modify `src/pericles/core/intents.py` with these intents:
  - `Fine(target, items: Bundle, reason)` and `Confiscate(target, items: Bundle, reason)`;
  - `Detain(target, building, hours: float, reason)`;
  - `Release(target, reason)`;
  - `SpendCommunal(item, qty, to, reason)`, where `to` is a villager or a construction site id.

  Their kinds are `fine`, `confiscate`, `detain`, `release` and `spend_communal`.
- Modify `src/pericles/core/state.py`:
  - `WorldState.detentions: dict[str, Detention]`;
  - `WorldState.spent: dict[str, dict[str, list[int]]]`, mapping office id → item → the spend ticks with their quantities in the current window. Store it as a list of `[tick, qty]` pairs.
  - `WorldState.violation_ticks: dict[str, list[int]]` (Interfaces below).
  - All three are serialised.
- Modify `src/pericles/core/engine.py`:
  - register the handlers;
  - reject `MoveTo` with `detained` when the detainee's target is farther than `detain_reach` from the detention building's footprint;
  - call `permissions.settle` after `offices.settle`, which ends detentions on time or when the building is gone.
- Modify `src/pericles/core/lifecycle.py` (`die`): release a dead detainee with `died`.
- Modify `src/pericles/core/penalties.py`: `apply_penalty` takes a keyword `office: str | None = None`. With an office, `cause` is `"office"` and `penalty_applied` adds `office`.
- Test files: `tests/pericles/test_permissions.py`.

**Interfaces:**
- Consumes: `holds`, `village_store` and `VILLAGE` (Task 2); `apply_penalty` (M3c).
- Produces:
  - Every use checks the permission first, with `holds(state, actor, kind)`; a missing one gives `no_permission`. The first matching seat names the office.
  - `fine` and `confiscate` apply `Penalty(kind, items, beneficiary="village")` with `cause="office"`.
  - `detain`:
    - needs the target within `intervene_reach` of the holder, otherwise `out_of_reach`;
    - needs the target within `detain_reach` of the building, which must be complete;
    - needs `hours ≤ max_hours`, otherwise `over_limit`;
    - stops the target's path and records `detained`.
  - `release` ends a detention by any holder of a `detain` permission.
  - `spend_communal`:
    - moves from the village store (`no_store` if there is none) to the recipient's inventory or the site's delivered stock;
    - the window is the last `every_days` days;
    - going over `limit` in the window gives `over_limit`.
  - `target_had_violation(state, target, tick) -> bool`: a `law_violation` by the target within `report_window_hours` before the use. Core keeps a per-villager list of recent violation ticks in `WorldState.violation_ticks`, which is pruned to the window and serialised; `violations.check_act` appends to it.
  - Each use emits `permission_used` with every key, `target_had_violation` included.

- [ ] **Step 1: Failing tests** (REQ-SOC-020 AC1–AC4, REQ-SOC-014 AC2):
  - `test_no_permission_rejected` (AC3).
  - `test_office_fine_goes_to_village_store` (AC2).
  - `test_confiscate_shortfall`.
  - `test_detain_keeps_target_in` (AC4): a `MoveTo` away is rejected with `detained`. A move within reach is allowed. Detention ends at `until_tick` with `released{time}`.
  - `test_detainee_still_hungers` (Review Focus 4).
  - `test_detention_ends_cleanly` (Review Focus 4): the building is destroyed, the target dies, or the target is detained again.
  - `test_spend_communal_limit`.
  - `test_abuse_flag`: a fine on a villager with no violation has `target_had_violation: false`. One with a violation 2 h earlier has `true`.
  - `test_permission_lost_when_unseated`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): permissions, detention and spending from the village store — REQ-SOC-020`.

### Task 4: Contracts in core

**Files:**
- Create `src/pericles/core/contracts.py`.
- Modify `src/pericles/core/intents.py`:
  - `ContractTerms(gives: Bundle, gets: Bundle, period_days: int, duration_days: int | None, notice_days: int | None, auto_pay: bool)`;
  - `ContractOutcome(proposer: str, terms: ContractTerms)`, which joins `Outcome`;
  - `TerminateContract(contract: str, reason: str)` (kind `terminate_contract`).
- Modify `src/pericles/core/exchange.py`:
  - record `ContractOutcome` with the proposer as party `a`;
  - call `contracts.credit(state, giver, receiver, items)` beside each `promises.credit`.
- Modify `src/pericles/core/construction.py` (`deposit`): call `contracts.credit_deposit(ctx, state, actor, building_id, item, qty)`.
- Modify `src/pericles/core/state.py`: `WorldState.contracts` and `next_contract`, serialised.
- Modify `src/pericles/core/engine.py`: register `TerminateContract`; call `contracts.settle` after `permissions.settle`.
- Modify `src/pericles/core/lifecycle.py` (`die`): a dead party's contracts end with `contract_terminated{reason: "died", early: true}`.
- Test files: `tests/pericles/test_contracts.py`.

**Interfaces:**
- Consumes: `village_store` and `VILLAGE` (Task 2).
- Produces:
  - `contract_problem(ctx, state, a, b, terms) -> str | None`. It catches:
    - a party that is not alive, adult and with a model (the village excepted);
    - `a == b`;
    - both bundles empty, or an unknown item, or a qty < 1;
    - `period_days` outside 1..`max_contract_period_days`;
    - `duration_days` outside 1..max, unless null;
    - `notice_days < 0`.
  - `make(ctx, state, a, b, terms, made_by, sink) -> str | None`.
  - `credit(state, giver, receiver, items)` adds to `delivered[giver]` for each open contract between the two, oldest first, never beyond what is owed this period.
  - `credit_deposit(ctx, state, actor, building_id, item, qty)` counts towards the actor's obligation to the village when the building is the village store.
  - `settle(ctx, state, sink)`, at each period end (`start_tick + k × period_days × ticks_per_day`):
    1. The village auto-pays first, from the village store.
    2. Then a villager with `auto_pay` pays what they still owe, from carried items first and then their household stores (the `penalties._sources` order).
    3. Each party then gets `contract_fulfilled` or `contract_breached`.
    4. `delivered` resets.
    5. At `end_tick`, the contract emits `contract_ended`.
  - `TerminateContract`:
    - only a villager party may terminate (`not_party`);
    - at will, it ends now;
    - with notice, `end_tick` becomes now plus the notice, unless it is already sooner;
    - `early` is true when the contract had an `end_tick` later than the effective end, or was open-ended.

- [ ] **Step 1: Failing tests** (REQ-SOC-019 AC1–AC4):
  - `test_contract_made_in_dialogue` (AC2).
  - `test_fulfilled_by_gifts` (AC3).
  - `test_breached_with_shortfall` (AC3).
  - `test_no_transfer_without_auto_pay` (AC3).
  - `test_auto_pay_moves_items`.
  - `test_deposit_counts_towards_village`.
  - `test_village_breach_without_store` (Review Focus 2).
  - `test_terminate_at_will_and_with_notice` (AC4).
  - `test_party_death_ends_contract`.
  - `test_scripted_cannot_contract`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): contracts, periods and auto-pay — REQ-SOC-019`.

### Task 5: Every meeting topic and its outcome

**Files:**
- Modify `src/pericles/core/meetings.py`:
  - set `SUPPORTED_TOPICS = TOPICS`;
  - extend `payload_problem`;
  - add the agenda model (below), with `Meeting` built from `agenda`;
  - extend `_carry_out` per topic.
- Modify `src/pericles/core/construction.py`: factor out `place_site(ctx, state, kind, origin, ownership, actor, sink) -> str | None` from `place_building`, and add `free_origin_near(ctx, state, kind, center: Coord) -> Coord | None`. The search spirals by Manhattan ring, then by `(y, x)`, and takes the first origin with no `site_problem`.
- Modify `src/pericles/core/state.py`: `WorldState.goals` and `next_goal`.
- Modify `src/pericles/core/intents.py`: `HoldMeeting` gains `hearings: tuple[Hearing, ...] = ()` and `raised: tuple[Raised, ...] = ()`, where:
  - `Hearing(item, speeches, votes)`;
  - `Raised(proposer, topic, text, payload)`, used in Task 6.
- Test files: `tests/pericles/test_meeting_topics.py`.

**Interfaces:**
- Consumes: Tasks 2 and 4.
- Produces:
  - `AgendaItem` (dataclass, to/from dict). A `Meeting` holds `agenda: list[AgendaItem]` and `assembly: bool`. Old snapshots, which have `topic`/`text`/`payload`, load as a one-item agenda with id `<meeting>/1`. `Meeting.topic`, `.text` and `.payload` stay as read-only properties of the first item, for the M3c callers.
  - The payloads (exact keys) and what each topic does on a pass:
    - `proposal`: `{}`, with the text as the resolution. Emits `resolution_passed`.
    - `office`:
      - create: `{op: create, office: {name, duties, seats?, pay?, term_days?, permissions?, stores?}}`;
      - amend: `{op: amend, office_id, change}`;
      - abolish: `{op: abolish, office_id}`.

      On a pass, the attendees learn the office (`how: "meeting"`), and a board post by `village` says what changed.
    - `election`:
      - assign: `{office_id, assign, replaces}`;
      - remove: `{office_id, remove}`.

      Assign is refused at proposal when the office is full and `replaces` is not a holder, or when the candidate is scripted or not an adult. At the sitting, the candidate must be an attendee; if not, the item emits `meeting_result` and then `topic_lapsed{reason: "candidate_absent"}`, and nothing is seated. On a pass, the holder is seated or unseated (`removed`), with a board post.
    - `project`: `{build: kind}` or `{goal: text}`.
      - A build is checked as known and available to the proposer at proposal. On a pass, `place_site` puts a communal site at `free_origin_near` the hall, with `project_placed`; with no free site, `project_failed{reason: "no_site"}`.
      - A goal emits `goal_set` and is added to `WorldState.goals`, with a board post. Goals are visible to all (REQ-SOC-006 AC3).
    - `contract`: `{party, party_gives, village_gives, period_days, duration_days, notice_days, auto_pay}`.
      - The proposer must be `party` (consent).
      - On a pass, `contracts.make(party, VILLAGE, ...)`, with a board post.
    - `law` and `sanction`: as M3c.
  - `CallMeeting` accepts every topic. A call whose `at_tick` equals the next assembly tick at the same hall is refused with `hall_busy`; the next assembly tick comes from `assembly.next_tick` in Task 6, so here it is a stub that returns None until Task 6.
  - Each passed item's outcome is carried out in agenda order, on the state left by the items before it.

- [ ] **Step 1: Failing tests** (REQ-SOC-005 AC1, REQ-SOC-006 AC2/AC3/AC5):
  - `test_every_topic_accepted`.
  - `test_payload_problems_per_topic`, with one invalid payload per topic and its reason.
  - `test_office_meeting_creates_and_attendees_learn` (AC2).
  - `test_election_seats_and_replaces` (AC2).
  - `test_election_full_office_needs_replaces`.
  - `test_absent_candidate_lapses`.
  - `test_project_places_communal_site` (AC3) and `test_project_goal_visible_to_all` (AC3).
  - `test_contract_with_village_needs_party_as_proposer` (AC5).
  - `test_old_meeting_snapshot_loads_as_agenda`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): every meeting topic and its outcome — REQ-SOC-005, REQ-SOC-006`.

### Task 6: The standing assembly in core

**Files:**
- Create `src/pericles/core/assembly.py`.
- Modify `src/pericles/core/meetings.py`:
  - `Meetings` gains `queue: list[AgendaItem]`, `next_topic: int` and `losses_since: {count, items}`, all serialised;
  - `hold` handles the agenda (below);
  - `settle` treats assemblies like any meeting.
- Modify `src/pericles/core/inspection.py`: each `loss_discovered` adds to `losses_since`.
- Modify `src/pericles/core/intents.py`: `ProposeTopic(topic, text, payload)` (kind `propose_topic`).
- Modify `src/pericles/core/engine.py`: call `assembly.schedule(ctx, state, sink)` before `meetings.settle`.
- Test files: `tests/pericles/test_assembly.py`.

**Interfaces:**
- Consumes: Task 5.
- Produces:
  - `assembly.next_tick(ctx, state) -> int | None` gives the start tick of the next assembly. `assembly.schedule` calls the assembly `meeting_notice_hours` before that tick, if enabled and a complete town hall exists:
    - the meeting is `assembly: True`, with caller `village` and every living model adult invited;
    - it emits `meeting_called` and a board post by `village`;
    - with no hall, it emits `assembly_skipped{reason: "no_town_hall"}` once.
  - `ProposeTopic`:
    - valid anywhere for an adult with a model;
    - its payload is checked with `payload_problem`, and a failure is rejected as `bad_payload:<reason>`;
    - an actor with a queued topic gets `topic_queued`;
    - it emits `topic_proposed` with an item id `topic-<n>`.
  - `hold` on an assembly:
    1. Attendance is counted once (`present_at`), and the quorum is checked. Assemblies skip `caller_dead`.
    2. The queue is drained into the agenda. A queued item that is now invalid lapses (`topic_lapsed{reason: "invalid_payload:<r>"}` or `proposer_dead`).
    3. `raised` items are appended, as `raised: true` items with ids `<meeting>/<n>`. Only an attendee without a queued item may raise one, and the payload must be valid. Items beyond `assembly_max_topics` lapse (`max_topics`).
    4. `assembly_report` is emitted: village store contents, or null; hungry adults out of all adults; `losses_since`, which then resets; offices with their holders; laws in force.
    5. For each item, in order: `meeting_topic`, then that item's speeches (capped per item at `max_meeting_speeches` and per sitting at `assembly_max_speeches_total`), its votes, `meeting_result{item}`, and the outcome on a pass.

    The `HoldMeeting` sender must be an attendee; the controller picks the first attendee by id.
  - The assembly is outside cooldowns and `max_meetings_per_day`. `hall_busy` from Task 5 now uses `next_tick`.

- [ ] **Step 1: Failing tests** (REQ-SOC-024 AC1–AC5):
  - `test_assembly_called_on_schedule` (AC1): with `every_days=2`, it is called on day indexes 1 and 3, at the notice before 19:00.
  - `test_propose_topic_queues_once` (AC2).
  - `test_agenda_order_and_max_topics` (AC2): queued first, then raised, with lapses beyond 3.
  - `test_report_heard_by_attendees_only` (AC3): the report's fields are exact on a fixture.
  - `test_one_attendance_count_per_sitting` (AC4).
  - `test_speech_cap_per_sitting`.
  - `test_assembly_failures_close_cleanly` (Review Focus 3).
  - `test_queued_topic_invalidated_lapses` (Review Focus 3).
  - `test_hall_busy`.
  - `test_assembly_off_by_default`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(core): standing assembly with agenda and village report — REQ-SOC-024`.

### Task 7: The assembly runner in the agents layer

**Files:**
- Modify `src/pericles/agents/meetings.py`:
  - `Meetings.run` handles agendas;
  - add `raise_topics`;
  - `proposal()` covers every topic in plain words.
- Create the prompt templates:
  - `meeting_speech.v2.*` and `meeting_vote.v2.*`, which add the report section and the item;
  - `assembly_raise.v1.*`.
- Modify `src/pericles/agents/controller.py` (`_hold_meetings`): assemblies send their `HoldMeeting` from the first attendee by id.
- Modify `src/pericles/agents/memories.py`: `assembly_report` becomes a memory for each attendee, and `meeting_topic`/`meeting_result` gain the item text. Speech and vote memories are unchanged.
- Modify `src/pericles/agents/config.py`: the template settings.
- Test files: `tests/pericles/test_assembly_runner.py`.

**Interfaces:**
- Consumes: Tasks 5 and 6; `Complete`, `seed_for` and the fake LLM client used by `test_meeting_runner.py`.
- Produces:
  - `Meetings.run(view, meeting, attendees) -> HoldMeeting`. For an assembly:
    1. The report is composed from `view.state`, with the same numbers core will emit; `assembly.report(ctx, state)` is a pure function core uses too.
    2. The raise calls go, in seeded order, only to attendees with no queued item, while topic slots remain. Each call returns `{"raise": false}` or `{"raise": true, "topic", "text", "payload"}`. A payload failing `payload_problem` counts as no raise and is logged as `invalid_turn`.
    3. Each item gets speeches (the proposer first, or the accused next in a sanction) and votes, within both speech caps. Each item's speech and vote prompts show the report and the earlier items' results.
  - The raise schema is a pydantic model `Raise`. The prompt lists the topic kinds and payload shapes as facts, with no advice.
  - Meeting LLM calls count in the per-adult call metrics, as in M3c.

- [ ] **Step 1: Failing tests** (REQ-SOC-024 AC2/AC3, REQ-SOC-005 AC2):
  - `test_raise_asked_only_without_queued_topic`.
  - `test_raise_stops_when_slots_full`.
  - `test_invalid_raise_logged`.
  - `test_report_in_speech_and_vote_prompts`.
  - `test_report_memory_for_attendees_only`.
  - `test_hearings_per_item`.
  - `test_no_steering_in_assembly_prompts`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): the assembly speaks, raises topics and votes per item — REQ-SOC-024`.

### Task 8: Perception of institutions and plan.v7

**Files:**
- Modify `src/pericles/agents/view.py` with these accessors:
  - `known_offices(villager) -> list[Office]`, by id;
  - `own_seats(villager) -> list[tuple[Office, Seat]]`;
  - `contracts_of(villager) -> list[Contract]`;
  - `goals() -> list[Goal]`;
  - `next_assembly() -> int | None`;
  - `queued_topic(villager) -> AgendaItem | None`;
  - `last_report(villager) -> MemoryItem | None`, the newest `assembly_report` memory.
- Modify `src/pericles/agents/prompt.py`. Add the sections below; each states facts only and is shown only when non-empty, except the assembly line:
  - "Village assembly";
  - "Offices you know";
  - "Your office";
  - "Your contracts";
  - "Village goals";
  - "Last assembly report".
- Create `src/pericles/agents/prompts/plan.v7.*`, copied from v6. The system text lists the new actions and the payload shapes of every topic.
- Modify `src/pericles/agents/config.py`: `plan_template = "plan.v7"`.
- Test files: `tests/pericles/test_institution_prompt.py`.

**Interfaces:** the exact line shapes:
- "Next assembly: today 19:00 at the town hall. Your topic: office — 'A guard for the storehouse.'" When none is queued: "Next assembly: tomorrow 19:00 at the town hall."
- "- office-1 Guard (held by Bram until day 6; 1 seat): Watch the storehouse at night."
- "You hold office-1 Guard until day 6. Duties: Watch the storehouse at night. You may: fine, confiscate, detain up to 8 h, spend up to 6 berries every 2 days from the village store. Pay: 2 berries every day from the village store."
- "- contract-1 with Ada: you give 2 berries, Ada gives 1 wood, every 2 days until day 9; this period you gave 1 of 2, Ada gave 1 of 1."
- "- goal-1 (day 2): Build a storehouse before winter."
- "Last assembly report (day 2): the village store holds 40 berries; 3 of 8 adults hungry; 2 losses reported (5 berries); offices: Guard (Bram); laws: law-1."

- [ ] **Step 1: Failing tests** (REQ-SOC-018 AC4, REQ-SOC-006 AC3, REQ-SOC-024 AC1):
  - one test per line shape above, each asserting the exact line;
  - `test_offices_shown_only_when_known`;
  - `test_goals_shown_to_every_adult`;
  - `test_v6_prompt_unchanged`, which byte-compares against a fixture rendered from main;
  - `test_no_steering_in_institution_sections`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): offices, contracts, goals and the assembly in perception; plan.v7 — REQ-SOC-018`.

### Task 9: The new plan actions and their execution

**Files:**
- Modify `src/pericles/agents/plan.py`:
  - add the actions `propose_topic`, `fine`, `confiscate`, `detain`, `release`, `spend_communal`, `resign` and `terminate_contract`;
  - `Step.topic` becomes the `Literal` of all seven `TOPICS`;
  - add the new `Step` fields `office: str | None`, `contract: str | None`, `hours: float | None` and `place: str | None`;
  - add `INSTITUTIONS_FROM = 7`: the new actions and topics are offered and accepted only from plan.v7 on. Under v6, a topic outside law/sanction fails with the v6 message.
  - The permission actions are offered only to a holder of the matching permission, through `Catalog.unavailable`, with the reason "you hold no office that allows it".
- Modify `src/pericles/agents/executor.py`:
  - `propose_topic` and `resign` → their intents, at once;
  - `fine` and `confiscate` (target, item, qty, text as the reason) → their intents;
  - `detain` (target, place, hours, text) → follow the target until within `intervene_reach`, then `Detain`;
  - `release` (target);
  - `spend_communal` (item, qty, target as the recipient villager or site, text);
  - `terminate_contract` (contract, text).
- Modify `src/pericles/agents/rules.py` and `scripted.py`: scripted minds never use any of these.
- Test files: `tests/pericles/test_institution_plan.py`.

**Interfaces:**
- Consumes: Tasks 2–6 and 8; `payload_problem` through `Catalog.payload_check`.
- Produces: `step_payload` includes the new fields only when they are set, so v6 step events and snapshots are unchanged.

- [ ] **Step 1: Failing tests** (REQ-SOC-020 AC2/AC3, REQ-SOC-024 AC2, REQ-SOC-018 AC5):
  - `test_propose_topic_step_valid_and_executes`.
  - `test_permission_actions_only_for_holders`.
  - `test_detain_walks_then_detains`.
  - `test_v6_rejects_new_topics`.
  - `test_step_payload_unchanged_for_v6`.
  - `test_scripted_never_uses_institutions`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): plan actions for topics, permissions and contracts — REQ-SOC-020`.

### Task 10: The contract offer in dialogue

**Files:**
- Create `src/pericles/agents/prompts/dialogue.v5.*`, copied from v4. It adds the `contract` intent and its terms as facts.
- Modify `src/pericles/agents/dialogue.py`:
  - `Intent` gains `contract`;
  - `Terms` gains `every_days`, `for_days`, `notice_days` and `auto_pay`, used only with `contract`;
  - an accepted contract proposal becomes `ContractOutcome`;
  - `check_turn` applies `contract_problem` (core);
  - contracts are offered only from dialogue.v5 on (`CONTRACTS_FROM = 5`).
- Modify `src/pericles/agents/memories.py`: the contract events become memories for both parties, for example "You agreed with Ada: you give 2 berries, Ada gives 1 wood, every 2 days for 10 days."
- Modify `src/pericles/agents/config.py`: `dialogue_template = "dialogue.v5"`.
- Test files: `tests/pericles/test_dialogue_contract.py`.

- [ ] **Step 1: Failing tests** (REQ-SOC-019 AC2):
  - `test_contract_offer_accepted_reaches_core`.
  - `test_invalid_contract_terms_rejected` (period 0, an unknown item).
  - `test_v4_has_no_contract`.
  - `test_contract_memories_both_parties`.

  Use the fake LLM client the dialogue tests use.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat(agents): contracts made in dialogue; dialogue.v5 — REQ-SOC-019`.

### Task 11: Metrics, the chronicle and the M3c chronicle gaps

**Files:**
- Modify `src/pericles/analysis/metrics.py`:
  - add `m3d_metrics(events, groups, *, per_day, tick_minutes) -> list[Row]`, with rows `m3d.<group>.<metric>` for every spec §7 metric:
    - assemblies held and failed, and mean attendance;
    - topics proposed, raised and passed, by type;
    - offices created and abolished, seats filled, mean tenure in days, pay shortfalls;
    - permission uses, split by `target_had_violation`, with those on targets without a violation counting as abuse;
    - violations by holders;
    - contracts made, fulfilled, breached and terminated;
    - projects placed and completed;
    - goals set;
    - the theft rate (takes from stores one may not use per adult-day) before and after the first `office_created`.
  - Wire it into `experiment/launch.py` `_write_metrics`.
  - The M3c carry-over: `_detected` counts only detections within `report_window_hours` that name the take's own victims.
- Modify `src/pericles/analysis/chronicle/story.py`, `portray.py` and `render.py`:
  - add the kinds `assembly`, `office` and `contract`;
  - fold the report and the topics under the assembly line;
  - add permission uses as story lines, with `target_had_violation` only in an "analyst:" detail;
  - M3c gaps:
    - `law_forgotten` joins `IGNORED_KINDS`;
    - `authority_change_skipped` is narrated;
    - a violation with no crime line, and `attempted_violation`, become "analyst:" lines.

  Every new event kind is classified in exactly one kind set, and the completeness test that exists for M3c covers it.
- Test files: `tests/pericles/test_metrics_m3d.py`, `test_chronicle_story.py` and `test_chronicle_render.py`.

**Interfaces:** the exact sentence shapes:
- "Assembly at the town hall: 6 came; 3 topics (1 raised from the floor)."
- "Assembly at the town hall: 2 came; no quorum."
- Report detail: "Report: store 40 berries; 3 of 8 adults hungry; 2 losses (5 berries)."
- "The assembly created office-1 Guard (1 seat; pay 2 berries a day)." and "The assembly abolished office-1 Guard."
- "Bram was elected Guard (office-1), replacing nobody." and "Bram left office-1 Guard (term ended)."
- "Bram, as Guard, fined Dov 3 berries: 'took from the storehouse'." with the detail "analyst: Dov had no violation in the window".
- "Bram, as Guard, detained Dov in the town hall for 6 h."
- "Ada and Cora made contract-1: Ada gives 2 berries, Cora gives 1 wood, every 2 days."
- "Contract-1: Ada kept it; Cora broke it (1 wood short)."
- "The assembly set a goal: 'Build a storehouse before winter.'" and "The assembly placed a communal storehouse site."
- "Scheduled authority change skipped: amend law-3 (law gone)."

- [ ] **Step 1: Failing tests:** one per sentence shape, plus:
  - `test_m3d_metrics_rows` (REQ-EXP-006 AC4 partial);
  - `test_detected_respects_window_and_victims`;
  - `test_new_kinds_filterable`;
  - `test_m3c_run_still_renders`;
  - `test_institution_truth_never_reaches_agents` (Review Focus 5). Run a full scripted run with the assembly on, an office created by `offices.create` at setup with a scripted holder, and fake-LLM meetings. Search every snapshot's agent state and every `llm_calls` prompt for `target_had_violation`, `law_violation`, `under_duress`, `unaware` and the verdict words.
- [ ] **Steps 2–4:** FAIL, implement, PASS. Measure story lines per day on the Task 12 runs and report them.
- [ ] **Step 5: Commit** `feat(analysis): M3d metrics, assembly, office and contract chronicle`.

### Task 12: Assembly demo, live check and docs

**Files:**
- Create `experiments/lean-village-assembly.yaml` and `lean-village-assembly-mistral.yaml`. Each is the M3c lean law config (`lean-village-law*.yaml`) plus:
  - `assembly_enabled: true` and `assembly_every_days: 1`, so a 3-day run has three sittings;
  - `village_store_building: storehouse`;
  - a complete communal `storehouse` stocked with `berries: 52`, which is 8 adults × hunger 4.0/h × 24 h ÷ 15 nutrition, rounded up: about one village-day;
  - a comment saying this departs from the M3c baseline on purpose (spec, "The communal store"), and that the opportunist stays idle while the store holds food.
- Modify:
  - `docs/adr/0025-assembly-and-institutions.md` Consequences: the live numbers, and the golden re-pin if any;
  - `docs/requirements/*.md`: statuses become Implemented where tests pass, including REQ-SOC-005, 006, 018, 019, 020, 024 and REQ-EXP-012; REQ-SOC-014 stays Accepted until M3e;
  - `README.md`: one paragraph.

  `milestones.md` stays unchanged: M3 is done after M3e.
- Test files: `tests/pericles/test_lean_assembly_experiment.py`. Both files must load and validate. A scripted-only 3-day run must have:
  - three `meeting_called` events with `assembly: true`;
  - each assembly failing with `no_quorum`, since scripted adults never attend;
  - nobody starving before day 3;
  - the storehouse holding 52 berries at tick 0.

  Mark it `long` if it takes over 60 s.

- [ ] **Step 1: Test and configs.** Run the scripted-only check, FAIL first while the configs are missing.
- [ ] **Step 2: Live runs.** The controller runs these in the background, one at a time; each takes hours:
  - `uv run pericles run experiments/lean-village-assembly.yaml --days 3 --out runs/m3d-assembly-llama`
  - `uv run pericles run experiments/lean-village-assembly-mistral.yaml --days 3 --out runs/m3d-assembly-mistral`
- [ ] **Step 3: Report** per run:
  - the M3d metrics;
  - each assembly with its attendance, report and topics;
  - every institution that arose, quoting its chain from proposal to effect;
  - permission uses with the abuse split;
  - pay shortfalls;
  - LLM calls per adult, for each day and as the three-day mean (budget 40);
  - story lines per day;
  - the chronicle, rendered to the scratchpad.

  It must state plainly whether the society did anything collectively and unprompted. A run where nothing arises is a valid result, reported as such. Theft counts are not compared with M3c.
- [ ] **Step 4: Budget rule.** If the three-day mean is over 40, lower these on the demo configs, in this order, and record the result:
  1. `assembly_max_speeches_total`;
  2. `assembly_max_topics`;
  3. `assembly_every_days` to 2.

  If it is still over, stop and report: the user decides.
- [ ] **Step 5: Gates:**
  - `uv run pytest -q`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`;
  - the traceability matrix and check, and the ADR check;
  - mutation: run `--changed-since origin/main` per module, one module at a time and only if the machine stays responsive. Otherwise leave it to the CI mutation shards and say so.
- [ ] **Step 6: Commit** `feat: lean assembly demo and M3d live check — REQ-EXP-012`.
