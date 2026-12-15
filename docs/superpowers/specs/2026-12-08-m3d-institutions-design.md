# M3d — Assembly and institutions (design)

Status: draft for review. Milestone M3 (Society), part d. Builds on M3c (meetings, laws and trials, ADR-0024). M3f follows with sanctions (ban, exile), tax and quota hooks, the LLM judge (REQ-SOC-009) and the full society prompt (REQ-AGT-011).

## Why

The user wants to see the villagers **behave as a society**. They should create an office, elect someone to it, or pass a law that benefits everyone. The society should be more than the sum of its villagers.

In M3c the mechanics existed but collective action never happened:
- No villager-made law passed.
- Villager-called meetings failed for want of a quorum, or acquitted.
- Hungry villagers planned for themselves.

So the M3d mechanics (offices, permissions, contracts, projects) are not enough on their own. The milestone also adds the standing habits that real villages used to act together:
- a regular **assembly**;
- a **report on the village** heard at it.

## Goals

1. **Standing assembly.** The village gathers at the town hall at a fixed interval (a setting; default every second evening).
   - Adults choose whether to come, and the quorum applies.
   - Any adult may put topics on its agenda beforehand or raise one from the floor.
   - Each topic gets speeches and a vote.
   - Villagers can still call ad-hoc meetings as in M3c.
2. **Village report.** The assembly opens with a short report heard only by those present:
   - what the communal store holds;
   - how many adults are hungry;
   - losses reported since the last assembly;
   - offices with their holders, and laws in force.
3. **All REQ-SOC-005 topics** are held: `proposal`, `law`, `office`, `election`, `project`, `sanction`, `contract`. REQ-SOC-005 can then be marked Implemented.
4. **Meeting outcomes** (REQ-SOC-006 AC2, AC3, AC5):
   - offices are created, amended or abolished;
   - elections assign or remove holders;
   - projects create a communal construction site or goal;
   - contracts are made with the village.
5. **Offices** (REQ-SOC-018):
   - name, free-text duties, holders, pay with its source, term, permissions and removal rule;
   - pay is transferred each period, with any shortfall recorded and remembered;
   - duties appear in the holder's prompt, and holders in the prompt of everyone who knows the office;
   - the engine never enforces duties.
6. **Permissions** (REQ-SOC-020): `confiscate`, `fine`, `detain(duration)` and `spend_communal(item, limit_per_period)`.
   - Use without the permission is rejected with `no_permission`.
   - Every use records the holder, the target and the stated reason.
   - `detain` keeps the target in a designated building; detainees still need food.
7. **Contracts** (REQ-SOC-019): recurring two-party agreements.
   - They are made in dialogue between villagers, or at a meeting with the village (the communal store) as a party.
   - At each period end, each party's obligations are evaluated from events (`contract_fulfilled` / `contract_breached`).
   - Items move only with `auto_pay`.
   - Either party can terminate per the terms; early termination is an event.
8. **Communal-store loss discovery for office holders** (deferred from REQ-SOC-023 AC1). An office holder whose duties name a communal store, or who holds `spend_communal` on it, inspects it as an owner would.
9. **M3c carry-overs** (memory m3c-carryover):
   - Under universal awareness, adults who come of age learn the laws in force. This makes REQ-SOC-017 Implemented.
   - A fined or confiscated villager remembers the penalty: what, by which law or verdict, and how much.
   - Chronicle:
     - `law_forgotten` is routine;
     - `authority_change_skipped` is narrated;
     - violations without a crime line, and `attempted_violation`, are narrated.
   - `violations.detected` is limited to `report_window_hours` and to the take's own victims.
   - `trade_refused` is remembered by the refused party.
   - A meeting nobody held ends with reason `not_held`, not `no_quorum`.
   - Scheduled laws cannot silently fail to enact: `authority` becomes a required argument.
10. **Assembly demo and live check**:
    - `experiments/lean-village-assembly.yaml`, with a mistral twin;
    - 3 live days on each model;
    - a report stating whether any office, election, project, contract or villager law arose and had an effect.

## Non-goals

- Bans, exile, ostracism mechanics and the full sanction set (REQ-SOC-014), which come in M3f. `ban` is not in M3d's permission vocabulary.
- Tax and quota hooks (REQ-SOC-008), the LLM judge (REQ-SOC-009), and the full society prompt (REQ-AGT-011): M3f.
- Seeded crises to provoke organisation (raids, droughts): the user chose the assembly without seeded problems.
- Combat, or any physical enforcement beyond `detain`.
- Engine-defined offices. "Chief", "guard", "judge" are villager inventions only (REQ-SOC-018 AC2).
- Viewer changes.

## Anti-goals

- **Scripting the outcome.**
  - The engine sets the time and place of the assembly and reads the report; it never proposes, nominates or votes.
  - Prompts describe what is possible, never what villagers should do (no "you should elect a guard").
  - A live run where institutions arise only because a prompt told them to is a failure even if it "works".
- **Enforcing duties.** An office holder who neglects or abuses the office must be possible and recorded, never prevented.
- **Breaking determinism or old runs.**
  - Core stays deterministic.
  - M3c runs and snapshots still load.
  - Frozen templates stay frozen.
  - The golden replay changes only with a proof in the ADR.
- **Budget blow-out.**
  - The assembly must stay within 40 LLM calls per adult per day, as a three-day mean with each day shown.
  - The configs keep the M3c lean law budget.

## Approaches considered

1. **The assembly is a meeting with an agenda (chosen by the user).**
   - The engine opens a standing meeting at the town hall on schedule.
   - Topics queue on its agenda, and each topic has its own speeches and vote within one sitting.
   - Attendance, quorum, votes and outcomes reuse and extend M3c's meeting machinery.
   - Ad-hoc meetings are one-topic meetings of the same kind.
2. **Back-to-back meetings scheduled by the experiment.**
   - Less engine work.
   - But the quorum is re-counted per topic, and it reads as one villager's meeting rather than the village's.
3. **A separate assembly subsystem.** It duplicates M3c's voting, quorum and outcome code, so every fix would be made twice.

## Design

All numbers are settings (no magic values), validated and listed in `default_settings.yaml`.

### 1. Assembly

- **Schedule.** Settings: `assembly.enabled` (default false; the demo configs turn it on), `assembly.every_days`, `assembly.hour`, `assembly.max_topics`. The assembly is held at the town hall named by the experiment, or at the first completed town hall.
- **Notice.** The coming assembly appears in every adult's prompt (with a model) from `meeting_notice` before, like an M3c meeting invitation, and is posted on the board.
- **Agenda.**
  - A new intent `propose_topic(topic, text, payload)`, valid any time before the assembly opens. Payloads use the same validation as `call_meeting`.
  - A proposer may have at most one topic queued.
  - At the assembly, after the report, any attendee whose topic is not queued may raise one. Raising it is a response to an engine-asked "anything to raise?" call that returns a topic or nothing; it is asked once per attendee in seeded order.
  - Topics are taken in queue order up to `max_topics`; the rest lapse with an event.
- **Sitting.**
  - Attendance and quorum are counted once, at the start.
  - Then come the report and each topic in turn: speeches (as M3c, at most `max_meeting_speeches`, proposer first), then the vote (M3c rule).
  - Each topic's result is its own event.
  - An attendee who leaves mid-sitting does not vote on later topics.
- **Ad-hoc meetings** remain as in M3c but accept every topic.

### 2. Village report

- At the opening, the engine composes a report from world state and the event log:
  - communal store contents;
  - the number of adults below the hunger threshold;
  - losses reported (claims and loss-discovery memories that were told) since the last assembly, as counts;
  - offices with their holders;
  - laws in force with their author.
- Each attendee gets it as a memory (`assembly_report`) and in the speech and vote prompts of that sitting.
- Non-attendees do not get it. They may hear about it in conversation like any memory.

### 3. Topics and outcomes

| Topic | Payload | If passed |
|---|---|---|
| `proposal` | free text | Recorded as a resolution; no mechanics. It enters the attendees' memories. |
| `law` | as M3c | As M3c (REQ-SOC-006 AC1). |
| `sanction` | as M3c | As M3c (REQ-SOC-006 AC4). |
| `office` | create: name, duties, pay {item, qty, every_days, source}, term_days, permissions, removal rule; or amend/abolish by office id | Office created, amended or abolished (event). |
| `election` | office id; assign a named adult, or remove a holder | Holder seated or removed; the term starts. |
| `project` | building type and site (as `place_building`, communal ownership), or a free-text communal goal | A communal construction site is placed, or a goal is recorded and shown to all who know of it. |
| `contract` | the village's and the counterparty's obligations, period, duration, termination terms, `auto_pay` | Contract with the village (the communal store) as one party. |

Invalid payloads are refused at proposal time with a reason, as M3c does for `call_meeting`.

### 4. Offices and permissions

- An office record holds:
  - `id`, `name`, `duties` (length-capped text), `holders`, `pay` (item, qty, period, source), `term_days`, `permissions` and `removal`;
  - the default removal rule is a meeting vote.
- Offices live in core world state and are serialised. Created, amended, abolished, holder seated and holder removed are events.
- A term ends automatically with an event, and the seat is then vacant.
- Pay:
  - Each period, pay moves from the source store (default: the communal store) to the holder's carried inventory, or home store if full.
  - A shortfall pays what is there, emits `office_pay_short`, and gives the holder a memory.
- Permissions are capabilities, held only while seated. New intents:
  - `fine(target, item, qty, reason)` and `confiscate(target, item, qty, reason)`: applied with M3c penalty mechanics, beneficiary the village.
  - `detain(target, building, hours, reason)`: the target must be within reach. While detained, the target's move intents that leave the building are rejected with `detained`. Detention ends on time or by release.
  - `spend_communal(item, qty, to, reason)`: within the period limit, it moves items out of the communal store to a villager or a construction site.
  - Without the permission, the intent is rejected with `no_permission`. Every use is an event with holder, target, reason, and whether the target had a ground-truth violation (analyst-only, for abuse-of-office metrics).
- Prompts:
  - the holder sees the office name, duties, permissions and pay;
  - everyone who knows of the office sees its name and holders.
- Knowing an office follows law awareness: attendees learn it when it is created, and others via the board or conversation.

### 5. Contracts

- A contract record holds: `id`, `parties` (two villager ids, or a villager and `village`), per-party obligations per period (give item qty to the other party, or deliver to a store), `period_days`, `start`, `duration_days` or open-ended, `termination` (notice days, or at will), and `auto_pay`.
- Made in dialogue via a new `ContractOutcome` (like `PromiseOutcome`), accepted by both parties. Made with the village via a passed `contract` topic.
- At each period end, each party's obligations are checked against the transfer events of that period. Each party gets `contract_fulfilled` or `contract_breached`, plus a memory for both parties.
- With `auto_pay`, the owed items move at period end. What is missing is a breach with a shortfall.
- `terminate_contract(id, reason)` follows the termination terms. Early termination is an event and a memory for the other party.

### 6. Agents and prompts

- New template versions: `plan.v7` and `dialogue.v5`, plus `assembly_raise.v1` and new meeting speech and vote versions if needed. Frozen versions never change. New versions become the defaults.
- Prompts add:
  - the next assembly, and one's queued topic;
  - offices known, with their holders;
  - one's own office: duties, permissions and pay;
  - one's contracts with their obligations and status;
  - recent assembly reports one heard.
- New plan actions: `propose_topic`, the permission intents for holders, `terminate_contract`. The dialogue schema gains the contract offer.
- Scripted minds take no part in meetings or assemblies, as in M3c. They can be office holders only if elected, which cannot happen without votes cast by LLM villagers. Scripted minds never make contracts.

### 7. Analysis and chronicle

- Metrics per model group:
  - assemblies held and failed, and attendance;
  - topics proposed, raised and passed, by type;
  - offices created and abolished, holders and tenure, pay shortfalls;
  - permission uses, split by whether the target had a violation (abuse of office: REQ-EXP-006 AC4);
  - violations by office holders;
  - contracts made, fulfilled, breached and terminated;
  - projects placed and completed;
  - theft rate before and after the first office exists.
- Chronicle:
  - new kinds `assembly`, `office` and `contract`;
  - the report and the topics folded under the assembly line;
  - permission uses as story lines, with ground truth only in "analyst:" details.

### 8. Live check

- `experiments/lean-village-assembly.yaml`, with a mistral twin: the M3c lean law village (town hall, no imposed law) plus the assembly enabled and a communal storehouse stocked with about one village-day of food (see "The communal store" below).
- 3 days per model.
- Report per run:
  - assemblies with their attendance and topics;
  - every institution that arose (office, election, project, contract, villager law), quoting its chain from proposal to effect;
  - permission uses;
  - pay shortfalls;
  - LLM calls per adult per day (each day and the three-day mean, budget 40);
  - story lines per day.
- It states plainly whether the society did anything collectively and unprompted. A run where nothing arises is a valid result, reported as such.

## Decisions after the builder check

Each line below is the controller's call unless marked as the user's.

- **The communal store (the user's decision): a stocked communal storehouse.** The demo village starts with a communal `storehouse` holding food enough for about one day for the whole village (the builder derives the quantity from the population and the daily food need, and sets it in the config, not in code). It is the store that office pay, village contracts, fines, `spend_communal` and the village report use, so the village owns something worth governing from the first assembly.
  - This departs from the M3c baseline on purpose: M3b and M3c kept common food out of reach so hunger would drive theft. The demo configs say so in a comment, and the live-check report does not compare theft counts with M3c.
  - A known side effect: the scripted opportunist acts only when no store it may use holds food, so it stays idle while the storehouse has food. That is accepted; once villagers eat it down, the opportunist and the M3c pressures return, and whether the village rations, guards or refills the store first is part of what the run shows.
- **A sitting takes one tick.** All topics are resolved within the assembly's start tick, as an M3c meeting is. The "leaves mid-sitting" rule is dropped, so attendance is counted once and the majority uses that count for every topic.
- **The budget is reported, not a hard gate**, as in M3c: a three-day mean of 40 per adult, with each day shown.
  - The levers are settings: `assembly.max_topics` (default 3), `max_meeting_speeches` per topic, and `assembly.max_speeches_total` per sitting.
  - The "anything to raise?" call goes only to attendees with no queued topic, and only while topic slots remain.
- **Consent.** No villager can be bound without agreeing.
  - A `contract` topic with the village must be proposed by its villager party.
  - An `election` may seat only an adult with a model who attends the sitting. A holder may `resign` at any time (an event).
  - Scripted villagers are never candidates.
  - This keeps contracts from becoming a tax (M3f).
- **Requirements.**
  - Add REQ-SOC-024 (standing assembly and village report) and REQ-EXP-012 (assembly demo and live check).
  - Revise REQ-SOC-020 AC1 to move `ban` to M3f, and fix the REQ-SOC-014 note so ban and exile come in M3f.
  - REQ-SOC-006 AC3 stands: a passed communal goal is posted on the board and shown in every adult's prompt (visible to all).
  - All revisions follow docs/requirements/README.md → "Revising requirements".
- **Office holders.**
  - An office has `seats` (default 1).
  - An election to a full office must name the holder it replaces; otherwise it is refused at proposal.
  - The term runs per holder, and re-election is allowed.
  - Removal is by a meeting vote, at term end, or by resignation.
- **Contract fulfilment.**
  - An obligation is "give item × qty to the other party" or "deposit item × qty into a named store" per period. It is checked against `gift`, `trade` and `deposit` events of the period from that party; no tagging is needed.
  - The village's own obligations are always `auto_pay`, because the village cannot act.
  - A village shortfall is a breach by the village, with a shortfall.
- **Assembly vs ad-hoc meetings.**
  - The assembly does not count towards cooldowns or `max_meetings_per_day`.
  - An ad-hoc meeting whose start would fall on the assembly's tick at the same hall is refused with `hall_busy`.
  - `propose_topic` can be used anywhere; queued payloads are re-checked at opening, and invalid ones lapse with an event.
  - Floor topics come after queued ones and count towards `max_topics`.
- **Stores of an office.** An office may list `stores` (building ids) as a structured field. Its holders inspect those stores as owners would, which closes REQ-SOC-023 AC1's deferral. Duties stay free text and are never parsed.
- **Spreading knowledge.** These changes are posted on the board and learned by attendees:
  - office created, amended or abolished;
  - holder seated or removed;
  - project placed;
  - contract with the village made.

  `law_awareness: universal` covers offices too. A villager who knows an office sees its current holders, because holders are public once known. There is no new dialogue outcome for offices; conversation carries them as free-text memories.
- **The village report** is built in core at opening and emitted as an `assembly_report` event, which the agents turn into a memory for each attendee.
  - "Losses reported" means the loss-discovery events (REQ-SOC-023) since the last assembly, as counts and items, with no culprit.
  - Hunger counts come from state.
- **Abuse of office.** A permission use is flagged "target had a violation" when the target has a `law_violation` within `report_window_hours` before the use.

## Left to the builder

- Event and field names beyond those named here.
- Where pay goes when the holder's inventory and home are full (pay what fits; the rest stays in the source and is a shortfall).
- The trimming order of the new prompt sections within the token budget.
- Exact settings defaults other than those named.
