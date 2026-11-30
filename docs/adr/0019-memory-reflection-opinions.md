# ADR-0019: Memory, reflection and opinions

- **Status:** Accepted
- **Date:** 2026-11-28
- **Spec:** [Pericles design](../superpowers/specs/2026-11-22-pericles-design.md) §5.2, §5.3
- **Builds on:** ADR-0017 (gateway), ADR-0018 (plan minds)

## Context

M2c gives villagers memory, a daily reflection, opinions of one another and an LLM call budget (REQ-AGT-006, REQ-AGT-007, REQ-SOC-010, REQ-NFR-004). On 2026-11-27 the user decided that embeddings come from Ollama `nomic-embed-text` through the gateway and are cached. A live run on 2026-11-28 made 16.2 calls per adult per day with plan minds alone, so the budget has to be measured from the start. Runs must still replay bit-exactly and resume mid-day, and `pericles.core` must stay free of all of this.

## Decision

1. **Notable events.** The kinds, and their default importance (1..10, `agents.memory_importance`), are: died 9, born 7, couple_formed 7, couple_proposed 5, couple_proposal_expired 4, conceived 6, pregnancy_lost 8, came_of_age 5, building_completed 4, technology_learned 5, moved_in 4, inherited 5, need_critical 6, tool_broken 3.
   - **Witness rule:** a living villager remembers an event if it is named in it, is the partner, parent or child of someone named, or is within `perception_radius` (Manhattan) of the last-known position of someone named. `building_completed` is witnessed near the building. `need_critical` and `tool_broken` are remembered only by their actor. Children form memories too.
   - **Cap:** `memory_max` per villager; the lowest importance goes first, then the oldest.
   - **Death:** a dead villager's own memories, opinions and goals are pruned. Others keep their memories of the dead.
2. **Score.** `recency = decay ** hours_since`, `importance = importance / 10`, `relevance = (cos + 1) / 2` when the query and the memory both have a nonzero vector, else 0. The score is `w_recency * recency + w_importance * importance + w_relevance * relevance`, plus `memory_reputation_boost` when the memory is about a villager involved in the situation. The top `memory_top_k` are shown, ordered by score, then tick (newer first), then text.
3. **Storage.** Snapshots hold memory text, importance, tick, subjects and source, never vectors. After a resume the vectors are fetched again from the gateway cache.
4. **Embeddings in the call log.** An embedding batch is one backend call and one `calls` row with `kind = "embed"`. The embedder is configured under `llm.embedder`, and cached like completions. In replay mode a miss is a `CacheMiss`. An embedding failure leaves the memory store unchanged: embedding comes before any change.
5. **Without an embedder,** relevance is 0 and recall runs on recency, importance and reputation. `check_models` also checks the embedder's model, and rejects an MLX embedder (MLX has no embeddings).
6. **Ownership.** The Controller owns one `Social` (memories, opinions, goals, last-known positions), shared by all plan minds, and receives the embed function. Memories are not engine events, so the golden event digest is unaffected by memory formation.
7. **Reflection.**
   - **Schedule:** once per in-game day at `agents.reflection_hour`, each plan mind sends one batched call for all its living adults, before prompts for planning are prepared. Children do not reflect; they keep their memories and reflect from the first adult evening.
   - **No retries.** Invalid output is skipped, `Social` is left unchanged, and a `reflection_invalid` event is logged.
   - **Limits:** more than `reflection_max_memories` memories or `reflection_max_goals` goals is invalid, and so is a blank goal or memory text. Goals are cut to `reflection_goal_chars` (default 120).
   - **`trust_delta`** beyond `opinion_max_delta` is clamped, not rejected. Trust stays in [-1, 1]. A second update about the same villager makes the reflection invalid, so updates cannot add up past the cap.
   - **The dead and the unknown:** an update about a dead villager is dropped. An update about an id that never existed, or about the villager itself, makes the whole reflection invalid.
   - **Atomicity:** the new memory texts of every valid reflection in a batch are embedded in one call before any is applied; if that raises, nothing in the batch is applied. In live mode an embedder failure (`BackendError`) does not raise: the memories are stored without vectors and score relevance 0. In wait mode `BackendUnavailable` still stops the run.
   - **Ids:** the reflection prompt lists the villagers it knows of (named in its recent memories, held an opinion of, family, in sight) as `Name (id)`, sorted by id, and its recent memories are trimmed oldest first.
8. **Opinion rules are config-driven.** `agents.opinion_rules` maps an event kind to a trust change. For a rule the villagers named by the event adjust their opinion of each other, except `couple_proposal_expired`, where only the proposer adjusts. Defaults: `couple_formed` +0.3, `couple_proposal_expired` -0.1. Promise rules arrive with M3 as new entries.
9. **Prompt.** `plan.v3` adds three sections: `Your goals` (never trimmed), `What you remember` (trimming rank 3, lowest score trimmed first) and `What you think of others` (rank 4). Ranks become recipes 1, nearby 2, memories 3, opinions 4, stores 5, family 6, belongings 7. `plan.v3` is the default; `plan.v2` stays loadable.
10. **Budget.** `llm_calls_per_adult` is the count of `calls` rows whose kind is not `embed`, cached or not, per adult per day. Cache hits count so a replay reports the same number as the run it replays. `llm.budget_per_adult_day` (default 20; 30 since ADR-0021 Amendment 2) is what the end-of-run line compares against (REQ-NFR-004).

## Consequences

- Planning costs one embedding call per tick with asking villagers or new memories, and reflection adds one generation call per adult per day. Embedding calls are cheap and excluded from the budget; reflection counts.
- Dropping vectors from snapshots keeps them small and engine-agnostic, at the cost of re-embedding every held memory after a resume: in replay mode that is a burst of cache hits, but in record mode the resumed run re-embeds them through the backend.
- A reflection that fails is lost, not retried: one day's thoughts for one villager. The next evening tries again.
- Memory text is whatever the notable table says, so changing a template changes embeddings and cache keys.
- Hearsay memories (source `hearsay`) have a place in the model but are produced only once dialogue exists (M3).
- Live check (llama, 3 days, `experiments/llm-village.yaml`, 8 villagers at day 3): 15.7 LLM calls per adult per day against the budget of 20, made up of 359 plan calls and 18 reflection calls. The 189 embed calls are excluded from the budget. There were 18 reflections: 16 `reflected` and 2 `reflection_invalid` (11%, under the 20% limit). Both invalid ones gave a name where an id was required ('Bram', 'Elin'). The reflection prompt now lists known villagers as Name (id) to fix this; that fix came after the run, so the next live run should confirm it. The run also had 0 deaths, 9 buildings completed, 2 needs that became critical and 38 `plan_invalid`.
