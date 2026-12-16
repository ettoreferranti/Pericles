"""Intention minds, the scorer path: the router, the scorer's choice expanded and adopted, the
intent events and a failed intention (REQ-AGT-013, REQ-AGT-014)."""

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, RouterConfig, ScorerConfig, ticks_for_hours
from pericles.agents.intent_prompt import intent_messages
from pericles.agents.intentmind import IntentMind
from pericles.agents.intents import Intent, menu_for
from pericles.agents.plan import Plan, Step, catalog_for
from pericles.agents.planmind import Record, plan_minds
from pericles.agents.prompt import Situation, load_template
from pericles.agents.scorer import SCORER_REASON
from pericles.agents.scripted import ScriptedMind, scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import Eat, MoveTo
from pericles.core.inventory import Inventory
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.fake import FakeBackend, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Sampling

MakeWorld = Callable[..., WorldState]
ROWS = ["." * 14] * 14
CONFIG = AgentConfig(storage_per_capita=0.0)
ACT = CONFIG.act_at
NOON = 12 * 60  # a tick, with one-minute ticks
DAY = {"hunger": 0.0, "fatigue": 0.0, "cold": 0.0}
# The last LLM decision, two hours before noon: the periodic re-plan is not due and a failed
# step is past the stall window.
LAST_LLM = NOON - 2 * 60


def gateway(backend: FakeBackend) -> Gateway:
    return Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy("wait", 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )


class Spy(IntentMind):
    """An intention mind that records the asks `prepare` hands to the LLM path and makes no
    call: these tests are about routing (the LLM path is tested in test_intentmind_llm)."""

    asks: list[dict[str, tuple[str, ...]]]

    def _plan(self, view: View, asks: Mapping[str, tuple[str, ...]]) -> None:
        self.asks.append(dict(asks))


def routing_mind(config: AgentConfig = CONFIG) -> Spy:
    template = load_template(config.intent_template)
    complete = gateway(FakeBackend()).complete_all
    mind = Spy("m", complete, ScriptedMind(), config, 7, template, Social(), None)
    mind.asks = []
    return mind


def intent_mind(backend: FakeBackend, config: AgentConfig = CONFIG) -> IntentMind:
    template = load_template(config.intent_template)
    complete = gateway(backend).complete_all
    return IntentMind("m", complete, ScriptedMind(), config, 7, template, Social(), None)


def view_of(registry: Registry, state: WorldState, config: AgentConfig = CONFIG) -> View:
    ctx = Context.build(registry, default_config())
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def ana_in(
    make_world: MakeWorld,
    needs: dict[str, float] | None = None,
    carrying: dict[str, int] | None = None,
    nodes: Sequence[Node] = (),
) -> WorldState:
    """Ana at (3, 3) at noon, at home in the communal house h0; Bram far off."""
    ana = Villager(
        "a",
        "Ana",
        Coord(3, 3),
        needs={**DAY, **(needs or {})},
        inventory=Inventory(dict(carrying or {})),
        home="h0",
        model="m",
    )
    bram = Villager("b", "Bram", Coord(12, 12), needs=dict(DAY), model="m")
    state = make_world(ROWS, [ana, bram], nodes)
    state.buildings["h0"] = Building(
        "h0", "house", Coord(10, 1), Ownership("communal"), complete=True
    )
    state.tick = NOON
    return state


def prepared(mind: IntentMind, view: View, vid: str = "a") -> list[tuple[str, dict[str, Any]]]:
    """One `prepare` for `vid`, the record's last LLM decision at LAST_LLM; its events."""
    mind.records.setdefault(vid, Record(planned_tick=LAST_LLM))
    mind.prepare(view, [view.state.villagers[vid]])
    return mind.take_events()


def of_kind(events: list[tuple[str, dict[str, Any]]], kind: str) -> list[dict[str, Any]]:
    return [data for k, data in events if k == kind]


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.req("REQ-AGT-013")
def test_scorer_decision_emits_chosen_and_expanded(
    registry: Registry, make_world: MakeWorld
) -> None:
    """REQ-AGT-014 AC1 / REQ-AGT-013 AC4: a hungry villager with food at hand is decided by the
    scorer. `intent_chosen` (decided_by scorer, the router's why, the triggers) comes first,
    then `intent_expanded` with the steps; the plan is adopted and its first decision made."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    mind = routing_mind()
    view = view_of(registry, state)
    events = prepared(mind, view)
    assert [k for k, _ in events] == ["intent_chosen", "intent_expanded"]
    assert events[0][1] == {
        "model": "m",
        "actor": "a",
        "kind": "eat",
        "fields": {},
        "reason": SCORER_REASON,
        "decided_by": "scorer",
        "why": "self",
        "triggers": ["idle", "need"],
    }
    eat = {"action": "eat", "target": None, "item": None, "qty": None}
    assert events[1][1] == {"model": "m", "actor": "a", "kind": "eat", "steps": [eat]}
    record = mind.records["a"]
    assert record.intent == Intent(kind="eat", reason=SCORER_REASON)
    assert record.plan is not None and record.plan.goal == "eat" and record.index == 0
    assert record.pending == [] and record.planned_tick == LAST_LLM
    decision = mind.decide(view, state.villagers["a"])
    assert decision is not None and isinstance(decision.intent, Eat)


@pytest.mark.req("REQ-AGT-014")
def test_scorer_decision_with_fields_reports_them(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: an idle, rested villager near a berry bush works; the job is the event's field and
    the expanded steps are the plan's."""
    bush = Node("n0", "berry_bush", Coord(5, 3), 20)
    state = ana_in(make_world, nodes=[bush])
    mind = routing_mind()
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["fields"], c["triggers"]) for c in chosen] == [
        ("work", {"job": "berries"}, ["idle"])
    ]
    record = mind.records["a"]
    assert record.plan is not None
    steps = [s.action for s in record.plan.steps]
    assert of_kind(events, "intent_expanded")[0]["steps"] == [
        {"action": a, "target": s.target, "item": s.item, "qty": s.qty}
        for a, s in zip(steps, record.plan.steps, strict=True)
    ]
    assert steps[0] == "gather"


@pytest.mark.req("REQ-AGT-014")
def test_scorer_decision_makes_no_llm_call(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a hungry villager with food at hand is the scorer's: the backend, which fails any
    call, is never called over several ticks of the engine, and the mind keeps no LLM ask."""
    bush = Node("n0", "berry_bush", Coord(5, 3), 20)  # work for after the meal
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2}, nodes=[bush])
    state.villagers["b"].model = None  # Bram is the scripted mind's
    backend = FakeBackend()  # no rules: any call is an error
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=LAST_LLM)
    engine = Engine(registry, default_config())
    controller = scripted_controller(engine.context, CONFIG, {"m": mind})
    notes: list[tuple[str, dict[str, Any]]] = []
    for _ in range(5):
        state, events = engine.step(state, controller.intents(state))
        controller.observe(state, events)
        notes += controller.events()
    assert backend.calls == []
    chosen = of_kind(notes, "intent_chosen")
    assert chosen and {d["decided_by"] for d in chosen} == {"scorer"}
    assert chosen[0]["kind"] == "eat"
    assert "a" not in mind.asked
    assert state.villagers["a"].needs["hunger"] < ACT["eat"]  # she ate


def gift(receiver: str, giver: str) -> Event:
    return Event(NOON, 0, "gift", {"giver": giver, "receiver": receiver, "items": {"fish": 1}})


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize(
    ("event", "routed"), [(gift("a", "b"), "involved"), (gift("b", "a"), None), (None, None)]
)
def test_involving_event_sends_next_decision_to_llm(
    registry: Registry, make_world: MakeWorld, event: Event | None, routed: str | None
) -> None:
    """AC1: after a `gift` naming the villager as receiver (an act of another involving it), its
    next decision goes to the LLM with why `involved`, though the scorer has a choice; a gift
    she gave, or none, leaves it with the scorer. The flag stays until the LLM answers."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    mind = routing_mind()
    view = view_of(registry, state)
    assert of_kind(prepared(mind, view), "intent_chosen")[0]["decided_by"] == "scorer"
    mind.decide(view, state.villagers["a"])
    mind.observe(state, [] if event is None else [event])
    state.tick += 1
    mind.records["a"].plan = None  # the eat step is over: she is idle again, still hungry
    events = prepared(mind, view_of(registry, state))
    record = mind.records["a"]
    if routed is None:
        assert [c["decided_by"] for c in of_kind(events, "intent_chosen")] == ["scorer"]
        assert "a" not in mind.asked
    else:
        assert events == []
        assert mind.asked["a"].why == routed and mind.asked["a"].by == "llm"
        assert record.involved is True  # until the LLM answers (test_intentmind_llm)


@pytest.mark.req("REQ-AGT-014")
def test_involvement_is_kept_until_the_next_decision(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: an involving act seen while a plan runs is not forgotten by later events: the
    flag stays set, and is saved with the record, until the LLM answers a decision."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    mind = routing_mind()
    view = view_of(registry, state)
    prepared(mind, view)
    prepared(mind, view, "b")
    mind.observe(state, [gift("a", "b")])
    mind.observe(state, [gift("b", "a")])
    mind.observe(state, [])
    record = mind.records["a"]
    assert record.involved is True  # her own gift and a quiet tick do not clear it
    assert mind.records["b"].involved is True  # Bram received hers
    assert Record.from_dict(record.to_dict()).involved is True
    other = RouterConfig(llm_on_events=("claim_made",))
    mind2 = routing_mind(AgentConfig(storage_per_capita=0.0, router=other))
    prepared(mind2, view)
    mind2.observe(state, [gift("a", "b")])
    assert mind2.records["a"].involved is False  # not a configured kind


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize(
    ("needs", "planned", "why"),
    [
        ({}, LAST_LLM, "nothing to do"),
        ({"hunger": ACT["eat"]}, LAST_LLM, "no relief: eat"),
        ({}, NOON - 6 * 60, "periodic"),
        ({}, NOON - 6 * 60 + 1, "nothing to do"),
    ],
)
def test_router_reads_pressing_and_periodic(
    registry: Registry,
    make_world: MakeWorld,
    needs: dict[str, float],
    planned: int,
    why: str,
) -> None:
    """AC1: with nothing the scorer may choose, the LLM decides: `no relief` for a need at
    act_at, else `nothing to do`; once replan_hours have passed since the last LLM decision,
    `periodic`."""
    state = ana_in(make_world, needs)
    mind = routing_mind()
    mind.records["a"] = Record(planned_tick=planned)
    assert prepared(mind, view_of(registry, state)) == []
    assert mind.asked["a"].why == why


@pytest.mark.req("REQ-AGT-014")
def test_llm_trigger_goes_to_llm(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a configured trigger (here `saw_take`) sends the decision to the LLM, though the
    scorer could choose."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    mind = routing_mind()
    mind.records["a"] = Record(planned_tick=LAST_LLM, pending=["saw_take"])
    assert prepared(mind, view_of(registry, state)) == []
    assert mind.asked["a"].why == "trigger:saw_take"


def storehouse(state: WorldState, held: dict[str, int]) -> None:
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(6, 6),  # within store_sight_radius of Ana
        Ownership("communal"),
        complete=True,
        storage=Inventory(dict(held)),
    )


@pytest.mark.req("REQ-AGT-013")
def test_intent_fails_when_target_store_empties(registry: Registry, make_world: MakeWorld) -> None:
    """AC3/AC4: the scorer's eat expands to eating from the store s0. The store is emptied
    before the take; the step is re-checked before it is issued, the villager gets
    `intent_failed` with a plain reason, the intention ends, and the next prompt states it."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    storehouse(state, {"berries": 5})
    mind = routing_mind()
    view = view_of(registry, state)
    events = prepared(mind, view)
    eat = {"action": "eat", "target": "s0", "item": "berries", "qty": None}
    assert of_kind(events, "intent_expanded")[0]["steps"] == [eat]
    decision = mind.decide(view, state.villagers["a"])
    assert decision is not None and isinstance(decision.intent, MoveTo)  # walking to s0
    state.buildings["s0"].storage = Inventory({})
    state.tick += 1
    view = view_of(registry, state)
    events = prepared(mind, view)
    reason = "s0 is now empty of berries"
    assert of_kind(events, "intent_failed") == [
        {"model": "m", "actor": "a", "kind": "eat", "fields": {}, "reason": reason}
    ]
    failed = of_kind(events, "plan_step")
    assert [(f["status"], f["reason"]) for f in failed] == [("failed", reason)]
    record = mind.records["a"]
    assert record.failed_intent == f"eat: {reason}"
    assert record.intent is None and record.plan is None
    assert "empty" in reason
    ana = state.villagers["a"]
    catalog = catalog_for(view, ana)
    menu = menu_for(view, ana, catalog, carry_on=False, config=CONFIG)
    situation = Situation(("idle",), None, 0, None)
    template = load_template(CONFIG.intent_template)
    _, user = intent_messages(view, ana, situation, menu, record.failed_intent, template)
    assert f"You could not eat: {reason}." in user.content


@pytest.mark.req("REQ-AGT-013")
def test_store_still_holding_lets_the_step_run(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the re-check passes while the store holds the item, and while the villager carries
    the food it went to fetch, so the intention goes on."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    storehouse(state, {"berries": 5})
    mind = routing_mind()
    prepared(mind, view_of(registry, state))
    state.tick += 1
    view = view_of(registry, state)
    assert prepared(mind, view) == []
    decision = mind.decide(view, state.villagers["a"])
    assert decision is not None and isinstance(decision.intent, MoveTo)
    state.buildings["s0"].storage = Inventory({})  # she took the last of it
    state.villagers["a"].inventory.add(registry, "berries", 5)
    state.tick += 1
    view = view_of(registry, state)
    assert of_kind(prepared(mind, view), "intent_failed") == []
    decision = mind.decide(view, state.villagers["a"])
    assert decision is not None and isinstance(decision.intent, Eat)


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(
    ("step", "held", "carried", "reason"),
    [
        (Step(action="take", target="fish", qty=2), {}, {}, "every store you may use"),
        (Step(action="take", target="fish", qty=2), {"fish": 1}, {}, None),
        (Step(action="take", target="s0", item="fish"), {}, {}, "s0"),
        (Step(action="take", target="s0", item="fish"), {"berries": 3}, {}, "s0"),
        (Step(action="take", target="s0", item="fish"), {"fish": 3}, {}, None),
        (Step(action="take", target="gone", item="fish"), {}, {}, None),
        (Step(action="take", target="s0", item="fish"), {}, {"fish": 1}, "s0"),
        (Step(action="eat", target="s0", item="fish"), {}, {"fish": 1}, None),
        (Step(action="eat"), {}, {}, None),
    ],
)
def test_step_recheck_of_store_steps(
    registry: Registry,
    make_world: MakeWorld,
    step: Step,
    held: dict[str, int],
    carried: dict[str, int],
    reason: str | None,
) -> None:
    """AC3: a take or eat step re-checks the stores it fetches from; a store that does not
    exist, food carried for an eat, or a step that names no item are the executor's to judge."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying=carried)
    storehouse(state, held)
    mind = routing_mind()
    view = view_of(registry, state)
    plan = Plan(goal="g", steps=(step,), reason="r")
    record = Record(intent=Intent(kind="work", fields={"job": "x"}), plan=plan)
    found = mind._step_problem(view, state.villagers["a"], record, step)
    item = step.item if step.item is not None else step.target
    assert found == (None if reason is None else f"{reason} is now empty of {item}")
    plain = Record(plan=plan)  # a plan-mode plan: never re-checked
    assert mind._step_problem(view, state.villagers["a"], plain, step) is None


@pytest.mark.req("REQ-AGT-013")
def test_failed_step_of_a_plan_without_intent_is_not_an_intent_failure(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC4: only a step of an intention's plan gives `intent_failed`; the plan goes on past
    any other failed step as in plan mode."""
    state = ana_in(make_world)
    mind = routing_mind()
    plan = Plan(
        goal="g", steps=(Step(action="rest", qty=1), Step(action="rest", qty=1)), reason="r"
    )
    mind.records["a"] = Record(plan=plan, planned_tick=LAST_LLM)
    mind._failed(NOON, state.villagers["a"], mind.records["a"], "why")
    assert [k for k, _ in mind.take_events()] == ["plan_step"]
    assert mind.records["a"].index == 1 and mind.records["a"].failed_intent is None


@pytest.mark.req("REQ-AGT-013")
def test_record_saves_intent_fields() -> None:
    """AC3: the intention fields survive a snapshot; a record saved before M3e loads with
    their defaults."""
    record = Record(
        intent=Intent(kind="work", fields={"job": "berries"}, reason="r"),
        interrupted=Intent(kind="guard", fields={"building": "s0", "hours": "2"}),
        failed_intent="eat: s0 is now empty of berries",
        rest_until=42,
        involved=True,
    )
    assert Record.from_dict(record.to_dict()) == record
    old = Record().to_dict()
    for key in ("intent", "interrupted", "failed_intent", "rest_until", "involved"):
        old.pop(key)
    assert Record.from_dict(old) == Record()


PLAN = json.dumps(
    {
        "goal": "food",
        "steps": [{"action": "gather", "target": "berries", "qty": 2}, {"action": "store"}],
        "reason": "stock up",
    }
)
REST = json.dumps({"goal": "rest", "steps": [{"action": "rest", "qty": 1}], "reason": "tired"})


def plan_run(registry: Registry, make_world: MakeWorld, config: AgentConfig) -> list[object]:
    """Two plan-mode villagers for three hours of the engine: every event and agent note."""
    backend = FakeBackend(
        [
            FakeRule((PLAN, REST), kind="plan", villager="a"),
            FakeRule((REST, PLAN), kind="plan", villager="b"),
        ]
    )
    engine = Engine(registry, default_config())
    minds = plan_minds(["m"], gateway(backend).complete_all, config, 7, Social(), None)
    controller = scripted_controller(engine.context, config, minds)
    people = [
        Villager("a", "Ana", Coord(2, 2), model="m"),
        Villager("b", "Bram", Coord(9, 9), model="m"),
    ]
    nodes = [Node("n0", "berry_bush", Coord(4, 2), 50), Node("n1", "berry_bush", Coord(9, 6), 50)]
    state = make_world(ROWS, people, nodes)
    stream: list[object] = []
    for _ in range(ticks_for_hours(1, 3.0)):
        state, events = engine.step(state, controller.intents(state))
        controller.observe(state, events)
        stream += [e.to_dict() for e in events]
        stream += controller.events()
    stream.append(controller.to_dict())
    assert len(backend.calls) >= 2
    return stream


@pytest.mark.req("REQ-AGT-014")
def test_plan_mode_unchanged(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: with mind_mode plan, a run's events, notes and mind state are the same whatever
    the intent-mode settings say: none of them reaches a plan mind."""
    base = AgentConfig(mind_mode="plan")
    changed = AgentConfig(
        mind_mode="plan",
        intent_template="plan.v9",
        router=RouterConfig(
            llm_triggers=("idle", "need"), llm_on_events=("moved",), fallback_rest_hours=3.0
        ),
        scorer=ScorerConfig(
            w_need=9.0, w_stock=0.0, w_skill=3.0, w_distance=1.0, w_build=5.0, night_from=1,
            night_to=2, retry_after_hours=0.5,
        ),
        intent_watch_max_hours=2.0,
        intent_text_max_chars=10,
        intent_reason_max_chars=10,
        intent_give_max_qty=1,
        intent_office_max_seats=1,
        intent_office_pay_max_days=1,
        intent_office_detain_hours=1.0,
        intent_office_spend_limit=1,
        intent_office_spend_every_days=2,
        intent_contract_duration_days=3,
        intent_contract_notice_days=1,
        intent_contract_auto_pay=False,
    )  # fmt: skip
    assert changed.mind_mode == base.mind_mode == "plan"
    assert plan_run(registry, make_world, base) == plan_run(registry, make_world, changed)


@pytest.mark.req("REQ-AGT-014")
def test_only_llm_routed_decisions_reach_the_llm_path(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a decision routed to the LLM is handed to the LLM path with its triggers; once the
    scorer decides again, the villager's ask is gone and nothing is handed over."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    config = CONFIG
    mind = Spy(
        "m", gateway(FakeBackend()).complete_all, ScriptedMind(), config, 7,
        load_template(config.intent_template), Social(), None, 5, {"plan": "big"},
    )  # fmt: skip
    mind.asks = []
    assert (mind.model, mind.seed, mind.max_enum_values, mind.roles) == ("m", 7, 5, {"plan": "big"})
    assert mind.template.version == config.intent_template and mind.config is config
    mind.records["a"] = Record(planned_tick=LAST_LLM, pending=["saw_take"])
    assert prepared(mind, view_of(registry, state)) == []
    assert mind.asks == [{"a": ("idle", "need", "saw_take")}]
    mind.records["a"].pending = []  # the LLM path answered it
    state.tick += 1
    events = prepared(mind, view_of(registry, state))
    assert [k for k, _ in events] == ["intent_chosen", "intent_expanded"]
    assert events[0][1]["model"] == "big"
    assert mind.asks == [{"a": ("idle", "need", "saw_take")}] and "a" not in mind.asked


@pytest.mark.req("REQ-AGT-013")
def test_talk_failure_of_an_intention_fails_it(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a step failing outside the plan's run (a talk that cannot happen) fails the
    intention at once: no intention is left, and the plan holds no further step."""
    state = ana_in(make_world)
    mind = routing_mind()
    steps = (Step(action="talk", target="b"), Step(action="rest", qty=1))
    talk = Intent(kind="talk", fields={"person": "b", "about": "x"})
    mind.records["a"] = Record(plan=Plan(goal="talk", steps=steps, reason="r"), intent=talk)
    mind.talk_failed(view_of(registry, state), "a", "Bram is busy")
    record = mind.records["a"]
    assert record.intent is None and record.index == len(steps)
    assert record.failed_intent == "talk: Bram is busy"
    assert of_kind(mind.take_events(), "intent_failed")[0]["fields"] == talk.fields
