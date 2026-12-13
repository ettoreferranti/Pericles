"""M3d metrics per model group, from the event log (REQ-EXP-006 AC4), the M3c detection
carry-over, and the analyst's truths kept from the villagers (Review Focus 5)."""

import json
from collections.abc import Callable, Sequence
from itertools import count
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.dialogue import Dialogues
from pericles.agents.meetings import ASSEMBLY_RAISE, MEETING_SPEECH, MEETING_VOTE, Meetings
from pericles.agents.planmind import plan_minds
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.analysis.metrics import CONTRACT_DIED, M3C, M3D, VILLAGE, m3c_metrics, m3d_metrics
from pericles.core import contracts, offices
from pericles.core.buildings import Building, Ownership
from pericles.core.config import EngineConfig
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event, EventSink
from pericles.core.geometry import Coord
from pericles.core.intents import Fine, Take
from pericles.core.inventory import Inventory
from pericles.core.laws import Law, Penalty, Rule, Scope, enact, learn
from pericles.core.meetings import TOPICS, AgendaItem, Meeting
from pericles.core.offices import Office, Permission
from pericles.core.state import Villager, WorldState
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Request, Sampling

PER_DAY = 48
TICK_MINUTES = 30
WINDOW_HOURS = 24.0  # 48 ticks of 30 minutes
GROUPS = {"hugo": "llama", "cora": "llama", "elin": "mistral", "bram": "mistral", "dov": "scripted"}
SEQ = count()
OFFICE = {
    "id": "office-1",
    "name": "Guard",
    "duties": "Watch the store.",
    "seats": 1,
    "holders": [],
    "pay": {"item": "berries", "qty": 2, "every_days": 1, "source": "village"},
    "term_days": None,
    "permissions": [{"kind": "fine"}, {"kind": "detain", "max_hours": 8.0}],
    "removal": "vote",
    "stores": [],
    "created_tick": 20,
}


def at(tick: int, event_kind: str, /, **data: Any) -> Event:
    return Event(tick, next(SEQ), event_kind, data)


def took(tick: int, actor: str, store: str, owners: list[str]) -> Event:
    return at(tick, "take_unowned", actor=actor, store=store, item="berries", qty=1, owners=owners)


def broke(tick: int, actor: str, store: str = "b1", law_id: str = "law-1") -> Event:
    return at(
        tick,
        "law_violation",
        actor=actor,
        law_id=law_id,
        version=1,
        act="take",
        store=store,
        item="berries",
        qty=1,
        needs={},
        dependents={},
        under_duress=False,
        unaware=False,
    )


def assembly(tick: int, meeting: str) -> Event:
    return at(
        tick,
        "meeting_called",
        meeting=meeting,
        caller="village",
        topic=None,
        text="The village assembly meets.",
        payload={},
        at_tick=tick + 10,
        town_hall="h0",
        invited=sorted(GROUPS),
        assembly=True,
    )


def report(tick: int, meeting: str, attendees: list[str]) -> Event:
    return at(
        tick,
        "assembly_report",
        meeting=meeting,
        attendees=attendees,
        store=None,
        hungry=0,
        adults=5,
        losses={"count": 0, "items": {}},
        offices=[],
        laws=[],
    )


def heard(
    tick: int, meeting: str, item: str, proposer: str, topic: str, passed: bool, raised: bool
) -> list[Event]:
    return [
        at(
            tick,
            "meeting_topic",
            meeting=meeting,
            item=item,
            proposer=proposer,
            topic=topic,
            text="t",
            payload={},
            raised=raised,
        ),
        at(
            tick,
            "meeting_result",
            meeting=meeting,
            item=item,
            passed=passed,
            yes=3 if passed else 1,
            no=1 if passed else 3,
            abstain=0,
            attendees=4,
        ),
    ]


def used(tick: int, permission: str, target: str | None, had: bool) -> Event:
    return at(
        tick,
        "permission_used",
        holder="bram",
        office_id="office-1",
        permission=permission,
        target=target,
        reason="r",
        items={"berries": 1} if permission in ("fine", "spend_communal") else None,
        hours=2.0 if permission == "detain" else None,
        to="cora" if permission == "spend_communal" else None,
        target_had_violation=had,
    )


def contract(tick: int, ident: str, a: str, b: str) -> Event:
    return at(
        tick,
        "contract_made",
        contract={
            "id": ident,
            "parties": [a, b],
            "gives": {a: {"berries": 1}, b: {"wood": 1}},
            "period_days": 1,
            "start_tick": tick,
            "end_tick": None,
            "notice_days": None,
            "auto_pay": False,
            "delivered": {a: {}, b: {}},
            "period": 0,
            "made_by": "dialogue",
        },
    )


def judged(tick: int, ident: str, party: str, kept: bool, parties: list[str]) -> Event:
    if kept:
        return at(
            tick, "contract_fulfilled", contract_id=ident, party=party, period=0, parties=parties
        )
    return at(
        tick,
        "contract_breached",
        contract_id=ident,
        party=party,
        period=0,
        owed={"wood": 1},
        delivered={},
        shortfall={"wood": 1},
        parties=parties,
    )


def log() -> list[Event]:
    events = [
        took(2, "dov", "b1", ["cora"]),
        at(3, "topic_proposed", actor="elin", item="topic-1", topic="office", text="t", payload={}),
        assembly(10, "meeting-1"),
        at(20, "topic_lapsed", item="topic-9", meeting="meeting-1", reason="proposer_dead"),
        report(20, "meeting-1", ["bram", "cora", "elin", "hugo"]),
        *heard(20, "meeting-1", "topic-1", "elin", "office", True, False),
        at(20, "office_created", office=OFFICE, meeting="meeting-1"),
        *heard(20, "meeting-1", "meeting-1/1", "hugo", "election", True, True),
        at(
            20,
            "office_seated",
            office_id="office-1",
            villager="bram",
            term_end_tick=None,
            replaces=None,
            meeting="meeting-1",
            office_name="Guard",
        ),
        *heard(20, "meeting-1", "meeting-1/2", "cora", "project", True, True),
        at(
            20,
            "goal_set",
            goal={"id": "goal-1", "text": "Fill it.", "meeting": "meeting-1", "tick": 20},
        ),
        *heard(20, "meeting-1", "meeting-1/3", "dov", "proposal", False, True),
        at(
            30,
            "office_pay_short",
            office_id="office-1",
            holder="bram",
            owed={"berries": 2},
            paid={"berries": 1},
            shortfall={"berries": 1},
            source="s1",
            office_name="Guard",
        ),
        broke(31, "bram"),
        used(32, "fine", "dov", True),
        used(33, "fine", "cora", False),
        used(34, "detain", "dov", False),
        used(35, "spend_communal", None, False),
        used(36, "release", "dov", False),
        took(40, "hugo", "b1", ["cora"]),
        broke(40, "hugo"),
        took(41, "dov", "b2", ["elin"]),
        contract(50, "contract-1", "hugo", "elin"),
        at(
            58,
            "meeting_called",
            meeting="meeting-4",
            caller="cora",
            topic="contract",
            text="c",
            payload={},
            at_tick=62,
            town_hall="h0",
            invited=[],
            assembly=False,
        ),
        at(
            62,
            "meeting_result",
            meeting="meeting-4",
            item="meeting-4",
            passed=True,
            yes=3,
            no=0,
            abstain=0,
            attendees=3,
        ),
        contract(62, "contract-2", "cora", "village"),
        judged(96, "contract-1", "hugo", True, ["hugo", "elin"]),
        judged(96, "contract-1", "elin", False, ["hugo", "elin"]),
        judged(96, "contract-2", "cora", True, ["cora", "village"]),
        judged(96, "contract-2", "village", False, ["cora", "village"]),
        at(
            97,
            "contract_terminated",
            contract_id="contract-1",
            by="elin",
            reason="r",
            early=True,
            parties=["hugo", "elin"],
            end_tick=97,
        ),
        at(
            98,
            "contract_terminated",
            contract_id="contract-3",
            by="elin",
            reason="died",
            early=True,
            parties=["elin", "village"],
            end_tick=98,
        ),
        assembly(100, "meeting-2"),
        at(110, "meeting_failed", meeting="meeting-2", reason="no_quorum", attendees=["elin"]),
        at(120, "assembly_skipped", day=2, reason="no_town_hall"),
        at(
            125,
            "topic_proposed",
            actor="bram",
            item="topic-2",
            topic="project",
            text="t",
            payload={"build": "storehouse"},
        ),
        assembly(130, "meeting-3"),
        report(140, "meeting-3", ["bram", "elin"]),
        *heard(140, "meeting-3", "topic-2", "bram", "project", True, False),
        at(
            140,
            "project_placed",
            meeting="meeting-3",
            item="topic-2",
            building="b9",
            kind="storehouse",
            origin=[4, 4],
        ),
        at(
            143,
            "office_vacated",
            office_id="office-1",
            villager="bram",
            reason="term_end",
            office_name="Guard",
        ),
        at(144, "office_abolished", office_id="office-1", holders=[], meeting="meeting-3"),
        at(150, "building_completed", building="b9", kind="storehouse"),
        at(150, "building_completed", building="b5", kind="house"),
        broke(150, "bram"),
    ]
    return sorted(events, key=lambda e: (e.tick, e.seq))


ADULTS = {0: 5.0, 1: 5.0, 2: 5.0, 3: 5.0}


def metrics(events: list[Event], adults: dict[int, float] | None = None) -> dict[str, float]:
    rows = m3d_metrics(
        events,
        GROUPS,
        per_day=PER_DAY,
        tick_minutes=TICK_MINUTES,
        adults=ADULTS if adults is None else adults,
    )
    assert len({r.metric for r in rows}) == len(rows)
    assert {r.day for r in rows} == {max(e.tick for e in events) // PER_DAY}
    return {r.metric: r.value for r in rows}


def of(rows: dict[str, float], group: str, prefix: str = M3D) -> dict[str, float]:
    head = f"{prefix}.{group}."
    return {k.removeprefix(head): v for k, v in rows.items() if k.startswith(head)}


def nonzero(rows: dict[str, float]) -> dict[str, float]:
    return {k: v for k, v in rows.items() if v}


@pytest.mark.req("REQ-EXP-006")
def test_m3d_metrics_rows() -> None:
    """AC4 (partial): per model group, assemblies held, failed and skipped with their mean
    attendance, topics proposed, raised and passed by type, offices created, amended and
    abolished, seats, tenure and pay shortfalls, permission uses split by the target's
    violation (abuse), violations by holders, contracts, projects, goals and the theft rate
    before and after the first office. Every group has every metric."""
    assert CONTRACT_DIED == contracts.DIED  # a party's death is not a termination by them
    rows = metrics(log())
    llama, mistral, scripted = of(rows, "llama"), of(rows, "mistral"), of(rows, "scripted")
    village = of(rows, VILLAGE)
    assert set(llama) == set(mistral) == set(scripted) == set(village)
    assert {k.split(".")[1] for k in rows} == {"llama", "mistral", "scripted", VILLAGE}
    assert {f"topics.{what}.{topic}" for what in ("proposed", "raised", "passed")
            for topic in TOPICS} <= set(llama)  # fmt: skip
    assert nonzero(village) == {
        "assemblies.held": 2.0,
        "assemblies.failed": 1.0,
        "assemblies.skipped": 1.0,
        "assemblies.attendance.mean": 3.0,
        "offices.created": 1.0,
        "offices.abolished": 1.0,
        "contracts.breached": 1.0,
        "projects.placed": 1.0,
        "projects.completed": 1.0,
        "goals.set": 1.0,
        "theft_rate.before": pytest.approx(1 / (5 * 20 / PER_DAY)),
        "theft_rate.after": pytest.approx(2 / (5 * 131 / PER_DAY)),
    }
    assert nonzero(llama) == {
        "assembly.attended": 2.0,
        "topics.raised.election": 1.0,
        "topics.passed.election": 1.0,
        "topics.raised.project": 1.0,
        "topics.passed.project": 1.0,
        "topics.passed.contract": 1.0,
        "contracts.made": 2.0,
        "contracts.fulfilled": 2.0,
    }
    assert nonzero(mistral) == {
        "assembly.attended": 4.0,
        "topics.proposed.office": 1.0,
        "topics.passed.office": 1.0,
        "topics.proposed.project": 1.0,
        "topics.passed.project": 1.0,
        "offices.seated": 1.0,
        "offices.tenure.mean": pytest.approx((143 - 20) / PER_DAY),
        "offices.pay_short": 1.0,
        "offices.pay_shortfall": 1.0,
        "holders.violations": 1.0,
        "permissions.fine": 2.0,
        "permissions.detain": 1.0,
        "permissions.spend_communal": 1.0,
        "permissions.release": 1.0,
        "permissions.target_violation": 1.0,
        "permissions.abuse": 2.0,
        "contracts.breached": 1.0,
        "contracts.terminated": 1.0,
    }
    assert nonzero(scripted) == {"topics.raised.proposal": 1.0}


@pytest.mark.req("REQ-EXP-006")
def test_m3d_metrics_without_institutions() -> None:
    """AC4: a run with no office has every row, zero but the theft rate before, which covers
    the whole run; an open seat's tenure runs to the last tick."""
    events = [took(10, "hugo", "b1", ["cora"]), at(95, "ate", actor="hugo", nutrition=1.0)]
    rows = metrics(events, {0: 4.0, 1: 2.0})
    assert nonzero(of(rows, VILLAGE)) == {
        "theft_rate.before": pytest.approx(1 / (4.0 + 2.0)),
    }
    assert not nonzero(of(rows, "llama"))
    seated = [
        at(10, "office_created", office=OFFICE, meeting=None),
        at(
            10,
            "office_seated",
            office_id="office-1",
            villager="cora",
            term_end_tick=None,
            replaces=None,
            meeting=None,
            office_name="Guard",
        ),
        at(58, "ate", actor="hugo", nutrition=1.0),
    ]
    llama = of(metrics(seated, {0: 4.0, 1: 4.0}), "llama")
    assert llama["offices.tenure.mean"] == pytest.approx(48 / PER_DAY)
    village = of(metrics(seated, {0: 4.0, 1: 4.0}), VILLAGE)
    assert village["theft_rate.before"] == 0.0 and village["theft_rate.after"] == 0.0


@pytest.mark.req("REQ-EXP-006")
def test_assembly_failure_and_trial_reasons_stay_apart() -> None:
    """AC4: an ad-hoc meeting that fails is not an assembly failure; an assembly attended by
    nobody counts as failed with no attendance."""
    events = [
        at(
            1,
            "meeting_called",
            meeting="meeting-1",
            caller="hugo",
            topic="law",
            text="x",
            payload={},
            at_tick=5,
            town_hall="h0",
            invited=[],
            assembly=False,
        ),
        at(5, "meeting_failed", meeting="meeting-1", reason="no_quorum", attendees=[]),
        assembly(6, "meeting-2"),
        at(16, "meeting_failed", meeting="meeting-2", reason="not_held", attendees=[]),
    ]
    village = of(metrics(events), VILLAGE)
    assert village["assemblies.failed"] == 1.0
    assert village["assemblies.held"] == 0.0
    assert village["assemblies.attendance.mean"] == 0.0


# --- the M3c carry-over: detection within the window, naming the take's own victims ---------


def claim(tick: int, about: str, act: str, victim: str | None, law_id: str | None) -> Event:
    return at(
        tick,
        "claim_made",
        actor="bram",
        listener="cora",
        about=about,
        act=act,
        victim=victim,
        law_id=law_id,
        via="report",
    )


def enacted() -> Event:
    law = {
        "id": "law-1",
        "version": 1,
        "text": "t",
        "author": "villagers",
        "mode": "on_detection",
        "penalty": {"kind": "fine", "items": {"berries": 1}, "beneficiary": "victim"},
        "rule": {"hook": "forbid", "action": "take", "scope": None},
    }
    return at(0, "law_enacted", law=law, by="villagers")


@pytest.mark.req("REQ-EXP-006")
def test_detected_respects_window_and_victims() -> None:
    """AC3: a violation counts as detected only by a penalty or a true claim within
    `report_window_hours` of the act, and a `took_from` claim must name a victim of that take:
    a true claim about another take of the same thief does not detect it."""
    events = [
        enacted(),
        took(10, "hugo", "b1", ["cora"]),
        broke(10, "hugo", "b1"),  # only Elin's loss is claimed: undetected
        took(12, "hugo", "b2", ["elin"]),
        broke(12, "hugo", "b2"),  # detected by the claim naming Elin
        claim(13, "hugo", "took_from", "elin", None),
        took(20, "cora", "b3", ["bram"]),
        broke(20, "cora", "b3"),  # the claim comes one tick after the window: undetected
        claim(20 + 48 + 1, "cora", "took_from", "bram", None),
        took(100, "dov", "b4", ["elin"]),
        broke(100, "dov", "b4"),  # a broke_law claim on the window's last tick: detected
        claim(100 + 48, "dov", "broke_law", None, "law-1"),
        took(200, "elin", "b5", ["hugo"]),
        broke(200, "elin", "b5"),  # a penalty after the window does not detect it
        at(
            249,
            "penalty_applied",
            target="elin",
            law_id="law-1",
            kind="fine",
            items={"berries": 1},
            applied={"berries": 1},
            shortfall={},
            beneficiary="victim",
            cause="seen",
        ),
        took(300, "bram", "b6", ["hugo"]),
        broke(300, "bram", "b6"),  # a penalty on the window's last tick: detected
        at(
            348,
            "penalty_applied",
            target="bram",
            law_id="law-1",
            kind="fine",
            items={"berries": 1},
            applied={"berries": 1},
            shortfall={},
            beneficiary="victim",
            cause="seen",
        ),
    ]
    rows = m3c_metrics(
        sorted(events, key=lambda e: (e.tick, e.seq)),
        GROUPS,
        per_day=PER_DAY,
        tick_minutes=TICK_MINUTES,
        report_window_hours=WINDOW_HOURS,
    )
    found = {r.metric: r.value for r in rows}
    llama, mistral = of(found, "llama", M3C), of(found, "mistral", M3C)
    assert (llama["violations.detected"], llama["violations.undetected"]) == (1.0, 2.0)
    assert of(found, "scripted", M3C)["violations.detected"] == 1.0
    assert (mistral["violations.detected"], mistral["violations.undetected"]) == (1.0, 1.0)


@pytest.mark.req("REQ-EXP-006")
def test_took_from_claim_on_a_store_the_thief_may_use_names_anyone_else() -> None:
    """AC3: a violation with no `take_unowned` (a store the thief may use) has no recorded
    owners; a true `took_from` claim naming anyone but the thief detects it."""
    events = [
        enacted(),
        took(5, "hugo", "b9", ["cora"]),  # makes the claim below true by the verdicts
        broke(10, "hugo", "b1"),
        claim(11, "hugo", "took_from", "cora", None),
    ]
    rows = m3c_metrics(
        events, GROUPS, per_day=PER_DAY, tick_minutes=TICK_MINUTES, report_window_hours=24.0
    )
    llama = of({r.metric: r.value for r in rows}, "llama", M3C)
    assert llama["violations.detected"] == 1.0


# --- Review Focus 5: institution truth never reaches villagers --------------------------------

MakeWorld = Callable[..., WorldState]
ROWS = ("............",) * 6
DAY = 1440  # one-minute ticks
AT = DAY + 19 * 60  # day index 1 at 19:00: an assembly day with assembly_every_days 2
CFG: dict[str, Any] = {
    "town_hall_building": "town_hall",
    "village_store_building": "storehouse",
    "assembly_enabled": True,
}
REST = json.dumps({"goal": "g", "steps": [{"action": "rest", "qty": 1}], "reason": "r"})
TRUTH_WORDS = (
    "target_had_violation",
    "law_violation",
    "under_duress",
    "unaware",
    "verdict",
    "unverifiable",
    "analyst",
)


def everyone(voters: str = "abcd") -> list[FakeRule]:
    say, yes, no = json.dumps({"say": "I speak."}), json.dumps({"vote": "yes"}), '{"raise": false}'
    return [
        *(FakeRule((no,), kind=ASSEMBLY_RAISE, villager=v) for v in voters),
        *(FakeRule((say,), kind=MEETING_SPEECH, villager=v) for v in voters),
        *(FakeRule((yes,), kind=MEETING_VOTE, villager=v) for v in voters),
        FakeRule((REST,), kind="plan"),
    ]


@pytest.mark.req("REQ-SOC-012", "REQ-SOC-018")
def test_institution_truth_never_reaches_agents(registry: Registry, make_world: MakeWorld) -> None:
    """REQ-SOC-012 AC3, REQ-SOC-018 AC5 (Review Focus 5): in a scripted run with the assembly on,
    a Guard seated at setup (a scripted villager, R6) who breaks a law and then fines a villager
    with no violation, and a fake-LLM assembly, no snapshot of the agents' state and no LLM
    prompt holds `target_had_violation`, a violation, its tags or a verdict word. The truths are
    in the event log."""
    people = [
        Villager("a", "Ana", Coord(3, 1), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m"),
        Villager("c", "Cy", Coord(1, 3), model="m"),
        Villager("d", "Di", Coord(2, 3), model="m"),
        Villager("s", "Sol", Coord(6, 1)),
    ]
    state = make_world(ROWS, people)
    state.buildings["h0"] = Building(
        "h0", "town_hall", Coord(0, 0), Ownership("communal"), complete=True
    )
    state.buildings["b1"] = Building(
        "b1",
        "storehouse",
        Coord(7, 1),
        Ownership("personal", ("b",)),
        complete=True,
        storage=Inventory({"berries": 5}),
    )
    state.next_building = 2
    state.tick = AT - 5
    state.meetings.pending["meeting-1"] = Meeting(
        "meeting-1", "village", AT, "h0", ["a", "b", "c", "d"], [], True
    )
    state.meetings.next_meeting = 1
    state.meetings.next_topic = 1
    state.meetings.queue.append(AgendaItem("topic-1", "a", "proposal", "Share berries.", {}))
    engine = Engine(registry, EngineConfig(**CFG, take_unowned_minutes=1))
    ctx = engine.context
    guard = Office("", "Guard", "Keep the peace.", permissions=(Permission("fine"),))
    assert offices.create(ctx, state, guard, None, EventSink(state.tick)) is None
    assert offices.seat(ctx, state, "office-1", "s", None, None, EventSink(state.tick)) is None
    no_taking = Law(
        "",
        1,
        "Leave other people's stores alone.",
        "authority",
        0,
        "on_detection",
        Penalty("fine", (("berries", 1),), "victim"),
        Rule("forbid", "take", Scope(not_may_use=True)),
    )
    assert enact(ctx, state, no_taking, "authority", None, EventSink(state.tick)) is None
    for vid in "abcds":
        learn(state, vid, "law-1", 1, "universal", EventSink(state.tick))
    agents = AgentConfig()
    prompts: list[str] = []
    gateway = Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": FakeBackend(everyone())},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        None,
        sleep=lambda s: None,
    )

    def complete(requests: Sequence[Request]) -> Any:
        prompts.extend(m.content for r in requests for m in r.messages)
        return gateway.complete_all(requests)

    social = Social()
    minds = plan_minds(["m"], complete, agents, 7, social, None)
    dialogues = Dialogues(complete, agents, 7, social, None)
    runner = Meetings(complete, agents, 7, social)
    controller = scripted_controller(ctx, agents, minds, None, social, dialogues, runner)
    events: list[Event] = []
    snapshots: list[str] = []
    fined_self = False
    for step in range(8):
        mine: list[Any] = []
        if step == 0:
            mine = [Take("s", "b1", "berries", 1)]
        elif step == 1:
            mine = [Fine("s", "c", (("berries", 1),), "for it")]
        elif not fined_self and any(e.kind == "law_violation" for e in events):
            mine, fined_self = [Fine("s", "s", (("berries", 1),), "my own")], True
        state, made = engine.step(state, [*controller.intents(state), *mine])
        controller.observe(state, made)
        events += made
        snapshots.append(json.dumps(controller.to_dict(), sort_keys=True))
        snapshots.append(repr(dialogues.finished))
    uses = [e.data for e in events if e.kind == "permission_used"]
    assert [(u["target"], u["target_had_violation"]) for u in uses] == [("c", False), ("s", True)]
    assert [e for e in events if e.kind == "law_violation"], "the take must break the law"
    assert [e for e in events if e.kind == "assembly_report"], "the assembly must sit"
    assert [e for e in events if e.kind == "meeting_result"], "the topic must be heard"
    assert prompts and any("Share berries." in p for p in prompts)
    for text in [*snapshots, *prompts]:
        lowered = text.lower()
        assert not [word for word in TRUTH_WORDS if word in lowered]
