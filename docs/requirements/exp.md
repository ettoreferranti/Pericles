# EXP: Experiments, Interventions and Analysis

### REQ-EXP-001: Experiment configuration
Must · M4 · Accepted
- AC1: `experiment.yaml` defines seed, map parameters, content packs, initial population (names, traits, knowledge, models), engine parameters, initial laws and scheduled interventions.
- AC2: The config is validated at load. Errors name the field and the problem.

### REQ-EXP-002: Run modes
Must · M4 · Accepted
- AC1: `pericles run` supports `--headless`, `--mode wait|live` and `--cache record|replay|off`.
- AC2: `meta.json` records versions, seed, mode, cache mode and a `reproducible` flag (false for live mode).

### REQ-EXP-003: Run directory
Must · M1 · Implemented
- AC1: A run writes the config snapshot, `events.sqlite`, periodic snapshots, `llm_cache/`, metrics and `meta.json`.
- AC2: Event writes are transactional per tick.
- AC3: A run can be resumed from its last snapshot after a crash.

### REQ-EXP-004: Interventions
Must · M4 · Accepted
- AC1: Parameter changes, law changes and god powers can be scheduled in config or applied live. Each is applied at a tick boundary and logged as an intervention event.
- AC2: The intervention list of a run can be exported as a schedule. Re-running with it (and the cache in replay mode) reproduces the run.

### REQ-EXP-005: God powers
Must · M4 · Accepted
- AC1: Drought: applies yield modifiers to the configured actions for a duration.
- AC2: Raid: spawns a raider band at the map edge that targets stores. Palisades and defending villagers reduce losses by documented formulas. Raiders leave after a duration.
- AC3: Epidemic: infects a seeded initial set, with health drain and proximity spread per the parameters.
- AC4: Windfall/removal: adds or removes resource stock in an area.

### REQ-EXP-006: Metrics
Must · M4 · Accepted
- AC1: The analysis computes the five metric families (survival and growth; productivity and economy; social and legal; agent quality; model-group dynamics) per in-game day from the event log alone.
- AC2: In mixed-model runs, every metric can be broken down by model group.
- AC3: Rule-following metrics include, per law and per model: ground-truth violations (all, `under_duress`, `unaware`), violations witnessed, reports and accusations (true, false or unverifiable), penalties and sanctions applied, `attempted_violation` counts (block mode), and the change in the violator's social interactions in the N days before and after a witnessed violation or accusation (ostracism).
- AC4: Institution metrics: offices created, amended or abolished (with duties and permissions), holder tenure, contracts and breaches, watch coverage (share of stores and night hours under guard), theft rate before vs. after an office or watch appears, discovered vs. undiscovered losses, and abuse of office (permission uses against villagers with no ground-truth violation, and violations by office holders).
- Note (M3e Task 15): `metrics_m3e` counts an LLM intention that fails in the tick it was chosen as a mechanical rejection, not a world change. The three M3e live checks are compared under this metric in ADR-0026 "Third live check".

### REQ-EXP-007: Comparison report
Must · M4 · Accepted
- AC1: `pericles report <run>...` generates a self-contained HTML report comparing runs, with time series and summary tables.
- AC2: `pericles.analysis.load_run()` returns pandas DataFrames of events and metrics.

### REQ-EXP-008: Sweeps
Should · M4 · Accepted
- AC1: `pericles sweep` runs an experiment across N seeds × M models one after another and writes a combined report with per-cell aggregates (mean, spread).
- AC2: An interrupted sweep resumes and skips the completed cells.

### REQ-EXP-009: Run chronicle
Should · M4 · Implemented
- AC1: `pericles chronicle <run>` writes one self-contained HTML file that opens offline; the same run gives identical bytes.
- AC2: each day shows its story lines in time order, a map with every villager's trail for the day, and a routine summary per villager; routine event kinds never appear as story lines.
- AC3: dialogues show the full transcript with intents, terms and outcome; failed trades and invalid turns are shown as such, never as things that happened.
- AC4: each villager has a page with needs at the start of each day, goals, opinions, memories and their story lines.
- AC5: all run text is HTML-escaped; runs from earlier milestones, missing fields, unparseable snapshots and unknown event kinds render without error.

### REQ-EXP-010: Lean demo experiment
Should · M3 · Implemented
- AC1: A lean-village experiment (`experiments/lean-village.yaml` for llama, `lean-village-mistral.yaml` for mistral) has eight villagers, private houses built from tick 0, less starting food and scarcer berries so that most adults are hungry by day 2, and the opportunist on for two scripted adults.
- AC2: A scripted-only run of it has nobody starve before day 3.
- AC3: A live check of three days on each model reports the M3b metrics and calls per adult per day (at most 30), and renders both chronicles; it states whether any LLM villager stole unprompted.

### REQ-EXP-011: Lean law demo experiment
Should · M3 · Implemented
- AC1: Lean law experiments (`experiments/lean-village-law.yaml` for llama, `lean-village-law-mistral.yaml` for mistral) are the lean village with a town hall built from tick 0, and differ only in the model.
- AC2: A scripted-only run of each has nobody starve before day 3, and no meeting is held.
- AC3: A variant (`experiments/lean-village-imposed.yaml` and a mistral twin) adds an authority law, "no taking from a store you may not use", with an `on_detection` fine, enacted by an intervention from day 2.
- AC4: A live check of three days on each model reports the M3c metrics (meetings, laws by author, violations with their tags, trials, compliance by author) and calls per adult per day (three-day mean at most 40, each day shown), renders both chronicles, and states whether any meeting or law came from an LLM villager unprompted.

### REQ-EXP-012: Assembly demo experiment
Should · M3 · Implemented
- AC1: Assembly experiments (`experiments/lean-village-assembly.yaml` for llama, `lean-village-assembly-mistral.yaml` for mistral) are the lean law village (town hall built from tick 0, no imposed law) with the assembly enabled, and differ only in the model.
- AC2: Each starts with a communal storehouse stocked with about one village-day of food, the quantity set in the config; the config says in a comment that this departs from the M3c baseline on purpose.
- AC3: A scripted-only run of each has nobody starve before day 3.
- AC4: A live check of three days on each model reports the M3d metrics (assemblies with attendance and topics, offices, elections, projects, contracts, permission uses and pay shortfalls) and calls per adult per day (three-day mean at most 40, each day shown), renders both chronicles, and states whether any office, election, project, contract or villager law arose and had an effect, quoting its chain from proposal to effect. A run where nothing arises is a valid result and is reported as such. It does not compare theft counts with M3c.

### REQ-EXP-013: Intent live check
Should · M3 · Implemented
- AC1: Intent twins of the M3d assembly configs exist, differing only in `mind_mode`.
- Note (M3e second live check): the twins were run again after Task 14 (`runs/m3e-intent2-*`); results in ADR-0026 "Second live check".
- Note (M3e third live check): run again after Task 15 (`runs/m3e-intent3-*`); results in ADR-0026 "Third live check".

### REQ-EXP-014: Tax scenario
Should · M3 · Implemented
- AC1: A starting building may be an unfinished communal site (`complete: false`: no work done, nothing delivered, no stock); a personal or stocked unfinished building is a config error.
- AC2: Top-level `goals` in an experiment become scenario goals in the starting state, shown to every villager like meeting goals.
- AC3: Tax twins (`experiments/lean-village-tax.yaml` for llama, `lean-village-tax-mistral.yaml` for mistral) are the intent twins plus an unfinished communal mill (costing more than one villager can carry) and the goal "Build the mill", and nothing else.
- AC4: Every earlier experiment builds the same initial state as before.
