# ADR-0023: Information and reputation — households, board, hearsay, watching, loss discovery

- **Status:** Accepted
- **Date:** 2026-12-01
- **Spec:** [M3b — Information and reputation](../superpowers/specs/2026-12-01-m3b-information-reputation-design.md)
- **Builds on:** ADR-0011 (agency first), ADR-0020 (dialogue and exchange), ADR-0021 (hybrid minds), ADR-0022 (run chronicle)

## Context

M3a gave villagers talk and exchange. M3b lets them learn about each other (seeing, being told, reading a board, noticing a loss) and act on it (trust less, guard, step in). In recent live runs nobody took from anyone else's store, every building was communal and food was plentiful, so the village could not produce the story the milestone is meant to show. M3b therefore also builds the conditions for it, as settings that are off by default so earlier experiments and the golden replay keep their meaning.

## Decision

1. **Conditions.** `agents.house_ownership` (`communal` | `personal`, default `communal`) makes a house its builder's. Households share by a core rule: `may_use(villager, building, state)` is true for a communal store, an owner, or an owner's current partner (a death clears the partner link, so an ex-partner stops qualifying); `_may_live_in` uses it. A villager's usable stores are their household's and the communal ones, own first. `take` and `eat` gain an optional store target, so any store can be taken from; a take from a store one may not use is a multi-tick activity of `take_unowned_minutes`, which makes it visible and stoppable. A lean experiment starts with personal houses and scarce food, and an optional scripted opportunist (`agents.scripted.opportunist`, default off) takes from unattended private stores when hungry; its plans carry `template: "opportunist"`. No prompt text nudges villagers to steal, suspect or guard. M3b introduces the `plan.v5` template (new sections, the `text` step field); `plan.v4` stays pinned.
2. **Town-square board (REQ-SOC-004).** A content-pack `board` building; the square is every tile within `square_radius`. A `post` plan action (truncated, one line, optionally an accusation) emits `board_posted`. Villagers on the square record their latest visit; those who visited recently get a prompt section of the latest posts. Reading an accusation names someone creates a hearsay memory once per post per reader.
3. **Reports, accusations and hearsay (REQ-SOC-012).** A claim carries `about`, an `act` (`took_from`, `broke_promise`, `other`), a `victim` and the spoken text. `about` may be the listener, never the speaker. The listener stores hearsay with its source and a chain of names (speaker first, capped at `hearsay_chain_max`). Ground truth is computed only by `pericles.analysis.accusations` from a verdict table and never enters world or agent state.
4. **Reputation (REQ-SOC-013).** Witnessed acts adjust trust by a weight per act kind (the victim gets a factor on top); hearsay adjusts it by a weight per claim act times the source's credence, `(trust + 1) / 2`. All changes go through `Opinions.adjust`, under the existing cap, and config validation rejects weights above it. The existing `memory_reputation_boost` is extended to reputation-relevant memories of those involved, the dialogue partner and those named on the board.
5. **Watch actions (REQ-SOC-021).** Core gains a villager `watch` field (mode, target, until), set by a `Watch` intent and cleared by any other intent, by expiry or by sleep. `guard(building)`, `patrol(building)`, `follow(villager)` and `keep_watch` last `watch_minutes`; guarding and patrolling widen the witness radius to `watch_radius`. Watching is not an activity, so it cannot be intervened against.
6. **Intervention (REQ-SOC-022).** `intervene(villager)` interrupts a target's multi-tick action within `intervene_reach` through the existing interruption path, emits `intervened`, and gives both parties a memory. There is no cooldown. A guard seeing a take start (`take_started`) gets a `saw_take` re-plan trigger; stepping in is the guard's choice.
7. **Loss discovery (REQ-SOC-023).** Core keeps, per owned store and per owner, the contents last seen (`store_seen`, serialised in snapshots). Depositing, taking or an explicit `inspect(building)` is an inspection; a decrease not explained by the owners' own takes emits `loss_discovered` and gives the owner a memory with a time window and no culprit. Only owners discover; office holders wait for M3d.
8. **Prompts and perception.** New sections for the board and for people watching nearby; hearsay is marked with its chain; the action catalog lists `post`, `guard`, `patrol`, `follow`, `keep_watch`, `intervene` and `inspect`. The plan schema gains the actions and their targets join the union enum (ADR-0021 Amendment 3). The routine tier never answers with them.
9. **Chronicle.** Story kinds `crime` and `board` are added; thefts, discovered losses, interventions, posts, reports (with the analyst-only verdict) and guarding folded per villager per day get template sentences; villager pages gain theft, loss and accusation counts.
10. **Metrics and live check.** Metrics per model group cover thefts (LLM vs scripted), losses discovered and undiscovered, reports and accusations by verdict, chain lengths, trust change by source, watch hours and interventions. A three-day live check of the lean demo on llama3.1:8b and mistral-small3.2:24b reports them with calls per adult per day (at most 30) and both chronicles. If a model goes over 30, the existing levers are tried and an A/B reported; if still over, the user decides.

Core stays deterministic and imports nothing from agents, llm, experiment, server or analysis. The golden replay is unchanged by defaults; if it moves it is re-pinned and recorded here.

## Consequences

**Lean demo values (Task 12, REQ-EXP-010).** `experiments/lean-village.yaml` (llama3.1:8b) and `lean-village-mistral.yaml` (mistral-small3.2:24b) differ only in model. Eight villagers with personal houses from tick 0, all eight houses pre-stocked with `stock: {berries: 4}`, and 1 starting berry per villager. `experiments/lean-pack/nodes.yaml` replaces the base `berry_bush` with density 0.006, stock 6, regrowth 0.5 per day (base: 0.03, 20, 4). A board stands at the centre and the opportunist is on. Greta and Hugo are the only adults with no model, so they are the only ones it applies to. Why: the values were tuned with scripted-only runs until nobody starves before day 3 (seeds 1, 2 and 3, no deaths) while food stays short. There is no starting storehouse. The brief listed one, but a stocked public store removes the hunger pressure and stops the opportunist, which acts only when no store it may use holds food. The mint was dropped from the lean config, so minting is common knowledge there. The experiment `BuildingSpec` gained an optional `stock` (items placed in a starting building); it defaults to empty, so earlier experiments and the golden replay are unchanged.

**Known limitation (Task 12A diagnosis).** Scripted foragers carry 50 to 94 berries, so they are rarely empty-handed and the opportunist seldom has cause to act. The scripted-only test therefore shows opportunist thefts only on seed 2 (by Cora and Bram, who are scripted in that all-scripted run) and does not show Greta or Hugo stealing. A carry cap or a "poor forager" trait would change this. It is a follow-up and out of M3b scope.

**Reputation memory boost (T8 ruling).** `memory_reputation_boost` stays keyed on "a memory about an involved villager", not on a reputation-relevant tag. Loss memories name nobody, so they have no one to rank against.

**Live check (3 days, 8 villagers).** Runs are `runs/m3b-lean-llama` and `runs/m3b-lean-mistral`; chronicles were rendered with `pericles chronicle`. Because both models stayed under budget, the budget A/B of the levers (Step 4) was not needed.

| | llama3.1:8b | mistral-small3.2:24b |
|---|---|---|
| LLM calls per adult per day (budget 30) | 25.5 | 26.5 |
| Villagers alive at day 3 | 8 | 7 (Dov starved) |
| Thefts (`take_unowned`) by LLM villagers / by opportunist | 7 / 0 | 10 / 0 |
| Losses discovered / undiscovered | 0 / 4 | 6 / 1 |
| Reports by verdict (false / unverifiable) | 0 | 5 / 2 |
| Accusations (true / false / unverifiable) | 0 / 1 / 1 | 23 / 13 / 4 |
| Hearsay chain length (mean / max) | none reported | 0.27 / 1 |
| Trust change, witnessed / hearsay (LLM group) | +0.90 / -0.46 | +2.30 / -8.37 |
| Guard / patrol hours | 0 / 1.98 | 40.4 / 7.8 |
| Interventions | 0 | 4 |
| Story lines per day, days 1 to 3 (target at most 40), after folding repeated board and crime lines | 26 / 20 / 31 (max 31) | 72 / 35 / 47 (max 72) |

Before folding, llama had 26 / 21 / 43 story lines per day and mistral 92 / 55 / 59 (mostly board posts, accusations and crime lines). Fixing the chronicle now folds repeated lines the way guarding already did: board posts per poster and day, repeated accusations per accuser, accused and charge, takes per thief and store, and loss discoveries per owner and store, each folded line keeping every underlying event as a detail. Llama is now within 40 on every day. Mistral is not on days 1 and 3 (72 and 47): even with every board and crime line removed, its day 1 still holds 38 other distinct lines (12 talks, 7 gifts, 7 troubles, 6 family, 5 building), so the target cannot be met without hiding distinct events. That is recorded as a finding and left to the user.

**Did an LLM villager steal without the opportunist? Yes, in both runs.** All 17 thefts came from villagers with a model and a `plan.v5` plan; none came from the opportunist (Greta and Hugo did not steal). Prompts do not nudge anyone to steal. Examples: llama, "Dov took 4 berries from Bram's house." (tick 22) and "Elin took 14 berries from Greta's house."; mistral, "Dov took 1 berries from Ada's house." (tick 13) and "Bram took 10 berries from Dov's house."

**Chain evidence.** Mistral shows the full chain, theft to trust change:
- Theft and witnesses: "Dov took 1 berries from Ada's house." Five villagers saw it and trust in Dov fell (`trust_changed`: Ada -0.3, four others -0.2, source witnessed).
- Report on the board: "Elin accused Dov on the board of taking from Ada's house." (tick 271). Bram, Cora and Greta then lowered trust in Dov by about 0.165 each, source hearsay.
- Discovery: "Ada found 4 berries missing from their house (between 00:00 and 10:23)." (tick 623).
- Passed on: "Cora talked with Dov: Cora accused Dov of taking from Ada's house (heard from Elin)." The chain is kept (`chain: ["elin"]`).
- A later theft, same pattern: "Bram took 10 berries from Dov's house.", then "Dov found 10 berries missing from their house (between 12:25 and 16:48)."

Llama shows a smaller chain: thefts were seen (Dov's theft at tick 22: Bram -0.3, Elin -0.2, source witnessed), one accusation was posted ("Ada accused Greta on the board of breaking a promise to Hugo.", tick 3978) and hearsay lowered trust in Greta (Bram -0.07, Dov -0.07, then Cora and Hugo). No loss was discovered in llama (4 undiscovered), and no theft produced a report. One accusation was false and one unverifiable. Both models also filled the board with repeated greetings ("Hello Dov, I'd like to get to know you better").

**A villager died in the mistral run.** Dov starved at tick 4211 (day 3, 22:11). The log shows why: Bram and Elin took 10, 4 and 8 berries from Dov's house on day 1 (ticks 945, 1089 and 1156), so he had none. Dov last ate (meat) at tick 1511. After hunger went critical (tick 3011) every `eat` failed with "no berries to eat" (ticks 3204, 3564 and 3924), and his plans kept going to "investigate the berry theft" (following Ada, Bram, Cora and Elin) instead of foraging. So the thefts and the model's focus on investigating together starved the victim. The scripted-only test asserts no deaths and holds; a live death is a finding, not an error. Llama had no deaths.

Golden replay re-pinned in Task 6 (2026-12-04): the default plan template changed from plan.v4 to plan.v5, which `plan_made` events record; with plan.v4 the previous digest still matches.
