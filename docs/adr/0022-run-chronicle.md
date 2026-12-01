# ADR-0022: Run chronicle — a self-contained HTML story of a finished run

- **Status:** Accepted
- **Date:** 2026-11-30
- **Spec:** [Run chronicle](../superpowers/specs/2026-11-30-run-chronicle-design.md)
- **Builds on:** ADR-0004 (event log), ADR-0016 (agent layer and runs)

## Context

A run's social life was visible only through SQL queries over `events.sqlite`. The user wants to read what happened in the village, not count events, and to share it. Real-time viewing is a later goal (M5). The chronicle must work on every existing run, including earlier milestones whose events lack newer fields, and must not change the engine, the minds or the run directory format.

## Decision

1. **Pipeline split: load, narrate, trails, portray, render** in `pericles.analysis.chronicle`.
   - `load_run` reads events, snapshots, config and meta into a `RunRecord`.
   - `narrate` is a pure function from events to days of story lines. It reads no files and does not need a finished run, so it is the seam a live view can reuse.
   - `trails` rebuilds each villager's route from `moved` events; `portray` builds villager pages from snapshots and events.
   - `render` turns the result into HTML.
2. **Template sentences, no LLM.** Every sentence is built from templates over recorded data, so the chronicle is reproducible and never invents events. Failures are stated as failures.
3. **One self-contained HTML file.** Inline CSS, JavaScript and SVG, no external URL, no new dependency. All run text is escaped with `html.escape`. The same run gives identical bytes: no wall clock, no unordered iteration.
4. **Read-only and tolerant.** `events.sqlite` is opened read-only; `llm_calls.sqlite` is not read. Missing files and fields leave sections empty, unparseable snapshots are skipped and unknown event kinds are counted as routine. Only a directory without `events.sqlite` is refused.
5. **Mutation gate.** `pericles.analysis` joins the mutation gate at 70%. The logic modules (load, narrate, trails, portray) are mutation-tested. `render.py` is excluded (`do_not_mutate`) because string templates mutate poorly; it is tested by parsing its output for structure and escaping.

## Consequences

- Users get a shareable story with the record behind every line, from any run.
- A live view can later feed `narrate` with events as they arrive.
- Sentence wording is fixed in templates; changing it is a code change with tests.
- The analysis package takes a 70% mutation threshold; lowering it needs a further ADR.
