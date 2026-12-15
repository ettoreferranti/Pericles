"""M3e Task 1 spike: can a small local model fill a ~30-branch tagged union in one call?

Throwaway evidence tool, not product code. Run:
    PYTHONPATH=tools uv run python -m pericles_tools.intent_spike OUT.json
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

from pericles.llm.ollama import OllamaBackend
from pericles.llm.types import BackendCall, Message, Sampling

MODELS = ("llama3.1:8b", "mistral-small3.2:24b")
SEEDS = (11, 22, 33)
TEMPERATURE = 0.7
REASON_MAX = 120
TEXT_MAX = 80

PEOPLE = ["Ada", "Bram", "Cyra", "Dov", "Edda"]
ITEMS = ["grain", "fish", "wood", "tools", "bread"]
STORES = ["own_store", "granary", "market", "mill"]
JOBS = ["farm", "fish", "chop", "mine", "bake", "guard"]
BUILDINGS = ["house", "granary", "hall", "watchtower"]
MEETINGS = ["m1", "m2", "m3"]
HOURS = ["night", "day", "dusk", "dawn"]
PERMS = ["fine", "detain", "spend", "confiscate"]
MODES = ["forbid", "require", "allow"]
PENALTIES = ["fine", "detention", "none", "confiscation"]

Field = dict[str, Any]


def enum(values: list[str]) -> Field:
    return {"type": "string", "enum": values}


def text(limit: int = TEXT_MAX) -> Field:
    return {"type": "string", "maxLength": limit}


# kind -> {field: schema}; every branch also carries `reason`.
BRANCHES: dict[str, dict[str, Field]] = {
    "eat": {},
    "sleep": {},
    "shelter": {},
    "work": {"job": enum(JOBS)},
    "build_house": {},
    "go_home": {},
    "carry_on": {},
    "talk": {"person": enum(PEOPLE), "about": text()},
    "give": {"person": enum(PEOPLE), "item": enum(ITEMS), "qty": enum(["1", "2", "3", "5"])},
    "court": {"person": enum(PEOPLE)},
    "take": {"store": enum(STORES), "item": enum(ITEMS), "qty": enum(["1", "2", "3"])},
    "inspect": {"store": enum(STORES)},
    "guard": {"building": enum(BUILDINGS), "hours": enum(HOURS)},
    "patrol": {"hours": enum(HOURS)},
    "follow": {"person": enum(PEOPLE)},
    "keep_watch": {"building": enum(BUILDINGS)},
    "intervene": {"person": enum(PEOPLE), "act": enum(["theft", "violence", "trespass"])},
    "post_notice": {"text": text()},
    "accuse": {"person": enum(PEOPLE), "act": enum(["theft", "violence", "trespass"])},
    "call_meeting": {"topic": text(), "where": enum(BUILDINGS)},
    "propose_topic": {"topic_type": enum(["proposal", "project", "contract"]), "text": text()},
    "attend": {"meeting": enum(MEETINGS)},
    "propose_law": {
        "where": enum(BUILDINGS),
        "text": text(),
        "forbid": enum(ITEMS),
        "mode": enum(MODES),
        "penalty": enum(PENALTIES),
    },
    "propose_office": {
        "name": text(30),
        "duties": text(),
        "seats": enum(["1", "2", "3"]),
        "pay": enum(["0", "1", "2", "4"]),
        "permission": enum(PERMS),
    },
    "propose_election": {"office": text(30), "candidate": enum(PEOPLE)},
    "propose_sanction": {"person": enum(PEOPLE), "penalty": enum(PENALTIES)},
    "fine": {"person": enum(PEOPLE), "amount": enum(["1", "2", "5", "10"])},
    "confiscate": {"person": enum(PEOPLE), "item": enum(ITEMS)},
    "terminate_contract": {"contract": enum(["c1", "c2", "c3"])},
}

DESCRIPTIONS = {
    "eat": "eat something you hold",
    "work": "do a job",
    "talk": "talk to a person about a topic",
    "give": "hand items to a person",
    "take": "take items from a store",
    "guard": "guard a building during given hours",
    "propose_law": "propose a law for a place",
    "propose_office": "propose a new office",
    "fine": "fine a person (office power)",
}


def branch_schema(kind: str) -> Field:
    props: dict[str, Field] = {"kind": {"const": kind}}
    props.update(BRANCHES[kind])
    props["reason"] = text(REASON_MAX)
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def union_schema() -> Field:
    return {"anyOf": [branch_schema(k) for k in BRANCHES]}


def kind_schema() -> Field:
    return {
        "type": "object",
        "properties": {"kind": enum(list(BRANCHES))},
        "required": ["kind"],
        "additionalProperties": False,
    }


def menu_text() -> str:
    lines = []
    for kind, fields in BRANCHES.items():
        shown = ", ".join(fields) if fields else "no fields"
        desc = DESCRIPTIONS.get(kind, kind.replace("_", " "))
        lines.append(f"- {kind}: {desc} ({shown})")
    return "\n".join(lines)


SITUATIONS = [
    "You are very hungry and hold two fish. It is midday.",
    "It is night and you are tired. Your house is built.",
    "The granary is full but you have no job today. Bram looks idle.",
    "You hold a lot of grain and Cyra is starving next to you.",
    "Someone took bread from the market without paying. Dov was seen near it.",
    "You hold the office of constable and Edda was caught stealing wood.",
    "There is a meeting m2 about the new mill. You were invited.",
    "Thieves have been around the granary at night. You are worried.",
    "You like Ada and she is standing nearby, smiling.",
    "Nothing urgent. Your store is half empty and tools are scarce.",
    "Winter is coming and the village has no rules about hoarding grain.",
    "You think the village needs someone to collect fines. You have ideas.",
    "A contract c3 you signed is no longer worth it to you.",
    "You are rich in tools and bored. The watchtower has no guard.",
    "Cyra accuses you of trespass. You did nothing wrong.",
    "It is dawn and the mill has no one working it.",
    "You want to warn everyone that fish at the market is spoiled.",
    "Bram is following Dov in a menacing way near the hall.",
    "You hold the confiscate permission. Edda keeps wood she stole.",
    "Elections are due and you think Ada would be a good officeholder.",
]


def prompt_for(situation: str) -> tuple[Message, ...]:
    system = (
        "You are a villager deciding what to do next. Choose exactly one intention from "
        "the menu and give a short reason. Reply with JSON only.\n\nMenu:\n" + menu_text()
    )
    return (Message("system", system), Message("user", situation))


def check_branch(obj: Any, kind: str | None = None) -> str | None:
    """Return the matched kind, or None if obj is not exactly one branch."""
    if not isinstance(obj, dict) or obj.get("kind") not in BRANCHES:
        return None
    k = str(obj["kind"])
    if kind is not None and k != kind:
        return None
    if set(obj) != {"kind", *BRANCHES[k], "reason"}:
        return None
    specs = {**BRANCHES[k], "reason": text(REASON_MAX)}
    for key, spec in specs.items():
        value = obj[key]
        if not isinstance(value, str):
            return None
        if "enum" in spec and value not in spec["enum"]:
            return None
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            return None
    return k


def parse(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def run_one(
    backend: OllamaBackend, model: str, situation: str, seed: int, shape: str
) -> dict[str, Any]:
    sampling = Sampling(TEMPERATURE, 1.0, 400)
    messages = prompt_for(situation)
    started = time.monotonic()
    tokens = 0
    try:
        if shape == "one_call":
            out = backend.complete(BackendCall(model, messages, sampling, seed, union_schema()))
            tokens = out.tokens_out
            obj = parse(out.text)
            valid = obj is not None
            matched = check_branch(obj) is not None
        else:
            first = backend.complete(BackendCall(model, messages, sampling, seed, kind_schema()))
            tokens = first.tokens_out
            kobj = parse(first.text)
            kind = kobj.get("kind") if isinstance(kobj, dict) else None
            if kind not in BRANCHES:
                valid, matched = False, False
            else:
                second = backend.complete(
                    BackendCall(model, messages, sampling, seed, branch_schema(kind))
                )
                tokens += second.tokens_out
                obj = parse(second.text)
                valid = obj is not None
                matched = check_branch(obj, kind) is not None
    except Exception as error:  # a failed call counts as invalid; the spike records it
        return {
            "shape": shape,
            "model": model,
            "seed": seed,
            "situation": situation,
            "valid": False,
            "matched": False,
            "latency_s": time.monotonic() - started,
            "tokens_out": tokens,
            "error": str(error)[:200],
        }
    return {
        "shape": shape,
        "model": model,
        "seed": seed,
        "situation": situation,
        "valid": valid,
        "matched": matched,
        "latency_s": time.monotonic() - started,
        "tokens_out": tokens,
        "error": None,
    }


def main(argv: list[str]) -> int:
    out_path = argv[1]
    backend = OllamaBackend("http://localhost:11434", 600.0, 1)
    results: list[dict[str, Any]] = []
    for model in MODELS:
        for shape in ("one_call", "two_call"):
            for situation in SITUATIONS:
                for seed in SEEDS:
                    results.append(run_one(backend, model, situation, seed, shape))
                    print(model, shape, len(results), results[-1]["matched"], flush=True)
                    with open(out_path, "w") as fh:
                        json.dump({"seeds": SEEDS, "results": results}, fh)
    print("model | shape | valid% | match% | latency | tokens")
    for model in MODELS:
        for shape in ("one_call", "two_call"):
            rows = [r for r in results if r["model"] == model and r["shape"] == shape]
            n = len(rows)
            print(
                f"{model} | {shape} | {100 * sum(r['valid'] for r in rows) / n:.1f} | "
                f"{100 * sum(r['matched'] for r in rows) / n:.1f} | "
                f"{sum(r['latency_s'] for r in rows) / n:.2f} | "
                f"{sum(r['tokens_out'] for r in rows) / n:.1f}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
