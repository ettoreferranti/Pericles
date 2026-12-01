# Run Chronicle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `pericles chronicle <run_dir>` writes one self-contained HTML page that tells a finished run's story: daily story lines with the record behind each, a map per day with every villager's trail, and a page per villager.

**Architecture:** A new package `pericles.analysis.chronicle` with four steps: load (run files → `RunRecord`), narrate (events → days of story lines; pure, the seam for a future live view), trails and portray (positions and villager pages from snapshots + events), render (HTML string). The CLI gains a `chronicle` subcommand. Nothing in core, agents, llm or the run-directory format changes.

**Tech Stack:** Python 3.12+, stdlib only (`sqlite3`, `json`, `html`, `dataclasses`); pytest; mutmut.

**Spec:** `docs/superpowers/specs/2026-11-30-run-chronicle-design.md` (approved). Read it before starting a task; it is the authority on what each story line says and what is routine.

## Global Constraints

- No new runtime dependency. HTML from Python string templates; every piece of run text (speech, goals, reasons, names, notes) passes through `html.escape` before it reaches the page.
- One self-contained HTML file: inline CSS, inline plain JavaScript, inline SVG. No external URL anywhere in the output (no CDN, no font, no image link).
- Deterministic: the same run directory gives byte-identical HTML. No wall-clock time, no `id()`/hash-order dependence, no unsorted dict/set iteration in output.
- Read-only on the run: `events.sqlite` opened with `sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=...)`; snapshots read with `json`; nothing written except the output file. `llm_calls.sqlite` is not read.
- Old and partial runs never raise: missing files, missing event fields, unknown event kinds, unparseable snapshots (skipped) and empty runs all render.
- `pericles.core` is not modified. `pericles.analysis.chronicle` may import `pericles.core` types and `pericles.experiment.rundir`, never `pericles.agents` or `pericles.llm` (it reads their snapshot JSON as plain data).
- No magic values: presentation choices are named module constants (`ROUTINE_KINDS`, `TERRAIN_COLOURS`, `CELL_PX`, …). Nothing here is a simulation parameter, so nothing goes into `default_settings.yaml`.
- Project rules (CLAUDE.md): TDD with the failing run shown; every requirement test carries `@pytest.mark.req("REQ-EXP-009")` and names its AC in the docstring; tests live in `tests/pericles/`; commits end with exactly `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and no other trailer.
- Mutation: `pericles.analysis` joins the gate at 70%. `render.py` is excluded from mutation (`do_not_mutate`), because string templates mutate poorly; it is tested by parsing its output.

## Review Focus

1. **Hostile or odd text from models.** Speech containing `<script>`, `</div>`, quotes, `&`, newlines or very long strings must appear as literal text and never break the page. Pinned by Task 5's `test_run_text_is_escaped_everywhere`.
2. **A day dominated by failures.** 100 rejected intents for one villager must give one "rough day" line, not 100 lines. Pinned by Task 2's `test_repeated_failures_fold_into_one_line_per_villager_per_day`.
3. **Old runs and missing data.** An M2-era run (no dialogue events, no `agents.social` in snapshots) and a run with no snapshots at all must render. Pinned by Task 6's `test_chronicle_of_a_minimal_old_run` and Task 1's `test_load_skips_bad_snapshots_and_missing_files`.
4. **Trails across day boundaries and births.** A villager born mid-run, or with no `moved` events on a day, must get a correct (possibly one-point) trail, starting from the last known position. Pinned by Task 3's `test_trail_starts_where_the_previous_day_ended` and `test_villager_with_no_snapshot_position`.
5. **Determinism of the whole page.** Two renders of the same run are identical bytes, including SVG coordinates and filter data. Pinned by Task 6's `test_chronicle_is_deterministic`.

---

### Task 1: Requirement, ADR and the loader

**Files:**
- Modify: `docs/requirements/exp.md` (add REQ-EXP-009), `docs/adr/README.md` (index)
- Create: `docs/adr/0022-run-chronicle.md`
- Create: `src/pericles/analysis/chronicle/__init__.py`, `src/pericles/analysis/chronicle/load.py`
- Create: `tests/pericles/chronicle_fixtures.py` (test helpers, not a test module), `tests/pericles/test_chronicle_load.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Calendar: tick_minutes: int; ticks_per_day: int` with `day(tick: int) -> int` (0-based) and `clock(tick: int) -> str` (`"HH:MM"` of that tick within its day).
  - `@dataclass(frozen=True) class RunRecord: name: str; events: tuple[Event, ...]; snapshots: Mapping[int, Mapping[str, Any]]` (tick → parsed snapshot JSON, sorted by tick)`; calendar: Calendar; names: Mapping[str, str]` (villager id → name, from every snapshot; ids never seen map to themselves via `name_of`)`; models: Mapping[str, str]` (model alias → backend model name from `config.yaml` `llm.models.<alias>.name`)`; seed: int | None; terrain: Terrain | None`.
  - `@dataclass(frozen=True) class Terrain: width: int; height: int; cells: tuple[str, ...]` (row-major terrain names, from the first snapshot's `world.tilemap`).
  - `RunRecord.name_of(vid: str) -> str`.
  - `load_run(run_dir: Path) -> RunRecord`; raises `ChronicleError` (new, in `load.py`) when `run_dir/events.sqlite` does not exist.
  - Test helper in `chronicle_fixtures.py`: `make_run(tmp_path: Path, events: Sequence[tuple[int, str, dict[str, Any]]], snapshots: Mapping[int, dict[str, Any]] | None = None, config: dict[str, Any] | None = None) -> Path`, which writes `events.sqlite` (table `events(tick, seq, kind, data)`, seq numbered per tick in list order, same schema as `pericles.experiment.rundir`), `snapshots/tick-%010d.json`, `config.yaml` and `meta.json`; plus `villager_snapshot(tick, villagers: list[dict], social: dict | None = None, width=4, height=4) -> dict` building a minimal `{"world": {...}, "agents": {...}}`.

- [ ] **Step 1: Docs.** Add to `docs/requirements/exp.md`:

  ```
  ### REQ-EXP-009: Run chronicle
  Should · M4 · Accepted
  - AC1: `pericles chronicle <run>` writes one self-contained HTML file that opens offline; the same run gives identical bytes.
  - AC2: each day shows its story lines in time order, a map with every villager's trail for the day, and a routine summary per villager; routine event kinds never appear as story lines.
  - AC3: dialogues show the full transcript with intents, terms and outcome; failed trades and invalid turns are shown as such, never as things that happened.
  - AC4: each villager has a page with needs at the start of each day, goals, opinions, memories and their story lines.
  - AC5: all run text is HTML-escaped; runs from earlier milestones, missing fields, unparseable snapshots and unknown event kinds render without error.
  ```

  Write `docs/adr/0022-run-chronicle.md` (Status: Accepted; Context, Decision, Consequences) recording: the load / narrate / trails / portray / render split, with `narrate` as the seam for a live view; template sentences and no LLM; one self-contained HTML file; read-only and tolerant of old runs; `pericles.analysis` joins the mutation gate at 70% with `render.py` excluded and tested by parsing. Add it to `docs/adr/README.md`. Run `PYTHONPATH=tools uv run python -m pericles_tools.adr check` → `ADRs OK`.

- [ ] **Step 2: Failing tests** in `tests/pericles/test_chronicle_load.py`, all `@pytest.mark.req("REQ-EXP-009")`:
  - `test_load_reads_events_in_order_and_the_calendar` (AC1): events come back sorted by `(tick, seq)`; with config `engine: {tick_minutes: 10, calendar: {day_minutes: 1440}}`, `calendar.ticks_per_day == 144`, `calendar.day(145) == 1`, `calendar.clock(150) == "01:00"`.
  - `test_load_names_models_and_terrain` (AC4): names collected from all snapshots (a villager present only in the second snapshot is named); `name_of("zz") == "zz"`; `models == {"llama": "mistral-small3.2:24b"}` from config `llm: {models: {llama: {name: mistral-small3.2:24b}}}`; terrain from the first snapshot.
  - `test_load_skips_bad_snapshots_and_missing_files` (AC5): a snapshot file containing `{"world": ` (truncated) is skipped; a run with no `snapshots/`, no `config.yaml` and no `meta.json` loads with `snapshots == {}`, a default calendar (`tick_minutes=1`, `ticks_per_day=1440`, named constants `DEFAULT_TICK_MINUTES`, `DEFAULT_DAY_MINUTES`), `models == {}`, `terrain is None`.
  - `test_load_refuses_a_directory_without_events` (AC5): `ChronicleError` naming the path.
  - `test_load_opens_events_read_only` (AC1): after `load_run`, the `events.sqlite` file's bytes and mtime are unchanged.

- [ ] **Step 3:** Run `uv run pytest tests/pericles/test_chronicle_load.py -q` → FAIL (module missing).

- [ ] **Step 4: Implement** `load.py`. Where the saved `config.yaml` keeps the calendar: `engine.tick_minutes` and `engine.calendar.day_minutes` (check one real `runs/*/config.yaml`; if `ticks_per_day` is derived differently in `pericles.core` config, use the same formula). Read events with a read-only URI connection; `Event` is `pericles.core.events.Event(tick, seq, kind, data)`.

- [ ] **Step 5:** Run the test file → PASS; `uv run mypy && uv run ruff check . && uv run ruff format --check .` clean; traceability check passes.

- [ ] **Step 6: Commit** `feat(analysis): chronicle loader; REQ-EXP-009 and ADR-0022`.

---

### Task 2: Narrate — story lines and routine summaries

**Files:**
- Create: `src/pericles/analysis/chronicle/story.py`
- Test: `tests/pericles/test_chronicle_story.py`

**Interfaces:**
- Consumes: `Calendar`, `RunRecord.name_of` (pass a `Callable[[str], str]`), `Event`.
- Produces:
  - `KINDS = ("talk", "trade", "gift", "family", "building", "learning", "promise", "mind", "trouble")`.
  - `@dataclass(frozen=True) class Turn: speaker: str; say: str; intent: str; terms: Mapping[str, Any] | None; about: str | None; invalid: str | None` (`invalid` holds the error for a rejected retry; `say` is `""` then).
  - `@dataclass(frozen=True) class StoryLine: day: int; tick: int; kind: str; who: tuple[str, ...]` (villager ids involved, first is the actor)`; text: str` (plain text sentence, not escaped)`; details: tuple[str, ...]` (plain-text detail lines: reasons, engine failure reasons, event summaries)`; transcript: tuple[Turn, ...] = ()`.
  - `@dataclass(frozen=True) class Day: index: int; lines: tuple[StoryLine, ...]; routine: Mapping[str, str]` (villager id → one-sentence routine summary for that day, only villagers with routine activity).
  - `narrate(events: Sequence[Event], calendar: Calendar, name_of: Callable[[str], str]) -> list[Day]` — pure; days from 0 to the last event's day, each day present even with no lines.
  - `ROUTINE_KINDS: frozenset[str]` and `TROUBLE_KINDS: frozenset[str]` named constants.

Read the spec's "Story lines" section; it fixes which kinds are story, trouble or routine. Exact event payloads: read the emit sites (`grep -rn 'sink.emit\|"kind"' src/pericles/core src/pericles/agents`), especially `core/exchange.py` (gift, trade_executed, trade_failed), `core/lifecycle.py` (couple_formed, conceived, born, died), `core/promises.py`, `core/lessons.py`, `core/construction.py` (site_placed, building_completed), `agents/dialogue.py` (dialogue_started/turn/turn_invalid/ended), `agents/planmind.py` (plan_made, plan_invalid, mind_fallback, reflected). Wording is the builder's choice within the spec; tests assert on facts in the text (names, items, counts, "failed"), not on exact sentences, except where stated.

- [ ] **Step 1: Failing tests**, all `@pytest.mark.req("REQ-EXP-009")`, events built as `Event(tick, seq, kind, data)`:
  - `test_routine_kinds_are_summarised_not_told` (AC2): 50 `moved`, 3 `work_done`, 2 `ate`, `fell_asleep`/`woke` for Ada on day 0 → no story line has `kind` in routine; `day.routine["ada"]` mentions "ate" and the count `2`.
  - `test_dialogue_with_a_failed_trade` (AC3): `dialogue_started` (initiator cora, partner elin), turns: cora `offer` with terms `{"give": {"berries": 10, "wood": 2}, "get": {"fish": 2}}`, a `dialogue_turn_invalid` for elin (`error: "accept: nothing to accept"`), elin `accept`; `trade_failed` with reason `missing:elin:fish`; `dialogue_ended`. → exactly one `talk` line for that dialogue; `who == ("cora", "elin")`; text contains `"Cora"`, `"Elin"`, `"fish"` and `"failed"`; a detail line says Elin did not have fish; `transcript` has 3 turns, the middle one with `invalid == "accept: nothing to accept"` and `say == ""`.
  - `test_dialogue_without_agreement_is_one_short_line` (AC3): 6 `inform`/`ask` turns, `dialogue_ended` reason `max_turns`, no outcome → one `talk` line whose text contains `"no agreement"` and `"6"`.
  - `test_talk_line_carries_the_initiators_reason` (AC3): a `plan_made` for cora with goal `"get fish"`, reason `"I am hungry"` and a step `{"action": "talk", "target": "elin"}` before the dialogue → a detail line contains `"get fish"` and `"I am hungry"`.
  - `test_executed_trade_states_both_bundles` (AC3): `trade_executed` inside a dialogue → the talk line text names both bundles from the trade event.
  - `test_gifts_from_one_plan_are_one_line` (AC2): `plan_made` for ada (goal `"help others"`, reason `"I am altruistic"`), then 5 `gift` events (`dialogue: null`) from ada to 5 villagers within the plan → one `gift` line, `who` = ada then the 5 receivers, text names all 5; a later second plan's gift is a second line.
  - `test_repeated_failures_fold_into_one_line_per_villager_per_day` (AC2): 100 `intent_rejected` for elin (reason `carry_limit`) plus 4 `plan_invalid` (error `"gather needs a target"`) on day 0 → exactly one `trouble` line for elin that day, mentioning `100` and `"gather needs a target"`; nothing for a villager with no failures.
  - `test_family_building_learning_promise_lines` (AC2): one each of `couple_formed`, `conceived`, `born`, `died` (cause `"starvation"`), `building_completed`, `lesson_started`, `promise_kept`, `promise_broken` (payloads exactly as the emit sites build them) → each gives one line of the expected kind, and the `died` line contains the cause.
  - `test_reflection_is_a_mind_line` (AC2): `reflected` with `goals: ["find a partner"]` → a `mind` line containing `"find a partner"`.
  - `test_unknown_kinds_count_as_other_routine` (AC5): an event `{"kind": "spaceship_landed"}` → no story line; routine summary for its actor (if it has one) mentions `"other"`; no exception when it has no actor.
  - `test_lines_are_in_time_order_and_days_are_complete` (AC2): events on days 0 and 2 → `len(days) == 3`, day 1 has no lines, lines within a day sorted by tick.

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement `story.py`.** Group dialogue events by their `dialogue` id; attach `trade_*`, `gift`, `couple_*`, `lesson_started`, `promise_made` events whose `dialogue` field equals that id to its line. Link non-dialogue gifts to the giver's latest `plan_made` at or before the gift (key: plan's tick). A villager's "rough day" counts `TROUBLE_KINDS` events by actor and day; the most common error string is quoted.
- [ ] **Step 4:** Run → PASS; mypy, ruff clean.
- [ ] **Step 5: Commit** `feat(analysis): chronicle story lines`.

---

### Task 3: Trails

**Files:**
- Create: `src/pericles/analysis/chronicle/trails.py`
- Test: `tests/pericles/test_chronicle_trails.py`

**Interfaces:**
- Consumes: `RunRecord` (events, snapshots, calendar), `StoryLine`.
- Produces:
  - `Point = tuple[int, int]`.
  - `@dataclass(frozen=True) class Marker: pos: Point; tick: int; text: str`.
  - `@dataclass(frozen=True) class DayMap: day: int; trails: Mapping[str, tuple[Point, ...]]` (villager id → route for that day, first point = start-of-day position, consecutive collinear points merged)`; ends: Mapping[str, Point]` (end-of-day position)`; buildings: tuple[tuple[str, Point], ...]` (kind, origin; from the snapshot at the start of the day, or the latest earlier one)`; nodes: tuple[tuple[str, Point], ...]; markers: tuple[Marker, ...]`.
  - `day_maps(record: RunRecord, days: Sequence[Day]) -> list[DayMap]` — one per `Day`.

- [ ] **Step 1: Failing tests** (`@pytest.mark.req("REQ-EXP-009")`, AC2):
  - `test_trail_follows_moved_events` : snapshot at tick 0 has ada at `[0, 0]`; `moved` to `[1,0]`, `[2,0]`, `[3,0]`, `[3,1]` → `trails["ada"] == ((0,0), (3,0), (3,1))` (collinear merged), `ends["ada"] == (3,1)`.
  - `test_trail_starts_where_the_previous_day_ended`: ada moves on day 0, no snapshot at the start of day 1 → day 1 trail starts at day 0's end.
  - `test_villager_with_no_snapshot_position`: `born` child with no snapshot and no `moved` → no trail entry, no exception; a villager whose first position comes from a `moved` event starts there.
  - `test_markers_sit_where_the_line_happened`: a talk line at tick t whose first actor was at `(5, 5)` at t → one marker at `(5, 5)` with the line's text.
  - `test_buildings_and_nodes_from_the_start_of_day_snapshot`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. Positions: start from the latest snapshot at or before the day's first tick (`world.villagers[].pos`), then replay `moved` (`actor`, `to`) in event order. **Step 4:** PASS, gates clean. **Step 5: Commit** `feat(analysis): chronicle trails`.

---

### Task 4: Villager pages

**Files:**
- Create: `src/pericles/analysis/chronicle/portray.py`
- Test: `tests/pericles/test_chronicle_portray.py`

**Interfaces:**
- Consumes: `RunRecord`, `Day`, `StoryLine`.
- Produces:
  - `@dataclass(frozen=True) class Opinion: of: str; trust: float; note: str`.
  - `@dataclass(frozen=True) class Memory: tick: int; text: str; importance: int; source: str`.
  - `@dataclass(frozen=True) class VillagerPage: id: str; name: str; sex: str | None; traits: tuple[str, ...]; model: str | None` (backend model name when the alias is known, else the alias)`; partner: str | None; fate: str | None` (e.g. `"died on day 2: starvation"`)`; needs: tuple[tuple[int, Mapping[str, float]], ...]` (day → needs at its start)`; goals: tuple[tuple[int, tuple[str, ...]], ...]; opinions: tuple[tuple[int, tuple[Opinion, ...]], ...]; memories: tuple[Memory, ...]` (last snapshot, newest first)`; lines: tuple[StoryLine, ...]` (every line with this id in `who`).
  - `portray(record: RunRecord, days: Sequence[Day]) -> list[VillagerPage]` — sorted by id; includes every villager seen in a snapshot or as an event actor.

- [ ] **Step 1: Failing tests** (`@pytest.mark.req("REQ-EXP-009")`, AC4):
  - `test_page_reads_needs_goals_opinions_per_day`: two snapshots (day 0 and day 1) with different needs, `agents.social.goals`, `agents.social.opinions` → `needs`, `goals`, `opinions` have one entry per snapshot day with those values.
  - `test_memories_newest_first_from_the_last_snapshot`.
  - `test_model_name_and_fate`: model alias `llama` with `models == {"llama": "mistral-small3.2:24b"}` → `model == "mistral-small3.2:24b"`; a `died` event gives `fate` with day and cause.
  - `test_page_lists_every_line_the_villager_is_in`: a gift line with ada giving to bram → bram's page includes it.
  - `test_page_without_social_data` (AC5): snapshot without `agents.social` → empty goals/opinions/memories, no exception.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS, gates clean. **Step 5: Commit** `feat(analysis): chronicle villager pages`.

---

### Task 5: Render the page

**Files:**
- Create: `src/pericles/analysis/chronicle/render.py`
- Modify: `pyproject.toml` (`[tool.mutmut] do_not_mutate` adds `"src/pericles/analysis/chronicle/render.py"`)
- Test: `tests/pericles/test_chronicle_render.py`

**Interfaces:**
- Consumes: `RunRecord`, `Day`, `DayMap`, `VillagerPage`, `KINDS`.
- Produces: `@dataclass(frozen=True) class Chronicle: record: RunRecord; days: tuple[Day, ...]; maps: tuple[DayMap, ...]; pages: tuple[VillagerPage, ...]` (in `render.py` or `__init__.py`), and `render(chronicle: Chronicle) -> str`.

Layout per the spec's "Page layout" sketch: header (run name, days, villager count, model names, seed); filter bar (villager select + one toggle per `KINDS` entry); one section per day (map SVG beside the lines; each line a `<details>` whose `<summary>` is the sentence with its `HH:MM` time, and whose body holds details and the transcript as a list of turns with speaker, words, intent and terms; invalid turns styled and labelled "retry, rejected: …"); routine summary per day; then one section per villager page with needs shown as a small table per day. Each line element carries `data-kind` and `data-who` (space-separated ids) for the filter script. The terrain is drawn once as an SVG `<symbol id="terrain">` (one `<rect>` per run of equal cells in a row, colours from `TERRAIN_COLOURS`, unknown names get `TERRAIN_FALLBACK`) and each day's map does `<use href="#terrain"/>` then adds nodes, buildings, trails (`<polyline>`, one colour per villager from a fixed palette by sorted id order), markers with `<title>` tooltips, and end-of-day labels. CSS defines colours as variables with a `prefers-color-scheme: dark` variant. The script is under 60 lines and only toggles a `hidden` attribute.

- [ ] **Step 1: Failing tests** (`@pytest.mark.req("REQ-EXP-009")`), parsing output with `html.parser.HTMLParser` (stdlib) in a small test helper that collects tags, attributes and text:
  - `test_page_is_self_contained` (AC1): no `src=` or `href=` attribute pointing at `http`, `//` or a file; exactly one `<style>` and one `<script>`; output starts with `<!doctype html>`.
  - `test_run_text_is_escaped_everywhere` (AC5): a villager named `<b>Bo</b>`, a turn saying `</details><script>alert(1)</script> & "x"`, a goal with `<img src=x>` → the parser finds no `<script>` beyond the page's own one, no `<img>`, and the text nodes contain the original strings literally.
  - `test_lines_carry_filter_data` (AC2): every line element has `data-kind` in `KINDS` and `data-who` listing its villagers.
  - `test_terrain_is_drawn_once` (AC2): with 3 days, exactly one `<symbol id="terrain">` and three `<use href="#terrain">`.
  - `test_invalid_turns_are_labelled_as_retries` (AC3).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** PASS, gates clean. **Step 5: Commit** `feat(analysis): render the chronicle page`.

---

### Task 6: CLI, gate, docs and a real-run check

**Files:**
- Modify: `src/pericles/experiment/cli.py` (subcommand), `src/pericles/analysis/chronicle/__init__.py` (`write_chronicle`), `tools/pericles_tools/mutation_gate.py` (threshold `"pericles.analysis": 0.70`), `README.md` (one paragraph under running a village), `docs/requirements/exp.md` (REQ-EXP-009 → Implemented at the end), `docs/requirements/milestones.md` unchanged (M4 not done)
- Test: `tests/pericles/test_chronicle_cli.py`; tooling test for the threshold if `tests/tools/` pins the threshold table.

**Interfaces:**
- Consumes: everything above.
- Produces: `write_chronicle(run_dir: Path, out: Path | None = None) -> Path` (default `run_dir / "chronicle.html"`; writes UTF-8; returns the path) and the CLI `pericles chronicle <run_dir> [--out FILE]`, printing the path; on `ChronicleError` it prints `pericles: <error>` to stderr and returns `EXIT_ERROR` (2).

- [ ] **Step 1: Failing tests** (`@pytest.mark.req("REQ-EXP-009")`):
  - `test_cli_writes_the_chronicle` (AC1): `main(["chronicle", str(run)])` returns 0, prints the path, the file exists and contains the villagers' names.
  - `test_cli_out_option_and_bad_directory` (AC1, AC5): `--out` respected; an empty directory gives exit 2 and a message naming it.
  - `test_chronicle_is_deterministic` (AC1): two `write_chronicle` calls to different files give identical bytes.
  - `test_chronicle_of_a_minimal_old_run` (AC5): a run with only `moved`, `plan_made` and `building_completed` events and a snapshot without `agents` renders and contains the building.
- [ ] **Step 2:** FAIL. **Step 3:** Implement; add the gate threshold; add the README paragraph (what the command does, where the file goes, that it works on any run).
- [ ] **Step 4: Real runs.** Run `uv run pericles chronicle runs/m3b0-mistral-nostanding --out /tmp/…/mistral.html` and the same for `runs/m3a-cmp-llama` (paths in the session scratchpad, never inside `runs/`). Both exit 0. Report the file sizes, the number of story lines per day, and paste 10 representative story lines from the mistral run into the task report. If a day has more than 40 story lines, or any line reads as a raw event dump, that is a finding to fix before committing (the spec's anti-goal).
- [ ] **Step 5: Gates.** `uv run pytest -q`, `uv run mypy`, `uv run ruff check .`, `uv run ruff format --check .`, `PYTHONPATH=tools uv run python -m pericles_tools.traceability matrix` then `check`, `PYTHONPATH=tools uv run python -m pericles_tools.adr check`, `rm -rf mutants && PYTHONPATH=tools uv run python -m pericles_tools.mutation_gate run --changed-since origin/main` (analysis ≥ 70%), then `rm -rf mutants`. Set REQ-EXP-009 to Implemented once all its tests pass.
- [ ] **Step 6: Commit** `feat: pericles chronicle — REQ-EXP-009 done`.
