# M3f — Tax and quota (design)

Status note (amended 2026-12-19, see ADR-0027): the live check's pass rule (§8 Live check) was
not met. On 2026-12-18 the user chose to record that and close M3f, carrying the behaviour goal
(villagers setting a tax) to M3g. Two points of the body differ from what was built: the
starting mill is recorded by its site and goal only, with no `project_placed` and no board
notice (ADR-0027 decision 7); and the attendance fix (§7) cuts the agent-side rest
`Record.rest_until` (the rest after an LLM failure), not the controller's `Memory.idle_until`.
The body below is unchanged.

Status: approved 2026-12-17. Milestone M3 (Society), part f. Closes REQ-SOC-008. The rest of the
old M3f list moves to **M3g**: ban and exile (REQ-SOC-014 AC2–AC3), the LLM judge
(REQ-SOC-009 AC3) and the sanctions section of the prompt (REQ-AGT-011). M3 is done after M3g.

## Why

The user's words: "I would like the society to set a tax." M3f is judged by a live run in
which villagers vote a tax into law and it collects goods.

The live runs so far show the gap:
- **Villagers want shared goods, but only say so.** In the third M3e live check (llama), two of
  the four resolutions passed were "establish a communal store where everyone can take what
  they need". No law, office or store followed. M3d showed the same pattern: villagers describe
  institutions in words instead of using the topic that creates them.
- **The law vocabulary cannot say "tax".** The only rule hook is `forbid`
  (`core/laws.py` `HOOKS`). M3d villagers who wanted "10 berries a day" could only pass
  "forbid gather".
- **Nobody hands goods over.** Intent-mode runs had 0 gifts and 0 trades. A tax that relies on
  villagers carrying goods to the storehouse would collect nothing.

## The change in one line

Two new law hooks, `tax` and `quota`. A `tax` takes a share of what a villager gathers or
crafts, at the moment it is made, into the village storehouse or to an office holder. A
`quota` makes taking more than N of an item from a store per day a violation. A scenario gives
the village a shared building project that the storehouse must supply.

## Goals

1. `tax` and `quota` exist as rule hooks with defined schemas, validated when a law is created
   or amended (REQ-SOC-008 AC1, AC4).
2. A `tax` moves its share automatically, with an event for the analyst and a memory for the
   taxed villager (AC3).
3. A `quota` counts as a violation when broken. It does not block the act unless the law is in
   `block` mode (AC2). Ground truth, duress tags and penalties work as they do for `forbid`.
4. Villagers can propose a tax and a quota from the intention menu, and see the laws, the
   treasury and what they have been taxed in their prompt.
5. A new experiment (the tax scenario) gives the village a reason to fill the storehouse: a
   shared building project that needs more than anyone carries.
6. Villagers can work on a communal building site: a new intention takes materials from the
   storehouse or their own hands, delivers them and builds. Without it, nothing in intent mode
   can move the storehouse's goods to the project, and the reason for a tax is one nobody can
   act on.
7. Resting villagers no longer miss the `meeting_soon` decision point (M3e carry-over), so
   assemblies have people at them.
8. A live check on llama and mistral (3 days each) passes when **at least one model enacts a
   tax law that collects something**, with no deaths and the call budget kept.

## Non-goals

- Ban, exile, the LLM judge and the sanctions section of the prompt (M3g).
- Taxes on transfers (gifts, trades, contract payments). REQ-SOC-008 AC3 allows "transfers or
  production"; M3f builds production only, because villagers make no transfers. The rule
  format must leave room for a transfer source later.
- Tax evasion, tax debts or collectors. The tax is collected by the engine, so evasion is not
  possible in M3f.
- The other M3e carry-over items (`give` never chosen, law re-check per step, private core
  imports, validators). They stay in the M3e carry-over list for M3g.

## Anti-goals (failure even if it technically works)

- **The engine or a prompt proposes the tax.** No prompt line tells villagers to tax, pay or
  fill the treasury (REQ-AGT-010, REQ-SOC-024 AC5). The scenario sets up a need; the villagers
  decide. A tax enacted by the experimenter does not count for the live check.
- **The tax starves someone.** A tax cannot take food that leaves a villager unable to eat when
  they need to. (Collection is a share of what was just made, so the villager always keeps the
  rest; this anti-goal is a check on the live run, not a new rule.)
- **Tax collection is mistaken for a violation.** A tax is collected, never "broken". It emits
  no `law_violation`.
- **The scenario is a different village.** Apart from the project and the changes listed under
  "The tax scenario", it is the M3e intent assembly scenario, so results compare with M3e.

## Approaches considered

How a tax collects (the user chose 1):
1. **Collected at once (chosen).** When a gather or craft finishes, the engine moves the taxed
   share from the villager's hands into the beneficiary's store. It matches REQ-SOC-008 AC3
   ("transfers … automatically"), reuses the law check that every finished gather and craft
   already runs (`violations.check_act`), and contracts already move goods automatically. It
   is the most likely to show a filled treasury within 3 days. Goods jump from wherever the
   villager is to the store, as contract payments already do.
2. **A debt villagers must pay.** Producing creates a debt to deposit by a deadline; an unpaid
   debt is a violation. Evasion becomes a social question, but it contradicts
   "automatically", needs a debt system, and M3e showed villagers almost never hand goods
   over, so the treasury would likely stay empty.
3. **Collected when goods are stored.** Taxed at deposit. No goods jump across the map, but
   villagers often eat what they carry without storing it, so most production escapes and the
   result is noisy.

What the treasury is for (the user chose A):
- **A. A shared building project (chosen).** The village starts with a communal building site
  that needs more materials than anyone carries. Concrete, visible, and close to what the
  villagers already said they wanted.
- B. An office that draws pay from the storehouse. A recurring drain, but it relies on offices,
  which have never been used in a live run.
- C. A storehouse running low on food. A survival motive rather than a civic one, and it risks
  deaths.

Scope (the user chose B): tax and quota together, because they share the rule plumbing and
complete REQ-SOC-008. Option A (tax only) left the requirement half done; option C (all of M3)
was about twice M3e's size and would have made a failed live check hard to read.

## Design

### 1. Rule format

`Rule` gains hook-specific fields. Existing `forbid` rules and stored laws load unchanged.

- `tax`: `{hook: tax, action: gather|craft, item?: id, pct: int 1..max_tax_pct, beneficiary:
  village|office, office?: id}`.
  - `action` is the source: `gather` (any finished gather action) or `craft` (any finished
    recipe). Other actions are rejected for `tax`.
  - `item`, when set, narrows the tax to that output item ("10% of berries gathered").
    Otherwise every output of the act is taxed.
  - `pct` is a whole percentage. `max_tax_pct` is a validated engine setting (no magic
    values).
  - `beneficiary: village` pays into the store `buildings.village_store` returns (the
    configured `engine.village_store_building`, else the first complete communal store). A law
    naming the village when that returns none is rejected with a reason.
  - `beneficiary: office` pays to the office's current holder (into their hands, then their
    home store if their hands are full, else what does not fit stays with the taxed villager
    and is recorded as a shortfall). With no holder, the share stays with the taxed villager
    and is recorded as uncollected.
  - `scope` (building type, tag or `not_may_use`) is accepted on `craft` taxes only, and narrows
    the workplace. Gathering happens at resource nodes, not buildings, so a scoped gather tax
    could never apply; it is rejected at creation. `item` is how a gather tax is narrowed.
- `quota`: `{hook: quota, action: take, item: id, per_day: int ≥ 1, scope?}`.
  - Counts what each villager takes of `item` from stores in the scope during the current
    village day (day boundaries as the engine already counts days). The take that brings the
    villager's total above `per_day` is a violation, and so is every later take that day.
  - Only `take` is allowed for `quota` in M3f (eating from a store is a take, so it is
    covered).
- `forbid` is unchanged.
- Unknown hooks, missing fields, and fields that belong to another hook are rejected when the
  law is created or amended (AC4), each with a reason, as `law_problem` does today.

### 2. Collecting a tax

- Where: at the end of a finished gather or craft, beside the existing `check_act` call in
  `core/work.py`. Laws in force with a `tax` rule matching the act (action, item, scope) are
  applied oldest first.
- How much: for each taxed output, `share = qty * pct / 100`. Whole items move now; the
  fraction is added to a per-villager, per-law, per-item carry, and a whole item moves once the
  carry reaches 1. The carry lives in world state, survives snapshots and replays exactly. Two
  tax laws on the same output each take their share of the produced quantity, in law order,
  and never more than the villager still holds of it.
- What moves: the share leaves the villager's inventory and enters the beneficiary's store. If
  the store is full, the part that does not fit stays with the villager and is recorded as a
  shortfall.
- Events: `tax_collected {law_id, version, payer, item, qty, beneficiary, to, carry,
  shortfall}` for every collection, including zero-quantity ones that only grow the carry
  (the analyst needs to see that a tax applied). The payer and, for an office, the holder get
  a memory of it. Seeing an amount taken is how a villager learns a tax exists in practice,
  besides knowing the law.
- Enforcement modes do not apply to collection. A tax is collected in every mode. `block`
  mode on a tax law is rejected at creation, since there is nothing to block.
- A tax never emits `law_violation`.

### 3. Detecting a quota

- Where: in `violations.check_act` for `take`, so it rides the existing ground-truth path:
  `law_violation` with needs, dependents, `under_duress` and `unaware`, then penalties by
  mode.
- Counting: a per-villager, per-law tally of the day's takes, kept in world state and cleared
  at the day boundary. Tallies survive snapshots.
- `block` mode: the intent that would take the villager past the quota is refused with
  `forbidden_by_law:<id>` and logged as `attempted_violation`, as for `forbid`. Only the
  experimenter can set `block` (unchanged).
- A slow take moves its items only when it finishes, so an interrupted take has taken
  nothing and adds nothing to the tally. A take interrupted when it would have broken a quota
  emits `attempted_violation` (interrupted), as `note_interrupted_take` does for `forbid`.

### 4. Villagers' side

- **Intention menu:** two new civic kinds, `propose_tax` and `propose_quota`, alongside
  `propose_law`. Each is a law topic to a meeting or to the next assembly, with only its own
  fields (tax: source, item or any, pct, beneficiary, optional penalty-free text; quota:
  item, per_day, store or any, mode, penalty). Dedicated kinds keep each schema small, which
  M3e showed small models need, and avoid "describe it in words" proposals. `propose_law`
  keeps `forbid` only. `amend_law` (text only, as today) and `repeal_law` work on tax and
  quota laws as on any law. To change a tax's terms, villagers repeal it and propose a new one;
  amend fields for terms are not added in M3f.
  The pct and per_day values are offered as short enums from validated settings.
- **Prompt:** the known-laws section shows a tax or quota law's terms in plain words ("10% of
  berries gathered go to the village storehouse"). The storehouse's contents are visible to
  villagers who can see it, as today. A villager's taxes paid recently appear as memories.
  Prompt wording stays neutral: it explains what a tax law is, never that one should be passed.
- **Meetings:** speeches and votes on a law topic carry the law's terms, so voters know what a
  tax takes. No new meeting topic.
- **Scorer:** a villager's own gathering and crafting choices ignore the tax in M3f. The scorer
  still respects `quota` in the same way it respects `forbid` (it does not choose a take that a
  known quota law makes a violation).
- **Chronicle and metrics:** `tax_collected` totals per law, per payer and per beneficiary,
  and quota violations, appear in the analysis and in the chronicle.

### 5. Working on the village project

No villager can work on a communal site in intent mode today: the menu has only
`build_my_house`, and the only path from the storehouse to a site is an office's
`spend_communal`. The engine already lets anyone deliver to and build any site (`Deliver` and
`Construct` have no ownership check), so this is agents-layer work.

- **New intention `work_on_project`**, with one field: the site, from the unfinished communal
  sites the villager knows. It is offered only when such a site exists and some material it
  still needs is in the villager's hands or in a store they may use (the menu checks that it
  expands, as M3e's menu does).
- **Planner:** fetch the missing materials, from the villager's hands first, then from stores
  they may use, nearest first; deliver; then build for a configurable number of hours
  (`project_work_hours`, a validated setting). When nothing is left to deliver and no work
  remains, the intention is done. Takes go through the normal `take` step, so laws and quotas
  apply to them as to any take, and the scorer's law check applies too.
- **Who chooses it:** the LLM only. It is a civic act, and whether villagers contribute is part
  of what the run measures; the scorer does not choose it (the M3e anti-goal that the scorer
  makes no social acts). It is not a SELF intent.
- **Events and metrics:** the existing intent, deliver and build events, plus a
  `project_contribution` count per villager in the M3f metrics.
- **Prompt:** the unfinished communal sites the villager knows, with what each still needs,
  appear beside the goals.

### 6. The tax scenario

A new experiment pair, `experiments/lean-village-tax.yaml` and `-tax-mistral.yaml`, copied
from the M3e intent assembly twins and changed only by:
- **A communal building site** that the village starts with, as if a meeting had approved it:
  placed as an unfinished, communal site near the town hall, with no materials delivered. It
  is recorded both ways a passed `project` topic can record one: the site with its
  `project_placed` event and board notice, and a village `Goal` ("Build the mill"), so
  villagers see it in their prompt as theirs. Starting buildings can be complete today only;
  the experiment config gains an option for an unfinished starting site and a starting goal.
- **Which building:** a mill (wood 12, stone 6, build work 300) unless the builder finds a
  better existing kind. Its cost must exceed what any one villager can carry, so it needs
  stock from the storehouse. No new content pack is needed.
- **The storehouse keeps its starting food** (52 berries), so the scenario does not add a
  hunger motive (option C was rejected).
- Everything else matches the intent assembly scenario: same seed, villagers, buildings,
  models and budget.

### 7. Meeting attendance (carry-over)

A villager in a fallback rest or a scorer rest (the agents layer's `idle_until` windows) when
`meeting_soon` fires does not get the decision point today. The fix is agents-only:
`meeting_soon` ends such a rest and gives the decision point, and one that arrives while it
cannot be acted on is kept until the villager's next decision instead of being dropped.
Sleepers are not woken (that would change engine behaviour and the golden digests). The live
check reports how many adults sat each assembly.

### 8. Live check

- Run the two tax experiments for 3 days each, in the background, as M3e did.
- **Pass:** at least one model enacts, by vote, a law with a `tax` rule, and that law emits at
  least one `tax_collected` with qty ≥ 1. No deaths in either run. The call budget is kept.
- **Recorded, not targets:** proposals of tax and quota laws, votes on them, amendments and
  repeals; goods collected per law; deliveries to the project site and whether it completes;
  assembly attendance; quota violations.
- If no tax passes, the report says where it stopped (never proposed, proposed but failed the
  vote, passed but collected nothing) and M3f is not finished; the next step is decided then,
  as in M3e.

## Constraints

- `pericles.core` never imports agents, llm, experiment, server or analysis. The engine stays
  deterministic: tax carries and quota tallies are state, with no unseeded randomness.
- No magic values: `max_tax_pct`, the menu's pct and per_day choices, and any new limit are
  validated settings.
- Old runs, snapshots and laws load unchanged. The plan-mode and intent golden digests do not
  change.
- TDD; tests carry literal requirement markers and name the AC. Mutation thresholds: core
  ≥ 80%, agents/llm ≥ 70%. Keep analysis and chronicle modules small enough for mutmut (new
  chronicle code in new modules).
- Requirement and ADR process: REQ-SOC-008 notes updated; a new ADR records the hook formats,
  the collection rule and the scenario.

## Left to the builder

- The exact field names and validation messages within the formats in §1.
- Whether `tax` and `quota` rules extend `Rule` or become separate rule classes, provided
  stored `forbid` laws load unchanged.
- The pct and per_day menu choices (for example 10, 20, 30 and 2, 5, 10), as settings.
- How the unfinished starting site is expressed in the experiment config.
- The wording of the prompt lines, within the neutrality rule.

## Settled after the builder check (Claude's calls)

- Gather taxes cannot be scoped (gathering happens at nodes, not buildings); `item` narrows
  them. Craft taxes may be scoped to a workplace.
- "No village store" means `buildings.village_store` returns none, not that the setting is
  unset.
- The starting site is recorded both as a placed project (`project_placed`, board notice) and
  as a village goal ("Build the mill").
- `amend_law` stays text-only. Changing a tax's terms means repeal and propose anew.
- The attendance fix cuts agent-side rests (`idle_until`) only; sleepers are not woken, so
  engine behaviour and the golden digests are unchanged.
- Interrupted takes take nothing; one that would have broken a quota emits
  `attempted_violation` (interrupted).

## Calls made by Claude (for the user to check)

- Tax is on production only (gather, craft); transfers later.
- Whole items move; each villager's fractions carry per law and item.
- A tax is collected in every enforcement mode; `block` on a tax law is rejected.
- Dedicated `propose_tax` and `propose_quota` menu kinds, not extra fields on `propose_law`.
- `work_on_project` is chosen by the LLM only, never the scorer.
- The project building is a mill (existing content), and the storehouse keeps its 52 berries.
- The scorer ignores taxes but respects quotas, as it respects `forbid`.
- Live-check pass: at least one model enacts a tax that collects ≥ 1 item, no deaths, budget
  kept.
