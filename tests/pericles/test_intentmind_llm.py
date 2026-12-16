"""Intention minds, the LLM path: one schema-constrained request per decision, its retries and
the bounded rest after a failure, carry on, interruption by an urgent need, watches that end
after their hours, the talk topic and a house built over several loads (REQ-AGT-013,
REQ-AGT-014)."""

import json
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, ticks_for_hours
from pericles.agents.dialogue import Dialogues
from pericles.agents.expand import Unexpandable, expand
from pericles.agents.intentmind import IntentMind
from pericles.agents.intents import Intent, menu_for, menu_schema
from pericles.agents.plan import Plan, Step, catalog_for
from pericles.agents.planmind import PlanMind, Record
from pericles.agents.prompt import load_template
from pericles.agents.router import Route
from pericles.agents.scorer import SCORER_REASON
from pericles.agents.scripted import ScriptedMind, scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.engine import Engine
from pericles.core.geometry import Coord
from pericles.core.intents import MoveTo, Wait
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
ACT, URGENT = CONFIG.act_at, CONFIG.urgent_at
NOON = 12 * 60  # a tick, with one-minute ticks
HOUR = 60  # ticks, with one-minute ticks
DAY = {"hunger": 0.0, "fatigue": 0.0, "cold": 0.0}
LAST_LLM = NOON - 2 * 60  # the last LLM decision: the periodic re-plan is not due
REST_TICKS = ticks_for_hours(1, CONFIG.router.fallback_rest_hours)
RETRY = "Your answer was not valid: "  # the plan.v8 retry template's opening


def gateway(backend: FakeBackend, mode: str = "wait") -> Gateway:
    """A gateway on `backend`; mode `live` turns a backend failure into a result's error."""
    return Gateway(
        {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
        {"f": backend},
        ResponseCache(None, "off"),
        FailurePolicy(mode, 0.0, 2.0, 0.0, 2),
        sleep=lambda s: None,
    )


def intent_mind(
    backend: FakeBackend, config: AgentConfig = CONFIG, mode: str = "wait"
) -> IntentMind:
    template = load_template(config.intent_template)
    complete = gateway(backend, mode).complete_all
    return IntentMind("m", complete, ScriptedMind(), config, 7, template, Social(), None)


def replies(*texts: str, villager: str = "a") -> FakeBackend:
    """A backend answering `villager`'s intention requests with `texts`, the last repeated."""
    return FakeBackend([FakeRule(tuple(texts), kind="plan", villager=villager)])


def intent(kind: str, reason: str = "why not", **fields: Any) -> str:
    return json.dumps({"kind": kind, **fields, "reason": reason})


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
    """One `prepare` for `vid` (a fresh record's last LLM decision at LAST_LLM); its events."""
    mind.records.setdefault(vid, Record(planned_tick=LAST_LLM))
    mind.prepare(view, [view.state.villagers[vid]])
    return mind.take_events()


def of_kind(events: list[tuple[str, dict[str, Any]]], kind: str) -> list[dict[str, Any]]:
    return [data for k, data in events if k == kind]


def kinds(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [k for k, _ in events]


def run(
    registry: Registry, state: WorldState, mind: IntentMind, ticks: int,
    each: Callable[[WorldState], None] | None = None,
) -> tuple[WorldState, list[tuple[str, dict[str, Any]]], list[WorldState]]:  # fmt: skip
    """`ticks` ticks of the engine with Bram scripted; the notes and each tick's state."""
    state.villagers["b"].model = None
    engine = Engine(registry, default_config())
    controller = scripted_controller(engine.context, CONFIG, {"m": mind})
    notes: list[tuple[str, dict[str, Any]]] = []
    states: list[WorldState] = []
    for _ in range(ticks):
        if each is not None:
            each(state)
        state, events = engine.step(state, controller.intents(state))
        controller.observe(state, events)
        notes += controller.events()
        states.append(state)
    return state, notes, states


# -- The LLM decision ----------------------------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_llm_intent_is_expanded_and_run(registry: Registry, make_world: MakeWorld) -> None:
    """AC1/AC2/AC4: an idle villager with nothing the scorer may choose is asked once, with the
    plan.v8 prompt and the menu's tagged-union schema; the intention chosen gives
    `intent_chosen` (decided_by llm, the router's why, the triggers) and `intent_expanded`, and
    its plan runs. The last failed intention is stated, then forgotten; involvement is cleared
    and the decision tick kept."""
    state = ana_in(make_world)
    backend = replies(intent("go_home", "tired of walking"))
    mind = intent_mind(backend)
    mind.records["a"] = Record(
        planned_tick=LAST_LLM, failed_intent="eat: s0 is now empty of berries", involved=True
    )
    view = view_of(registry, state)
    events = prepared(mind, view)
    assert len(backend.calls) == 1
    call = backend.calls[0]
    ana = state.villagers["a"]
    menu = menu_for(view, ana, catalog_for(view, ana), carry_on=False, config=CONFIG)
    assert call.schema == menu_schema(menu, mind.max_enum_values, config=CONFIG)
    assert call.messages[-1].content.count("You could not eat: s0 is now empty of berries.") == 1
    assert kinds(events) == ["intent_chosen", "intent_expanded"]
    assert events[0][1] == {
        "model": "m",
        "actor": "a",
        "kind": "go_home",
        "fields": {},
        "reason": "tired of walking",
        "decided_by": "llm",
        "why": "involved",
        "triggers": ["idle"],
    }
    go = {"action": "go_home", "target": None, "item": None, "qty": None}
    assert events[1][1] == {"model": "m", "actor": "a", "kind": "go_home", "steps": [go]}
    record = mind.records["a"]
    assert record.intent == Intent(kind="go_home", reason="tired of walking")
    assert record.llm_intent is True and record.planned_tick == NOON
    assert record.failed_intent is None and record.involved is False and record.pending == []
    assert "a" not in mind.asked
    decision = mind.decide(view, ana)
    assert decision is not None and isinstance(decision.intent, MoveTo)


@pytest.mark.req("REQ-AGT-014")
def test_invalid_output_retries_then_rests(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: output that is not a menu intention is retried with the plan.v8 retry message and
    the parse error, `plan_invalid` each time; after `max_retries` the villager rests in place
    (`mind_fallback`, mode intent) until `rest_until`, driven by no scripted rule. Involvement
    and the failed intention wait for an answer."""
    state = ana_in(make_world)
    backend = replies("not json", intent("fly"), json.dumps({"kind": "go_home", "x": 1}))
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=LAST_LLM, involved=True, failed_intent="eat: gone")
    view = view_of(registry, state)
    events = prepared(mind, view)
    attempts = CONFIG.max_retries + 1
    assert len(backend.calls) == attempts
    invalid = of_kind(events, "plan_invalid")
    assert [i["attempt"] for i in invalid] == list(range(attempts))
    errors = [str(i["error"]) for i in invalid]
    assert errors[0].startswith("not valid JSON")
    assert errors[1].startswith("kind: 'fly' is not one of")
    assert errors[2] == "x: go_home does not take x"
    for call, error in zip(backend.calls[1:], errors, strict=False):
        assert call.messages[-1].content == f"{RETRY}{error}. Choose one option from the menu.\n"
        assert call.messages[-2].role == "assistant"
    assert of_kind(events, "mind_fallback") == [
        {
            "model": "m",
            "actor": "a",
            "reason": f"invalid output after {attempts} attempts: {errors[-1]}",
            "flagged": False,
            "mode": "intent",
        }
    ]
    assert of_kind(events, "intent_chosen") == []
    record = mind.records["a"]
    assert record.rest_until == NOON + REST_TICKS and record.fallback_until == 0
    assert record.plan is None and record.involved is True and record.failed_intent == "eat: gone"
    decision = mind.decide(view, state.villagers["a"])
    assert decision is not None and decision.intent == Wait("a")
    assert "a" not in mind.asked


@pytest.mark.req("REQ-AGT-014")
def test_valid_after_a_retry_is_adopted(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an answer valid on its retry is adopted; no rest starts."""
    state = ana_in(make_world)
    backend = replies("{}", intent("go_home"))
    mind = intent_mind(backend)
    events = prepared(mind, view_of(registry, state))
    assert len(backend.calls) == 2
    assert kinds(events) == ["plan_invalid", "intent_chosen", "intent_expanded"]
    assert mind.records["a"].rest_until == 0


@pytest.mark.req("REQ-AGT-014")
def test_backend_error_rests_flagged(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a backend that fails gives no retry and a flagged rest."""
    state = ana_in(make_world)
    backend = FakeBackend()  # no rule: every call fails
    mind = intent_mind(backend, mode="live")
    events = prepared(mind, view_of(registry, state))
    fallback = of_kind(events, "mind_fallback")
    assert len(fallback) == 1 and fallback[0]["flagged"] is True
    assert str(fallback[0]["reason"]).startswith("backend: ")
    assert fallback[0]["mode"] == "intent"
    assert mind.records["a"].rest_until == NOON + REST_TICKS


@pytest.mark.req("REQ-AGT-014")
def test_no_reask_inside_fallback_rest(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a hungry villager with no food is the LLM's; when it answers nothing valid, the
    backend gets exactly max_retries + 1 calls, then none until `rest_until`, when the
    villager is asked again."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    backend = replies("not json")
    mind = intent_mind(backend)
    prepared(mind, view_of(registry, state))
    attempts = CONFIG.max_retries + 1
    assert len(backend.calls) == attempts
    for tick in range(NOON + 1, NOON + REST_TICKS):
        state.tick = tick
        assert prepared(mind, view_of(registry, state)) == []
    assert len(backend.calls) == attempts
    state.tick = NOON + REST_TICKS
    prepared(mind, view_of(registry, state))
    assert len(backend.calls) == 2 * attempts


@pytest.mark.req("REQ-AGT-014")
def test_scorer_still_acts_inside_fallback_rest(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the fallback rest stops LLM asks, not the scorer (spec Settled 3): a moment the
    scorer may take inside the rest is taken (here, food found), and no scripted rule acts."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    backend = replies("not json")
    mind = intent_mind(backend)
    prepared(mind, view_of(registry, state))
    state.tick = NOON + 1
    state.villagers["a"].inventory = Inventory({"fish": 1})
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["decided_by"]) for c in chosen] == [("eat", "scorer")]
    assert len(backend.calls) == CONFIG.max_retries + 1


@pytest.mark.req("REQ-AGT-014")
def test_intent_fallback_never_uses_the_scripted_mind(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: on LLM failure an intent-mode villager rests and is never handed to the scripted
    mind (whose opportunist and couple rules would act; spec Settled 3): the fallback mind is
    not asked."""

    class Never(ScriptedMind):
        def decide(self, view: View, villager: Villager) -> Any:
            raise AssertionError("the scripted mind was asked")

    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    template = load_template(CONFIG.intent_template)
    complete = gateway(replies("not json")).complete_all
    mind = IntentMind("m", complete, Never(), CONFIG, 7, template, Social(), None)
    _, notes, _ = run(registry, state, mind, 30)
    assert of_kind(notes, "mind_fallback")


@pytest.mark.req("REQ-AGT-013")
def test_unexpandable_intent_fails_and_rests(
    registry: Registry, make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: an intention on the menu that cannot be turned into steps now (here the planner
    finds the way home gone) gives `intent_failed` with the reason, keeps it for the next
    prompt, and rests."""

    def blocked(view: View, villager: Villager, chosen: Intent, *rest: Any) -> Any:
        if chosen.kind == "go_home":
            return Unexpandable("the way home is gone")
        return expand(view, villager, chosen, *rest)

    monkeypatch.setattr("pericles.agents.intentmind.expand", blocked)
    state = ana_in(make_world)
    mind = intent_mind(replies(intent("go_home")))
    events = prepared(mind, view_of(registry, state))
    assert kinds(events) == ["intent_chosen", "intent_failed", "mind_fallback"]
    assert of_kind(events, "intent_failed")[0] == {
        "model": "m", "actor": "a", "kind": "go_home", "fields": {},
        "reason": "the way home is gone",
    }  # fmt: skip
    assert of_kind(events, "mind_fallback") == [
        {
            "model": "m",
            "actor": "a",
            "reason": "could not go_home: the way home is gone",
            "flagged": False,
            "mode": "intent",
        }
    ]
    record = mind.records["a"]
    assert record.failed_intent == "go_home: the way home is gone"
    assert record.rest_until == NOON + REST_TICKS and record.intent is None


# -- Carry on ------------------------------------------------------------------------------


@pytest.mark.req("REQ-AGT-014")
def test_carry_on_hands_to_scorer(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: when the scorer has a choice, the menu offers carry_on; choosing it hands the moment
    to the scorer, whose intention is chosen (why carry_on) and adopted."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    backend = replies(intent("carry_on"))
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=LAST_LLM, pending=["saw_take"])
    events = prepared(mind, view_of(registry, state))
    schema = backend.calls[0].schema
    assert schema is not None
    assert "carry_on" in [b["properties"]["kind"]["const"] for b in schema["oneOf"]]
    assert kinds(events) == ["intent_chosen", "intent_chosen", "intent_expanded"]
    llm, scorer = of_kind(events, "intent_chosen")
    assert (llm["kind"], llm["decided_by"], llm["why"]) == ("carry_on", "llm", "trigger:saw_take")
    assert (scorer["kind"], scorer["decided_by"], scorer["why"]) == ("eat", "scorer", "carry_on")
    record = mind.records["a"]
    assert record.intent == Intent(kind="eat", reason=SCORER_REASON)
    assert record.llm_intent is False and record.planned_tick == NOON


@pytest.mark.req("REQ-AGT-014")
def test_carry_on_keeps_a_running_intention(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: carry_on while an intention runs keeps it: no new plan is adopted."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2})
    mind = intent_mind(replies(intent("carry_on")))
    guard = Intent(kind="keep_watch", fields={"hours": "2"}, reason="r")
    plan = Plan(goal="keep_watch", steps=(Step(action="rest", qty=3),), reason="r")
    mind.records["a"] = Record(
        plan=plan, intent=guard, llm_intent=True, planned_tick=LAST_LLM, pending=["saw_take"]
    )
    mind._start(NOON, state.villagers["a"], mind.records["a"])
    events = prepared(mind, view_of(registry, state))
    assert kinds(events) == ["intent_chosen"]
    record = mind.records["a"]
    assert record.intent == guard and record.plan == plan and record.llm_intent is True


@pytest.mark.req("REQ-AGT-014")
def test_carry_on_absent_when_scorer_has_nothing(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a hungry villager with no food the scorer can use gets no carry_on: neither the
    schema nor the prompt offers it, and an answer naming it is invalid."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    backend = replies(intent("carry_on"))
    mind = intent_mind(backend)
    events = prepared(mind, view_of(registry, state))
    schema = backend.calls[0].schema
    assert schema is not None
    assert "carry_on" not in [b["properties"]["kind"]["const"] for b in schema["oneOf"]]
    assert "carry_on" not in backend.calls[0].messages[-1].content
    assert str(of_kind(events, "plan_invalid")[0]["error"]).startswith("kind: 'carry_on'")


# -- Interruption and watches --------------------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_urgent_need_interrupts_then_resumes(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (spec Settled 2): Ana guards h0 for 4 h. A need crossing act_at does not stop her;
    hunger crossing urgent_at at 1 h does: the scorer's relief (eat) is adopted, then the guard
    is re-expanded and resumed, so `intent_expanded` appears twice for guard."""
    state = ana_in(make_world, carrying={"fish": 2})
    backend = replies(intent("guard", building="h0", hours="4"))
    mind = intent_mind(backend)
    mind.records["a"] = Record(planned_tick=LAST_LLM)

    def hunger(now: WorldState) -> None:
        ana = now.villagers["a"]
        if now.tick == NOON + HOUR // 2:
            ana.needs["hunger"] = ACT["eat"] + 1  # act_at only: the guard goes on
        if now.tick == NOON + HOUR:
            ana.needs["hunger"] = URGENT["eat"] + 1

    state, notes, _ = run(registry, state, mind, 2 * HOUR, hunger)
    expanded = [n["kind"] for n in of_kind(notes, "intent_expanded")]
    assert expanded == ["guard", "eat", "guard"]
    chosen = of_kind(notes, "intent_chosen")
    assert [(c["kind"], c["decided_by"], c["why"]) for c in chosen] == [
        ("guard", "llm", "nothing to do"),
        ("eat", "scorer", "urgent"),
    ]
    eat_at = next(n for n in notes if n[0] == "intent_chosen" and n[1]["kind"] == "eat")
    assert eat_at[1]["triggers"] == ["need"]
    assert len(backend.calls) == 1
    record = mind.records["a"]
    assert record.intent is not None and record.intent.kind == "guard"
    assert record.llm_intent is True and record.interrupted is None
    assert state.villagers["a"].needs["hunger"] < URGENT["eat"]  # she ate


@pytest.mark.req("REQ-AGT-013")
def test_interrupted_intention_no_longer_possible_is_told(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: when the relief ends and the interrupted intention cannot be expanded any more,
    it fails with the reason, kept for the next LLM prompt; the router has the next decision."""
    state = ana_in(make_world)
    mind = intent_mind(FakeBackend(), mode="live")
    gone = Intent(kind="guard", fields={"building": "nowhere", "hours": "2"}, reason="r")
    relief = Plan(goal="rest", steps=(Step(action="rest", qty=1),), reason="r")
    mind.records["a"] = Record(plan=relief, planned_tick=LAST_LLM, interrupted=gone, index=1)
    view = view_of(registry, state)
    mind._run(view, state.villagers["a"], mind.records["a"])
    events = mind.take_events()
    record = mind.records["a"]
    assert record.interrupted is None and record.plan is None
    failed = of_kind(events, "intent_failed")
    assert [f["kind"] for f in failed] == ["guard"]
    reason = failed[0]["reason"]
    assert isinstance(reason, str) and "nowhere" in reason
    assert record.failed_intent == f"guard: {reason}"
    assert record.planned_tick == NOON


@pytest.mark.req("REQ-AGT-013")
def test_watch_ends_after_hours(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a keep_watch of 1 h (one watch step of watch_minutes = 2 h) ends at its hours, not
    at the end of the step: the watch is over one hour after it began, the intention ends and
    the periodic re-plan counts from then."""
    state = ana_in(make_world)
    mind = intent_mind(replies(intent("keep_watch", hours="1"), intent("go_home")))
    mind.records["a"] = Record(planned_tick=LAST_LLM)
    assert CONFIG.watch_minutes > HOUR
    watching: list[int] = []

    def watch(now: WorldState) -> None:
        if now.villagers["a"].watch is not None:
            watching.append(now.tick)

    _, notes, _ = run(registry, state, mind, 2 * HOUR, watch)
    expanded = of_kind(notes, "intent_expanded")
    assert [e["kind"] for e in expanded][:2] == ["keep_watch", "go_home"]
    assert len(expanded[0]["steps"]) == 1
    deadline = NOON + HOUR
    assert watching and watching[-1] == deadline and watching[0] < deadline
    ended = [n for n in of_kind(notes, "intent_chosen") if n["kind"] == "go_home"]
    assert ended[0]["why"] == "nothing to do"


@pytest.mark.req("REQ-AGT-013")
def test_watch_hours_capped(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a watch's deadline is its hours from the decision, capped by
    intent_watch_max_hours."""
    state = ana_in(make_world)
    config = AgentConfig(storage_per_capita=0.0, intent_watch_max_hours=2.5)
    mind = intent_mind(replies(intent("keep_watch", hours="2")), config)
    prepared(mind, view_of(registry, state, config))
    assert mind.records["a"].until == NOON + 2 * HOUR
    capped = Intent(kind="keep_watch", fields={"hours": "9"})
    assert mind._deadline(view_of(registry, state, config), capped) == NOON + 150
    assert mind._deadline(view_of(registry, state, config), Intent(kind="eat")) is None


@pytest.mark.req("REQ-AGT-014")
def test_periodic_waits_for_running_intent(registry: Registry, make_world: MakeWorld) -> None:
    """AC1 (spec Settled 2): the periodic re-plan does not cut an LLM intention short; a
    scorer intention gets it. When the LLM intention ends, `planned_tick` is its end."""
    state = ana_in(make_world)
    old = NOON - 7 * HOUR  # past replan_hours
    plan = Plan(goal="keep_watch", steps=(Step(action="rest", qty=3),), reason="r")
    watch = Intent(kind="keep_watch", fields={"hours": "3"}, reason="r")
    backend = replies(intent("go_home"))
    mind = intent_mind(backend)
    mind.records["a"] = Record(plan=plan, intent=watch, llm_intent=True, planned_tick=old)
    mind._start(NOON - HOUR, state.villagers["a"], mind.records["a"])
    assert prepared(mind, view_of(registry, state)) == []
    assert backend.calls == []
    scorer = intent_mind(backend)
    scorer.records["a"] = Record(plan=plan, intent=watch, planned_tick=old)
    scorer._start(NOON - HOUR, state.villagers["a"], scorer.records["a"])
    events = prepared(scorer, view_of(registry, state))
    assert of_kind(events, "intent_chosen")[0]["why"] == "trigger:periodic"
    end = NOON + 2 * HOUR
    state.tick = end
    view = view_of(registry, state)
    mind._run(view, state.villagers["a"], mind.records["a"])
    record = mind.records["a"]
    assert record.plan is None and record.planned_tick == end and record.llm_intent is False


@pytest.mark.req("REQ-AGT-014")
def test_stall_guard_does_not_hand_a_scorer_intent_to_the_scripted_mind(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: an LLM intention that fails at once rests (mode intent); a scorer intention
    failing at once, within stall_hours of the last LLM decision, gives `intent_failed` and
    the next decision to the router, never a scripted fallback (spec Settled 3)."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    state.buildings["s0"] = Building(
        "s0", "storehouse", Coord(6, 6), Ownership("communal"), complete=True,
        storage=Inventory({"berries": 5}),
    )  # fmt: skip
    mind = intent_mind(replies("not json"))
    mind.records["a"] = Record(planned_tick=NOON - 1)
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "intent_chosen")[0]["decided_by"] == "scorer"
    state.buildings["s0"].storage = Inventory({})
    state.tick += 1
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "intent_failed")
    fallbacks = of_kind(events, "mind_fallback")
    assert all(f["mode"] == "intent" for f in fallbacks)
    assert all(f["reason"] != "the plan made no progress" for f in fallbacks)
    assert mind.records["a"].fallback_until == 0
    calm = ana_in(make_world)
    calm.buildings["s0"] = Building(
        "s0", "storehouse", Coord(6, 6), Ownership("communal"), complete=True,
        storage=Inventory({"fish": 5}),
    )  # fmt: skip
    llm = intent_mind(replies(intent("take", store="s0", item="fish")))
    view = view_of(registry, calm)
    events = prepared(llm, view)
    assert of_kind(events, "intent_chosen")[0]["decided_by"] == "llm"
    record = llm.records["a"]
    assert record.llm_intent is True and record.plan is not None  # walking to s0
    calm.buildings["s0"].storage = Inventory({})
    calm.tick += 1
    events = prepared(llm, view_of(registry, calm))
    assert of_kind(events, "intent_failed")
    assert [f["reason"] for f in of_kind(events, "mind_fallback")] == ["the plan made no progress"]
    assert of_kind(events, "mind_fallback")[0]["mode"] == "intent"
    assert record.fallback_until == 0 and record.rest_until == calm.tick + REST_TICKS


# -- Talk topic and house building -----------------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_talk_topic_reaches_the_dialogue(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a talk intention's `about` is what the speaker came to talk about: the talk request
    carries it, and the dialogue prompt the initiator gets says it."""
    state = ana_in(make_world)
    state.villagers["b"].pos = Coord(3, 4)
    talk = intent("talk", person="b", about="the harvest")
    backend = FakeBackend(
        [
            FakeRule((talk,), kind="plan", villager="a"),
            FakeRule((json.dumps({"say": "hello", "intent": "leave"}),), kind="dialogue"),
        ]
    )
    mind = intent_mind(backend)
    view = view_of(registry, state)
    prepared(mind, view)
    talks = mind.take_talks()
    assert talks == [("a", "b", "the harvest")]
    dialogues = Dialogues(gateway(backend).complete_all, CONFIG, 7, Social(), None)
    dialogues.run(view, talks)
    first = next(c for c in backend.calls if c.kind == "dialogue")
    assert "the harvest" in first.messages[-1].content


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize("delivered", [2, 0])
def test_build_step_short_of_materials(
    registry: Registry, make_world: MakeWorld, delivered: int
) -> None:
    """AC3: building a house takes more than one load. Ana carries 2 wood to her site; when the
    build step then fails as "the house still needs …" after a delivery (the site's need went
    down), the same intention is re-expanded (fetching the rest) and adopted, `intent_expanded`
    again, not failed; with nothing delivered it is `intent_failed`."""
    trees = [Node("n0", "tree", Coord(5, 3), 30), Node("n1", "boulder", Coord(6, 3), 30)]
    state = ana_in(make_world, carrying={"wood": 2}, nodes=trees)
    state.villagers["a"].home = None
    kind = CONFIG.house_building
    need = sum(registry.buildings[kind].cost.values())
    state.buildings["site"] = Building(
        "site", kind, Coord(8, 8), Ownership("personal", owners=("a",)), complete=False
    )
    mind = intent_mind(FakeBackend())
    build = Intent(kind="build_my_house", reason="r")
    plan = Plan(goal="build_my_house", steps=(Step(action="build", target=kind),), reason="r")
    record = Record(planned_tick=LAST_LLM)
    mind.records["a"] = record
    mind._adopt(view_of(registry, state), state.villagers["a"], record, build, plan, by_llm=True)
    assert record.site_need == need and record.plan == plan  # walking to the site
    mind.take_events()
    state.villagers["a"].inventory = Inventory({})  # the wood went to the site, or was lost
    state.buildings["site"].delivered = {"wood": delivered} if delivered else {}
    state.tick += 1
    mind._run(view_of(registry, state), state.villagers["a"], record)
    events = mind.take_events()
    failed = of_kind(events, "intent_failed")
    if delivered:
        assert failed == []
        expanded = of_kind(events, "intent_expanded")
        assert [e["kind"] for e in expanded] == ["build_my_house"]
        assert [s["action"] for s in expanded[0]["steps"]][-1] == "build"
        assert record.intent == build and record.llm_intent is True
        assert record.site_need == need - delivered
    else:
        assert len(failed) == 1 and str(failed[0]["reason"]).startswith(f"the {kind} still needs")
        assert of_kind(events, "intent_expanded") == []
        assert record.intent is None


@pytest.mark.req("REQ-AGT-013")
def test_build_progress_that_cannot_go_on_fails(
    registry: Registry, make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: after a delivery, a house the planner re-expands whose next step fails fails with
    that step's reason; one the planner cannot re-expand fails with the planner's reason."""
    for blocked in (False, True):
        state = ana_in(make_world, carrying={"wood": 2})
        state.villagers["a"].home = None
        kind = CONFIG.house_building
        state.buildings["site"] = Building(
            "site", kind, Coord(8, 8), Ownership("personal", owners=("a",)), complete=False
        )
        mind = intent_mind(FakeBackend())
        build = Intent(kind="build_my_house", reason="r")
        plan = Plan(goal="build_my_house", steps=(Step(action="build", target=kind),), reason="r")
        record = Record(planned_tick=LAST_LLM)
        mind.records["a"] = record
        mind._adopt(view_of(registry, state), state.villagers["a"], record, build, plan)
        state.villagers["a"].inventory = Inventory({})
        state.buildings["site"].delivered = {"wood": 2}
        state.tick += 1
        if blocked:
            monkeypatch.setattr(
                "pericles.agents.intentmind.expand", lambda *a: Unexpandable("the site is gone")
            )
        mind._run(view_of(registry, state), state.villagers["a"], record)
        failed = of_kind(mind.take_events(), "intent_failed")
        reason = "the site is gone" if blocked else "no stone source within reach"
        assert [f["reason"] for f in failed] == [reason]


# -- Saved state and housekeeping -----------------------------------------------------------


@pytest.mark.req("REQ-AGT-013")
def test_record_round_trips_intent_fields() -> None:
    """AC3: every intention field survives a snapshot; a record saved without them loads with
    their defaults."""
    record = Record(
        intent=Intent(kind="guard", fields={"building": "s0", "hours": "2"}, reason="r"),
        interrupted=Intent(kind="guard", fields={"building": "s0", "hours": "2"}),
        failed_intent="eat: s0 is now empty of berries",
        rest_until=42,
        involved=True,
        llm_intent=True,
        until=99,
        site_need=7,
    )
    assert Record.from_dict(record.to_dict()) == record
    old = Record().to_dict()
    for key in (
        "intent", "interrupted", "failed_intent", "rest_until", "involved", "llm_intent",
        "until", "site_need",
    ):  # fmt: skip
        old.pop(key)
    assert Record.from_dict(old) == Record()


@pytest.mark.req("REQ-AGT-014")
def test_asked_is_consumed_and_pruned(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the LLM path consumes the router's reason; a villager who died leaves none."""
    state = ana_in(make_world)
    mind = intent_mind(replies(intent("go_home")))
    prepared(mind, view_of(registry, state))
    assert mind.asked == {}
    mind.asked["gone"] = Route("llm", "periodic")
    mind.observe(state, [])
    assert "gone" not in mind.asked


@pytest.mark.req("REQ-AGT-013")
def test_plan_mode_fallback_has_no_mode(registry: Registry, make_world: MakeWorld) -> None:
    """AC4: plan mode's `mind_fallback` payload is as before (no mode)."""
    state = ana_in(make_world)
    template = load_template(CONFIG.plan_template)
    mind = PlanMind(
        "m", gateway(FakeBackend(), "live").complete_all, ScriptedMind(), CONFIG, 7, template,
        Social(),
        None,
    )  # fmt: skip
    mind.records["a"] = Record(planned_tick=LAST_LLM)
    mind.prepare(view_of(registry, state), [state.villagers["a"]])
    fallback = of_kind(mind.take_events(), "mind_fallback")
    assert fallback and set(fallback[0]) == {"model", "actor", "reason", "flagged"}


# -- Edges of the running intention ---------------------------------------------------------


def watching_ana(mind: IntentMind, state: WorldState, **record: Any) -> Record:
    """Ana on an LLM keep_watch intention (a long rest step stands in for its watch)."""
    plan = Plan(goal="keep_watch", steps=(Step(action="rest", qty=3),), reason="r")
    watch = Intent(kind="keep_watch", fields={"hours": "3"}, reason="r")
    found = Record(plan=plan, intent=watch, llm_intent=True, **{"planned_tick": LAST_LLM, **record})
    mind.records["a"] = found
    mind._start(NOON - 1, state.villagers["a"], found)
    return found


@pytest.mark.req("REQ-AGT-014")
def test_llm_trigger_cuts_into_a_running_intention(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: an LLM trigger while an LLM intention runs asks the LLM (why the trigger), though
    the villager is involved too; the answer replaces the intention."""
    state = ana_in(make_world)
    backend = replies(intent("go_home"))
    mind = intent_mind(backend)
    watching_ana(mind, state, pending=["saw_take"], involved=True)
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["why"], c["triggers"]) for c in chosen] == [
        ("go_home", "trigger:saw_take", ["saw_take"])
    ]
    assert len(backend.calls) == 1


@pytest.mark.req("REQ-AGT-013")
def test_urgent_need_with_no_relief_asks_the_llm(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (spec Settled 2 and 3): hunger newly at urgent_at during an LLM watch, with no food
    the scorer can use, goes to the LLM (no relief). When it answers nothing valid, the
    villager rests in place until `rest_until` (no plan, no re-expansion, waiting), and then
    the interrupted watch resumes with its original deadline, never running past its hours."""
    state = ana_in(make_world, {"hunger": URGENT["eat"] + 1})
    backend = replies("not json")
    mind = intent_mind(backend)
    deadline = NOON + REST_TICKS + 30  # the watch's hours end half an hour after the rest
    record = watching_ana(mind, state, until=deadline)
    watch = record.intent
    events = prepared(mind, view_of(registry, state))
    assert len(of_kind(events, "plan_invalid")) == CONFIG.max_retries + 1
    assert record.interrupted == watch and record.plan is None and record.until == deadline
    for tick in range(NOON + 1, NOON + REST_TICKS):
        state.tick = tick
        view = view_of(registry, state)
        assert prepared(mind, view) == []
        assert record.plan is None and record.intent is None
        decision = mind.decide(view, state.villagers["a"])
        assert decision is not None and decision.intent == Wait("a")
    assert len(backend.calls) == CONFIG.max_retries + 1
    state.tick = NOON + REST_TICKS
    events = prepared(mind, view_of(registry, state))
    assert [e["kind"] for e in of_kind(events, "intent_expanded")] == ["keep_watch"]
    assert record.intent == watch and record.interrupted is None and record.llm_intent is True
    assert record.until == deadline  # the original hours, not counted again from the resume
    state.tick = deadline
    mind._run(view_of(registry, state), state.villagers["a"], record)
    assert record.plan is None and record.intent is None and record.until is None


@pytest.mark.req("REQ-AGT-013")
def test_suppressed_ask_leaves_no_interruption(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an urgent need with no relief during an LLM intention, inside a rest, asks
    nothing, so it does not interrupt: the intention runs on, and when it ends it is not
    resumed again."""
    state = ana_in(make_world, {"hunger": URGENT["eat"] + 1})
    backend = replies(intent("go_home"))
    mind = intent_mind(backend)
    record = watching_ana(mind, state, rest_until=NOON + REST_TICKS)
    assert prepared(mind, view_of(registry, state)) == []
    assert backend.calls == [] and record.interrupted is None and record.llm_intent is True
    assert record.plan is not None
    record.index = len(record.plan.steps)
    state.tick += 1
    mind._run(view_of(registry, state), state.villagers["a"], record)
    assert record.plan is None and record.intent is None
    assert of_kind(mind.take_events(), "intent_expanded") == []


@pytest.mark.req("REQ-AGT-014")
def test_carry_on_hands_a_scorer_plan_back_to_the_scorer(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2 (spec Settled 2): carry_on keeps only a running LLM intention. While a scorer
    intention runs, an LLM trigger and a hunger trigger fire together; carry_on hands the
    moment to the scorer, which re-decides (eat) with both triggers."""
    bush = Node("n0", "berry_bush", Coord(5, 3), 20)
    state = ana_in(make_world, {"hunger": ACT["eat"] + 20}, carrying={"fish": 2}, nodes=[bush])
    mind = intent_mind(replies(intent("carry_on")))
    work = Intent(kind="work", fields={"job": "berries"}, reason=SCORER_REASON)
    plan = Plan(goal="work", steps=(Step(action="gather", target="berries"),), reason="r")
    record = Record(plan=plan, intent=work, planned_tick=LAST_LLM, pending=["saw_take"])
    mind.records["a"] = record
    mind._start(NOON, state.villagers["a"], record)
    events = prepared(mind, view_of(registry, state))
    chosen = of_kind(events, "intent_chosen")
    assert [(c["kind"], c["decided_by"], c["why"]) for c in chosen] == [
        ("carry_on", "llm", "trigger:saw_take"),
        ("eat", "scorer", "carry_on"),
    ]
    assert chosen[1]["triggers"] == ["need", "saw_take"]
    assert record.intent is not None and record.intent.kind == "eat"
    assert record.llm_intent is False


@pytest.mark.req("REQ-AGT-014")
def test_fallback_rest_restarts_the_periodic_count(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a decision the periodic re-plan sent to the LLM that ends in a fallback rest
    restarts the periodic count, so the ask after the rest needs a real reason."""
    state = ana_in(make_world)
    failed = ("not json",) * (CONFIG.max_retries + 1)
    mind = intent_mind(replies(*failed, intent("go_home")))
    mind.records["a"] = Record(planned_tick=NOON - 7 * HOUR)  # periodic due
    events = prepared(mind, view_of(registry, state))
    record = mind.records["a"]
    assert of_kind(events, "mind_fallback") and record.planned_tick == NOON
    state.tick = NOON + REST_TICKS
    events = prepared(mind, view_of(registry, state))
    assert [c["why"] for c in of_kind(events, "intent_chosen")] == ["nothing to do"]


@pytest.mark.req("REQ-AGT-013")
def test_a_need_at_act_at_does_not_interrupt(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: a need crossing only act_at leaves an LLM intention running; no call is made."""
    state = ana_in(make_world, {"hunger": ACT["eat"] + 1}, carrying={"fish": 2})
    backend = replies(intent("go_home"))
    mind = intent_mind(backend)
    record = watching_ana(mind, state)
    assert prepared(mind, view_of(registry, state)) == []
    assert backend.calls == [] and record.interrupted is None and record.llm_intent is True


@pytest.mark.req("REQ-AGT-013")
def test_urgent_flag_is_not_kept_from_an_earlier_tick(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: a need that turned urgent at an earlier decision does not interrupt an LLM
    intention when a later need crosses only act_at."""
    state = ana_in(make_world, {"fatigue": ACT["sleep"] + 1}, carrying={"fish": 2})
    mind = intent_mind(replies(intent("go_home")))
    record = watching_ana(mind, state)
    mind._urgent["a"] = {"eat"}  # left from an earlier tick
    assert prepared(mind, view_of(registry, state)) == []
    assert record.interrupted is None and record.llm_intent is True


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize(
    ("pending", "decided", "stalled"),
    [
        (["step_failed"], NOON - 1, True),
        (["step_completed", "step_failed"], NOON - 1, False),
        (["step_failed"], NOON - 60, False),
        ([], NOON - 1, False),
    ],
)
def test_stall_of_an_llm_intention(
    registry: Registry,
    make_world: MakeWorld,
    pending: list[str],
    decided: int,
    stalled: bool,
) -> None:
    """AC3: an LLM intention ending with a failed step, none done, within stall_hours of its
    decision rests; otherwise its end leaves the next decision to the router."""
    state = ana_in(make_world)
    mind = intent_mind(FakeBackend())
    record = watching_ana(mind, state, planned_tick=decided)
    assert record.plan is not None
    record.pending, record.index = list(pending), len(record.plan.steps)
    mind._run(view_of(registry, state), state.villagers["a"], record)
    fallbacks = of_kind(mind.take_events(), "mind_fallback")
    if stalled:
        assert fallbacks == [
            {
                "model": "m",
                "actor": "a",
                "reason": "the plan made no progress",
                "flagged": False,
                "mode": "intent",
            }
        ]
        assert record.rest_until == NOON + REST_TICKS
    else:
        assert fallbacks == [] and record.rest_until == 0
    assert record.planned_tick == NOON and record.llm_intent is False


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.parametrize(
    ("kind", "until", "resumed"),
    [
        ("keep_watch", NOON, False),
        ("keep_watch", NOON + 1, True),
        ("keep_watch", None, True),
        ("go_home", None, True),
    ],
)
def test_resume_only_within_the_watch_hours(
    registry: Registry, make_world: MakeWorld, kind: str, until: int | None, resumed: bool
) -> None:
    """AC3: an interrupted intention is re-expanded for the villager when the relief ends; a
    watch whose hours ran out meanwhile is not, and its end is the next periodic count."""
    state = ana_in(make_world)
    mind = intent_mind(FakeBackend())
    fields = {"hours": "2"} if kind == "keep_watch" else {}
    watch = Intent(kind=kind, fields=fields, reason="r")
    record = Record(planned_tick=LAST_LLM, interrupted=watch, until=until)
    mind.records["a"] = record
    mind._run(view_of(registry, state), state.villagers["a"], record)
    events = mind.take_events()
    assert (record.intent == watch) is resumed
    assert [e["kind"] for e in of_kind(events, "intent_expanded")] == ([kind] if resumed else [])
    if not resumed:
        assert record.planned_tick == NOON and record.until is None and record.plan is None


@pytest.mark.req("REQ-AGT-013")
def test_topic_only_for_a_talk_being_held(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: a talk intention still walking to its person asks no talk yet; a talk step of a
    plan with no intention keeps the plan's goal."""
    state = ana_in(make_world)
    state.villagers["b"].pos = Coord(3, 8)  # in sight, not at hand
    mind = intent_mind(replies(intent("talk", person="b", about="the harvest")))
    prepared(mind, view_of(registry, state))
    assert mind.records["a"].intent is not None and mind.take_talks() == []
    state.villagers["b"].pos = Coord(3, 4)
    plain = Plan(goal="chat", steps=(Step(action="talk", target="b"),), reason="r")
    record = Record(plan=plain, planned_tick=LAST_LLM)
    mind.records["a"] = record
    mind._start(NOON, state.villagers["a"], record)
    mind._run(view_of(registry, state), state.villagers["a"], record)
    assert mind.take_talks() == [("a", "b", "chat")]


@pytest.mark.req("REQ-AGT-014")
def test_rest_drops_a_stale_ask_and_watch_flag(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: inside a rest a left-over ask is dropped, and a villager with no plan is not on a
    watch step (the controller ends any watch)."""
    state = ana_in(make_world)
    mind = intent_mind(replies("not json"))
    prepared(mind, view_of(registry, state))
    mind.asked["a"] = Route("llm", "periodic")
    state.tick += 1
    view = view_of(registry, state)
    assert prepared(mind, view) == []
    assert "a" not in mind.asked
    mind._watch_step.add("a")
    mind.decide(view, state.villagers["a"])
    assert mind.on_watch_step("a") is False


@pytest.mark.req("REQ-AGT-014")
def test_plan_invalid_payload(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: `plan_invalid` names the model, the villager, the attempt and the error."""
    state = ana_in(make_world)
    mind = intent_mind(replies("[]", intent("go_home")))
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "plan_invalid") == [
        {"model": "m", "actor": "a", "attempt": 0, "error": "the answer must be one JSON object"}
    ]


@pytest.mark.req("REQ-AGT-014")
def test_intention_done_at_once_rests(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: an LLM intention whose plan is over at once (shelter while home) gives nothing
    to do: the villager rests rather than being asked again next tick."""
    state = ana_in(make_world)
    state.villagers["a"].pos = Coord(10, 1)  # at home
    mind = intent_mind(replies(intent("shelter")))
    events = prepared(mind, view_of(registry, state))
    assert of_kind(events, "mind_fallback") == [
        {
            "model": "m",
            "actor": "a",
            "reason": "the intention gave nothing to do",
            "flagged": False,
            "mode": "intent",
        }
    ]
    assert mind.records["a"].rest_until == NOON + REST_TICKS


@pytest.mark.req("REQ-AGT-014")
def test_batch_of_two_villagers(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: villagers asked together each get their own answer and retries: Ana's invalid
    first answer is retried while Bram's valid one is adopted, and a failing backend for one
    leaves the other's answer standing."""
    state = ana_in(make_world)
    state.villagers["b"].pos = Coord(4, 4)
    state.villagers["b"].home = "h0"
    backend = FakeBackend(
        [
            FakeRule(("not json", intent("go_home")), kind="plan", villager="a"),
            FakeRule((intent("go_home"),), kind="plan", villager="b"),
        ]
    )
    mind = intent_mind(backend)
    for vid in ("a", "b"):
        mind.records[vid] = Record(planned_tick=LAST_LLM)
    mind.prepare(view_of(registry, state), [state.villagers["a"], state.villagers["b"]])
    events = mind.take_events()
    assert sorted(c["actor"] for c in of_kind(events, "intent_chosen")) == ["a", "b"]
    assert len(backend.calls) == 3
    lone = FakeBackend([FakeRule((intent("go_home"),), kind="plan", villager="b")])
    mind = intent_mind(lone, mode="live")
    for vid in ("a", "b"):
        mind.records[vid] = Record(planned_tick=LAST_LLM)
    state.tick += 1
    mind.prepare(view_of(registry, state), [state.villagers["a"], state.villagers["b"]])
    events = mind.take_events()
    assert [c["actor"] for c in of_kind(events, "intent_chosen")] == ["b"]
    assert [f["actor"] for f in of_kind(events, "mind_fallback")] == ["a"]


@pytest.mark.req("REQ-AGT-013")
def test_urgent_need_with_no_relief_is_the_llms_no_relief(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC3: the LLM's answer to an urgent need with no relief is recorded with why `no relief`
    and replaces the interrupted intention."""
    state = ana_in(make_world, {"hunger": URGENT["eat"] + 1})
    mind = intent_mind(replies(intent("go_home")))
    record = watching_ana(mind, state)
    events = prepared(mind, view_of(registry, state))
    assert [(c["kind"], c["why"]) for c in of_kind(events, "intent_chosen")] == [
        ("go_home", "no relief: eat")
    ]
    assert record.interrupted is None and record.intent is not None
    assert record.intent.kind == "go_home"


@pytest.mark.req("REQ-AGT-013")
def test_only_a_running_watch_past_its_hours_is_woken(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a villager whose running LLM watch is past its hours is asked again at once; a
    deadline on a plan not running, or not yet reached, wakes nobody."""
    state = ana_in(make_world)
    mind = intent_mind(FakeBackend())
    record = watching_ana(mind, state, until=NOON)
    mind.observe(state, [])
    assert mind.take_woken() == {"a"}
    record.until = NOON + 1
    mind.observe(state, [])
    assert mind.take_woken() == set()
    record.until, record.plan = NOON, None
    mind.observe(state, [])
    assert mind.take_woken() == set()
