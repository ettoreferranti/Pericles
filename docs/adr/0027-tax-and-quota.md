# ADR-0027: Tax and quota hooks, and a village project to fund

- **Status:** Accepted
- **Date:** 2026-12-18
- **Spec:** [M3f — Tax and quota](../superpowers/specs/2026-12-17-m3f-tax-and-quota-design.md)
- **Builds on:** ADR-0024 (meetings, laws and trials), ADR-0025 (assembly and institutions), ADR-0026 (intention minds)

## Context

REQ-SOC-008 asks for `tax` and `quota` beside `forbid` and `penalty`. The goal set for M3f was that villagers set a tax themselves. The engine never proposes, so the scenario may only give them a reason to want a treasury: a communal project that needs more than anyone carries.

## Decision

1. **Hook formats.** A rule has `hook` (`forbid`, `tax`, `quota`), `action`, optional `scope` and `item`. A tax adds `pct` (1 to `max_tax_pct`, default 50) and a `beneficiary` (`village`, or `office` with an office name). A tax applies to production only: `gather` (narrowed by item only, as gathering is not in a building) and `craft`. Taxes on transfers stay for later. A quota adds `per_day` and applies to `take`. A village tax needs a village store and an office tax an existing office when the law is enacted. Block mode is refused on tax laws.
2. **Collection.** At the end of a gather or craft, after the law check, the engine moves the taxed share from the producer's hands to the beneficiary: the village store, the office holder, or the holder's home store. Only whole items move; the remainder is kept per villager, law and item in hundredths (`WorldState.tax_carry`). Whatever cannot be placed (a full store, no holder) is forgiven and recorded as `shortfall`, so the carry never grows without bound. A tax is never a violation and is collected under every enforcement mode. Producer and receiver each get a `tax_collected` event and a memory.
3. **Quotas.** Takes are counted per villager, law and day (`WorldState.quota_taken`). A take past `per_day` is a violation, handled by the law's mode like `forbid`; it blocks only in block mode. The scorer avoids takes over a known quota.
4. **Proposing.** The intention menu offers `propose_tax` and `propose_quota` with enum fields (`agents.intent_tax_pcts` 5/10/20, `agents.intent_quota_per_day` 2/5/10). Law lines in the prompt and meeting topics are worded in plain words by one module (`law_words`).
5. **Working on the village project.** `work_on_project` fetches what a communal site lacks from stores, gathers the rest, delivers and builds for `agents.project_work_hours`. The menu offers only the site the build would join. Hours on a build come only from the step planner; plans written by the model may not set them, and hours must be finite and within a day.
6. **Meeting calls reach resting villagers.** A `meeting_soon` trigger ends an agent-side rest of an awake villager and asks the LLM. Sleepers are not woken.
7. **The tax scenario.** `BuildingSpec.complete: false` places an unfinished site and `Experiment.goals` sets village goals (REQ-EXP-014). `lean-village-tax*.yaml` are the intent twins with an unfinished communal mill and the goal "Build the mill". The starting site and goal record the project; `project_placed` stays a meeting event, since no meeting placed it.

## Live check (2026-12-17, 3 days, 8 adults)

| | llama | mistral |
|---|---|---|
| Deaths | 0 | 0 |
| LLM calls per adult per day (budget 40) | 8.8 | 9.0 |
| Meetings called / failed for quorum | 5 / 3 | 4 / 0 |
| Resolutions passed | 1 ("start building the mill") | 3 (communal store ×2, heating) |
| Laws enacted | 0 | 1 (+1 amendment) |
| `propose_tax` chosen | 0 | 0 |
| `work_on_project` chosen | 0 | 1 |
| Mill completed | tick 3521 | tick 2914 |

**The pass rule (a tax enacted that collects at least one item) was not met.** Both villages finished the mill on day 3, mostly from their own goods, after which nothing needed funding. Mistral's one law reads as a quota ("no more than 2 wood a day from the town hall") but was proposed as a plain `forbid take` with scope null, so every take from any store counted as a violation. There were 15 `law_violation` events, all food (berries x12, meat x3): 9 at the town hall, 4 at the storehouse and 2 at the violators' own houses. The law's mode was `by_villagers`, so no penalty was automatic. Llama lost three of five meetings to no quorum.

## Consequences

- The hooks are built and tested, so REQ-SOC-008 is Implemented. Whether villagers choose a tax is open behaviour, carried to M3g: a lasting reason for a treasury (a project they cannot finish from their own goods), and why quotas are proposed through the free-form law form as `forbid`.
- M3 is not done: ban and exile, the LLM judge and the sanctions section of the prompt (REQ-SOC-014, REQ-SOC-009 judge, REQ-AGT-011) remain for M3g.
- The live check's pass rule was not met. On 2026-12-18 the user chose to record that and close M3f, carrying the behaviour goal (villagers setting a tax) to M3g.
