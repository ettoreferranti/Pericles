"""Contracts offered and agreed in dialogue (dialogue.v5), and the memories they leave
(REQ-SOC-019)."""

import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from pericles.agents.config import STEERING, AgentConfig, day_and_year
from pericles.agents.dialogue import (
    Dialogues,
    Talk,
    Terms,
    Turn,
    apply_turn,
    check_turn,
    turn_schema,
)
from pericles.agents.memories import CONTRACT_DIED, MemoryItem
from pericles.agents.prompt import load_template
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core import contracts
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import ContractOutcome, ContractTerms, Converse, TerminateContract
from pericles.core.offices import VILLAGE
from pericles.core.state import Villager as V
from pericles.core.state import WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.types import Request, Result

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......")
FIXTURE = Path(__file__).parent / "fixtures" / "dialogue_v4_schema.json"
# The schema arguments the fixture was rendered with, at main 37557a7 (before M3d)
ITEMS, ABOUT, LIMIT, VICTIMS = (
    ["berries", "wood"],
    ["ada", "bo", "smelting"],
    64,
    ["ada", "bo", "cy"],
)
# Words that would tell a villager what to do with a contract (global constraints)
STEERING_WORDS = ("you should", "you must", "you ought", "should pay", "it is wise", "it is best")


@pytest.fixture
def world(make_world: MakeWorld) -> WorldState:
    return make_world(
        ROWS,
        [
            V("a", "Ada", Coord(0, 0), model="m"),
            V("b", "Bo", Coord(1, 0), model="m"),
            V("c", "Cy", Coord(2, 0)),  # scripted
        ],
    )


def v5(initiator: str = "a", partner: str = "b") -> Talk:
    return Talk("t1", initiator, partner, law=True, contracts=True)


def contract(**kw: Any) -> Turn:
    terms = {"give": {"berries": 2}, "get": {"wood": 1}, "every_days": 2, **kw}
    return Turn(say="x", intent="contract", terms=Terms(**terms))


def say(intent: Any, **kw: Any) -> Turn:
    return Turn(say="x", intent=intent, **kw)


def _complete(script: dict[tuple[str, int], Turn]) -> Callable[[Sequence[Request]], list[Result]]:
    def complete(requests: Sequence[Request]) -> list[Result]:
        out = []
        for r in requests:
            n = int(re.search(r"Turn (\d+) of", r.messages[-1].content).group(1))  # type: ignore[union-attr]
            out.append(Result(r, "", script.get((r.villager, n)), None, None, 0, 0, 0.0, False))
        return out

    return complete


@pytest.mark.req("REQ-SOC-019")
def test_contract_offer_accepted_reaches_core(
    world: WorldState, registry: Registry, view_of: Callable[..., View]
) -> None:
    """AC2: Bo proposes a contract in dialogue and Ada accepts it; the Converse carries a
    `ContractOutcome` with Bo as proposer (party a), and the engine makes the contract with
    `made_by: dialogue`. The turn log shows the contract terms."""
    script = {
        ("a", 1): say("ask"),
        ("b", 2): contract(for_days=10, notice_days=1, auto_pay=True),
        ("a", 3): say("accept"),
        ("b", 4): say("leave"),
    }
    dialogues = Dialogues(_complete(script), AgentConfig(), 7, Social(), None)
    converses = dialogues.run(view_of(world), [("a", "b", "")])
    (converse,) = converses
    deal = ContractTerms((("berries", 2),), (("wood", 1),), 2, 10, 1, True)
    assert converse.outcomes == (ContractOutcome("b", deal),)
    log = dialogues.take_events()
    (ended,) = [d for k, d in log if k == "dialogue_ended"]
    assert ended["outcomes"] == ["contract"]
    turns = [d for k, d in log if k == "dialogue_turn"]
    assert turns[1]["intent"] == "contract"
    assert turns[1]["terms"] == {
        "give": {"berries": 2},
        "get": {"wood": 1},
        "partner": False,
        "due_days": None,
        "every_days": 2,
        "for_days": 10,
        "notice_days": 1,
        "auto_pay": True,
    }
    assert turns[0]["terms"] is None
    engine = Engine(registry, default_config())
    _, events = engine.step(world, list(converses))
    (made,) = [e.data["contract"] for e in events if e.kind == "contract_made"]
    assert made["parties"] == ["b", "a"]
    assert made["gives"] == {"b": {"berries": 2}, "a": {"wood": 1}}
    assert (made["period_days"], made["notice_days"], made["auto_pay"]) == (2, 1, True)
    ticks = engine.context.config.calendar.ticks_per_day
    assert made["end_tick"] - made["start_tick"] == 10 * ticks
    assert made["made_by"] == "dialogue"
    remembered = _observe(world, events)
    assert [m.text for m in remembered["b"]] == [
        "You agreed with Ada: you give 2 berries, Ada gives 1 wood, every 2 days for 10 days."
    ]
    assert [m.text for m in remembered["a"]] == [
        "You agreed with Bo: you give 1 wood, Bo gives 2 berries, every 2 days for 10 days."
    ]


@pytest.mark.req("REQ-SOC-019")
def test_contract_defaults_open_ended_at_will(
    world: WorldState, view_of: Callable[..., View]
) -> None:
    """AC2: a contract without for_days, notice_days or auto_pay is open-ended, at will and paid
    by hand; the initiator's proposal makes the initiator party a."""
    view = view_of(world)
    t = v5()
    apply_turn(t, "a", contract(), view)
    assert t.open is not None and t.open[0] == "a"
    assert t.outcomes == []
    apply_turn(t, "b", say("accept"), view)
    deal = ContractTerms((("berries", 2),), (("wood", 1),), 2, None, None, False)
    assert t.outcomes == [ContractOutcome("a", deal)]
    assert t.open is None


@pytest.mark.req("REQ-SOC-019")
def test_invalid_contract_terms_rejected(world: WorldState, view_of: Callable[..., View]) -> None:
    """AC2: a contract turn is checked as the engine would make it (`contract_problem`): a
    period of 0 or above the maximum, an unknown item, a bad duration or notice, nothing given,
    or a party who cannot contract; contract fields on another intent are refused."""
    view = view_of(world)
    config = view.ctx.config
    period, duration = config.max_contract_period_days, config.max_contract_duration_days
    assert check_turn(v5(), "a", contract(), view) is None
    assert check_turn(v5(), "a", contract(every_days=period, for_days=duration), view) is None
    assert check_turn(v5(), "a", contract(notice_days=0), view) is None
    bad_period = f"terms.every_days: must be 1..{period}"
    assert check_turn(v5(), "a", contract(every_days=0), view) == bad_period
    assert check_turn(v5(), "a", contract(every_days=period + 1), view) == bad_period
    assert check_turn(v5(), "a", contract(every_days=None), view) == bad_period
    assert (
        check_turn(v5(), "a", contract(give={"gold": 1}), view) == "terms.give: unknown item 'gold'"
    )
    bad_duration = f"terms.for_days: must be null or 1..{duration}"
    assert check_turn(v5(), "a", contract(for_days=0), view) == bad_duration
    assert check_turn(v5(), "a", contract(for_days=duration + 1), view) == bad_duration
    bad_notice = "terms.notice_days: must be null or at least 0"
    assert check_turn(v5(), "a", contract(notice_days=-1), view) == bad_notice
    assert (
        check_turn(v5(), "a", contract(give={}, get={}), view)
        == "terms: a contract needs give or get"
    )
    assert check_turn(v5(), "a", say("contract"), view) == "terms: contract needs terms"
    assert (
        check_turn(v5(), "a", contract(partner=True), view)
        == "terms: a contract cannot also make partners"
    )
    assert (
        check_turn(v5(), "a", contract(due_days=2), view) == "terms.due_days: only a promise has it"
    )
    # a scripted villager cannot make a contract
    assert (
        check_turn(v5("a", "c"), "a", contract(), view)
        == "contract: the two of you cannot make a contract"
    )
    # nothing carried is needed: a contract binds future periods
    assert world.villagers["a"].inventory.count("berries") == 0
    for field, value in (
        ("every_days", 2),
        ("for_days", 3),
        ("notice_days", 1),
        ("auto_pay", True),
    ):
        offer = say("offer", terms=Terms(give={"wood": 1}, **{field: value}))
        assert check_turn(v5(), "a", offer, view) == f"terms.{field}: only a contract has it"


@pytest.mark.req("REQ-SOC-019")
def test_v4_has_no_contract(world: WorldState, view_of: Callable[..., View]) -> None:
    """AC2: dialogue.v4 and earlier never offer a contract: their schemas are byte-identical to
    main 37557a7 (before M3d), their talks refuse a contract turn and the v4 text does not name
    one; dialogue.v5 offers the contract intent and its terms, and is the default."""
    fixture = json.loads(FIXTURE.read_text())
    v3 = turn_schema(ITEMS, ABOUT, LIMIT, VICTIMS)
    v4 = turn_schema(ITEMS, ABOUT, LIMIT, VICTIMS, ["law-1"])
    assert json.dumps({"v3": v3, "v4": v4}, indent=1) + "\n" == FIXTURE.read_text()
    assert fixture["v4"] == v4
    new = turn_schema(ITEMS, ABOUT, LIMIT, VICTIMS, ["law-1"], contracts=True)
    assert new["properties"]["intent"]["enum"] == [*v4["properties"]["intent"]["enum"], "contract"]
    terms = new["$defs"]["Terms"]["properties"]
    assert list(terms) == [
        "give",
        "get",
        "partner",
        "due_days",
        "every_days",
        "for_days",
        "notice_days",
        "auto_pay",
    ]
    assert terms["give"] == v4["$defs"]["Terms"]["properties"]["give"]
    view = view_of(world)
    old = Talk("t1", "a", "b", law=True)
    assert (
        check_turn(old, "a", contract(), view) == "intent: contracts are not part of this dialogue"
    )
    assert AgentConfig().dialogue_template == "dialogue.v5"
    v4_config = AgentConfig(dialogue_template="dialogue.v4")
    assert not Dialogues(_complete({}), v4_config, 7, Social(), None).contracts
    assert Dialogues(_complete({}), AgentConfig(), 7, Social(), None).contracts
    old_text = load_template("dialogue.v4", ("system", "user", "retry")).system.template
    assert "contract" not in old_text
    text = load_template("dialogue.v5", ("system", "user", "retry")).system.template
    for name in ("contract", "every_days", "for_days", "notice_days", "auto_pay"):
        assert name in text
    lowered = text.lower()
    assert not [w for w in (*STEERING, *STEERING_WORDS) if w in lowered]


@pytest.mark.req("REQ-SOC-019")
def test_contract_on_the_table_and_limits_in_prompt(
    world: WorldState, view_of: Callable[..., View]
) -> None:
    """AC2: the listener sees the contract on the table with its terms; the v5 system text
    states the configured period and duration limits."""
    from pericles.agents.dialogue import dialogue_messages
    from pericles.agents.prompt import Recall

    view = view_of(world)
    t = v5()
    apply_turn(t, "a", contract(for_days=10, notice_days=1, auto_pay=True), view)
    template = load_template("dialogue.v5", ("system", "user", "retry"))
    system, user = dialogue_messages(view, world.villagers["b"], t, Recall(), template)
    assert (
        "Ada offers a contract: gives 2 berries; wants 1 wood; every 2 days for 10 days; "
        "1 days' notice to end it; paid automatically" in user.content
    )
    config = view.ctx.config
    assert f"1 to {config.max_contract_period_days}" in system.content
    assert f"1 to {config.max_contract_duration_days}" in system.content
    t = v5()
    apply_turn(t, "a", contract(), view)
    _, user = dialogue_messages(view, world.villagers["b"], t, Recall(), template)
    assert (
        "Ada offers a contract: gives 2 berries; wants 1 wood; every 2 days, with no end; "
        "ended at will" in user.content
    )


def _observe(state: WorldState, events: list[Event]) -> dict[str, list[MemoryItem]]:
    social = Social()
    calendar = default_config().calendar
    social.observe(state, events, AgentConfig(), calendar=calendar)
    return {vid: social.memories.of(vid) for vid in sorted(state.villagers)}


def _made(a: str, b: str, end: int | None, made_by: str = "dialogue") -> Event:
    record = {
        "id": "contract-1",
        "parties": [a, b],
        "gives": {a: {"berries": 2}, b: {"wood": 1}},
        "period_days": 2,
        "start_tick": 0,
        "end_tick": end,
        "notice_days": None,
        "auto_pay": False,
        "delivered": {a: {}, b: {}},
        "period": 1,
        "made_by": made_by,
    }
    return Event(0, 1, "contract_made", {"contract": record})


@pytest.mark.req("REQ-SOC-019")
def test_contract_memories_both_parties(world: WorldState) -> None:
    """AC3, AC4: both villager parties remember a contract made, each period's fulfilment or
    breach and its termination, each in their own words and with the configured importance;
    no one else remembers them."""
    days = default_config().calendar.ticks_per_day
    parties = ["a", "b"]
    events = [
        _made("a", "b", 10 * days),
        Event(
            1,
            2,
            "contract_fulfilled",
            {"contract_id": "contract-1", "party": "a", "period": 1, "parties": parties},
        ),
        Event(
            2,
            3,
            "contract_breached",
            {
                "contract_id": "contract-1",
                "party": "b",
                "period": 1,
                "owed": {"wood": 1},
                "delivered": {},
                "shortfall": {"wood": 1},
                "parties": parties,
            },
        ),
        Event(
            3,
            4,
            "contract_terminated",
            {
                "contract_id": "contract-1",
                "by": "a",
                "reason": "moving\n\nfar  away",
                "early": True,
                "parties": parties,
                "end_tick": 3,  # at will: it ends now
            },
        ),
        Event(3, 5, "contract_ended", {"contract_id": "contract-9", "parties": parties}),
    ]
    memories = _observe(world, events)
    assert [(m.text, m.importance, m.about) for m in memories["a"]] == [
        (
            "You agreed with Bo: you give 2 berries, Bo gives 1 wood, every 2 days for 10 days.",
            6,
            ("a", "b"),
        ),
        ("contract-1 with Bo: you kept it this period.", 5, ("a", "b")),
        ("contract-1 with Bo: Bo fell 1 wood short this period.", 7, ("a", "b")),
        ("You ended contract-1 with Bo early: moving far away.", 6, ("a", "b")),
        ("contract-9 with Bo has ended.", 6, ("a", "b")),
    ]
    assert [m.text for m in memories["b"]] == [
        "You agreed with Ada: you give 1 wood, Ada gives 2 berries, every 2 days for 10 days.",
        "contract-1 with Ada: Ada kept it this period.",
        "contract-1 with Ada: you fell 1 wood short this period.",
        "Ada ended contract-1 early: moving far away.",
        "contract-9 with Ada has ended.",
    ]
    assert memories["c"] == []


@pytest.mark.req("REQ-SOC-019")
def test_village_contract_memories(world: WorldState) -> None:
    """AC3, AC4: in a contract with the village (made by a meeting), only the villager party
    remembers, naming the village; notice given is remembered with the day the contract ends,
    not as an end; a dead party's contracts end with their death."""
    parties = ["a", VILLAGE]
    calendar = default_config().calendar
    days = calendar.ticks_per_day
    until = "day {} of year {}".format(*day_and_year(calendar, 3 + 2 * days))
    made = _made("a", VILLAGE, None, "meeting-1")
    events = [
        made,
        Event(
            1,
            2,
            "contract_breached",
            {
                "contract_id": "contract-1",
                "party": VILLAGE,
                "period": 1,
                "owed": {"wood": 1},
                "delivered": {},
                "shortfall": {"wood": 1},
                "parties": parties,
            },
        ),
        Event(
            2,
            3,
            "contract_fulfilled",
            {"contract_id": "contract-1", "party": "a", "period": 1, "parties": parties},
        ),
        Event(
            3,
            4,
            "contract_terminated",
            {
                "contract_id": "contract-1",
                "by": "a",
                "reason": "done",
                "early": False,
                "parties": parties,
                "end_tick": 3 + 2 * days,
            },
        ),
        Event(
            4,
            5,
            "contract_terminated",
            {
                "contract_id": "contract-2",
                "by": "b",
                "reason": "died",
                "early": True,
                "parties": ["b", "a"],
                "end_tick": 4,
            },
        ),
    ]
    memories = _observe(world, events)
    assert [(m.text, m.about) for m in memories["a"]] == [
        (
            "You agreed with the village: you give 2 berries, the village gives 1 wood, "
            "every 2 days, with no end.",
            ("a",),
        ),
        ("contract-1 with the village: the village fell 1 wood short this period.", ("a",)),
        ("contract-1 with the village: you kept it this period.", ("a",)),
        (
            f"You gave notice to end contract-1 with the village: done. It binds until {until}.",
            ("a",),
        ),
        ("contract-2 with Bo ended: Bo died.", ("a", "b")),
    ]
    assert memories["b"] == []  # the dead party remembers nothing
    assert CONTRACT_DIED == contracts.DIED
    assert memories["c"] == []


@pytest.mark.req("REQ-SOC-019")
def test_notice_is_remembered_until_the_contract_ends(
    world: WorldState, registry: Registry
) -> None:
    """AC4: a party who gives notice still owes until the contract ends: both parties remember
    the notice and the day the contract ends, the periods in between are still judged, and
    both remember the end when it comes."""
    engine = Engine(registry, default_config())
    calendar = engine.context.config.calendar
    deal = ContractTerms((("berries", 1),), (), 1, None, 1, False)
    world, _ = engine.step(world, [Converse("a", "b", "t", (ContractOutcome("a", deal),))])
    world, events = engine.step(world, [TerminateContract("b", "contract-1", "moving")])
    (notice,) = [e for e in events if e.kind == "contract_terminated"]
    end = notice.tick + calendar.ticks_per_day
    assert notice.data["end_tick"] == end
    while not any(e.kind == "contract_ended" for e in events):
        world, step_events = engine.step(world, [])
        events += step_events
    assert [e.kind for e in events if e.kind.startswith("contract_")] == [
        "contract_terminated",
        "contract_breached",
        "contract_fulfilled",
        "contract_ended",
    ]
    memories = _observe(world, events)
    until = "day {} of year {}".format(*day_and_year(calendar, end))
    assert sorted(m.text for m in memories["a"]) == sorted(
        [
            f"Bo gave notice to end contract-1 early: moving. It binds until {until}.",
            "contract-1 with Bo: you fell 1 berries short this period.",
            "contract-1 with Bo: Bo kept it this period.",
            "contract-1 with Bo has ended.",
        ]
    )
    assert memories["b"][0].text == (
        f"You gave notice to end contract-1 with Ada early: moving. It binds until {until}."
    )
    assert memories["b"][-1].text == "contract-1 with Ada has ended."
    assert memories["b"][-1].importance == 6
