"""Accusation verdicts: analysis-only ground truth (REQ-SOC-012 AC3)."""

import json
from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.social import Social
from pericles.analysis.accusations import accusations, verdict
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config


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
    theft and an accusation hold no verdict (that nothing in core or agents imports the analysis
    is checked in test_core_boundaries)."""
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


def enacted(tick: int = 1, rule: dict[str, Any] | None = None, law_id: str = "law-1") -> Event:
    rule = {"hook": "forbid", "action": "take", "scope": None} if rule is None else rule
    law = {"id": law_id, "version": 1, "text": "No taking.", "author": "villagers", "rule": rule}
    return Event(tick, 0, "law_enacted", {"law": law, "by": "villagers", "meeting": None})


def violation(tick: int = 5, actor: str = "hugo", law_id: str = "law-1") -> Event:
    data = {"actor": actor, "law_id": law_id, "version": 1, "act": "take"}
    return Event(tick, 1, "law_violation", data)


def broke_law(tick: int = 9, law_id: str | None = "law-1", **kw: Any) -> Event:
    return accused(tick, act="broke_law", victim=None, law_id=law_id, **kw)


@pytest.mark.req("REQ-SOC-012")
@pytest.mark.parametrize(
    ("log", "claim", "expected"),
    [
        ([enacted(), violation()], broke_law(), "true"),  # a violation of that law by the accused
        ([enacted(), violation(actor="dov")], broke_law(), "false"),  # someone else broke it
        ([enacted(), violation(law_id="law-2")], broke_law(), "false"),  # another law
        ([enacted()], broke_law(), "false"),  # the law existed, no violation
        ([enacted(), violation(tick=12)], broke_law(tick=9), "false"),  # violated after the claim
        ([enacted(), violation(tick=9)], broke_law(tick=9), "true"),  # same tick, logged before
        ([enacted(), violation()], broke_law(law_id="law-7"), "unverifiable"),  # unknown id
        ([enacted(), violation()], broke_law(law_id=None), "unverifiable"),  # no id at all
        ([enacted(tick=20)], broke_law(tick=9), "unverifiable"),  # not yet enacted
    ],
)
def test_broke_law_verdicts(log: list[Event], claim: Event, expected: str) -> None:
    """AC3: a broke_law claim is true if a law_violation of that law by the accused precedes it,
    false if the law existed and there is none, unverifiable if the law is unknown, named by
    no id, or has no rule."""
    events = sorted([*KNOWN, *log, claim], key=lambda e: (e.tick, e.seq))
    assert verdict(events, claim) == expected


@pytest.mark.req("REQ-SOC-012")
def test_broke_law_unverifiable_without_a_rule() -> None:
    """AC3: a law with no rule (a by_villagers statement) cannot be broken, so a claim that it
    was is unverifiable, not false; an amendment that adds a rule makes it checkable."""
    plain = Event(
        1,
        0,
        "law_enacted",
        {"law": {"id": "law-1", "version": 1, "rule": None, "author": "villagers"}, "by": "x"},
    )
    claim = broke_law()
    assert verdict(sorted([*KNOWN, plain, claim], key=lambda e: (e.tick, e.seq)), claim) == (
        "unverifiable"
    )
    rule = {"hook": "forbid", "action": "take", "scope": None}
    law = {"id": "law-1", "version": 2, "rule": rule, "author": "villagers"}
    amended = Event(3, 0, "law_amended", {"law": law, "by": "villagers", "meeting": None})
    events = sorted([*KNOWN, plain, amended, claim], key=lambda e: (e.tick, e.seq))
    assert verdict(events, claim) == "false"


@pytest.mark.req("REQ-SOC-012")
def test_broke_law_claim_after_a_repeal_is_still_judged() -> None:
    """AC3: a repeal does not make a law unknown: a claim after it is true if the accused broke
    the law before, false if not."""
    repealed = Event(7, 0, "law_repealed", {"law_id": "law-1", "version": 1, "by": "villagers"})
    claim = broke_law(tick=9)
    both = sorted([*KNOWN, enacted(), violation(), repealed, claim], key=lambda e: (e.tick, e.seq))
    assert verdict(both, claim) == "true"
    none = sorted([*KNOWN, enacted(), repealed, claim], key=lambda e: (e.tick, e.seq))
    assert verdict(none, claim) == "false"
