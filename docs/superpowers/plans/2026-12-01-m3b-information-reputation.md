# M3b Information and Reputation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Villagers learn about each other (witnessing, hearsay, the board, discovered losses) and act on it (trust, guarding, stepping in). A lean demo village makes theft, discovery and gossip actually happen, and the chronicle tells it.

**Architecture:**
- **Core** owns the world facts:
  - who may use a store;
  - slow takes from stores one may not use;
  - `store_seen` and `loss_discovered`;
  - the villager `watch` field;
  - the `Intervene` and `Post` intents.
- **Agents** own the rest:
  - perception and the new plan actions;
  - hearsay memories with source chains;
  - trust changes from witnessed acts and hearsay;
  - the scripted opportunist.
- **Analysis** owns accusation verdicts, metrics and chronicle lines.

**Execution:** subagent-driven (user decision, 2026-12-01). Not started yet: paused for the weekly usage limit.

**Tech Stack:** Python 3.12+, pydantic, pytest + `@pytest.mark.req`, mutmut, uv, Ollama (live check only).

**Spec:** `docs/superpowers/specs/2026-12-01-m3b-information-reputation-design.md` (approved). Requirements: REQ-SOC-004, 012, 013, 021, 022, 023; changes to REQ-AGT-008, SOC-011, SOC-012, SOC-021, SOC-023; new REQ-EXP-010.

## Global Constraints

- `pericles.core` never imports `agents`, `llm`, `experiment`, `server` or `analysis`. Core is deterministic: no wall clock and no unseeded randomness. Every new core field is serialised in snapshots and restored by `from_dict`.
- No magic values. Every number below is a setting with the default given here. Engine settings go in `EngineConfig` (`src/pericles/core/config.py`); agent settings go in `AgentConfig` (`src/pericles/agents/config.py`). Each setting is validated in the existing `_problems` style.
  - **EngineConfig:**
    - `take_unowned_minutes = 10`
    - `square_radius = 4`
    - `board_post_max_chars = 200`
    - `intervene_reach = 2`
    - `keep_watch_fatigue_factor = 0.5`
  - **AgentConfig:**
    - `house_ownership = "communal"` (`communal | personal`)
    - `store_sight_radius = 8`
    - `watch_radius = 12` (must exceed `witness_radius`)
    - `watch_minutes = 120`
    - `patrol_radius = 4`
    - `board_visible_posts = 5`
    - `board_recall_days = 2`
    - `hearsay_chain_max = 4`
  - **`AgentConfig.reputation`** (a `ReputationConfig`):
    - `witnessed = {"take_unowned": -0.2, "intervened": 0.1, "gift": 0.1}`
    - `victim_factor = 1.5`
    - `hearsay = {"took_from": -0.3, "broke_promise": -0.2, "other": 0.0}`
  - **`AgentConfig.scripted`** (a `ScriptedConfig`):
    - `opportunist = False`
    - `opportunist_take_qty = 3`
- **Defaults leave existing experiments unchanged:** communal houses and the opportunist off. The golden replay (`tests/golden/`) must still pass. If it moves, re-pin it and record why in ADR-0023 Consequences.
- **Claim acts:** `CLAIM_ACTS = ("took_from", "broke_promise", "other")`. Verdicts are `"true" | "false" | "unverifiable"`. They are computed only in `pericles.analysis`, and never written to world or agent state or into any prompt.
- **No prompt text nudges** villagers to steal, suspect, guard or report (spec anti-goal). Prompt changes add facts and actions only. The existing `STEERING` check applies.
- **New event kinds and payloads** (exact keys):
  - `take_started {actor, store, item, qty, owners}`
  - `take_unowned {actor, store, item, qty, owners}` (unchanged, now fires on completion of the slow take)
  - `loss_discovered {owner, store, items, since_tick, until_tick}`
  - `watch_started {actor, mode, target}`
  - `watch_ended {actor, mode, target, reason}`
  - `intervened {actor, target, work, ident, store}`
  - `board_posted {actor, post_id, text, accusation, about, act, victim}`
  - `accused {actor, listener, about, act, victim, via}` (`via` is `"dialogue"` or `"board"`)
  - `reported` gains `act`, `victim` and `chain`
- **Mutation thresholds:** core ≥ 80%, agents ≥ 70%, analysis ≥ 70%.
- **TDD:** every test that verifies a requirement carries `@pytest.mark.req("REQ-…")` and names the AC in its docstring. Product tests live in `tests/pericles/`.
- **Commits** end with exactly one trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Truth leaking to villagers.** A thief nobody saw must never be named in the owner's loss memory, prompt or opinions, and verdicts must never reach a prompt. Pinned by Task 3's `test_loss_memory_names_no_culprit` and Task 10's `test_verdicts_never_reach_agent_state`.
2. **A take interrupted half-way.** Intervening, the actor's own new intent, sleep or death must give no items and no `take_unowned`. The store must be unchanged and the owners' `store_seen` must not record a loss. Pinned by Task 2's `test_interrupted_slow_take_moves_nothing` and Task 5's `test_intervention_stops_the_take`.
3. **Households and couples changing.** A partner using the household store is never a loss and never a theft. After a split or death, the ex-partner using it is. Pinned by Task 1's `test_partner_may_use_household_store` and Task 3's `test_partner_takes_are_explained`.
4. **Hearsay loops and odd claims.** A chain that comes back to the listener, a claim about the speaker, a victim who is dead, and a source with trust −1 must not crash. They must not create runaway trust moves or chains longer than `hearsay_chain_max`. Pinned by Task 7's `test_chain_is_capped_and_loops_kept` and Task 8's `test_distrusted_source_moves_nothing`.
5. **Old snapshots and runs.** Snapshots without `store_seen` and `watch`, and runs without the new events, must load. The chronicle must still render M3a runs. Pinned by Task 3's `test_old_snapshot_without_store_seen_loads` and Task 11's `test_m3a_run_still_renders`.

---

### Task 1: Households, store use, private houses; requirements and ADR

**Files:**
- Modify: `src/pericles/core/buildings.py` (add `may_use`), `src/pericles/core/lifecycle.py` (`_may_live_in` uses `may_use`), `src/pericles/agents/view.py` (`_usable_stores`), `src/pericles/agents/executor.py` (house ownership when placing), `src/pericles/agents/config.py` (`house_ownership`)
- Modify: `docs/requirements/soc.md`, `agt.md`, `exp.md` (changes listed in the spec, "Requirement changes"; follow `docs/requirements/README.md` → "Revising requirements"); create `docs/adr/0023-information-and-reputation.md` and add it to `docs/adr/README.md`
- Test: `tests/pericles/test_households.py`

**Interfaces:**
- Produces: `may_use(villager: Villager, building: Building, state: WorldState) -> bool` in `pericles.core.buildings`. True if the store is communal, the villager is an owner, or the villager's current partner is an owner. Later tasks use it everywhere they need "is this the villager's store?".

- [ ] **Step 1: Failing tests** (`REQ-SOC-023`, the household rule it relies on):
  - `test_partner_may_use_household_store`:
    - True for the owner, the owner's partner and a communal store.
    - False for a stranger.
    - False for the ex-partner after the couple ends (partner cleared), and after the owner dies.
  - `test_owners_also_use_communal_stores`: a villager who owns a personal store gets both their own store and the storehouse from `View._usable_stores`, their own first.
  - `test_personal_house_belongs_to_builder`: with `house_ownership="personal"`, a house placed by the executor has `Ownership("personal", (builder,))`. The default still gives communal.
- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement. **Step 4:** PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Requirements and ADR.**
  - Apply the spec's requirement changes, including the new REQ-EXP-010 (Should · M3 · Accepted).
  - Write ADR-0023: Context, the Decision (one paragraph per spec section), Consequences (to be filled in by Task 12).
  - Run `PYTHONPATH=tools uv run python -m pericles_tools.adr check` and the `traceability check`.
- [ ] **Step 6: Commit** `feat(core): households share stores; private houses setting — REQ-SOC-023 groundwork, ADR-0023`.

### Task 2: Slow takes and store targets

**Files:**
- Modify: `src/pericles/core/construction.py` (Take handler), `src/pericles/core/work.py` (a `take` activity finisher), `src/pericles/core/config.py`
- Modify: `src/pericles/agents/plan.py` (`take` and `eat` accept a store target), `src/pericles/agents/executor.py` (`_take`, `_eat`), `src/pericles/agents/prompt.py` (a "Stores you can see" section), `src/pericles/agents/view.py`
- Test: `tests/pericles/test_slow_take.py`, `tests/pericles/test_store_targets.py`

**Interfaces:**
- Consumes: `may_use` (Task 1).
- Produces:
  - Activity `kind="take"`, `ident=item`, `target=store id`, with `reserved` empty. Items move only on completion.
  - Events `take_started` and `take_unowned` (Global Constraints).
  - `Step` for `take`/`eat`: `item` names the item, `target` names the store. Today `take` uses `target` for the item; keep backward compatibility by accepting the old form when the target is an item id.
  - `View.visible_stores(villager) -> list[tuple[Building, Mapping[str, int]]]`: stores within `store_sight_radius`, sorted by distance then id.

- [ ] **Step 1: Failing tests:**
  - `test_take_from_usable_store_is_instant` (REQ-SIM-008 AC1): unchanged behaviour, `item_taken` on the same tick.
  - `test_take_from_other_store_is_slow` (REQ-SOC-011 note):
    - `take_started` fires on the start tick;
    - nothing moves for `take_unowned_minutes` worth of ticks;
    - then the items move and `item_taken` and `take_unowned` fire.
  - `test_interrupted_slow_take_moves_nothing` (REQ-SIM-008 AC3): an actor intent mid-take gives `work_interrupted` and the store and inventory are unchanged.
  - `test_take_names_a_store`: a plan step `{action: take, item: berries, target: <cora's house>}` passes `check_plan` and the executor walks there and takes.
  - `test_visible_stores_in_prompt`: the prompt lists "Cora's house: 12 berries" for a store within radius and nothing beyond it. No line contains "steal", "allowed" or "yours" (anti-goal).
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: slow takes from others' stores and store targets`.

### Task 3: Loss discovery

**Files:**
- Modify: `src/pericles/core/state.py` (`WorldState.store_seen: dict[str, dict[str, dict[str, int]]]`, keyed owner → store → item counts), `src/pericles/core/construction.py` (deposit and take hooks), `src/pericles/core/intents.py` (`Inspect(actor, building)`), `src/pericles/core/engine.py` (handler)
- Modify: `src/pericles/agents/config.py` (`PLAN_ACTIONS` gains `inspect`), `executor.py`, `plan.py` (catalog: own stores), `social.py` (memory on `loss_discovered`)
- Test: `tests/pericles/test_loss_discovery.py`

**Interfaces:**
- Produces:
  - `inspect_store(state, owner_id, building, sink) -> None` in core. It compares the store with `store_seen[owner][store]`. A decrease not explained by takes by the owner or the owner's partner since then emits `loss_discovered`, and the store's current contents are then recorded as seen.
  - Owner/partner takes are tracked by updating `store_seen` on each of their deposits and takes (the "explained" baseline).
  - `since_tick` is the tick of the previous view; `until_tick` is now.

- [ ] **Step 1: Failing tests** (REQ-SOC-023):
  - `test_owner_discovers_loss_on_use` (AC1, AC2):
    - Cora stores 12 berries.
    - Hugo slow-takes 3.
    - Cora deposits 1 wood.
    - Expect `loss_discovered{owner: cora, items: {berries: 3}, since_tick: <her deposit tick>, until_tick: now}`.
  - `test_explicit_inspect_discovers` (AC2): the `inspect` plan action at the store does the same.
  - `test_partner_takes_are_explained`: the partner's takes give no loss.
  - `test_loss_memory_names_no_culprit` (AC1):
    - the owner's memory text has the item, amount and time window;
    - it contains no villager name and `about` is empty;
    - the thief is not in the owner's opinions as a result.
  - `test_non_owner_never_discovers`: a non-owner, and a child, using or inspecting the store get no event.
  - `test_old_snapshot_without_store_seen_loads`: `WorldState.from_dict` of an M3a snapshot works and `store_seen == {}`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite.
- [ ] **Step 5: Commit** `feat: owners discover losses from their stores — REQ-SOC-023`.

### Task 4: Watch actions

**Files:**
- Modify: `src/pericles/core/state.py` (`Villager.watch: Watch | None` with `mode`, `target`, `until_tick`), `src/pericles/core/intents.py` (`StartWatch(actor, mode, target)`), `src/pericles/core/engine.py` (an intent from the actor ends the watch, except a `MoveTo` with `keep_watch=True`), `src/pericles/core/life.py` (keep_watch fatigue), `src/pericles/core/config.py`
- Modify: `src/pericles/agents/config.py` (`guard`, `patrol`, `follow`, `keep_watch` in `PLAN_ACTIONS`), `executor.py`, `plan.py`, `social.py` (radius), `prompt.py` ("Nearby" shows watchers' mode and target)
- Test: `tests/pericles/test_watch.py`

**Interfaces:**
- Produces:
  - `WATCH_MODES = ("guard", "patrol", "follow", "keep_watch")` in `pericles.core.intents`.
  - Events `watch_started`/`watch_ended`, with `reason` one of `done | intent | sleep | target_gone`.
  - `Social` uses `watch_radius` as the witness radius for an awake villager whose `watch.mode` is `guard` or `patrol`.

- [ ] **Step 1: Failing tests** (REQ-SOC-021):
  - `test_catalog_has_watch_actions` (AC1): the four actions appear with valid targets: buildings for guard and patrol, villagers for follow, none for keep_watch.
  - `test_guard_extends_witness_radius` (AC2): a `take_unowned` 10 tiles away is witnessed by a guard and not by an idle villager (with `witness_radius` 6 and `watch_radius` 12).
  - `test_patrol_moves_without_ending_the_watch`: over `watch_minutes` the patroller visits tiles within `patrol_radius` of the building and stays watching. A non-watch intent ends the watch with `reason: intent`.
  - `test_follow_stays_close`: the follower stays within 2 tiles of a walking target, and the watch ends with `target_gone` if the target dies.
  - `test_keep_watch_stays_awake_at_reduced_fatigue`: at night, keep_watch doesn't sleep, and fatigue rises at `keep_watch_fatigue_factor` of the waking rate.
  - `test_sleepers_witness_nothing` (AC3): unchanged, still passes with a sleeping guard.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: guard, patrol, follow and keep watch — REQ-SOC-021`.

### Task 5: Intervention and its triggers

**Files:**
- Modify: `src/pericles/core/intents.py` (`Intervene(actor, target)`), `src/pericles/core/engine.py` (handler), `src/pericles/core/config.py`
- Modify: `src/pericles/agents/config.py` (`intervene` action; triggers `interrupted` and `saw_take` added to `TRIGGERS` and `DEFAULT_TRIGGERS`), `executor.py`, `plan.py`, the planmind/controller trigger code, `social.py` (memories)
- Test: `tests/pericles/test_intervene.py`

**Interfaces:**
- Consumes: the slow take (Task 2), watch (Task 4).
- Produces:
  - `Intervene` is valid if the target is within `intervene_reach` tiles and has an `Activity` (not sleep). Otherwise it is rejected with `out_of_reach` or `nothing_to_stop`. When valid, it calls `work.interrupt(target, cause="intervened")` and emits `intervened`.
  - The `saw_take` trigger fires for a guarding or patrolling villager on a `take_started` within `watch_radius`.
  - The `interrupted` trigger fires for the target.

- [ ] **Step 1: Failing tests** (REQ-SOC-022):
  - `test_intervention_stops_the_take` (AC1):
    - the target's take is interrupted and the store is unchanged;
    - `intervened` is emitted;
    - both parties get a memory naming the other;
    - a nearby adult witnesses it.
  - `test_intervene_needs_reach_and_work` (AC1): too far gives `out_of_reach`; a target with no activity, or asleep, gives `nothing_to_stop`.
  - `test_target_may_retry` (AC2): after an interruption the target may start the same take again, there is no cooldown, and a second intervention also works.
  - `test_guard_replans_on_seen_take`: a guarding LLM villager (stub mind) gets a plan request with trigger `saw_take`; the routine tier never answers it.
  - `test_target_replans_when_interrupted`: the target's next plan request has trigger `interrupted`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: intervene in another's work — REQ-SOC-022`.

### Task 6: Town-square board

**Files:**
- Modify: `src/pericles/content/base/buildings.yaml` (add `{id: board, cost: {wood: 4}, build_work: 30, footprint: [1, 1], tags: [civic]}`), `src/pericles/core/intents.py` (`Post(actor, text, accusation, about, act, victim)`), `src/pericles/core/engine.py` (handler: the actor must be within `square_radius` of a complete board; text is cut to `board_post_max_chars` and whitespace-collapsed; `post_id = f"post-{tick}-{seq}"`), `src/pericles/core/config.py`
- Modify: `src/pericles/agents/social.py` (keeps the board posts seen in events, and each villager's last square-visit tick, both serialised), `prompt.py` ("Town-square board" section), `executor.py` and `plan.py` (`post` action: `target` is the text, plus optional accusation fields — see Task 7 for the claim fields), `agents/config.py`
- Test: `tests/pericles/test_board.py`

**Interfaces:**
- Produces:
  - `Social.board: list[Post]`, where `Post` is `(post_id, tick, actor, text, accusation, about, act, victim)`.
  - `Social.square_visits: dict[str, int]`.
  - `View.board_for(villager) -> list[Post]`: the latest `board_visible_posts`, newest first, if the villager visited within `board_recall_days`; otherwise `[]`.

- [ ] **Step 1: Failing tests** (REQ-SOC-004):
  - `test_adult_posts_on_square` (AC1): a valid post emits `board_posted` with the capped text. Off the square, it is rejected with `not_on_square`. A child is rejected with `too_young`.
  - `test_post_text_is_capped_and_one_line` (AC1): a 500-character multi-line text becomes ≤ `board_post_max_chars` characters on one line.
  - `test_recent_visitors_see_latest_posts` (AC2):
    - with 7 posts, a visitor sees the latest 5, newest first;
    - a villager who hasn't visited in 3 days sees none;
    - a visit is any tick spent within `square_radius`.
  - `test_board_survives_snapshot`: posts and visits round-trip through `Social.to_dict`/`from_dict`.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite.
- [ ] **Step 5: Commit** `feat: town-square board — REQ-SOC-004`.

### Task 7: Claims, reports and hearsay

**Files:**
- Modify: `src/pericles/agents/dialogue.py` (`Turn` gains `act: Literal[CLAIM_ACTS] | None` and `victim: str | None`; `turn_schema` limits `victim` like `about`; `check_turn`: `about` may be the listener but not the speaker, `victim` may be anyone known, `act` is required for `report`/`accuse`; reports carry the chain), `src/pericles/agents/memories.py` (`MemoryItem` gains `chain: tuple[str, ...] = ()` and `claim: tuple[str, str | None] | None = None`, serialised only when set), `src/pericles/agents/social.py` (hearsay memories from `reported` and from accusation posts), the `post` plan action (accusation fields), `prompt.py` (hearsay marked "(heard from Bram, who heard from Elin)")
- Test: `tests/pericles/test_hearsay.py`

**Interfaces:**
- Consumes: board posts (Task 6).
- Produces:
  - `CLAIM_ACTS` in `pericles.agents.dialogue`.
  - The hearsay memory, with `source="hearsay"`, `about=(accused,)`, `chain=(speaker, *speaker_chain)[:hearsay_chain_max]` and `claim=(act, victim)`.
  - `accused` events.

- [ ] **Step 1: Failing tests** (REQ-SOC-012):
  - `test_report_and_accuse_carry_a_claim` (AC1): a `report` turn with `act: took_from`, `about: hugo`, `victim: cora` passes. Without `act` it fails `check_turn`. `about` equal to the speaker fails. `about` equal to the listener passes.
  - `test_listener_stores_hearsay` (AC2): after the report, the listener holds a hearsay memory with source, claim and text naming the speaker.
  - `test_hearsay_passes_on_with_its_chain` (AC4):
    - Elin tells Bram, then Bram tells Dov;
    - Dov's memory chain is `("bram", "elin")`;
    - the `reported` event's `chain` is `["elin"]`.
  - `test_chain_is_capped_and_loops_kept` (AC4): a chain longer than `hearsay_chain_max` is cut. A chain containing the listener is kept as-is (no crash, no dedupe).
  - `test_accusation_post_becomes_hearsay_for_readers` (AC1, AC2): each reader of an accusation post gets one hearsay memory with the poster as source, and only once per post.
  - `test_accused_event_for_dialogue_and_board`: `accused` fires with `via` set correctly.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: claims, hearsay and its chain — REQ-SOC-012`.

### Task 8: Reputation

**Files:**
- Modify: `src/pericles/agents/config.py` (`ReputationConfig` with validation: `abs(weight) * victim_factor <= opinion_max_delta` for every witnessed weight, and `abs(hearsay) <= opinion_max_delta`), `src/pericles/agents/social.py` (trust changes), `src/pericles/agents/prompt.py` (the existing `memory_reputation_boost` involved-set grows to include the dialogue partner and villagers named in the board section; memories from `take_unowned`, `intervened`, `loss_discovered` and hearsay are reputation-relevant)
- Test: `tests/pericles/test_reputation.py`

**Interfaces:**
- Consumes: witnessing, hearsay (Task 7), interventions (Task 5).
- Produces: trust changes via `Opinions.adjust` with notes such as "saw Hugo take from Cora's house, day 2" and "heard from Bram that Hugo took from Cora's house, day 2".

- [ ] **Step 1: Failing tests** (REQ-SOC-013):
  - `test_witnessed_take_lowers_trust` (AC1): a witness moves −0.2 and the victim, if they witnessed it, moves −0.3.
  - `test_hearsay_weighted_by_credence` (AC1): with source trust 0 → −0.15; source trust 1 → −0.3; source trust −1 → 0.
  - `test_distrusted_source_moves_nothing` (AC1): trust −1 in the source gives no change and no opinion note.
  - `test_reputation_weights_validated`: a config with weight × factor above the cap raises `ValueError`.
  - `test_reputation_memories_prioritised` (AC2): in a dialogue prompt with Hugo, a low-importance hearsay memory about Hugo outranks a higher-scoring unrelated memory.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: trust from witnessed acts and hearsay — REQ-SOC-013`.

### Task 9: The scripted opportunist

**Files:**
- Modify: `src/pericles/agents/config.py` (`ScriptedConfig`), `src/pericles/agents/scripted.py` (and the utility rules it uses), `docs/requirements/agt.md` (REQ-AGT-008 AC3 → Implemented when tested)
- Test: `tests/pericles/test_opportunist.py`

**Interfaces:**
- Consumes: `may_use` (Task 1), `View.visible_stores` (Task 2), the `interrupted` trigger (Task 5).
- Produces:
  - Plans built by this rule emit `plan_made` with `template: "opportunist"` and `model: null`.
  - The rule applies only to adults running the scripted mind (not children, not the LLM fallback).

- [ ] **Step 1: Failing tests** (REQ-AGT-008 AC3):
  - `test_opportunist_takes_when_hungry_and_unseen`:
    - hunger past `act_at`, no food at hand and no usable store with food;
    - a private store with food is out of every awake adult's `witness_radius`;
    - the villager walks there and starts a slow take of `opportunist_take_qty` food.
  - `test_opportunist_waits_when_watched`: an awake adult within `witness_radius` of the store means no take.
  - `test_opportunist_leaves_when_interrupted`: after `intervened`, it does not retry that store the same day.
  - `test_opportunist_off_by_default`: the default config never takes from others.
  - `test_llm_fallback_never_steals`: the scripted fallback for an LLM villager ignores the rule.
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus the full suite and the golden replay.
- [ ] **Step 5: Commit** `feat: optional scripted opportunist — REQ-AGT-008 AC3`.

### Task 10: Accusation verdicts and metrics

**Files:**
- Create: `src/pericles/analysis/accusations.py`
- Modify: `src/pericles/analysis/metrics.py`, the metrics CLI output
- Test: `tests/pericles/test_accusations.py`, `tests/pericles/test_metrics_m3b.py`

**Interfaces:**
- Produces:
  - `verdict(events: Sequence[Event], accusation: Event) -> Literal["true", "false", "unverifiable"]`, following the spec table (§3). The store's owners come from the `take_unowned` event's `owners`.
  - `accusations(events) -> list[tuple[Event, str]]`.
  - `m3b_metrics(events, groups) -> list[Row]` with:
    - thefts split by `plan_made.template == "opportunist"` vs other;
    - losses discovered vs undiscovered, where undiscovered means a `take_unowned` whose loss no `loss_discovered` covered by the run's end;
    - reports and accusations by verdict;
    - mean and maximum hearsay chain length;
    - trust change from witnessed acts vs from hearsay;
    - guard and patrol hours;
    - interventions;
    - all per model group.

- [ ] **Step 1: Failing tests** (REQ-SOC-012 AC3, REQ-EXP-010):
  - `test_verdict_true_false_unverifiable`: one case per table row, including a victim not known (`unverifiable`) and an accusation *before* the theft (`false`).
  - `test_verdicts_never_reach_agent_state`: a full scripted run with accusations, then search every snapshot and every `llm_calls` prompt for "true"/"false" verdict fields. None appear. Check by key and by the `verdict` word.
  - `test_m3b_metrics_rows`: on a synthetic event list, each metric has its expected value.
- [ ] **Steps 2–4:** FAIL, implement, PASS. **Step 5: Commit** `feat(analysis): accusation verdicts and M3b metrics — REQ-SOC-012 AC3`.

### Task 11: Chronicle lines

**Files:**
- Modify: `src/pericles/analysis/chronicle/story.py` (kinds `crime` and `board` added to `KINDS`; sentences below; guarding folds per villager per day), `portray.py` (stolen-from count, losses discovered, accusations made and received with verdict counts), `render.py` (verdict shown in details as "analyst: true"; a scripted thief marked "(scripted)")
- Test: `tests/pericles/test_chronicle_story.py`, `test_chronicle_portray.py`, `test_chronicle_render.py` (add to the existing files)

**Interfaces:**
- Consumes: `verdict` (Task 10), all new events.
- Produces these exact sentence shapes, tested verbatim:
  - "Hugo took 3 berries from Cora's house." (+ " (scripted)" when the plan template is opportunist)
  - "Hugo tried to take from Cora's house but was stopped by Fenn."
  - "Cora found 3 berries missing from her house (between 08:10 and 19:40)."
  - "Elin posted on the board: '…'" / "Elin accused Hugo on the board of taking from Cora's house."
  - Inside talk lines: "Bram told Dov that Hugo took from Cora's house (heard from Elin)."
  - "Fenn guarded Cora's house 3 times (5 h)."

- [ ] **Step 1: Failing tests** (REQ-EXP-009 AC2, AC4): one per sentence shape, plus:
  - `test_crime_and_board_kinds_filterable`;
  - `test_villager_page_counts_thefts_losses_accusations`;
  - `test_m3a_run_still_renders` (a fixture with only M3a event kinds renders, with no crime lines).
- [ ] **Steps 2–4:** FAIL, implement, PASS, plus all chronicle tests. Max story lines per day stays ≤ 40 on the Task 12 runs.
- [ ] **Step 5: Commit** `feat(analysis): chronicle tells thefts, losses, board and gossip`.

### Task 12: Lean demo, live check and docs

**Files:**
- Create: `experiments/lean-village.yaml` (llama) and `experiments/lean-village-mistral.yaml`, based on `llm-village*.yaml`, with:
  - personal houses pre-built: ada+hugo, bram+greta, cora+dov, elin+fenn, matching the M3b-0 couples, or one per adult if couples aren't set at the start;
  - a board and a storehouse at the village centre;
  - less starting food;
  - fewer or slower berry nodes, via map or content overrides;
  - `agents.house_ownership: personal`;
  - `agents.scripted.opportunist: true`.
- Modify: `docs/adr/0023-information-and-reputation.md` (Consequences: live-check numbers), `docs/requirements/*.md` (statuses → Implemented), `README.md` (one paragraph on the lean demo), `docs/requirements/milestones.md` (unchanged: M3 not done until M3c/M3d)
- Test: `tests/pericles/test_lean_experiment.py` (the experiment files load and validate; a scripted-only 3-day run of the lean config has nobody starve before day 3 and at least one `take_unowned` by the opportunist — mark it `long` if over 60 s)

- [ ] **Step 1: Failing test, then tune.** Write `test_lean_village_is_hungry_but_survivable`. Tune the food values with scripted-only runs until it passes. Record the values and why in the ADR.
- [ ] **Step 2: Live runs** (each takes hours; run in the background, never in `runs/` of an existing run):
  - `uv run pericles run experiments/lean-village.yaml --days 3 --out runs/m3b-lean-llama`
  - `uv run pericles run experiments/lean-village-mistral.yaml --days 3 --out runs/m3b-lean-mistral`
  - Use the command form the README gives if it differs.
- [ ] **Step 3: Report.** Gather, for each run:
  - the M3b metrics (Task 10);
  - calls per adult per day (must be ≤ 30);
  - the number of story lines per day;
  - `pericles chronicle` for each run (output to the scratchpad);
  - whether a chain of theft → discovery or witness → report → trust change appears (quote the chronicle lines);
  - whether any LLM villager stole without the opportunist.
- [ ] **Step 4: Budget rule.** If over 30, A/B the levers (`routine.repeatable: [gather, craft]`, then narrower `saw_take`) on the lean config, as in ADR-0021 Amendment 2. If still over 30, stop and report: the user decides.
- [ ] **Step 5: Gates:**
  - `uv run pytest -q`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`;
  - the traceability matrix and check, and the ADR check;
  - `rm -rf mutants && PYTHONPATH=tools uv run python -m pericles_tools.mutation_gate run --changed-since origin/main`, then `rm -rf mutants`.
  - Set the six SOC requirements, REQ-AGT-008 AC3 and REQ-EXP-010 to Implemented once their tests pass.
- [ ] **Step 6: Commit** `feat: lean demo village and M3b live check — REQ-EXP-010`.
