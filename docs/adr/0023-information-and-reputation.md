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

To be filled in by the M3b live check (plan Task 12).

Golden replay re-pinned in Task 6 (2026-12-04): the default plan template changed from plan.v4 to plan.v5, which `plan_made` events record; with plan.v4 the previous digest still matches.
