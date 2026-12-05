"""Accusation verdicts: analysis-only ground truth (REQ-SOC-012 AC3)."""

import ast
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.social import Social
from pericles.analysis.accusations import accusations, verdict
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

SRC = Path(__file__).parents[2] / "src" / "pericles"


def theft(
    tick: int = 5, seq: int = 0, actor: str = "hugo", owners: tuple[str, ...] = ("cora",)
) -> Event:
    return Event(
        tick,
        seq,
        "take_unowned",
        {"actor": actor, "store": "b1", "item": "berries", "qty": 3, "owners": list(owners)},
    )


def broken(tick: int = 5, promisor: str = "hugo", promisee: str = "cora") -> Event:
    data = {"id": "p1", "promisor": promisor, "promisee": promisee, "delivered": {}, "owed": {}}
    return Event(tick, 0, "promise_broken", data)


def accused(
    tick: int = 9, act: str | None = "took_from", victim: str | None = "cora", **kw: Any
) -> Event:
    data = {"actor": "elin", "listener": "bram", "about": "hugo", "act": act, "victim": victim}
    return Event(tick, 3, "accused", {**data, **kw})


# a log that names every villager the cases need
CAST = Event(0, 0, "gift", {"giver": "elin", "receiver": "bram"})
KNOWN = [CAST, Event(0, 1, "died", {"villager": "cora"}), Event(0, 2, "died", {"villager": "hugo"})]


@pytest.mark.req("REQ-SOC-012")
@pytest.mark.parametrize(
    ("log", "claim", "expected"),
    [
        ([theft()], accused(), "true"),  # took_from: a take by about from victim's store, before
        ([theft(actor="dov")], accused(), "false"),  # someone else took
        ([theft(owners=("elin",))], accused(), "false"),  # from another's store
        ([], accused(), "false"),  # nothing taken at all
        ([theft(tick=12)], accused(tick=9), "false"),  # the theft came after the accusation
        ([theft(tick=9, seq=5)], accused(tick=9), "false"),  # same tick, logged after it
        ([theft(tick=9, seq=0)], accused(tick=9), "true"),  # same tick, logged before it
        ([theft()], accused(victim="zed"), "unverifiable"),  # a victim the log never names
        ([theft()], accused(victim=None), "unverifiable"),  # no victim at all
        ([broken()], accused(act="broke_promise"), "true"),  # broke_promise: promisor, promisee
        ([broken(promisor="dov")], accused(act="broke_promise"), "false"),
        ([broken(promisee="elin")], accused(act="broke_promise"), "false"),
        ([broken(tick=20)], accused(act="broke_promise"), "false"),  # after the accusation
        ([theft()], accused(act="broke_promise"), "false"),  # a theft is not a broken promise
        ([broken()], accused(act="broke_promise", victim="zed"), "unverifiable"),
        ([theft()], accused(act="other"), "unverifiable"),  # other: always unverifiable
        ([theft()], accused(act=None), "unverifiable"),
        ([theft()], accused(act="arson"), "unverifiable"),
    ],
)
def test_verdict_true_false_unverifiable(log: list[Event], claim: Event, expected: str) -> None:
    """AC3: one case per row of the verdict table, including a victim the log does not know
    (unverifiable), a theft after the accusation (false) and `other` (always unverifiable)."""
    events = sorted([*KNOWN, *log, claim], key=lambda e: (e.tick, e.seq))
    assert verdict(events, claim) == expected


@pytest.mark.req("REQ-SOC-012")
def test_accusations_lists_each_accused_event_with_its_verdict() -> None:
    """AC3: `accusations` returns the `accused` events, in log order, and nothing else."""
    first, second = accused(tick=9), accused(tick=11, victim="zed")
    report = Event(10, 0, "reported", dict(first.data))
    events = [*KNOWN, theft(), first, report, second]
    assert accusations(events) == [(first, "true"), (second, "unverifiable")]


@pytest.mark.req("REQ-SOC-012")
def test_verdicts_never_reach_agent_state(make_world: Callable[..., WorldState]) -> None:
    """AC3: villagers never see the truth value. Agent state and agent events built from a
    theft and an accusation hold no verdict, and nothing in `pericles.core` or
    `pericles.agents` imports the analysis."""
    state = make_world(
        ["." * 10] * 3,
        [Villager("elin", "Elin", Coord(0, 0)), Villager("bram", "Bram", Coord(1, 0))],
    )
    post = Event(
        4,
        1,
        "board_posted",
        {
            "actor": "elin",
            "post_id": "p0",
            "text": "Hugo took berries",
            "accusation": True,
            "about": "hugo",
            "act": "took_from",
            "victim": "cora",
        },
    )
    social = Social()
    social.observe(state, [theft(), post], AgentConfig(), calendar=default_config().calendar)
    sent = social.take_events()
    assert [kind for kind, _ in sent if kind == "accused"] == ["accused"]
    text = json.dumps([social.to_dict(), sent]).lower()
    assert "verdict" not in text
    for word in ('"true"', '"false"', '"unverifiable"'):
        assert word not in text
    for package in ("core", "agents"):
        for path in sorted((SRC / package).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                else:
                    continue
                assert not any("analysis" in n for n in names), path
