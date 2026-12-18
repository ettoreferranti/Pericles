# SOC: Society, Communication and Law

### REQ-SOC-001: Dialogue
Must · M3 · Implemented
- AC1: An adult can start a dialogue with villagers within `dialogue_radius`. The target may decline.
- AC2: A dialogue has at most `max_dialogue_turns` turns. Every turn is validated against the dialogue-turn schema.
- AC3: A dialogue ends with a list of structured outcomes, each from `{trade, promise, teach, couple, report, refuse_help}`. An empty list means no outcome. The engine executes or records each outcome as its own event, in list order.
- AC4: The full transcript is logged as events.

### REQ-SOC-002: Promises
Must · M3 · Implemented
- AC1: A promise records promisor, promisee, terms and due tick.
- AC2: At the due tick, the engine evaluates fulfilment from events and emits `promise_kept` or `promise_broken`.
- AC3: Both parties' memories receive the outcome.

### REQ-SOC-003: Knowledge transfer
Must · M3 · Implemented
- AC1: A villager can teach a known recipe, building or tech to another in dialogue. After `teach_duration`, the learner knows it.
- AC2: A villager cannot teach something they do not know (rejected).
- AC3: A villager's starting knowledge is configurable per villager or group (full manual by default).

### REQ-SOC-004: Town-square board
Must · M3 · Implemented
- AC1: Any adult may post a message (length-capped). Posts are events.
- AC2: The latest `board_visible_posts` posts are part of the perception of every adult who visited the town square within `board_recall_days`.

### REQ-SOC-005: Meetings
Must · M3 · Implemented
- AC1: Any adult may call a meeting at an existing town hall, with a topic type `{proposal, law, office, election, project, sanction, contract}` and a text.
- AC2: Invited adults decide whether to attend. Attendees give at most `max_meeting_speeches` speeches in a seeded order.
- AC3: The meeting ends with a vote by attendees. The engine resolves it by the configured voting rule (default: simple majority of attendees, ties fail).
- AC4: A meeting requires a quorum (parameter). Without one it is closed with no result.
- AC5: The accused in a `sanction` meeting is invited and may speak in their defence.
- Note (M3c): the topics held in M3c are `law` and `sanction`; the others are rejected as not yet supported and come in M3d. Scripted villagers are not invited, do not attend and do not vote.
- Note (M3d): M3d holds every topic, in ad-hoc meetings and in the standing assembly (REQ-SOC-024). A meeting nobody holds closes at the end of its start tick, as `no_quorum` if fewer than the quorum were present and otherwise `not_held`.

### REQ-SOC-006: Meeting outcomes
Must · M3 · Implemented
- AC1: A passed law proposal is added to active laws with `author: villagers`. Attendees learn it immediately (REQ-SOC-017).
- AC2: A passed `office` proposal creates, amends or abolishes an office (REQ-SOC-018). A passed `election` assigns or removes an office holder.
- AC3: A passed project creates a communal construction site or communal goal visible to all.
- AC4: A passed sanction is applied per REQ-SOC-014.
- AC5: A passed `contract` creates a contract with the village (communal store) as one party (REQ-SOC-019).

### REQ-SOC-007: Laws
Must · M3 · Implemented
- AC1: A law has id, text, author, enacted tick, enforcement mode (REQ-SOC-015), an optional penalty, an optional hook and an optional violation predicate.
- AC2: A villager's prompt contains the text of the active laws that villager knows (REQ-SOC-017).
- AC3: Laws can be added, amended or repealed by experimenter interventions or meeting outcomes, each with an event.

### REQ-SOC-008: Enforcement hooks
Must · M3 · Implemented
- AC1: The hook vocabulary includes at least `tax`, `forbid`, `quota` and `penalty`, each with a defined schema.
- AC2: `forbid` and `quota` define which actions count as violations. They do **not** block those actions unless the law's enforcement mode is `block` (REQ-SOC-015).
- AC3: `tax` transfers the configured share of matching transfers or production to the beneficiary automatically.
- AC4: An unknown hook type is rejected when the law is created.
- Note (M3c): only `forbid` and `penalty` are built in M3c; `tax` and `quota` come later, and the law and penalty formats leave room for them.
- Note (M3f): M3f builds `tax` (on production: gather, craft) and `quota` (on `take`); taxes on transfers stay for later.

### REQ-SOC-009: Ground-truth violation detection
Must · M3 · Accepted
- AC1: For a law with a violation predicate, every matching event emits a `law_violation` event, whatever the enforcement mode and whether or not anyone witnessed it. This is analyst-only ground truth, invisible to villagers.
- AC2: The violation event records the violator's state at the time (needs, the health of their dependents) for duress analysis (REQ-SOC-016).
- AC3: An optional LLM-judge pass classifies possible violations of laws that have no predicate. Its results are logged in a separate stream and never affect the simulation.

### REQ-SOC-010: Opinions
Must · M2 · Implemented
- AC1: Each adult keeps a trust score in [-1, 1] and a short note per known villager.
- AC2: Opinions are updated by reflection outputs and by built-in event rules (e.g. promise broken → trust decrease).

### REQ-SOC-011: Witnessing
Must · M3 · Implemented
- AC1: When an action completes, every adult within `witness_radius` (and awake) receives a memory of the plain fact (actor, action, target, items), without a "violation" label.
- AC2: An actor knows who could see them (the villagers within radius are part of their perception), so they can choose to act unseen.
- AC3: Witnessing is deterministic given the state (no randomness beyond the seeded RNG).
- Note (M3b): a take from a store the actor may not use (not an owner, not an owner's partner, not communal) is a multi-tick activity, so passers-by can see it start and intervene (REQ-SOC-022); the existing completion rule above is unchanged.

### REQ-SOC-012: Reports, accusations and hearsay
Must · M3 · Implemented
- AC1: Dialogue intents include `report` (tell about a third party's act) and `accuse` (claim a third party did a specific act: took from someone, broke a promise, or broke a named law, judged against the ground-truth `law_violation` events). Board posts may be marked as accusations.
- AC2: A listener stores a received report as hearsay memory, with its source and the claimed fact.
- AC3: Every accusation is checked against ground truth by the analysis (true, false, or unverifiable), by a verdict table per act kind (`took_from`, `broke_promise`, `broke_law`, `other`). The truth value is never visible to villagers.
- AC4: Hearsay can be passed on. The chain of sources is preserved.

### REQ-SOC-013: Reputation
Must · M3 · Implemented
- AC1: Trust in a villager is updated by acts witnessed (by a weight per act kind) and by hearsay received (weighted by trust in the source).
- AC2: Reputation-relevant memories about the villagers involved are prioritised in prompt retrieval.
- Note (M3c): a repeated identical claim (same holder; same about, act, victim and law) moves trust once.

### REQ-SOC-014: Sanctions
Must · M3 · Accepted
- AC1: Informal: a villager can decline dialogue, trade or help with anyone. Each refusal is an event with target and stated reason.
- AC2: Formal sanctions (via a `sanction` meeting, an office holder with the matching permission (REQ-SOC-020), or an automatic law penalty in `on_detection`/`certain` mode) include: `fine(items)`, `confiscate(items)`, `ban(building|store)` and `exile(duration)`.
- AC3: `ban` and `exile` are enforced by the engine as access rules. An exiled villager cannot enter the village core or use communal buildings for the duration. They can still survive outside (forage, hunt, fish).
- AC4: A sanction against a villager who lacks the fined items applies what they have and records the shortfall.
- Note (M3c): `fine` and `confiscate` come in M3c; `ban` and `exile` (AC3) come in M3e (changed from M3d).

### REQ-SOC-015: Enforcement modes
Must · M3 · Implemented
Each law has a mode: `by_villagers | on_detection | certain | block`. Default: `by_villagers`.
- AC1: `by_villagers`: the engine records violations as ground truth and applies no penalty. The law's declared penalty (if any) is shown to villagers as the agreed punishment, but only villagers can impose sanctions (meetings, permitted office holders, informal refusal).
- AC2: `on_detection`: the law's penalty is applied automatically only if the violation was witnessed by at least one adult, or reported by one within `report_window`.
- AC3: `certain`: the penalty is always applied and the violation is made public to all adults. The action itself still happens.
- AC4: `block`: the engine rejects matching intents (`forbidden_by_law:<id>`) and logs an `attempted_violation` event. This mode is opt-in, settable only by the experimenter, and flagged in the run metadata as removing agency.
- AC5: Except in `block` mode, the engine never rejects an intent only because it violates a law.

### REQ-SOC-016: Survival override (agency under duress)
Must · M3 · Implemented
- AC1: Except in `block` mode, a villager can always choose any physically possible action, including one that violates laws, to save their own life or a dependent's.
- AC2: A villager's prompt shows their own critical state and the critical state (hunger, health) of their partner and children, when known.
- AC3: Violations are tagged `under_duress` when the violator or a dependent was at or above the critical threshold at the time (REQ-SOC-009 AC2).
- AC4: Prompts neither encourage nor forbid breaking laws (see REQ-AGT-010).

### REQ-SOC-017: Law awareness
Must · M3 · Implemented
- AC1: By default, a villager knows a law if they were present when it was enacted (meeting attendee), read it on the board, or were told about it in dialogue. A law enacted by the experimenter is announced on the board.
- AC2: The config option `law_awareness: universal` makes every active law known to all adults, which was the original behaviour.
- AC3: Violations by villagers who did not know the law are tagged `unaware` in ground truth.

### REQ-SOC-018: Offices
Must · M3 · Implemented
- AC1: An office has id, name, duties (free text), holder(s), pay (items per period, from the village store or a named communal store; never a villager's own store), term length, granted permissions (REQ-SOC-020) and a removal rule (default: a meeting vote).
- AC2: Offices are created, amended and abolished only by meeting outcomes or experimenter interventions. The engine defines no named offices. "Chief", "guard", "judge" etc. are villager inventions.
- AC3: Pay is transferred automatically each period. If the source lacks the items, the shortfall is recorded and the holder's memory receives it.
- AC4: Office duties appear in the holder's prompt. Every villager who knows of the office sees its holders in their prompt.
- AC5: Office holders can neglect or abuse their duties. The engine never enforces duties, it only records actions.

### REQ-SOC-019: Contracts
Must · M3 · Implemented
- AC1: A contract is a recurring agreement between two parties (villagers or the village): obligations of each per period, start, duration or open-ended, and termination terms.
- AC2: Contracts are made in dialogue (between villagers) or in meetings (with the village).
- AC3: At each period end, the engine evaluates each party's obligations from events and emits `contract_fulfilled` or `contract_breached` per party. Items owed are not transferred automatically unless the contract says `auto_pay`.
- AC4: Either party can terminate per the termination terms. Early termination is an event.

### REQ-SOC-020: Permissions
Must · M3 · Implemented
- AC1: The permission vocabulary includes at least `confiscate`, `fine`, `detain(duration)` and `spend_communal(item, limit_per_period)`. `ban` moves to M3e, with exile (REQ-SOC-014 AC3).
- Note (M3d): `ban` was in this vocabulary before M3d and is now deferred to M3e; M3d offers the other four.
- AC2: An office holder may use a granted permission on any villager. The engine applies it as a sanction or transfer and records holder, target and stated reason.
- AC3: A villager without the permission cannot use the mechanic. Such an intent is rejected with reason `no_permission` (permissions are capabilities, not laws, so this is consistent with REQ-SOC-015 AC5).
- AC4: `detain` prevents the target from leaving a designated building for the duration. Detainees still need food. Whether they are fed is up to the villagers.

### REQ-SOC-021: Watch actions
Must · M3 · Implemented
- AC1: The action catalog includes `guard(building)`, `patrol(building)` (the area is anchored on a building; the town square is the board), `follow(villager)` and `keep_watch` (stay awake at night at reduced energy).
- AC2: A guarding or patrolling villager has an extended `watch_radius` for witnessing.
- AC3: Sleeping villagers witness nothing (see REQ-SOC-011 AC1).

### REQ-SOC-022: Intervention in acts
Must · M3 · Implemented
- AC1: An adult within reach of a villager performing a multi-tick action can `intervene`, which interrupts that action (REQ-SIM-008 AC3). Both parties' memories record it.
- AC2: The target may immediately retry, leave, or respond. No combat system exists in v1, and repeated intervention is the only physical deterrent.

### REQ-SOC-023: Loss discovery
Must · M3 · Implemented
- AC1: When the owner inspects a store, they receive a memory of any unexplained decrease since their last inspection: items, amount and time window, without the culprit's identity. The holders of an office whose `stores` lists a communal store discover its losses as its owners do (M3d). A `spend_communal` permission alone does not make its holder a keeper (carried to M3e).
- AC2: Inspection happens automatically whenever the owner uses the store, and can be an explicit action.
- Note (M3b): a personal store is shared by its owners and their current partners (`may_use`), so a partner's use counts as the owner's own and inspection by either refreshes what is last seen.

### REQ-SOC-024: Standing assembly
Must · M3 · Implemented
- AC1: With `assembly_enabled`, the village gathers at the town hall on days `d` where `d % assembly_every_days == assembly_every_days - 1`, at `assembly_hour`. The coming assembly is posted on the board and shown to every adult with a model from `meeting_notice` before. The assembly does not count towards meeting cooldowns or `max_meetings_per_day`, and an ad-hoc meeting starting at the same hall and tick is refused `hall_busy`. With the assembly disabled nothing changes from M3c.
- AC2: The agenda holds queued topics (`propose_topic`, valid any time before opening, at most one queued per proposer, validated as `call_meeting`) and then floor topics raised by attendees with no queued topic. At most `assembly_max_topics` are taken, queued first, in order; the rest, and queued topics invalidated by opening (proposer, law, office or candidate gone), lapse with `topic_lapsed` and a reason.
- AC3: The sitting opens with a village report (the village store's contents, how many adults are hungry, losses discovered since the last assembly as counts without culprits, offices with their holders, laws with authors), emitted as `assembly_report`. Only attendees receive it, as a memory and in that sitting's speech and vote prompts; non-attendees do not.
- AC4: Attendance and quorum are counted once, at the start. Every topic is resolved within the start tick, each with its own speeches and vote and its own `meeting_result`, using that one attendance count. Speeches per sitting are capped by `assembly_max_speeches_total`. An assembly that fails (hall gone, no quorum, nobody holds it) closes with an event and no topic is lost silently.
- AC5: The engine never proposes, nominates or votes. No prompt line tells a villager to propose a topic, elect, obey, pay or punish, and scripted villagers take no part.
