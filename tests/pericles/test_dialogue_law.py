"""Law claims and telling laws in dialogue (M3c; dialogue.v4; REQ-SOC-012, REQ-SOC-017)."""

import re
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.dialogue import (
    Dialogues,
    Talk,
    Turn,
    apply_turn,
    check_turn,
    turn_schema,
    uses_law_vocabulary,
)
from pericles.agents.prompt import load_template
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.intents import ClaimOutcome, InformLawOutcome
from pericles.core.laws import Law
from pericles.core.state import Villager as V
from pericles.core.state import WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.types import Request, Result

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......")
LAW = Law("law-1", 1, "Leave other people's stores alone.", "villagers", 0, "by_villagers", None)


@pytest.fixture
def world(make_world: MakeWorld) -> WorldState:
    state = make_world(
        ROWS,
        [
            V("a", "Ada", Coord(0, 0), model="m"),
            V("b", "Bo", Coord(1, 0), model="m"),
            V("c", "Cy", Coord(2, 0), model="m"),
        ],
    )
    state.laws["law-1"] = LAW
    state.law_knowledge["a"] = {"law-1": 1}
    return state


def v4() -> Talk:
    return Talk("t1", "a", "b", law=True)


def say(intent: Any, **kw: Any) -> Turn:
    return Turn(say="x", intent=intent, **kw)


@pytest.mark.req("REQ-SOC-012")
def test_broke_law_claim_needs_known_law(world: WorldState, view_of: Callable[..., View]) -> None:
    """AC1/AC2: a broke_law claim carries the id of a law the speaker knows; dialogue.v3 keeps
    exactly its M3b acts."""
    view = view_of(world)
    claim = say("accuse", about="c", act="broke_law", law_id="law-1")
    assert check_turn(v4(), "a", claim, view) is None
    unknown = say("accuse", about="c", act="broke_law", law_id="law-9")
    assert check_turn(v4(), "a", unknown, view) == "law_id: you do not know the law 'law-9'"
    # b has not heard of law-1
    assert check_turn(v4(), "b", claim, view) == "law_id: you do not know the law 'law-1'"
    missing = say("report", about="c", act="broke_law")
    assert check_turn(v4(), "a", missing, view) == "law_id: a broke_law claim needs law_id"
    stray = say("report", about="c", act="took_from", law_id="law-1")
    assert check_turn(v4(), "a", stray, view) == "law_id: only a broke_law claim names a law"
    # dialogue.v3: no broke_law, no law_id
    assert check_turn(Talk("t", "a", "b"), "a", claim, view) is not None
    assert check_turn(Talk("t", "a", "b"), "a", say("inform_law", law_id="law-1"), view) is not None


@pytest.mark.req("REQ-SOC-017")
def test_inform_law_turn_is_checked(world: WorldState, view_of: Callable[..., View]) -> None:
    """AC1: telling a law needs a law the speaker knows."""
    view = view_of(world)
    assert check_turn(v4(), "a", say("inform_law", law_id="law-1"), view) is None
    assert check_turn(v4(), "a", say("inform_law"), view) == "law_id: inform_law needs law_id"
    assert (
        check_turn(v4(), "b", say("inform_law", law_id="law-1"), view)
        == "law_id: you do not know the law 'law-1'"
    )


@pytest.mark.req("REQ-SOC-012")
def test_law_claims_become_outcomes_by_speaker(
    world: WorldState, view_of: Callable[..., View]
) -> None:
    """AC1: a report or accusation of v4 is a ClaimOutcome of its speaker, an inform_law an
    InformLawOutcome; neither is an agreed outcome."""
    view = view_of(world)
    t = v4()
    apply_turn(t, "a", say("accuse", about="c", act="broke_law", law_id="law-1", victim="b"), view)
    apply_turn(t, "b", say("report", about="a", act="other"), view)
    apply_turn(t, "a", say("inform_law", law_id="law-1"), view)
    assert t.said == [
        ("a", ClaimOutcome("c", "broke_law", "b", "law-1", True, "a")),
        ("b", ClaimOutcome("a", "other", None, None, False, "b")),
        ("a", InformLawOutcome("law-1", "a")),
    ]
    assert t.outcomes == []


@pytest.mark.req("REQ-SOC-012")
def test_dialogue_v3_schema_is_unchanged_and_v4_adds_the_law_fields() -> None:
    """AC1: the v3 schema offers no broke_law, inform_law or law_id; v4 offers them."""
    old = turn_schema(["wood"], ["ada"], 64)
    assert "law_id" not in old["properties"]
    assert "inform_law" not in old["properties"]["intent"]["enum"]
    assert old["properties"]["act"]["anyOf"][0]["enum"] == ["took_from", "broke_promise", "other"]
    new = turn_schema(["wood"], ["ada"], 64, laws=["law-1"])
    assert new["properties"]["law_id"]["anyOf"][0]["enum"] == ["law-1"]
    assert "inform_law" in new["properties"]["intent"]["enum"]
    assert new["properties"]["act"]["anyOf"][0]["enum"] == [
        "took_from",
        "broke_promise",
        "broke_law",
        "other",
    ]


def test_dialogue_v4_template_exists_and_v3_does_not_mention_laws() -> None:
    """dialogue.v4 has laws (the default from v4 on); v3 keeps its M3b text."""
    assert uses_law_vocabulary(AgentConfig().dialogue_template)
    new = load_template("dialogue.v4", ("system", "user", "retry"))
    assert "inform_law" in new.system.template and "law_id" in new.system.template
    old = load_template("dialogue.v3", ("system", "user", "retry"))
    assert "law" not in old.system.template.lower()


def _complete(script: dict[tuple[str, int], Turn]) -> Callable[[Sequence[Request]], list[Result]]:
    def complete(requests: Sequence[Request]) -> list[Result]:
        out = []
        for r in requests:
            n = int(re.search(r"Turn (\d+) of", r.messages[-1].content).group(1))  # type: ignore[union-attr]
            reply = script.get((r.villager, n))
            out.append(Result(r, "", reply, None, None, 0, 0, 0.0, False))
        return out

    return complete


@pytest.mark.req("REQ-SOC-017")
def test_inform_law_outcome_reaches_core(
    world: WorldState, registry: Registry, view_of: Callable[..., View]
) -> None:
    """AC1: Ada tells Bo the law in dialogue; the Converse carries an InformLawOutcome and the
    engine teaches Bo the law she knows (law_learned, how told). A claim is recorded too."""
    script = {
        ("a", 1): say("inform_law", law_id="law-1"),
        ("b", 2): say("accuse", about="c", act="took_from"),
        ("a", 3): say("leave"),
    }
    dialogues = Dialogues(_complete(script), AgentConfig(), 7, Social(), None)
    view = view_of(world)
    converses = dialogues.run(view, [("a", "b", "")])
    (converse,) = converses
    assert (converse.actor, converse.partner) == ("a", "b")
    assert converse.outcomes == (
        InformLawOutcome("law-1", "a"),
        ClaimOutcome("c", "took_from", None, None, True, "b"),
    )
    engine = Engine(registry, default_config())
    _, events = engine.step(world, list(converses))
    learned = [e.data for e in events if e.kind == "law_learned"]
    assert learned == [{"villager": "b", "law_id": "law-1", "version": 1, "how": "told"}]
    (claim,) = [e.data for e in events if e.kind == "claim_made"]
    assert claim["actor"] == "b" and claim["act"] == "took_from" and claim["about"] == "c"


def _talk(world: WorldState, registry: Registry, outcomes: tuple[Any, ...]) -> list[Any]:
    from pericles.core.intents import Converse

    engine = Engine(registry, default_config())
    return engine.step(world, [Converse("a", "b", "t", outcomes)])[1]


@pytest.mark.req("REQ-SOC-012")
def test_partner_speaker_claim_is_recorded_with_the_partner_as_claimant(
    world: WorldState, registry: Registry
) -> None:
    """AC1: a claim whose speaker is the Converse's partner is a claim_made by that partner,
    heard by the actor."""
    events = _talk(world, registry, (ClaimOutcome("c", "took_from", None, None, True, "b"),))
    (claim,) = [e.data for e in events if e.kind == "claim_made"]
    assert (claim["actor"], claim["listener"], claim["about"]) == ("b", "a", "c")
    assert claim["via"] == "accuse"
    own = _talk(world, registry, (ClaimOutcome("c", "took_from"),))
    (mine,) = [e.data for e in own if e.kind == "claim_made"]
    assert (mine["actor"], mine["listener"]) == ("a", "b")  # no speaker: the actor


@pytest.mark.req("REQ-SOC-017")
def test_partner_inform_law_teaches_the_initiator(world: WorldState, registry: Registry) -> None:
    """AC1: a law told by the partner is learnt by the actor, if the partner knows it."""
    world.law_knowledge = {"b": {"law-1": 1}}
    events = _talk(world, registry, (InformLawOutcome("law-1", "b"),))
    learned = [e.data for e in events if e.kind == "law_learned"]
    assert learned == [{"villager": "a", "law_id": "law-1", "version": 1, "how": "told"}]
    world.law_knowledge["b"] = {}
    world.law_knowledge["a"] = {}
    assert not [
        e
        for e in _talk(world, registry, (InformLawOutcome("law-1", "b"),))
        if e.kind == "law_learned"
    ]  # b does not know it


@pytest.mark.req("REQ-SOC-012")
def test_speaker_outside_the_conversation_is_rejected(
    world: WorldState, registry: Registry
) -> None:
    """AC1: an outcome naming a speaker who is neither party is dropped alone."""
    events = _talk(world, registry, (ClaimOutcome("a", "other", speaker="c"),))
    (rejected,) = [e.data for e in events if e.kind == "outcome_rejected"]
    assert rejected["reason"] == "bad_speaker"
    assert not [e for e in events if e.kind == "claim_made"]
