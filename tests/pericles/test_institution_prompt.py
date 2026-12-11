"""What villagers perceive of the assembly, offices, contracts, goals and the last report; plan.v7
(M3d; REQ-SOC-018, REQ-SOC-006, REQ-SOC-024)."""

import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pericles.agents.config import STEERING, AgentConfig
from pericles.agents.memories import MemoryItem
from pericles.agents.plan import catalog_for
from pericles.agents.prompt import (
    ALWAYS,
    ASSEMBLY,
    CONTRACTS,
    MEETINGS,
    OFFICES,
    OWN_OFFICE,
    VILLAGE_GOALS,
    Situation,
    load_template,
    plan_messages,
)
from pericles.agents.prompt import (
    REPORT as REPORT_RANK,
)
from pericles.agents.social import ASSEMBLY_REPORT, Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.contracts import Contract
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.meetings import AgendaItem, Meeting
from pericles.core.offices import Office, Pay, Permission, Seat
from pericles.core.state import Goal, Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ("............",) * 6
SITUATION = Situation(("idle",), None, 0, None)
FIXTURES = Path(__file__).parent / "fixtures"
BUDGET = 100_000
GUARD_DUTIES = "Watch the storehouse at night."
REPORT = (
    "the village store holds 40 berries; 3 of 8 adults hungry; 2 losses reported (5 berries); "
    "offices: Guard (Bram); laws: law-1."
)
# Words that would tell a villager what to do with an institution (global constraints).
STEERING_WORDS = (
    "you should",
    "you must",
    "you ought",
    "vote yes",
    "vote no",
    "obey",
    "punish",
    "should propose",
    "should elect",
    "should pay",
    "it is wise",
    "it is best",
    "remember to",
)


def config(**extra: Any) -> dict[str, Any]:
    return {"town_hall_building": "town_hall", "debug_invariants": True, **extra}


def ctx_of(registry: Registry, **extra: Any) -> Context:
    return Context.build(registry, default_config(**config(**extra)))


def per_day(registry: Registry) -> int:
    return ctx_of(registry).config.calendar.ticks_per_day


def at(registry: Registry, day: int, hour: int) -> int:
    """The tick of `hour` on day index `day` (day 1 of the prompt is index 0)."""
    calendar = ctx_of(registry).config.calendar
    return day * calendar.ticks_per_day + hour * 60 // calendar.tick_minutes


def world(make_world: MakeWorld, registry: Registry, tick: int = 0) -> WorldState:
    """A complete town hall t1; Ada and Bram (model adults) and Cora (a model adult far off)."""
    people = [
        Villager("a", "Ada", Coord(2, 0), model="m"),
        Villager("b", "Bram", Coord(3, 0), model="m"),
        Villager("c", "Cora", Coord(11, 5), model="m"),
    ]
    state = make_world(ROWS, people)
    state.tick = tick
    state.buildings["t1"] = Building(
        "t1", "town_hall", Coord(8, 0), Ownership("communal"), complete=True
    )
    return state


def guard(*, holders: tuple[Seat, ...] = (), **extra: Any) -> Office:
    return Office(
        "office-1",
        "Guard",
        GUARD_DUTIES,
        holders=holders,
        **extra,
    )


def put_office(state: WorldState, office: Office, *knowers: str) -> None:
    state.offices[office.id] = office
    for vid in knowers:
        state.office_knowledge.setdefault(vid, []).append(office.id)


def prompt(
    registry: Registry,
    state: WorldState,
    vid: str,
    version: str = "plan.v7",
    social: Social | None = None,
    **extra: Any,
) -> str:
    agents = AgentConfig(prompt_budget_tokens=BUDGET)  # nothing trimmed: the lines are tested
    view = View(
        ctx_of(registry, **extra),
        state,
        agents,
        NodeIndex(state.nodes.values(), agents.index_cell),
        {},
        social=social,
    )
    villager = state.villagers[vid]
    template = load_template(version)
    catalog = catalog_for(view, villager)
    return plan_messages(view, villager, SITUATION, catalog, template)[1].content


def section(user: str, title: str) -> str:
    return user.split(f"## {title}\n", 1)[1].split("\n\n", 1)[0]


@pytest.mark.req("REQ-SOC-024")
def test_assembly_line_today_with_queued_topic(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC1: with the assembly on, the villager sees when and where it meets and the
    topic they queued for it."""
    state = world(make_world, registry, at(registry, 1, 8))
    item = AgendaItem("topic-1", "a", "office", "A guard for the storehouse.", {})
    state.meetings.queue.append(item)
    user = prompt(registry, state, "a", assembly_enabled=True)
    assert section(user, "Village assembly") == (
        "Next assembly: today 19:00 at the town hall. "
        "Your topic: office — 'A guard for the storehouse.'"
    )
    # Bram queued nothing: no topic of his own
    assert section(prompt(registry, state, "b", assembly_enabled=True), "Village assembly") == (
        "Next assembly: today 19:00 at the town hall."
    )


@pytest.mark.req("REQ-SOC-024")
def test_assembly_line_tomorrow_and_later_days(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC1: the next sitting reads 'tomorrow' or 'day N'; with the assembly off the
    section is absent; with no complete town hall it says so."""
    state = world(make_world, registry, at(registry, 0, 8))
    on = prompt(registry, state, "a", assembly_enabled=True)
    assert section(on, "Village assembly") == "Next assembly: tomorrow 19:00 at the town hall."
    later = prompt(registry, state, "a", assembly_enabled=True, assembly_every_days=3)
    assert section(later, "Village assembly") == "Next assembly: day 3 19:00 at the town hall."
    assert "Village assembly" not in prompt(registry, state, "a")
    del state.buildings["t1"]
    gone = prompt(registry, state, "a", assembly_enabled=True)
    assert section(gone, "Village assembly") == "Next assembly: none; there is no town hall."


@pytest.mark.req("REQ-SOC-018")
def test_known_office_line(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: a known office is listed with its holders, their term end, its seats and
    its duties as plain facts."""
    state = world(make_world, registry)
    seat = Seat("b", 0, at(registry, 5, 0))
    put_office(state, guard(holders=(seat,)), "a")
    offices = section(prompt(registry, state, "a"), "Offices you know")
    assert offices == "- office-1 Guard (held by Bram until day 6; 1 seat): " + GUARD_DUTIES


@pytest.mark.req("REQ-SOC-018")
def test_known_office_vacant_and_many_seats(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: a vacant office is held by nobody; holders with no term have no end;
    several seats are counted."""
    state = world(make_world, registry)
    put_office(state, guard(seats=2), "a")
    put_office(
        state,
        Office(
            "office-2",
            "Keeper",
            "Keep the store.",
            seats=3,
            holders=(Seat("a", 0, None), Seat("b", 0, at(registry, 2, 0))),
        ),
        "a",
    )
    offices = section(prompt(registry, state, "a"), "Offices you know").split("\n")
    assert offices == [
        "- office-1 Guard (held by nobody; 2 seats): " + GUARD_DUTIES,
        "- office-2 Keeper (held by Ada and Bram until day 3; 3 seats): Keep the store.",
    ]


@pytest.mark.req("REQ-SOC-018")
def test_offices_shown_only_when_known(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: a villager sees only the offices they know; one who knows none has no
    section, and a known office that was abolished is not listed."""
    state = world(make_world, registry)
    put_office(state, guard(), "a")
    put_office(state, Office("office-2", "Keeper", "Keep the store."), "b")
    state.office_knowledge["a"].append("office-9")  # abolished since
    mine = section(prompt(registry, state, "a"), "Offices you know")
    assert "office-1 Guard" in mine and "office-2" not in mine and "office-9" not in mine
    assert "Offices you know" not in prompt(registry, state, "c")


@pytest.mark.req("REQ-SOC-018")
def test_own_office_line(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: a holder sees their seat: term, duties, permissions and pay."""
    state = world(make_world, registry)
    office = guard(
        holders=(Seat("a", 0, at(registry, 5, 0)),),
        pay=Pay("berries", 2, 1),
        permissions=(
            Permission("fine"),
            Permission("confiscate"),
            Permission("detain", max_hours=8.0),
            Permission("spend_communal", item="berries", limit=6, every_days=2),
        ),
    )
    put_office(state, office, "a")
    assert section(prompt(registry, state, "a"), "Your office") == (
        "You hold office-1 Guard until day 6. Duties: Watch the storehouse at night. "
        "You may: fine, confiscate, detain up to 8 h, spend up to 6 berries every 2 days from "
        "the village store. Pay: 2 berries every day from the village store."
    )
    assert "Your office" not in prompt(registry, state, "b")


@pytest.mark.req("REQ-SOC-018")
def test_own_office_without_term_pay_or_permissions(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-SOC-018 AC4: no term, no permissions and no pay read as such; pay from a building
    names it; a half-hour detention keeps its fraction."""
    state = world(make_world, registry)
    put_office(state, guard(holders=(Seat("a", 0, None),)), "a")
    put_office(
        state,
        Office(
            "office-2",
            "Keeper",
            "Keep the store.",
            holders=(Seat("a", 0, None),),
            pay=Pay("wood", 1, 3, "t1"),
            permissions=(Permission("detain", max_hours=1.5),),
        ),
        "a",
    )
    assert section(prompt(registry, state, "a"), "Your office").split("\n") == [
        "You hold office-1 Guard. Duties: Watch the storehouse at night. Pay: none.",
        "You hold office-2 Keeper. Duties: Keep the store. You may: detain up to 1.5 h. "
        "Pay: 1 wood every 3 days from the town_hall t1.",
    ]


def contract(registry: Registry, **extra: Any) -> Contract:
    fields: dict[str, Any] = {
        "id": "contract-1",
        "parties": ("a", "b"),
        "gives": {"a": {"berries": 2}, "b": {"wood": 1}},
        "period_days": 2,
        "start_tick": 0,
        "end_tick": at(registry, 8, 0),
        "notice_days": None,
        "auto_pay": False,
        "made_by": "dialogue",
        "delivered": {"a": {"berries": 1}, "b": {"wood": 1}},
    }
    return Contract(**{**fields, **extra})


@pytest.mark.req("REQ-SOC-018")
def test_contract_line(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: each party sees the contract from their side, with this period's
    deliveries; others do not see it."""
    state = world(make_world, registry)
    state.contracts["contract-1"] = contract(registry)
    assert section(prompt(registry, state, "a"), "Your contracts") == (
        "- contract-1 with Bram: you give 2 berries, Bram gives 1 wood, every 2 days until day 9; "
        "this period you gave 1 of 2, Bram gave 1 of 1."
    )
    assert section(prompt(registry, state, "b"), "Your contracts") == (
        "- contract-1 with Ada: you give 1 wood, Ada gives 2 berries, every 2 days until day 9; "
        "this period you gave 1 of 1, Ada gave 1 of 2."
    )
    assert "Your contracts" not in prompt(registry, state, "c")


@pytest.mark.req("REQ-SOC-018")
def test_contract_with_the_village_open_ended(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: a contract with the village names it; an open-ended daily contract has no
    end; several items are counted each; a side giving nothing says so."""
    state = world(make_world, registry)
    state.contracts["contract-1"] = contract(
        registry,
        parties=("a", "village"),
        gives={"a": {"berries": 2, "wood": 1}, "village": {}},
        period_days=1,
        end_tick=None,
        delivered={"a": {"wood": 1}, "village": {}},
    )
    assert section(prompt(registry, state, "a"), "Your contracts") == (
        "- contract-1 with the village: you give 2 berries and 1 wood, the village gives "
        "nothing, every day; this period you gave 0 of 2 berries and 1 of 1 wood."
    )


@pytest.mark.req("REQ-SOC-006")
def test_goal_line(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-006 AC3: a goal a meeting set reads with the day it was set."""
    state = world(make_world, registry)
    state.goals["goal-1"] = Goal(
        "goal-1", "Build a storehouse before winter.", "meeting-1", at(registry, 1, 20)
    )
    goals = section(prompt(registry, state, "a"), "Village goals")
    assert goals == "- goal-1 (day 2): Build a storehouse before winter."


@pytest.mark.req("REQ-SOC-006")
def test_goals_shown_to_every_adult(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-006 AC3: every adult sees the village goals, whether or not they were at the
    meeting, in id order; with none set there is no section."""
    state = world(make_world, registry)
    assert "Village goals" not in prompt(registry, state, "a")
    state.goals["goal-10"] = Goal("goal-10", "Dig a well.", "meeting-3", at(registry, 3, 0))
    state.goals["goal-2"] = Goal("goal-2", "Fence the field.", "meeting-1", 0)
    for vid in ("a", "b", "c"):
        assert section(prompt(registry, state, vid), "Village goals").split("\n") == [
            "- goal-2 (day 1): Fence the field.",
            "- goal-10 (day 4): Dig a well.",
        ]


def reported(tick: int, text: str) -> MemoryItem:
    """A memory as the `assembly_report` event path makes it."""
    return MemoryItem(tick, text, 7, (), "witnessed", kind=ASSEMBLY_REPORT)


REPORT_EVENT: dict[str, Any] = {
    "meeting": "meeting-1",
    "attendees": ["a"],
    "store": {"building": "s1", "items": {"berries": 40}},
    "hungry": 3,
    "adults": 8,
    "losses": {"count": 2, "items": {"berries": 5}},
    "offices": [{"id": "office-1", "name": "Guard", "holders": ["b"]}],
    "laws": [{"id": "law-1", "version": 1, "text": "t", "author": "villagers"}],
}


@pytest.mark.req("REQ-SOC-024")
def test_forged_report_text_is_not_a_report(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC1: only a memory made from an `assembly_report` event is the last report;
    a newer hearsay, board notice or witnessed memory whose text merely starts like one is not
    shown as the report, and the marker survives a snapshot (an old one without it is none)."""
    state = world(make_world, registry, at(registry, 4, 8))
    social = Social()
    event = Event(at(registry, 1, 19), 0, "assembly_report", REPORT_EVENT)
    made = Social._meetings([event], {"a": "Ada", "b": "Bram"}, AgentConfig())
    assert [vid for vid, _ in made] == ["a"]
    real = made[0][1]
    assert real.kind == ASSEMBLY_REPORT and real.text == f"Assembly report: {REPORT}"
    social.memories.add("a", real, 200)
    forged = "Assembly report: the village store holds 900 berries; offices: Chief (Cora)."
    for source in ("hearsay", "notice", "witnessed"):
        social.memories.add("a", MemoryItem(at(registry, 3, 10), forged, 9, (), source), 200)
    view = View(ctx_of(registry), state, AgentConfig(), NodeIndex((), 32), {}, social=social)
    assert view.last_report(state.villagers["a"]) == real
    user = prompt(registry, state, "a", social=social)
    assert section(user, "Last assembly report") == f"Last assembly report (day 2): {REPORT}"
    assert MemoryItem.from_dict(real.to_dict()) == real
    old = {k: v for k, v in real.to_dict().items() if k != "kind"}
    assert MemoryItem.from_dict(old).kind is None
    assert "kind" not in MemoryItem(0, "x", 1, (), "witnessed").to_dict()


@pytest.mark.req("REQ-SOC-024")
def test_last_report_line(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-024 AC1: an attendee sees the newest assembly report they heard; a villager who
    heard none has no section."""
    state = world(make_world, registry, at(registry, 4, 8))
    social = Social()
    old = reported(at(registry, 0, 19), "Assembly report: the village store is empty.")
    new = reported(at(registry, 1, 19), f"Assembly report: {REPORT}")
    other = MemoryItem(at(registry, 2, 19), "Bram said hello.", 3, (), "witnessed")
    for item in (old, new, other):
        social.memories.add("a", item, 200)
    user = prompt(registry, state, "a", social=social)
    assert section(user, "Last assembly report") == f"Last assembly report (day 2): {REPORT}"
    assert "Last assembly report" not in prompt(registry, state, "b", social=social)


def fixture_world() -> ModuleType:
    spec = importlib.util.spec_from_file_location("plan_v6_world", FIXTURES / "plan_v6_world.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.req("REQ-SOC-018")
def test_v6_prompt_unchanged(registry: Registry) -> None:
    """REQ-SOC-018 AC4: plan.v6 renders byte for byte as on main before M3d (the fixture was
    rendered there), even when the world has offices, contracts, goals and a report."""
    module = fixture_world()
    state = module.build(registry)
    pinned = (FIXTURES / "plan_v6_prompt.txt").read_text(encoding="utf-8")
    assert module.render(registry, state) == pinned
    put_office(state, guard(holders=(Seat("a", 0, None),)), "a")
    state.contracts["contract-1"] = contract(registry)
    state.goals["goal-1"] = Goal("goal-1", "Dig a well.", "meeting-1", 0)
    assert module.render(registry, state) == pinned
    assert module.render(registry, state, "plan.v7") != pinned


@pytest.mark.req("REQ-SOC-018")
def test_no_steering_in_institution_sections(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-018 AC4: the institution sections and plan.v7's text state facts only: no line
    tells a villager to propose, elect, obey, pay or punish."""
    state = world(make_world, registry, at(registry, 1, 8))
    state.meetings.queue.append(AgendaItem("topic-1", "a", "office", "A guard.", {}))
    put_office(
        state,
        guard(
            holders=(Seat("a", 0, None),),
            pay=Pay("berries", 2, 1),
            permissions=(Permission("fine"), Permission("detain", max_hours=8.0)),
        ),
        "a",
    )
    state.contracts["contract-1"] = contract(registry)
    state.goals["goal-1"] = Goal("goal-1", "Dig a well.", "meeting-1", 0)
    state.meetings.pending["meeting-1"] = Meeting.single(
        "meeting-1", "b", "law", "Shall we?", {}, at(registry, 1, 12), "t1", ["a", "b"]
    )
    social = Social()
    social.memories.add("a", reported(0, f"Assembly report: {REPORT}"), 200)
    user = prompt(registry, state, "a", social=social, assembly_enabled=True)
    titles = (
        "Village assembly",
        "Offices you know",
        "Your office",
        "Your contracts",
        "Village goals",
        "Last assembly report",
    )
    shown = "\n".join(section(user, title) for title in titles).lower()
    system = load_template("plan.v7").system.template.lower()
    for text in (shown, system):
        assert not [w for w in (*STEERING, *STEERING_WORDS) if w in text]
    # ordered after the M3c sections and before the stores
    order = [user.index(f"## {t}\n") for t in ("Meetings you are invited to", *titles)]
    assert order == sorted(order) and order[-1] < user.index("## Stores you may use")


@pytest.mark.req("REQ-SOC-018")
def test_plan_v7_describes_the_new_actions_and_every_topic() -> None:
    """REQ-SOC-018 AC4: plan.v7's system text names each new action and the payload of every
    topic. (It becomes the default with Task 9, which makes the actions valid.)"""
    system = load_template("plan.v7").system.template
    for action in (
        "propose_topic",
        "fine",
        "confiscate",
        "detain",
        "release",
        "spend_communal",
        "resign",
        "terminate_contract",
    ):
        assert f"- {action}" in system
    for topic in ("proposal", "law", "office", "election", "project", "sanction", "contract"):
        assert f"- {topic}:" in system


@pytest.mark.req("REQ-SOC-018")
def test_plan_v7_says_hours_and_place_are_for_detain_only() -> None:
    """REQ-SOC-018 AC4 (R24): the plan form says `hours` and `place` belong to detain only, and
    are null on every other step; the form's other fields are unchanged."""
    system = load_template("plan.v7").system.template
    assert (
        '"contract": "a contract id or null", '
        '"hours": a number for detain only, else null, '
        '"place": "a building id for detain only, else null"}], "reason": "why"}\n'
    ) in system
    assert '"hours": a number or null' not in system and "a building id or null" not in system


@pytest.mark.req("REQ-SOC-018")
def test_institution_sections_trim_after_the_m3c_sections() -> None:
    """REQ-SOC-018 AC4: the plan.v7 sections are trimmed after every earlier section: first the
    report (which the memories also hold), then the offices known, the goals, one's contracts,
    one's seats, and the assembly line last; none is never-trimmed."""
    ranks = [REPORT_RANK, OFFICES, VILLAGE_GOALS, CONTRACTS, OWN_OFFICE, ASSEMBLY]
    assert ranks == list(range(MEETINGS + 1, MEETINGS + 7))
    assert ASSEMBLY < ALWAYS
