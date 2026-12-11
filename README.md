# Pericles

A research sandbox for studying how a village society evolves when every adult villager is driven
by a local LLM (Ollama / MLX), under engine parameters and natural-language laws that the
experimenter can change during a run.

- Design spec: [docs/superpowers/specs/2026-11-22-pericles-design.md](docs/superpowers/specs/2026-11-22-pericles-design.md)
- Requirements: [docs/requirements/](docs/requirements/README.md)
- Architecture decisions: [docs/adr/](docs/adr/README.md)

Status: M1 Headless sim is done (M1a to M1d), with every M1 requirement Implemented, including REQ-NFR-003 (at least 1000 scripted ticks/s with 150 villagers on a 128×128 map). M2 LLM minds is done (M2a to M2c), with every M2 requirement Implemented: the LLM gateway, plan minds, memory, reflection, opinions and the LLM budget. Next is M3: society.

## Run a village

```bash
uv run pericles run experiments/baseline.yaml --out runs/baseline
uv run pericles resume runs/baseline --days 90
PYTHONPATH=tools uv run python -m pericles_tools.bench     # REQ-NFR-003 check
uv run pytest -m long                                      # baseline village tests
uv run pytest -m perf                                      # perf test (target machine)
```

### Chronicle

`uv run pericles chronicle runs/baseline` reads a finished (or interrupted) run and writes `chronicle.html` into the run directory, or to the file given with `--out`. The page is self-contained and opens offline: for each day it tells what happened as story lines, shows a map with every villager's trail, and summarises routines; dialogues show their full transcripts, and each villager has a page with needs, goals, opinions and memories. It only reads the run and works on any run, including those from earlier milestones. The same run always gives identical bytes.

### Language models

Villagers with a `model:` are planned by that model (ADR-0018). When a trigger fires (idle, step done or failed, a need reaching its level, or every `replan_hours`), the villager asks for a short plan of village jobs, which plain code then carries out. Invalid plans are retried with the error, then the scripted mind takes over for `fallback_hours`. Plans, retries and fallbacks appear in `events.sqlite`. `experiments/llm-village.yaml` is a ready example: `uv run pericles run experiments/llm-village.yaml --out runs/llm`.

Villagers also remember (ADR-0019). Notable events they take part in or witness, such as a death, a birth, a new couple or a finished building, become memories. Each memory has an importance, and trust rules from the config adjust their opinions of each other. Once a day, at `reflection_hour`, each model adult makes one reflection call that turns recent memories into lasting ones, updates trust and revises its goals. Plan prompts then recall the best memories, scored by recency, importance and relevance, along with the opinions and goals. Relevance needs an embedder, `llm: {embedder: {backend: local, name: nomic-embed-text}}` (run `ollama pull nomic-embed-text`). Embeddings are cached and logged like other calls. With no embedder, recall uses only recency and importance. Memories, opinions and goals are saved in every snapshot, so `pericles resume` continues with them.

Model villagers also talk and trade (ADR-0020). A plan can include `talk <villager>`: the two walk up to each other and take turns, one model call per turn, up to `max_dialogue_turns`, each turn checked against a schema. A turn can offer, accept or reject terms, inform, report or accuse, teach, or leave. Agreed terms become outcomes that only the engine carries out: a trade or a gift moves the goods with `give` (a gift needs no `get`), a couple forms, and a teaching starts the lesson, after which the learner knows the recipe or building. A promise records what is owed and when, and it is judged only by deliveries: at the due tick the engine emits `promise_kept` or `promise_broken` from the gives it saw, so a promise is worth what is handed over. Promises cover items only. `report` and `accuse` are only recorded for now. Agreed outcomes are applied before the tick's other actions. Villagers re-plan after the conversation's time has passed. Parties and bystanders witness outcomes, and these become memories. Knowledge can be restricted: a villager's `knowledge:` lists what they start with, and the experiment's `buildings:` places starting buildings. Transcripts are events, and each turn is a logged call, so dialogue runs replay like any other.

Not every decision needs a model (ADR-0021). With `agents.routine.enabled` (on by default), a plan request is answered by a rule, with no call, when it is a pressing need whose relief is at hand (eat, sleep), a carry that is full (store), or, when `routine.repeatable` lists the action, a standing job (repeat the last work step and store the output, ending at the next `replan_hours` re-plan or after `routine.max_in_row` routine plans in a row). The standing job is off by default: answering "what now?" with "keep working" stopped villagers from deciding to talk and trade. The LLM budget (`llm.budget_per_adult_day`) is 30 calls per adult per day. Anything involving another villager, and every periodic or dialogue trigger, still goes to the model. Each routine decision emits `plan_routine`. Every plan and dialogue call also limits ids in its schema to values valid for that villager now, as enums up to `llm.max_enum_values` per field: a plan step's `target` (one list across all actions) and `item`, and a dialogue turn's trade items and `about`. Actions are the fixed action list and there is no partner enum, so `check_plan` and `check_turn` still decide which action takes which target and who may be addressed. `llm.roles` can send each call kind (`plan`, `dialogue`, `reflection`) to a different model key, and the metrics then count calls per kind. Prompt and mind changes are live-checked on two models, llama3.1:8b (`experiments/llm-village.yaml`) and mistral-small3.2:24b (`experiments/llm-village-mistral.yaml`), so the design is not tuned to one model.

The lean demo (M3b, ADR-0023) is the village to run when you want to see theft, witnessing, hearsay, the board and trust change: `uv run pericles run experiments/lean-village.yaml --days 3 --out runs/lean` (llama3.1:8b), or `experiments/lean-village-mistral.yaml` (mistral-small3.2:24b); both need `ollama serve` and the models pulled. Eight villagers live in private houses with little food and scarce berries, and a board stands at the centre. Greta and Hugo are the only adults without a model: they run the scripted opportunist, which takes food from a private store when hungry and unwatched. Render the result with `uv run pericles chronicle runs/lean`. Known limitation: scripted foragers carry so many berries that the opportunist rarely has cause to act (in the scripted-only test only on seed 2, by Cora and Bram, and never by Greta or Hugo). In the live runs the thefts came from LLM villagers instead. A carry cap or a poor-forager trait would change that and is a follow-up outside M3b.

The lean law demo (M3c, ADR-0024) adds a town hall from tick 0, so villagers can call meetings, vote on laws and hold trials: `uv run pericles run experiments/lean-village-law.yaml --days 3 --out runs/law` (llama3.1:8b) or `lean-village-law-mistral.yaml`. `lean-village-imposed.yaml` (and `-mistral`) also has the experimenter enact a law from day 2, "no taking from a store you may not use", fined on detection. The law configs allow a three-day mean of 40 LLM calls per adult per day, since meetings add speeches and votes. In the three-day live check no villager-made law passed: llama meetings failed for want of quorum and mistral meetings were trials, two of which found the accused guilty.

The lean assembly demo (M3d, ADR-0025) adds a standing daily assembly at the town hall and a communal storehouse stocked with about one village-day of food (a deliberate departure from the M3c baseline): `uv run pericles run experiments/lean-village-assembly.yaml --days 3 --out runs/assembly` (llama3.1:8b) or `lean-village-assembly-mistral.yaml`. At each sitting the village hears a report, raises topics and votes; passed topics can create offices, elections, projects, contracts, permissions and laws. The engine never proposes or enforces any of them, and a run where nothing arises is a valid result. The assembly configs keep the 40-call budget.

All calls go through the gateway (ADR-0017), which checks the models when a run starts (it fails fast if a model is missing) and keeps a response cache and call log. Configure backends and models in the experiment's `llm:` section:

```yaml
llm:
  cache: record            # off | record | replay (replay needs cache_from: <run dir>)
  backends:
    local: {kind: ollama}  # http://localhost:11434 by default
  models:
    qwen: {backend: local, name: "qwen3:latest", temperature: 0.7}
  assign: {qwen: 1.0}      # split adults without a pinned model by ratio
```

- Ollama: install it, run `ollama serve`, and `ollama pull` each model. `pericles run` checks the models before it starts.
- MLX (Apple Silicon): `uv sync --extra mlx`, then use `kind: mlx` with a Hugging Face name or a local path.
- Replay a recorded run without any model installed: `cache: replay` with `cache_from:` pointing at the recorded run directory.
- Contract tests against live models: `uv run pytest -m slow` (set `PERICLES_OLLAMA_MODEL` or `PERICLES_MLX_MODEL` to choose the model).
- A run stopped by an unreachable backend exits 3. Continue it with `pericles resume <run dir>`.

## Development

Requirements: macOS or Linux, Python ≥ 3.12 with [uv](https://docs.astral.sh/uv/), Node ≥ 20 with pnpm, and [Ollama](https://ollama.com) for live runs.

```bash
uv sync && uv run pytest
cd viewer && pnpm install && pnpm dev
```

See [CLAUDE.md](CLAUDE.md) for all commands and working agreements.
