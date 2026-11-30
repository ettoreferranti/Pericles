# Run chronicle — design

Status: approved by the user (2026-11-30)

## Intent

After a run, the user wants to **see what happened in the village**, not count events. The project studies how language models behave socially. Up to now a run's social life has only been visible through SQL queries over `events.sqlite`. The chronicle turns a finished run into one readable page: a story the user can read in minutes and share, with the full record behind every line for when they need to know *why*.

Real-time viewing is the eventual goal (M5) and is out of scope here. The design keeps a seam so a live view can reuse the same story-building step later.

## Goals

- `pericles chronicle <run_dir> [--out FILE]` writes **one self-contained HTML file**, by default `<run_dir>/chronicle.html`. It works offline and can be shared as a file.
- **A story on top, the record underneath.** Each day is a short list of story lines written in plain sentences. Each line expands to show the events behind it, the dialogue transcript, and the plan goals and reasons.
- **Day sections.** Each day has a small map of the village (terrain, buildings, and each villager's trail for the day), the story lines, and a one-line summary of routine activity ("Ada gathered berries 6 times, ate twice, slept 8 h").
- **Villager pages.** For each villager: who they are (traits, model, partner), their needs over the run, their goals, their opinions of the others, their memories and reflections, and every story line they appear in.
- **Filtering.** Show only one villager's lines, or one kind of line (talk, trade, family, building, trouble).
- **Works on every existing run**, including M2 and M3a runs whose events lack newer fields. Missing data leaves a section empty; it never raises an error.

## Non-goals

- No live or real-time view (M5).
- No LLM-written narrative. Every sentence is built from templates over recorded data, so the chronicle is reproducible and never invents anything.
- No charts beyond a simple needs sparkline. Metrics stay in `metrics.parquet` and the metrics tooling.
- No comparison across runs (REQ-EXP-007 covers reports).
- No change to the engine, the minds or the run directory format.

## Anti-goals

- **A wall of events.** If the story section reads like a log (5,000 `moved` lines), the chronicle has failed even if every fact is right. Routine activity must be folded into summaries.
- **A page that lies.** A trade that was agreed but failed must read as failed, with the engine's reason. An invalid plan or turn must not read as something that happened.
- **Heavy tooling.** No new runtime dependency, no build step, no server needed to open the file.

## Constraints

- Python only, in a new module `pericles.analysis.chronicle` (package `pericles.analysis` already holds metrics). The CLI gains a `chronicle` subcommand in `src/pericles/experiment/cli.py`, next to `run` and `resume`.
- Reads only: `events.sqlite` (opened read-only, with a busy timeout), `snapshots/*.json` (an unparseable snapshot, such as a half-written last one, is skipped), `config.yaml` and `meta.json`. It does not read `llm_calls.sqlite`: plan goals and reasons are already in the events. It never writes into the run except the output file.
- `pericles.core` is untouched. The analysis package may import core types to parse snapshots.
- No new dependencies: HTML from Python string templates with escaping (`html.escape`), inline CSS, and a small amount of plain inline JavaScript for expand, collapse and filter.
- All text from the run (villager speech, goals, reasons) is escaped. Model output is untrusted.
- Deterministic: the same run produces byte-identical HTML. There is no wall-clock timestamp in the output.
- No magic values: anything that is a tunable choice (for example, which event kinds count as routine, or the size of the map) is a named constant in the module or a setting. A constant is fine for presentation choices that are not simulation parameters.
- Project process: TDD, `@pytest.mark.req` on requirement tests, the mutation gate covers the new module (threshold to be set with the package: analysis is not gated today, see below).

## Approaches considered

- **A. Python page builder, one self-contained HTML file (chosen by the user).** It reads the run files, builds the story in plain data, and renders it with string templates. Pros: nothing new to install, tested like the rest of the product, opens anywhere. Cons: styling lives in Python strings.
- **B. JSON export plus a page in the existing `viewer/` app (Vite/TypeScript).** Closer to M5 and real-time. Rejected for now: it is two halves to build and test, it needs a dev server or a build to open, and it would fix the viewer's data protocol before real-time needs are known.
- **C. An LLM writes the narrative.** Rejected: it costs calls, is not reproducible, and can invent events, which is wrong for a research record.

## Design

### Pipeline

The work is split into three pure steps plus I/O, so that the middle step can later be fed by a live run:

1. **Load** (`load_run(run_dir) -> RunRecord`): read events in `(tick, seq)` order, the snapshots, the config and the meta. Tolerate missing files and fields.
2. **Narrate** (`narrate(events, calendar, names) -> list[Day]`): a pure function from events to days of story lines. It does not read files and does not need the run to be finished, which is the seam for a later live view.
3. **Portray** (`portray(record) -> list[VillagerPage]`): build villager pages from snapshots and events.
4. **Render** (`render(chronicle) -> str`): the HTML. `write_chronicle(run_dir, out)` ties them together.

### Story lines

A `StoryLine` has a day, a tick, a kind (`talk`, `trade`, `gift`, `family`, `building`, `learning`, `promise`, `mind`, `trouble`), the villager ids involved, one sentence, and the details: the events behind it, and for talks the transcript.

What becomes a story line (one line each, sentence shown as an example):

- **Dialogue** (`dialogue_started` … `dialogue_ended` with its `dialogue_turn`s and any outcomes): one line per dialogue. With an outcome: "Cora talked with Elin and agreed a trade: 10 berries and 2 wood for 2 fish. It failed: Elin had no fish." The agreed terms come from the outcome event itself (`trade_executed` / `trade_failed` bundles), not from guessing which offer was accepted. Without an outcome (the common case): "Cora and Elin talked (6 turns, no agreement)", collapsed. Expanded, the line shows the transcript (each turn's speaker, words, intent and terms; invalid turns marked as retries, not speech), how it ended (left, turn limit, declined) and the initiator's reason for talking, taken from their latest `plan_made` with a `talk` step to that partner (its goal and reason; none for routine or fallback plans).
- **Trade** (`trade_executed`, `trade_failed`): folded into its dialogue's line when it came from one; the outcome is stated plainly, including failures with the engine's reason in words ("failed: Elin had no fish").
- **Gift** (`gift`): gifts made in a dialogue fold into its line. Other gifts are grouped by giver and by the plan that made them: the giver's latest `plan_made` at or before the gift, so one plan's gifts become one line ("Ada gave 1 berry each to Bram, Cora, Dov, Elin and Fenn — to help others; she is altruistic").
- **Family**: `couple_formed`, `conceived` (with the due day), births and deaths with cause, using the payloads the engine emits (the plan reads the emit sites in `pericles.core` for the exact shapes). `couple_proposed` and `couple_proposal_expired` are routine unless they lead to `couple_formed`.
- **Building**: `site_placed` and `building_completed` ("The village finished a mill").
- **Learning**: lessons started and finished.
- **Promise**: made, kept, broken, void.
- **Mind**: daily reflections with the new goals ("Ada reflected: wants to find a partner to work with tomorrow"), and a villager's first plan of the day with its goal and reason.
- **Trouble**: critical needs and deaths from needs as lines of their own. Everything that goes wrong repeatedly is summarised as **one line per villager per day**, never one line per event: invalid plans, scripted fallbacks (`mind_fallback`), rejected intents, failed moves, steps and gifts ("Bram had a rough day: 6 plans rejected, mostly 'gather needs a target'; 2 gifts refused, carry limit"). The line is omitted when the count is zero.

Everything else (`moved`, `move_started`, `arrived`, `work_started`, `work_done`, `ate`, `fell_asleep`, `woke`, `item_taken`, `item_deposited`, `delivered`, `plan_step`, `plan_routine`, …) is **routine**: it is counted into each villager's daily summary line, not shown as story.

Kinds with no live data yet (promises, lessons, births, deaths, reports) are tested against synthetic events built from the engine's emit sites. Unknown event kinds (from future milestones) are counted into the routine summary under "other", so a newer run never breaks an older chronicle.

### Days and time

Days come from the run's calendar (`ticks_per_day`, `tick_minutes` from `config.yaml`). Each line shows the in-game time of day ("Day 2, 09:40"). A day with no story lines still shows its map and routine summary.

### Map

One small inline SVG per day. The terrain is drawn once (a constant colour per terrain name, in the module) and reused by every day's map, so the file stays small. Each day adds the buildings and resource nodes from the snapshot at the start of that day (the last snapshot for a day after it), and the villagers. The map is a picture of the village, not an interactive viewer. On top, each villager's **trail** for the day (chosen by the user): their route rebuilt from the day's `moved` events (each carries `actor` and `to`), drawn as a thin line in the villager's colour from their start-of-day position to where they ended the day, with a small marker and tooltip where each of the day's story lines happened (the position of the line's first actor at that tick, rebuilt the same way). Consecutive points on a straight line are merged to keep the file small. Villagers are labelled at their end-of-day position.

### Villager pages

From the snapshots (`world.villagers` for the villager; `agents.social` for goals, memories, opinions and partners) and the events. Snapshots are taken once per day, so per-day values are start-of-day values. A villager who never appears in a snapshot is shown by id. The header shows the real model name from `config.llm.models[alias].name`.
- header: name, id, sex, life stage, traits, model, partner, alive or dead (cause);
- needs at the start of each day as a small row of values per need (daily snapshots are the only source of need levels), with the day's `ate` and sleep events and any critical needs;
- goals per day (from reflections);
- opinions of each other villager per day (trust values), showing changes;
- memories at the end (`agents.social.memories`, last snapshot), newest first, with importance and source (own or witnessed);
- every story line the villager appears in.

### Page layout

```
┌───────────────────────────────────────────────────────┐
│ Village chronicle — run m3b0-mistral-nostanding        │
│ 3 days · 8 villagers · mistral-small3.2:24b · seed 1   │
│ Filter: [all villagers ▾] [talk][trade][family][...]  │
├───────────────────────────────────────────────────────┤
│ Day 1                                    ┌─────────┐  │
│ 06:10  Ada gave 1 berry each to Bram, …  │  map    │  │
│ 09:40  Cora talked with Elin ▸           │  (SVG)  │  │
│        offered 10 berries + 2 wood for   └─────────┘  │
│        2 fish; Elin accepted. Trade      │
│        failed: Elin had no fish.                       │
│ 14:00  The village finished a hut.                     │
│ Routine: Ada gathered berries ×6, ate ×2, slept 8 h …  │
├───────────────────────────────────────────────────────┤
│ Day 2 …                                                │
├───────────────────────────────────────────────────────┤
│ Villagers: Ada · Bram · Cora · …  (one section each)   │
└───────────────────────────────────────────────────────┘
```

▸ expands the line: transcript, events, plan reasons.

### CLI

`pericles chronicle <run_dir> [--out FILE]`. It prints the output path. Exit 2 with a clear message when `run_dir` is not a run directory (no `events.sqlite`). A run that is still being written can be chronicled; it shows what exists so far.

### Requirement and ADR

- New requirement **REQ-EXP-009 Run chronicle** (Proposed, then Accepted with this design), milestone M4 (Experiments), pulled forward. Draft ACs:
  - AC1: `pericles chronicle <run>` writes one self-contained HTML file that opens offline; the same run gives identical bytes.
  - AC2: each day shows its story lines in time order, a map from the nearest snapshot, and a routine summary per villager; routine event kinds never appear as story lines.
  - AC3: dialogues show the full transcript with intents, terms and outcome; failed trades and invalid turns are shown as such, never as things that happened.
  - AC4: each villager has a page with needs over time, goals, opinions, memories and their story lines.
  - AC5: all run text is HTML-escaped; runs from earlier milestones, missing fields, and unknown event kinds render without error.
- **ADR-0022** records the pipeline split (load, narrate, portray, render), the "template sentences, no LLM" decision and the self-contained HTML choice, and names `narrate` as the seam for a live view.
- `pericles.analysis` is not mutation-gated today. The chronicle's logic (load, narrate, portray) goes in modules that join the mutation gate at 70%; the HTML rendering lives in its own module, tested by parsing its output for structure and escaping, and stays out of the gate because string templates mutate poorly. The plan records this in ADR-0022.

### Filter

The villager filter shows every line the villager is involved in, in any role (initiator, partner, giver, recipient), and the routine summary narrows to that villager. Kind filters combine with it. Villager pages are not filtered.

## What is left to the builder

- Exact wording of each sentence template, as long as it is plain and states failures as failures.
- Colours, typography and CSS, kept small and readable in light and dark.
- Map scaling and how terrain codes map to colours (read from the content pack).
- Internal data classes and module split inside `pericles.analysis.chronicle`.
- How grouping thresholds (e.g. "gifts within the same hour") are named and set.
