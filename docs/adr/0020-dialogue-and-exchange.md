# ADR-0020: Dialogue, exchange, promises, teaching and witnessing

- **Status:** Accepted
- **Date:** 2026-11-28
- **Spec:** [Pericles design](../superpowers/specs/2026-11-22-pericles-design.md) §5.4
- **Builds on:** ADR-0018 (plan minds), ADR-0019 (memory, reflection and opinions)

## Context

M3a lets villagers talk, trade, give, promise and teach one another, and notice what others do (REQ-SOC-001 and following). Villagers so far act alone and see one another only through events. Dialogue is an LLM-driven exchange, but items, promises and lessons change world state, so they must stay in `pericles.core`, deterministic and replayable, while the conversation itself lives in `pericles.agents`.

## Decision

1. **`Converse` intent.** A dialogue ends in an ordered list of outcomes applied by the engine in list order. Outcomes are atomic: if one cannot apply, none of the list is applied and the dialogue ends without effect.
2. **`Give`.** One villager hands items to another within `dialogue_radius` (Manhattan). It is the only transfer between villagers apart from a trade outcome.
3. **Promises.** Terms are items only, owed by the promisor to the promisee, with a deadline no further than `max_promise_days`. A promise is judged by the gifts and trades between the two before the deadline: delivered in full it is kept, otherwise broken.
4. **Lessons.** A lesson is scheduled in core and takes `teach_hours`. The learner gains the teacher's knowledge when it ends.
5. **One tick per dialogue.** A dialogue is resolved within a single tick. `dialogue_turn_minutes` per turn is charged to the initiator only.
6. **Agreement protocol.** Outcomes need both parties' agreement as set out in the M3a plan (Task 5).
7. **Witnessing.** Villagers also remember events they see that are not notable: `witness_importance` names the kinds and their importance, and `witness_radius` the distance. Notable memories are unchanged.
8. **`report` and `accuse`.** Both are recorded as memories only, for now. They change no state.
9. **Restricted knowledge and starting buildings.** Some knowledge is restricted so that teaching has something to pass on, and the start can give buildings (Task 8).
10. **Budget.** Defaults: `max_dialogue_turns` 6, `dialogues_per_day` 2, `dialogue_radius` 3, `teach_hours` 4, `max_promise_days` 7. The `dialogue` trigger joins `DEFAULT_TRIGGERS`; the new memory kinds and the promise opinion rules (`promise_kept` +0.1, `promise_broken` -0.3) get their importances in `agents`.

## Consequences

- Dialogue adds LLM calls, bounded by `max_dialogue_turns * dialogues_per_day` per villager per day and counted in the ADR-0019 budget.
- Because outcomes are atomic and ordered, a dialogue can fail cleanly and replays bit-exactly.
- Recording `report` and `accuse` without effect leaves room to give them consequences later without changing the dialogue format.
- Every number above is a setting, so experiments can vary them.
