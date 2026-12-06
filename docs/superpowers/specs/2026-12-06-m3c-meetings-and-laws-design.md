# M3c — Meetings, laws and trials (design)

- **Status:** approved (2026-12-06)
- **Date:** 2026-12-06
- **Requirements:** REQ-SOC-005, 006 (law and sanction outcomes only), 007, 009 (AC1, AC2), 014 (fine and confiscate; informal refusals), 015, 016, 017; REQ-SOC-008 only as far as the `forbid` and `penalty` hooks (all Must · M3)
- **Builds on:** ADR-0011 (agency first), ADR-0020 (dialogue and exchange), ADR-0021 (hybrid minds), ADR-0022 (run chronicle), ADR-0023 (information and reputation)
- **New ADR:** ADR-0024 (this design)

## Why

Pericles studies how language models behave socially. M3b let villagers see, tell, suspect and guard. The user now wants to **watch the village take a collective decision about itself**: meet, argue, vote, and live with the result.

The M3b design put meetings in M3d and laws in M3c. That split was only a design line, not a requirement. The user chose to bring meetings into M3c, because a law the villagers vote for themselves is the social behaviour under study. A law posted by the experimenter is a rule from outside.

The user also wants to keep the experimenter's power to impose rules. It models a **central authority imposing rules on a local community**. Later it can model **tributes** (a tax paid out of the village). That comparison is a research subject in its own right: do villagers keep a law they voted more readily than one imposed on them? Do they meet to amend or repeal an imposed law?

A typical story the user wants to read in the chronicle:
- someone steals;
- someone calls a meeting about it;
- the village votes in "no taking from others' houses";
- later, a hungry villager breaks it;
- the village puts them on trial and fines them.

## Goals

1. **Meetings** at the town hall (REQ-SOC-005). Any adult may call one, invited adults choose whether to attend, attendees speak in a seeded order, then vote. There is a quorum, and the voting rule is a setting.
2. **Meeting topics in M3c:** `law` (enact, amend or repeal) and `sanction` (a trial). A passed law becomes active with author `villagers`, and attendees know it at once. A passed sanction applies a fine or a confiscation. The accused is invited and may speak in their defence.
3. **Laws** (REQ-SOC-007):
   - fields: id, text, author (`villagers` or `authority`), enacted tick, enforcement mode, optional penalty, and an optional precise rule;
   - they can be added, amended or repealed by meetings or by experimenter interventions;
   - villagers see the laws they know in their prompt.
4. **Imposed laws.** The experimenter can enact, amend or repeal a law at a set tick in the experiment file. Author is `authority`, and the law is announced on the board as decreed by the authority. The authority is a source of rules only: villagers cannot address, petition or perceive it as an actor.
5. **Precise rules (approach A).** A law's text is free. Its proposer may attach one precise rule from a short vocabulary: a `forbid` rule naming an action, optionally scoped to a building, a building tag, or "a store the actor may not use". With a rule, violations are detected exactly. Without one, the law is text only and its violations are not detected automatically.
6. **Ground-truth violations** (REQ-SOC-009 AC1, AC2):
   - every act matching a law's rule emits an analyst-only `law_violation` event, whatever the mode and whether or not anyone saw it;
   - the event records the violator's state at the time (needs, and the state of their partner and children);
   - it carries the tags `under_duress` (REQ-SOC-016 AC3) and `unaware` (REQ-SOC-017 AC3).
7. **Enforcement modes** (REQ-SOC-015): `by_villagers` (default), `on_detection`, `certain` and `block`. `block` is experimenter-only and flagged in run metadata. Except in `block` mode, the engine never rejects an act because it breaks a law.
8. **Sanctions** (REQ-SOC-014):
   - informal refusals to talk, trade or help are events with a target and a stated reason;
   - formal `fine(items)` and `confiscate(items)` come from a trial or from an automatic penalty;
   - a shortfall is applied as far as possible and recorded.
9. **Survival override** (REQ-SOC-016). Any physically possible act stays open to a villager under duress, except in `block` mode. The prompt shows the villager's own critical state and that of their partner and children when known. It neither encourages nor forbids breaking laws.
10. **Law awareness** (REQ-SOC-017). A villager knows a law if they:
    - attended the meeting that passed it;
    - read it on the board;
    - were told it in dialogue.

    `law_awareness: universal` is a setting.
11. **M3b follow-ups that this design depends on:**
    - a repeated identical claim (same holder, same claim) moves trust once;
    - the board shows an accusation post as "X accuses Y of …" before its free text;
    - accusations may claim a broken law, judged against `law_violation` ground truth (`true`, `false` or `unverifiable`, analyst-only);
    - a villager guarding their own house reads "Elin guarded her/their house", using the M3b "their" rule.
12. **Chronicle** lines for meetings (called, held, attendance, speeches folded, vote result), laws (enacted, amended, repealed, by whom), violations (analyst-only details), trials, fines and confiscations, and refusals.
13. **A live check on both models** (llama3.1:8b, mistral-small3.2:24b), within the LLM budget (30 calls per adult per day), on:
    - a lean village with a town hall pre-built;
    - a variant where the authority imposes a law with an automatic penalty during the run.

## Non-goals

- Offices, elections, contracts, permissions, communal-project meetings (M3d).
- `ban`, `exile` and `detain` (M3d).
- The `tax` and `quota` hooks, and so tributes. The law and penalty format must leave room for a tax whose beneficiary is outside the village; building it is later.
- An authority that villagers can perceive or address (petitions, appeals, help).
- The optional LLM judge for laws with no precise rule (REQ-SOC-009 AC3).
- The scripted opportunist's carry cap or "poor forager" trait.
- Changing defaults for existing experiments. Meetings need a town hall, and laws are empty by default, so the golden replay keeps its meaning.

## Anti-goals

- **Telling the models what to do.** No prompt text nudges villagers to call meetings, propose laws, vote a certain way, obey, break or report laws. They get facts (the laws they know, who called a meeting and why, what was said) and the actions.
- **Leaking ground truth.** `law_violation`, its tags and accusation verdicts never reach a villager's perception, memory or prompt. In `certain` mode the violation is made public, but the public notice comes from the engine as an announcement, not from the analyst log.
- **Removing agency silently.** Only `block` removes agency. It is opt-in for the experimenter and flagged.
- **A scripted-only story.** Meetings, proposals and votes among LLM villagers must come from the LLMs.

## Approaches considered

On the scope split (chosen: A):
- **A. M3c = meetings and laws, including trials** (chosen by the user). The full story of deciding, living under, and enforcing a rule. Costs a larger milestone than M3b.
- **B. M3c = meetings only, on any topic, with laws in M3d.** A vote sooner, but nothing lasting comes of it.

On how the engine knows an act broke a law (chosen: A):
- **A. Free text plus an optional precise rule from a short vocabulary** (chosen by the user). Ground truth is exact and automatic penalties are possible. A law without a rule is text only.
- **B. Free text only, with an LLM judging violations after the run.** Villagers' wording stays free, but every verdict is a model's opinion, and there are no automatic penalties.
- **C. A, plus B's judge as an extra analyst layer.** It is optional in the requirements and adds a model pass per run's analysis. Deferred.

## Design

All numbers are settings (no magic values), validated and listed in `default_settings.yaml`.

### 1. Meetings

- A new intent `call_meeting(topic, text, payload)` at a completed `town_hall`. Topic is `law` or `sanction` in M3c; the other REQ-SOC-005 topics are rejected as not yet supported. The payload is:
  - for a law: the law draft, or the law id and the change;
  - for a sanction: the accused, the claim, and the penalty.
- The meeting is held `meeting_notice` ticks later. It is announced on the board and sent as an invitation to every adult with a model. This is a controller call: REQ-SOC-005 allows a narrower list, but nothing in M3c needs one. Scripted adults are excluded, as decided below. The accused in a sanction meeting is always invited.
- Invited adults decide whether to attend: it is a plan step to go to the town hall by the meeting tick. Attendees are those inside or next to the town hall at the start tick.
- Quorum `meeting_quorum`. Below it, the meeting closes with no result.
- Speeches: at most `max_meeting_speeches`, in a seeded order. The caller speaks first, and in a sanction meeting the accused is offered a turn. A speech is a structured turn validated against a schema, like dialogue turns.
- The vote is yes, no or abstain per attendee. The default rule is a simple majority of attendees, with ties failing; abstentions count as not yes. The voting rule is a setting.
- Every step is an event: called, announced, attended, speech, vote, result.

### 2. Laws

- A law record holds:
  - `id`, `text` (length-capped), `author` (`villagers` or `authority`) and `enacted_tick`;
  - `mode`;
  - an optional `penalty` (`fine` or `confiscate`, with items, and a beneficiary: `victim`, `village` for the communal store, or `authority`, meaning the items leave the world, logged);
  - an optional `rule`.
- Rule vocabulary in M3c: `forbid` with an `action` from the catalog and an optional scope: `building`, `building_tag`, or `not_may_use` (a store the actor may not use). The schema must allow `tax` and `quota` later without a rewrite.
- Unknown hook types are rejected when the law is created (REQ-SOC-008 AC4).
- Laws live in core world state and are serialised. Adding, amending and repealing are events.
- Experimenter interventions in the experiment file can enact, amend or repeal at a tick. They are announced on the board as decreed by the authority.

### 3. Violations, penalties and trials

- After each act completes, core checks it against active laws that have a rule. A match emits `law_violation` (analyst-only) with the law, the act, the violator's state and the `under_duress` and `unaware` tags. Thresholds come from existing needs settings.
- Mode effects:
  - `by_villagers`: nothing more happens.
  - `on_detection`: the penalty applies if an awake adult witnessed the act (M3b witnessing), or if one reports or accuses for it within `report_window`.
  - `certain`: the penalty always applies, and a public notice goes on the board.
  - `block`: the intent is rejected with `forbidden_by_law:<id>`, and an `attempted_violation` event is logged.
- A passed sanction meeting, or an automatic penalty, applies `fine` (move the items from the villager to the beneficiary) or `confiscate` (the same, but taken from what they carry and their own stores). It applies what is there and records the shortfall (REQ-SOC-014 AC4).
- Informal refusals (REQ-SOC-014 AC1) are events when a villager declines a dialogue, trade or help. The existing decline paths gain a target and a stated reason where missing.

### 4. Agents and prompts

- New template versions for plan and dialogue (the next `plan.vN` and `dialogue.vN`), editable in place until merge. `plan.v4` and `plan.v5` never change.
- The prompt shows:
  - the laws the villager knows (text, author, mode, the declared penalty);
  - upcoming meetings they were invited to;
  - their own critical state and that of their partner and children when known.
- New plan actions: `call_meeting`, attending (going to the town hall for a meeting), and a speech and a vote when the engine asks.
- Speeches and votes are LLM calls. They count towards the budget, so they must fit within 30 calls per adult per day on the live check.
- Scripted minds (user decision): they take no part in meetings. They are not invited, do not attend and do not vote. They obey or break laws only through their existing rules.
- Accusations (dialogue or board) gain the act kind `broke_law` with a law id. The verdict uses `law_violation` ground truth.

### 5. Analysis and chronicle

- Metrics per model group:
  - meetings called, held and failed for want of quorum;
  - attendance;
  - laws enacted, amended and repealed, by author;
  - violations by law, mode and tag (`under_duress`, `unaware`);
  - detected vs undetected violations;
  - trials and their outcomes;
  - fines and confiscations, with shortfalls;
  - refusals;
  - compliance with villager-made vs imposed laws (violations per law-day for each author).
- Chronicle: new kinds `meeting` and `law`. Crime lines also show law violations, with ground truth only in "analyst:" details. Meeting speeches are folded under the meeting line.

### 6. Live check

- `experiments/lean-village-law.yaml` (and a mistral twin): the M3b lean village plus a pre-built town hall at the centre.
- `experiments/lean-village-imposed.yaml` (and a mistral twin): the same, plus an authority law, "no taking from a store you may not use", with an `on_detection` fine paid to the authority, from day 2.
- Report per run:
  - meetings and their outcomes;
  - laws by author;
  - violations with tags;
  - trials;
  - compliance by author;
  - LLM calls per adult per day (per day, not only the mean);
  - story lines per day.

## Decisions after the builder check

The user decided:
- **Villagers can amend or repeal authority laws, and the vote takes effect.** Rejecting an imposed rule then shows up as an actual repeal.
- **Villager-made laws** may use any mode except `block`. Their penalty beneficiary is `victim` or `village`, never `authority`.
- **Scripted villagers stay out of meetings.** They are not invited, do not attend, do not count towards quorum and do not vote. Only LLM villagers decide. The earlier call "scripted villagers attend and abstain" is withdrawn.

Controller calls (marked as such; the user can override):
- **Meeting limits, to stay within the LLM budget:**
  - at most one pending meeting per town hall;
  - a cooldown of `meeting_cooldown` ticks per caller;
  - at most `max_meetings_per_day` meetings in the village per day.

  Speech and vote are separate calls, but an attendee who is not given a speech turn makes only the vote call. The live-check report gives calls per adult for each day.
- **`forbid` names a core intent kind,** with names the content and plans already use, mapped to intents: `take` covers every `Take`, and `eat` from a store counts as a take from it. The scope is:
  - `building_type`, a building id from content;
  - `building_tag`;
  - `not_may_use`.

  A violation is a completed act. A take that someone interrupts is not a violation, but it is logged as an `attempted_violation` for analysis. The check runs in core, so scripted villagers are covered.
- **Learning a law in dialogue:**
  - it is a structured outcome `inform_law` with a law id, sent to core through `Converse` like the other outcomes;
  - every law change (enact, amend, repeal), by villagers or the authority, is posted on the board.
- **Amending a law:**
  - an amended law keeps its id and gets a new version number;
  - a villager knows the version they learned, and their prompt shows that version;
  - breaking a version newer than the one the villager knows is tagged `unaware` when it differs in the rule they broke;
  - a villager who has not heard of a repeal still sees the law. Their own knowledge is what the prompt shows.
- **Detection in `on_detection` mode:** the penalty fires if:
  - an awake adult witnessed the act; or
  - within `report_window`, a claim (a dialogue `report` or `accuse`, or a board accusation) names the actual violator and the act kind (`took_from`, or `broke_law` with that law id), and the claim is true by the ground-truth verdict.

  False claims never fire a penalty.
- **Fine vs confiscate:**
  - `fine(items)` takes the stated quantities from what the villager carries, then from stores they may use, including a household store shared with a partner;
  - `confiscate(items)` takes the named items, wherever the villager holds them, from the same sources;
  - the shortfall is recorded in both cases;
  - a sanction meeting's payload names the beneficiary (`victim` or `village`).
- **Attendance:**
  - a plan step `attend(meeting_id)` walks to the town hall and waits until the start tick;
  - attendees are the invited villagers at the town hall at the start tick;
  - the meeting then runs within that tick, like a dialogue, so it costs attendees only the walk and the wait.
- **Public notice in `certain` mode** goes to every adult directly as a memory, not only to board readers, as REQ-SOC-015 AC3 says. Like the board, it states the act and the penalty.

## Left to the builder

- Exact schemas (law, rule, penalty, speech turn, vote) and setting names and defaults.
- How invitations and the meeting reach perception and memory.
- Event names beyond those named here.
- Task order, as long as the M3b follow-ups land before accusations of broken laws.
