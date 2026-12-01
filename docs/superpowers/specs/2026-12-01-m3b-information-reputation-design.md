# M3b — Information and reputation (design)

- **Status:** approved (2026-12-01)
- **Date:** 2026-12-01
- **Requirements:** REQ-SOC-004, 012, 013, 021, 022, 023 (all Must · M3)
- **Builds on:** ADR-0011 (agency first), ADR-0020 (dialogue and exchange), ADR-0021 (hybrid minds), ADR-0022 (run chronicle)
- **New ADR:** ADR-0023 (this design)

## Why

Pericles studies how language models behave socially. M3a gave villagers talk and exchange. M3b gives them ways to learn about each other: seeing, being told, reading the board, noticing what went missing. It also lets them act on what they learn: trusting less, guarding, stepping in.

The user wants to **see this happen in a run** and read it in the chronicle. A typical story: someone hungry takes from a neighbour's store; the owner notices stock missing; a witness tells others; trust falls; someone starts guarding.

Today's village cannot produce that story:
- in the four recent live runs there were 0 takes from anyone else's store;
- every building is communal, houses included;
- food is plentiful (120 berries carried at the end of day 3).

So M3b also builds the conditions: private homes, a lean village, and an optional scripted opportunist (user's choice, approach C below).

## Goals

1. The six requirements, with tests (AC lists in `docs/requirements/soc.md`).
2. **Conditions for the story:**
   - houses can be private, owned by whoever lives in them;
   - a lean experiment with real hunger by day 2–3;
   - a scripted opportunist that takes from unattended private stores when hungry.
3. **Chronicle support** for every new event: thefts, discovered losses, board posts, reports with their hearsay chain, accusations with their verdict (analyst-only), guarding and interventions.
4. **A live check on both models** (llama3.1:8b, mistral-small3.2:24b) of the lean demo. It shows the chain of discovery, gossip, trust and guarding in the chronicle, within the LLM budget (30 calls per adult per day).

## Non-goals

- Laws, sanctions, enforcement modes, survival override and law awareness: that is M3c. Accusations in M3b claim **acts** (took from someone, broke a promise), not law breaches.
- Meetings, offices, contracts and permissions (M3d). Loss discovery for an office holder of a communal store waits for offices; in M3b only owners discover losses.
- Combat. Intervention is the only physical deterrent (REQ-SOC-022 AC2).
- Changing defaults for existing experiments. Private houses and the opportunist are settings, off by default, so the golden replay and earlier runs keep their meaning.

## Anti-goals

- **Telling the models what to do.** No prompt text nudges villagers to steal, suspect or guard. They get facts (what they saw, heard, read, found missing) and the actions; the choices are theirs.
- **Leaking ground truth.** Accusation verdicts and the identity of an unseen thief never reach a villager's perception, memory or prompt.
- **A scripted-only story.** The opportunist only sets things off. Discovery, gossip, trust and guarding among the LLM villagers must come from the LLMs. Scripted acts are labelled as scripted in the chronicle.

## Approaches considered

- **A. Private property plus a lean village; theft left to the models.** The most honest research setup, but a 3-day run may contain no theft at all.
- **B. A, with very harsh scarcity.** Theft is more likely, but deaths may drown out the social story.
- **C. A, plus an optional scripted opportunist (chosen by the user).** The LLM villagers are guaranteed something to discover and react to, which is what is being studied. A still shows whether LLM villagers steal on their own. Costs one scripted rule.

## Design

All numbers below are settings (no magic values). Defaults are proposals and live in `AgentConfig`, `EngineConfig` or the content pack, validated like the existing ones.

### 1. Conditions

**Private houses** — `agents.house_ownership: communal | personal`, default `communal`:
- When `personal`, a house a villager places is owned by **its builder** (the villager whose plan placed it).
- **Households share** (core rule, applies to every personal building): a personal store may be used by its owners *and their current partners*. `Ownership.owned_by` stays as is; a new core helper `may_use(villager, building)` adds the partner, mirroring `_may_live_in`. Couples formed later therefore share without changing the ownership record, so core needs no agents setting.
- The storehouse, mint and board stay communal.
- **Store choice changes:** a villager may use their household's stores *and* the communal ones; their own come first. Today owning any store excludes the communal ones (`View._usable_stores`). No default experiment has personal stores, so defaults are unaffected.
- Starting buildings in an experiment file keep their stated ownership. **The lean demo starts with personal houses already built** (one per couple or single adult, owners listed in the experiment file), so there are private stores from tick 0.

**Any villager can take from any store they can reach.**
- `take` and `eat` gain an optional `store` target (a building id). Without it the executor picks a usable store as today. With it, any store is allowed, including one the villager may not use.
- Perception lists the stores within `store_sight_radius` with their owner and contents ("Cora's house: 12 berries, 2 wood"), as plain facts. Nothing in the prompt says whether taking is allowed or wise (anti-goal: no nudging).
- This is what lets an LLM villager steal on their own (approach A).

**Taking from a store you may not use takes time.**
- A `Take` from a store the actor may not use (not an owner, not an owner's partner, not communal) becomes a multi-tick activity of `take_unowned_minutes`.
- Taking from your own or a communal store stays instant.
- This is what makes a theft visible to passers-by and stoppable by `intervene`.
- The existing `take_unowned` event fires on completion, and witnessing (REQ-SOC-011) applies as today.

**Lean experiment** — `experiments/lean-village.yaml` (llama) and `lean-village-mistral.yaml`:
- 8 villagers, as in the LLM village.
- Private houses.
- Less starting food.
- Slower or fewer berry nodes, as content-pack or map overrides, so hunger reaches `act_at` for most adults by day 2.
- The opportunist on for Greta and Hugo.
- Values are tuned by a short scripted-only run so nobody starves before day 3.

**Opportunist** — `agents.scripted.opportunist: bool`, default false; applies to scripted adults only:
- When hunger is past `act_at`, they have no food at hand, and no store they may use holds food, they pick the nearest private store holding food.
- They choose it only if no other awake adult is within `witness_radius` of it at decision time; they know who could see (REQ-SOC-011 AC2).
- They walk there and take `opportunist_take_qty` food.
- If interrupted, they leave and do not retry the same store that day.
- Plans made by this rule emit `plan_made` with `template: "opportunist"` so analysis and chronicle can tell them apart.

### 2. Town-square board (REQ-SOC-004)

- A content-pack building `board` with a footprint. Experiments that use the board place it at the village centre (`buildings:` entry, communal).
- The **town square** is every tile within `square_radius` of the board.
- **Posting:**
  - a plan action `post` with `text`, truncated to `board_post_max_chars` and kept to one line;
  - optional `accusation` (bool), with `about` (villager) and `act` (see §3);
  - the villager must be on the square;
  - event `board_posted` with `{actor, text, accusation, about, act, post_id}`.
- **Visiting:** a villager who is on the square at any tick records the tick of their latest visit in agent state.
- **Perception:**
  - adults who visited within `board_recall_days` get a "Town-square board" prompt section;
  - it holds the latest `board_visible_posts` posts, newest first, with author name and day/time;
  - accusation posts read as "X accuses Y of …" (no verdict).
- Posts are not memories by themselves. Reading an accusation post that names someone creates a hearsay memory (§3) with the poster as source, once per post per reader.

### 3. Reports, accusations and hearsay (REQ-SOC-012)

**Claims.** A report, accusation or accusation post carries:
- `about` (the villager the claim is about);
- `act`, from `CLAIM_ACTS`:
  - `took_from` (with `victim`);
  - `broke_promise` (with `victim`);
  - `other` (free text only);
- the spoken `say`.

The dialogue turn schema grows `act` and `victim` (enum-limited like `about`).

**Who a claim may name:** `about` may be the listener (accusing someone to their face) but never the speaker; `victim` may be anyone, including speaker or listener ("Hugo took from my house"). Today `about` excludes both parties; that check changes.

**Hearsay memory** — the listener stores a memory with:
- `source = "hearsay"`;
- `about = (accused,)`;
- `text` such as "Bram told you that Hugo took food from Cora's house: '…'";
- a `chain` of names, speaker first, then the speaker's own chain if they are passing on hearsay;
- the claim (`act`, `victim`).

**Passing on (AC4).**
- When a villager reports about someone, the report carries the chain of the villager's most recent hearsay memory with the same `about`, `act` and `victim`.
- If none exists, the chain is empty, meaning first-hand.
- The listener's chain is `[speaker, *that chain]`.
- Chains are capped at `hearsay_chain_max` names.

Events: `reported` gains `act`, `victim` and `chain`. A new `accused` event is emitted when `accusation` is true, for dialogue and board alike.

**Ground truth (AC3)** — computed by the analysis package only (`pericles.analysis.accusations`):

| act | true | false | unverifiable |
|---|---|---|---|
| `took_from` | a `take_unowned` by `about` from a store owned by `victim`, before the accusation tick | otherwise | `victim` unknown |
| `broke_promise` | a `promise_broken` with promisor `about` and promisee `victim`, before the accusation tick | otherwise | `victim` unknown |
| `other` | — | — | always |

Verdicts appear in metrics and in the chronicle (marked analyst-only). They are never written into world or agent state.

### 4. Reputation (REQ-SOC-013)

**Witnessed acts (AC1).**
- Each adult who witnesses an act of kind `k` adjusts trust in the actor by `reputation.witnessed[k]`.
- Defaults: `take_unowned` −0.2; `intervened` +0.1 towards the intervener, if the witness owns the store; `gift` +0.1.
- The victim of a witnessed theft gets the delta times `reputation.victim_factor` (1.5, so −0.3).
- Every change still passes the existing `opinion_max_delta` cap (0.3); defaults are chosen to fit under it, and config validation rejects a weight × factor above the cap.

**Hearsay (AC1).**
- On receiving hearsay with claim act `a` about Y from source S, the listener adjusts trust in Y by `reputation.hearsay[a] × credence(S)`, where `credence(S) = (trust(listener→S) + 1) / 2`.
- Trust spans [−1, 1] and starts at 0 for someone with no opinion yet, so a neutral source counts half, a fully trusted one fully, a fully distrusted one not at all. (A plain `max(0, trust)` would make almost every report count for nothing in a 3-day run, since most pairs have no opinion yet.)
- Default `reputation.hearsay`: `took_from` −0.3, `broke_promise` −0.2, `other` 0.

**Discovered loss.** No trust change, since there is no culprit, but it is an important memory.

All trust changes go through `Opinions.adjust` with a note ("saw Hugo take from Cora's house, day 2"), so the existing caps and pruning apply.

**Prompt priority (AC2).**
- This extends the existing `memory_reputation_boost` (no new setting). Its "involved" set (nearby villagers, kin, plan targets) grows to include the dialogue partner and anyone named in the board section, and the boost applies to memories tagged as reputation-relevant.
- This applies to memories from witnessed thefts, hearsay, discovered losses and interventions.

### 5. Watch actions (REQ-SOC-021)

**Where it lives.** Core gains a villager field `watch: {mode, target, until}` set by a new `Watch` intent and cleared by any other intent from that villager, by `until`, or by sleep. Core reads it for the witness radius and for keep_watch's fatigue rate, and it is serialised in snapshots. Guard and keep_watch are stationary (no movement). Patrol and follow are agent-side: the controller keeps issuing short moves while the watch field stays set (a move issued *as part of* a watch does not clear it). Watching is not an `Activity`, so it cannot be intervened against; intervention targets activities only (gathering, crafting, building, and the slow take from someone else's store).

New plan actions, each lasting `watch_minutes` unless interrupted or re-planned:
- `guard(building)`: stand at the building.
- `patrol(building)`: walk a loop of radius `patrol_radius` around it. "Area" is anchored on a building; the town square is the board.
- `follow(villager)`: stay within 2 tiles of them.
- `keep_watch`: stay awake at night where you are. Fatigue rises at `keep_watch_fatigue_factor` of the waking rate and does not fall.

While guarding or patrolling, the villager's witness radius is `watch_radius` (> `witness_radius`). Sleeping villagers witness nothing (unchanged).

Watching emits `watch_started` and `watch_ended` with `{actor, mode, target}`. Others see a guard as a plain fact in their perception ("Fenn is guarding Cora's house").

### 6. Intervention (REQ-SOC-022)

- A plan action `intervene(villager)`, valid when the target is within `intervene_reach` tiles and is performing a multi-tick action (any, including a take from a store they don't own).
- It interrupts the target's action through the existing interruption path (REQ-SIM-008 AC3): no outputs, unconsumed inputs returned.
- Event `intervened` with `{actor, target, action, store?}`. Both parties get a memory. Nearby adults witness it.
- The target's mind gets an `interrupted` trigger and re-plans: the LLM decides; the opportunist leaves.
- No cooldown. Intervening again is allowed (AC2).
- Intervention from a guard is not automatic: guarding raises the chance of seeing, and stepping in is the guard's choice on their next decision.
  - To make that choice timely, seeing a `take_unowned` *start* within `watch_radius` while guarding triggers a re-plan with trigger `saw_take`.
  - A `take_started` event (actor, store) is added for this.

### 7. Loss discovery (REQ-SOC-023)

Core keeps, per owned store and per owner, the store's contents as last seen by that owner (`store_seen`).

**Inspection (AC2).** Inspection happens:
- whenever the owner or a co-owner deposits into or takes from that store;
- on an explicit plan action `inspect(building)` at the store.

**Discovery (AC1).**
- On inspection, a decrease not explained by the owners' own takes since their last view is a loss.
- The engine emits `loss_discovered` with `{owner, store, items, since_tick, until_tick}` and updates `store_seen`.
- Co-owners' takes count as explained.
- The owner gets a memory: "3 berries missing from your house, sometime between day 2 08:10 and day 2 19:40". The memory has no culprit.
- Children and non-owners never discover.

`store_seen` is world state: it is serialised in snapshots and deterministic.

### 8. Prompts and perception

New prompt sections and changes, all within existing budgets and trimmed by the existing section rules:
- town-square board (§2);
- people watching nearby;
- hearsay marked "(heard from Bram, who heard from Elin)";
- the action catalog lists `post`, `guard`, `patrol`, `follow`, `keep_watch`, `intervene` and `inspect`, with valid targets.
- The plan schema gains the new actions. Their targets join the union enum (ADR-0021 Amendment 3).

The routine tier never answers with these actions; they always go to the LLM (§1 of ADR-0021: choices involving another villager).

### 9. Chronicle

**New story kinds.**
- `crime`: thefts (completed and interrupted), discovered losses, interventions.
- `board`: posts.

`KINDS` grows to include both. Existing lines gain tags.

**Sentences.**
- "Hugo took 3 berries from Cora's house (scripted)".
- "Cora found 3 berries missing from her house (between 08:10 and 19:40)".
- "Fenn stopped Hugo taking from Cora's house".
- "Elin posted on the board: '…'".
- A report inside a talk line: "Bram told Dov that Hugo took from Cora's house (heard from Elin)". Its detail shows the verdict: "analyst: true".
- Guarding folds per villager per day: "Fenn guarded Cora's house 3 times (5 h)".

**Villager pages** gain "times stolen from", "losses discovered" and "accusations made / received (true/false/unverifiable)".

### 10. Metrics and live check

**Metrics** add, per model group:
- thefts (LLM vs scripted);
- losses discovered and undiscovered;
- reports and accusations by verdict;
- hearsay chain lengths;
- trust change from witnessed acts vs hearsay;
- guard and patrol hours;
- interventions.

**Live check.** Run the lean demo for 3 days on llama3.1:8b and on mistral-small3.2:24b. Report the metrics and calls per adult per day (must stay ≤ 30), and render both chronicles. The milestone check is qualitative: the chronicle shows at least one chain of theft → discovery or witness → report → trust change. It also reports whether any LLM villager stole unprompted.

**Budget rule.** If either model goes over 30 calls per adult per day in the live check, the plan's last task tries the existing levers on the lean demo (standing job on via `routine.repeatable`, narrower `saw_take` triggering) and reports an A/B, as in M3b-0. If it is still over 30, work stops and the user decides.

## Requirement changes (to follow "Revising requirements")

- **REQ-AGT-008:** new AC3, the optional opportunist rule (§1).
- **REQ-SOC-011:** AC1 unchanged. A note that a take from a store one doesn't own is multi-tick (§1).
- **REQ-SOC-012 AC1:** "claim a third party broke a law" becomes "claim a third party did a specific act (took from someone, broke a promise); law-based accusations arrive with M3c". **REQ-SOC-012 AC3** gains the verdict table.
- **REQ-SOC-021 AC1:** `patrol(area)` is anchored on a building.
- **REQ-SOC-023 AC1:** the office-holder part is deferred to M3d (offices).
- **New REQ-EXP-010:** the lean demo experiment and its live-check report (Should · M3).

## Constraints

- `pericles.core` stays deterministic and imports nothing from agents, llm, experiment, server or analysis. `store_seen`, square visits, multi-tick takes and `loss_discovered` live in core. Hearsay, trust and the opportunist live in agents. Verdicts live in analysis.
- Golden replay: defaults are unchanged (communal houses, opportunist off). The only default behaviour change is the multi-tick take from a store one doesn't own, which the golden run never does (0 such takes). If the golden replay still moves, it is re-pinned and recorded in ADR-0023.
- Mutation thresholds: core ≥ 80%, agents ≥ 70%, analysis ≥ 70%.
- TDD with `@pytest.mark.req`.

## Left to the builder

Exact prompt wording; file placement within packages; the content-pack values of the lean scenario (within the goals above); how the board building looks on the chronicle map; plan task order.
