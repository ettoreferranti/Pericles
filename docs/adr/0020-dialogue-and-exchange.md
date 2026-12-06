# ADR-0020: Dialogue, exchange, promises, teaching and witnessing

- **Status:** Accepted
- **Date:** 2026-11-28
- **Spec:** [Pericles design](../superpowers/specs/2026-11-22-pericles-design.md) §5.4
- **Builds on:** ADR-0018 (plan minds), ADR-0019 (memory, reflection and opinions)

## Context

M3a lets villagers talk, trade, give, promise and teach one another, and notice what others do (REQ-SOC-001 and following). Villagers so far act alone and see one another only through events. Dialogue is an LLM-driven exchange, but items, promises and lessons change world state, so they must stay in `pericles.core`, deterministic and replayable, while the conversation itself lives in `pericles.agents`.

## Decision

1. **`Converse` intent.** A dialogue ends in an ordered list of outcomes applied by the engine in agreement order. Outcomes are atomic: if one cannot apply, none of the list is applied and the dialogue ends without effect.
   - **Rejected whole:** a `Converse` is rejected (`partner_gone`) if the partner is dead, asleep, or beyond `dialogue_radius` (Manhattan) when the engine runs it. Nothing moves.
2. **`Give`.** One villager hands items to another within `dialogue_radius`. It is the only transfer between villagers apart from a trade outcome.
3. **Promises.** Terms are items only, owed by the promisor to the promisee, with a deadline of `due_days` (1..`max_promise_days`).
   - **Deliveries are cumulative.** Every gift or trade from the promisor to the promisee from the promise's tick through its due tick counts, up to what is owed, oldest promise first. The promise is judged at the due tick: delivered in full it is kept, otherwise broken.
   - **Voiding:** a promise whose promisor or promisee dies before the due tick closes as `promise_void` and is not judged.
4. **Lessons.** A lesson is scheduled in core and takes `teach_hours`. The learner gains the teacher's knowledge when it ends. A lesson whose teacher or learner dies closes as `lesson_void`.
5. **One tick per dialogue.** A dialogue is resolved within a single tick. `dialogue_turn_minutes` per turn is charged to the initiator only. Each villager is in at most one dialogue per tick; pairs are taken in initiator-id order.
6. **Agreement protocol.** Each turn carries an intent.
   - `offer` opens a trade, a gift (an empty `get`) or a couple proposal (`terms.partner`). `promise` opens a promise to give items within `due_days`. `teach` with `about` opens a lesson.
   - `accept` by the other party closes the open proposal into an outcome; `reject` closes it with none. Outcomes run in agreement order.
   - `refuse_help`, `report` and `accuse` are recorded as notes only, for now; they change no state.
   - If the partner's first turn is `leave`, that is a decline. The dialogue ends on `leave` or after `max_dialogue_turns` turns.
7. **Witnessing.** A villager gets a witnessed memory of an event if it is a living, awake adult other than the actor within `witness_radius` (Manhattan) of the actor. The witnessed kinds and default importances (`agents.witness_importance`) are `item_taken` 3, `item_deposited` 2, `work_done` 2 and `delivered` 2. A kind not listed is not witnessed. Notable memories are unchanged.
8. **`report` and `accuse`** are recorded only (see 6).
9. **Restricted knowledge and starting buildings.**
   - `knowledge.restricted` ids are outside the common manual: only villagers whose `knowledge` lists them can use them. The default is none, which keeps today's full manual.
   - Starting `buildings` are placed complete near the start.
   - Why: teaching needs something to pass on, and whether a Mint exists and who knows minting are run parameters (REQ-SOC-003 AC3, REQ-ECO-003 AC3).
10. **Budget defaults.** `max_dialogue_turns` 6, `dialogues_per_day` 2, `dialogue_radius` 3, `teach_hours` 4, `max_promise_days` 7. The `dialogue` trigger joins `DEFAULT_TRIGGERS`. The new memory kinds get their importances in `agents.memory_importance`, and the promise opinion rules are `promise_kept` +0.1 and `promise_broken` -0.3.

Amended on 2026-11-28 (M3a Task 7 review):

- **Agreements run first.** In `Engine.step`, the tick's `Converse` intents are applied before every other intent, in actor-id order. The remaining intents are then shuffled and applied as before. The duplicate, unknown and too-young checks still apply to every intent. Why: an agreement is executed against the state the dialogue saw. Otherwise a partner's same-tick `Sleep` could void it as `partner_gone`, and an `Eat`, `Craft` or `Give` could spend the goods so the trade fails as missing. A tick with no `Converse` shuffles exactly as before.
- **The `dialogue` trigger fires when the busy time ends.** A dialogue that agreed or noted something sets `dialogue_at = start + turns x dialogue_turn_minutes` for both parties. This value is saved with the plan record; a snapshot without it loads as none. The trigger joins the villager's pending triggers on the first tick at or after `dialogue_at` on which the villager is due. The initiator's `talk` step completes at the same point, so the re-plan comes after it and not in place of it. The partner, who is not busy, is made due by `dialogue_at`.

Amended on 2026-11-29 (M3a final review):

- **Outcomes are applied one by one (amends §1).** §1 and the first Consequences bullet said the list is all-or-nothing. It is not. The engine applies the outcomes in list order, and each outcome is atomic on its own: a failing outcome emits its own `*_failed` or `*_rejected` event and moves nothing, and the rest still run. Only `partner_gone` rejects the whole `Converse`. This is what `test_outcomes_run_in_list_order` pins. A promise can therefore be recorded although a paired trade failed.
- **Partner offers carry no goods.** An offer that sets `partner` together with `give` or `get` is invalid at turn time: on agreement only the couple would form and the goods would be dropped silently.
- **Couples by dialogue follow the courting rules (ADR-0015 §6).** A `partner` offer is valid only when `agents.couples` is on, both parties are adults, neither has a partner, and `rules.compatible` holds. The engine also checks the pairing on `CoupleOutcome` (exactly one of the pair has `bearing_sex`; otherwise `couple_failed` with reason `incompatible`), so the core path does not depend on the agent layer. The `couples` setting stays an agent-layer check, because the core does not know it.
- **`dialogue.v2` replaces `dialogue.v1` as the default (ADR-0018 §8: a version pins the text).** v1 is unchanged. v2 shows the speaker's goals and, to the initiator only, the goal of the plan that holds the `talk` step ("Why you came to talk", carried through the talk request into `Talk.reason`; it is not snapshotted, because a `Talk` lives within one tick). It lists the valid item ids, says to `leave` once there is nothing more to gain, says that a proposal binds only when the listener answers `accept`, and shows `"partner": false` in the terms shape. Whether the other party's goods are shown stays private.

Amended on 2026-11-29 (M3b-0 live check, REQ-ECO-002 AC4):

- **Turns are checked against the speaker's own goods.** An `offer` whose speaker does not hold what they give, an `offer` with the same item in `give` and `get`, and an `accept` whose speaker does not hold what the open offer asks of them are invalid turns, so the model is told why ("you have 0 fish, not 2") and retries. Each speaker is checked only against their own inventory, so a turn never reveals what the other party holds. A `promise` gives later and is not checked. Why: in the M3b-0 mistral run (`runs/m3b0-mistral`), 3 of 4 agreed trades failed at execution (`missing:…`, `carry_limit:…`), and 6 of 22 offers swapped an item for itself; both gaps predate M3b-0 (the M3a baseline lost 2 of 9 agreements the same way and had 11 of 23 same-item offers). The engine still re-checks at execution (REQ-ECO-002 AC2), so carry limits and same-tick changes still fail there.

Amended on 2026-12-04 (M3b, REQ-SOC-012):

- **Reports and accusations carry a claim; `dialogue.v3` is the default.** A `report` or `accuse` turn names `about` (never the speaker; the listener is allowed), `act` (`took_from`, `broke_promise` or `other`; required) and optionally `victim` (anyone known, the dead included). The `reported` event gains `act`, `victim` and `chain`, and an accusation also emits `accused` (`via: "dialogue"`). The listener stores a `hearsay` memory with the speaker in front of the chain the speaker had the claim by (capped at `hearsay_chain_max`). v3 adds the two fields to the turn form and says act is required; v2 is unchanged.

## Consequences

- Every turn by either party is one logged call. One dialogue costs at most `max_dialogue_turns` calls, plus retries. A villager starts at most `dialogues_per_day` dialogues, and it can also be talked to by others. These calls count in the ADR-0019 budget. Live check (M3a, `runs/m3a-live`, `experiments/llm-village.yaml`, 3 days, llama3.1:8b): **the budget was breached**, with 35.5 calls per adult per day against a budget of 20 (M2c: 18.9). No settings were tuned. Calls: 707 plan, 127 dialogue, 18 reflection, 280 embed. Plan calls dominate: 707 calls for 191 plans made, because 516 plan attempts were invalid and retried (169 fell back to a default plan). The commonest errors are `gather takes no item` and `gather needs a target`, a plan-format problem that predates M3a. Dialogue: 20 started and 20 ended, all by `max_turns` (6 turns); 19 produced no outcome and 1 produced an outcome; 7 turns were invalid (5.5% of dialogue calls, under the 30% limit), mostly unknown item names such as `mint` or `rest`. No trades, promises, lessons or deaths occurred; 16 gifts, 4 couples formed, 0 `trade_failed`. Dialogues rarely converge, so a villager spends up to `max_dialogue_turns` calls per talk with little to show for it. Follow-up: cut plan retries and make dialogue end earlier before raising the budget.
- Because outcomes are atomic and ordered, a dialogue can fail cleanly and replays bit-exactly.
- Recording `report` and `accuse` without effect leaves room to give them consequences later without changing the dialogue format.
- Every number above is a setting, so experiments can vary them.
