import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from pericles.agents.config import AgentConfig, RoutineConfig
from pericles.agents.controller import Controller
from pericles.agents.dialogue import DIALOGUE_KIND, Dialogues, Turn, turn_schema
from pericles.agents.executor import Outcome, Progress, advance
from pericles.agents.plan import Plan, Step
from pericles.agents.planmind import PlanMind, Record, plan_minds
from pericles.agents.scripted import scripted_controller
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.intents import Give, MoveTo, Wait
from pericles.core.inventory import Inventory
from pericles.core.state import Activity, Villager, WorldState
from pericles.experiment.defaults import default_config
from pericles.llm.cache import ResponseCache
from pericles.llm.calls import CallLog
from pericles.llm.fake import FakeBackend, FakeError, FakeRule
from pericles.llm.gateway import FailurePolicy, Gateway
from pericles.llm.types import ModelSpec, Request, Result, Sampling

MakeWorld = Callable[..., WorldState]
Run = Callable[..., tuple[Outcome, Progress]]
Notes = list[tuple[str, dict[str, Any]]]
ROWS = ["." * 16] * 16
DIALOGUE_NOTES = ("dialogue_started", "dialogue_turn", "dialogue_turn_invalid", "dialogue_ended")


def plan(*steps: dict[str, Any]) -> str:
    return json.dumps({"goal": "g", "steps": list(steps), "reason": "r"})


REST = plan({"action": "rest", "qty": 1})


def talk_to(vid: str) -> str:
    return plan({"action": "talk", "target": vid})


def turn(say: str, intent: str, **extra: Any) -> str:
    return json.dumps({"say": say, "intent": intent, **extra})


def said(vid: str, n: int, *replies: str | FakeError) -> FakeRule:
    """`vid`'s reply on turn `n` of any dialogue (the user message names the turn)."""
    return FakeRule(tuple(replies), kind=DIALOGUE_KIND, villager=vid, pattern=rf"Turn {n} of")


def plans(vid: str, *replies: str | FakeError) -> FakeRule:
    return FakeRule(tuple(replies), kind="plan", villager=vid)


OFFER = turn(
    "my wood for your berries", "offer", terms={"give": {"wood": 2}, "get": {"berries": 6}}
)
ACCEPT = turn("agreed", "accept")
LEAVE = turn("goodbye", "leave")
CHAT = turn("nice weather", "inform")


class Sim:
    def __init__(
        self,
        registry: Registry,
        make_world: MakeWorld,
        villagers: Sequence[Villager],
        rules: Sequence[FakeRule],
        *,
        mode: str = "wait",
        calls: CallLog | None = None,
        with_dialogues: bool = True,
        engine_config: dict[str, Any] | None = None,
        seed: int = 1,
        **config: Any,
    ) -> None:
        self.agents = AgentConfig(**config)
        self.backend = FakeBackend([*rules, FakeRule((REST,), kind="plan")])
        self.gateway = Gateway(
            {"m": ModelSpec("f", "fake-model", Sampling(0.7, 0.9, 256))},
            {"f": self.backend},
            ResponseCache(None, "off"),
            FailurePolicy(mode, 0.0, 2.0, 0.0, 2),
            calls,
            sleep=lambda s: None,
        )
        self.batches: list[list[Request]] = []
        self.engine = Engine(registry, default_config(**(engine_config or {})))
        self.social = Social()
        minds = plan_minds(["m"], self.gateway.complete_all, self.agents, 7, self.social, None)
        dialogues = Dialogues(self._complete, self.agents, 7, self.social, None)
        self.controller: Controller = scripted_controller(
            self.engine.context,
            self.agents,
            minds,
            None,
            self.social,
            dialogues if with_dialogues else None,
        )
        self.state = make_world(ROWS, villagers, seed=seed)
        self.events: list[Event] = []
        self.notes: Notes = []
        self.at: list[int] = []  # the tick of each note

    def _complete(self, requests: Sequence[Request]) -> list[Result]:
        self.batches.append(list(requests))
        return self.gateway.complete_all(requests)

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            intents = self.controller.intents(self.state)
            self.state, events = self.engine.step(self.state, intents)
            self.controller.observe(self.state, events)
            self.events.extend(events)
            notes = self.controller.events()
            self.notes.extend(notes)
            self.at.extend([self.state.tick - 1] * len(notes))

    def mind(self) -> PlanMind:
        mind = self.controller.minds["m"]
        assert isinstance(mind, PlanMind)
        return mind

    def noted(self, kind: str) -> list[dict[str, Any]]:
        return [d for k, d in self.notes if k == kind]

    def noted_at(self, kind: str) -> list[tuple[int, dict[str, Any]]]:
        return [(t, d) for t, (k, d) in zip(self.at, self.notes, strict=True) if k == kind]

    def dialogue_calls(self) -> list[Request]:
        return [r for batch in self.batches for r in batch]


def pair(
    ada_inv: dict[str, int] | None = None, bo_inv: dict[str, int] | None = None
) -> list[Villager]:
    return [
        Villager("ada", "Ada", Coord(2, 2), model="m", inventory=Inventory(ada_inv or {})),
        Villager("bo", "Bo", Coord(3, 2), model="m", inventory=Inventory(bo_inv or {})),
    ]


TRADE = [
    plans("ada", talk_to("bo"), REST),
    said("ada", 1, OFFER),
    said("bo", 2, ACCEPT),
    said("ada", 3, LEAVE),
]


@pytest.mark.req("REQ-SOC-001")
@pytest.mark.req("REQ-ECO-002")
def test_a_dialogue_ending_in_a_trade_moves_the_goods(
    registry: Registry, make_world: MakeWorld
) -> None:
    """SOC-001 AC2 / ECO-002 AC1: an offer accepted in dialogue is a trade the engine carries
    out at once: the goods change hands that tick."""
    sim = Sim(registry, make_world, pair({"wood": 2}, {"berries": 6}), TRADE)
    sim.step()
    ada, bo = sim.state.villagers["ada"], sim.state.villagers["bo"]
    assert ada.inventory.count("berries") == 6 and ada.inventory.count("wood") == 0
    assert bo.inventory.count("wood") == 2 and bo.inventory.count("berries") == 0
    (trade,) = [e for e in sim.events if e.kind == "trade_executed"]
    (started,) = sim.noted("dialogue_started")
    assert trade.data["dialogue"] == started["dialogue"]
    assert trade.data["a"] == "ada" and trade.data["b"] == "bo"


@pytest.mark.req("REQ-SOC-001")
def test_partner_may_decline(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the partner may decline (leave on the first reply); nothing is agreed, both
    parties remember it, and the initiator's talk step still completes."""
    rules = [plans("ada", talk_to("bo"), REST), said("ada", 1, OFFER), said("bo", 2, LEAVE)]
    sim = Sim(registry, make_world, pair({"wood": 2}, {"berries": 6}), rules)
    seen: list[Event] = []
    observe = sim.social.observe

    def spy(state: WorldState, events: Sequence[Event], *args: Any, **kw: Any) -> Any:
        seen.extend(events)
        return observe(state, events, *args, **kw)

    sim.social.observe = spy  # type: ignore[method-assign]
    sim.step()
    assert [e.kind for e in seen][-1] == "dialogue_declined"
    assert len({(e.tick, e.seq) for e in seen}) == len(seen)  # no seq shared with the engine
    (ended,) = sim.noted("dialogue_ended")
    assert ended["reason"] == "declined" and ended["outcomes"] == []
    (declined,) = sim.noted("dialogue_declined")
    assert declined == {"actor": "bo", "target": "ada", "reason": "goodbye"}
    assert not [e for e in sim.events if e.kind in ("trade_executed", "intent_rejected")]
    assert sim.state.villagers["ada"].inventory.count("wood") == 2
    for vid in ("ada", "bo"):
        texts = [m.text for m in sim.social.memories.of(vid)]
        assert "Bo would not talk with Ada." in texts
    sim.step(40)
    talk_steps = [d for d in sim.noted("plan_step") if d["action"] == "talk"]
    assert [d["status"] for d in talk_steps] == ["done"]


@pytest.mark.req("REQ-SOC-001")
def test_every_turn_and_the_outcome_are_logged_as_events(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC4: the start, every turn, the notes and the end of a dialogue are agent events."""
    rules = [
        plans("ada", talk_to("bo")),
        said("ada", 1, OFFER),
        said("bo", 2, ACCEPT),
        said("ada", 3, turn("I won't help you", "refuse_help")),
        said("bo", 4, LEAVE),
    ]
    sim = Sim(registry, make_world, pair({"wood": 4}, {"berries": 12}), rules)
    sim.step()
    talk = [(k, d) for k, d in sim.notes if k in (*DIALOGUE_NOTES, "help_refused")]
    assert [k for k, _ in talk] == [
        "dialogue_started",
        "dialogue_turn",
        "dialogue_turn",
        "dialogue_turn",
        "dialogue_turn",
        "help_refused",
        "dialogue_ended",
    ]
    dialogue = talk[0][1]["dialogue"]
    assert talk[0][1] == {"dialogue": dialogue, "initiator": "ada", "partner": "bo"}
    assert talk[1][1] == {
        "dialogue": dialogue,
        "turn": 1,
        "speaker": "ada",
        "say": "my wood for your berries",
        "intent": "offer",
        "terms": {"give": {"wood": 2}, "get": {"berries": 6}, "partner": False, "due_days": None},
        "about": None,
    }
    assert [d["speaker"] for k, d in talk if k == "dialogue_turn"] == ["ada", "bo", "ada", "bo"]
    assert [d["turn"] for k, d in talk if k == "dialogue_turn"] == [1, 2, 3, 4]
    assert talk[5][1] == {"actor": "ada", "target": "bo", "reason": "I won't help you"}
    assert talk[6][1] == {
        "dialogue": dialogue,
        "turns": 4,
        "reason": "leave",
        "error": None,
        "outcomes": ["trade"],
    }
    # the refusal is remembered by both (a memory from an agent event, at the end of the tick)
    assert any("refused to help" in m.text for m in sim.social.memories.of("bo"))
    # the talk step waits out the turns, then completes; its event names the item too
    sim.step(40)
    (done,) = [d for d in sim.noted("plan_step") if d["action"] == "talk"]
    assert done["target"] == "bo" and done["item"] is None and done["status"] == "done"


@pytest.mark.req("REQ-SOC-001")
def test_crossed_requests_pair_each_villager_once_in_id_order(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1 (Review Focus 2): a→b, b→c, c→a: only a talks with b; b and c are refused as busy."""
    villagers = [
        Villager("a", "Ada", Coord(2, 2), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m"),
        Villager("c", "Cy", Coord(2, 3), model="m"),
    ]
    rules = [
        plans("a", talk_to("b")),
        plans("b", talk_to("c")),
        plans("c", talk_to("a")),
        said("a", 1, LEAVE),
    ]
    sim = Sim(registry, make_world, villagers, rules)
    sim.step()
    assert sim.noted("dialogue_started") == [{"dialogue": "0-a", "initiator": "a", "partner": "b"}]
    failed = {d["actor"]: d["reason"] for d in sim.noted("plan_step") if d["status"] == "failed"}
    assert failed == {"b": "you are already talking with Ada", "c": "Ada is busy"}
    assert [r.villager for r in sim.dialogue_calls()] == ["a"]
    # ending with neither outcome nor note fires no dialogue trigger
    sim.step()
    assert all("dialogue" not in d["triggers"] for d in sim.noted("plan_made"))


@pytest.mark.req("REQ-SOC-001")
def test_invalid_turns_are_retried_then_the_speaker_leaves(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2 (Review Focus 3): an invalid turn is retried with the error up to max_retries; then
    the speaker leaves and the dialogue ends with the outcomes agreed so far."""
    gift = turn("take some wood", "offer", terms={"give": {"wood": 1}})
    bad = turn("unobtainium!", "offer", terms={"give": {"unobtainium": 1}, "get": {"wood": 1}})
    retry = FakeRule((bad,), kind=DIALOGUE_KIND, villager="bo", pattern="could not be used")
    rules = [
        plans("ada", talk_to("bo")),
        said("ada", 1, gift),
        said("bo", 2, ACCEPT),
        said("ada", 3, CHAT),
        said("bo", 4, bad),
        retry,
    ]
    sim = Sim(registry, make_world, pair({"wood": 2}), rules, max_retries=2)
    sim.step()
    invalid = sim.noted("dialogue_turn_invalid")
    assert [d["attempt"] for d in invalid] == [0, 1, 2]
    assert {d["speaker"] for d in invalid} == {"bo"}
    assert "unknown item 'unobtainium'" in invalid[0]["error"]
    bo_calls = [r for r in sim.dialogue_calls() if r.villager == "bo"]
    assert [r.attempt for r in bo_calls] == [0, 0, 1, 2]
    assert "unknown item 'unobtainium'" in bo_calls[2].messages[-1].content
    assert bo_calls[2].seed == bo_calls[1].seed  # a retry is the same turn
    (ended,) = sim.noted("dialogue_ended")
    assert ended["reason"] == "leave" and ended["turns"] == 3 and ended["outcomes"] == ["gift"]
    assert ended["error"] is not None and "after 3 attempts" in ended["error"]
    assert sim.state.villagers["bo"].inventory.count("wood") == 1


def test_a_failing_backend_ends_the_dialogue_as_a_leave(
    registry: Registry, make_world: MakeWorld
) -> None:
    """A backend failure mid-dialogue ends it as the speaker's leave, with the cause."""
    gift = turn("take some wood", "offer", terms={"give": {"wood": 1}})
    rules = [
        plans("ada", talk_to("bo")),
        said("ada", 1, gift),
        said("bo", 2, ACCEPT),
        said("ada", 3, FakeError("down")),
    ]
    sim = Sim(registry, make_world, pair({"wood": 2}), rules, mode="live")
    sim.step()
    (ended,) = sim.noted("dialogue_ended")
    assert ended["reason"] == "leave" and ended["turns"] == 2 and ended["outcomes"] == ["gift"]
    assert "backend" in ended["error"] and "down" in ended["error"]
    assert sim.state.villagers["bo"].inventory.count("wood") == 1


@pytest.mark.req("REQ-SOC-001")
def test_talk_is_limited_per_day_and_every_turn_is_a_logged_call(
    registry: Registry, make_world: MakeWorld, tmp_path: Path
) -> None:
    """AC3 (Review Focus 5): a villager starts at most dialogues_per_day dialogues a day; then
    `talk` leaves the catalog. Every turn is one logged call of kind dialogue."""
    calls = CallLog(tmp_path / "calls.sqlite")
    twice = plan({"action": "talk", "target": "bo"}, {"action": "talk", "target": "bo"})
    rules = [
        plans("ada", twice, REST),
        said("ada", 1, CHAT),
        said("bo", 2, CHAT),
        said("ada", 3, LEAVE),
    ]
    sim = Sim(registry, make_world, pair(), rules, calls=calls, dialogues_per_day=1)
    sim.step(40)
    assert len(sim.noted("dialogue_started")) == 1
    steps = [(d["action"], d["target"], d["item"], d["status"]) for d in sim.noted("plan_step")]
    assert steps[:2] == [("talk", "bo", None, "done"), ("talk", "bo", None, "failed")]
    (failed,) = [d for d in sim.noted("plan_step") if d["status"] == "failed"]
    assert "1 dialogue" in failed["reason"] and failed["actor"] == "ada"
    ada_asks = [c for c in sim.backend.calls if c.kind == "plan" and c.villager == "ada"]
    assert "talk <villager>" in ada_asks[0].messages[-1].content
    assert "talk <villager>" not in ada_asks[-1].messages[-1].content
    records = sim.mind().records
    assert records["ada"].dialogues_today == 1 and records["bo"].dialogues_today == 0
    logged = [r for r in calls.records() if r.kind == DIALOGUE_KIND]
    assert len(logged) == len(sim.noted("dialogue_turn")) == 3
    # saved, and absent in older snapshots
    blob = records["ada"].to_dict()
    assert blob["dialogues_today"] == 1 and blob["dialogue_day"] == 0
    old = {k: v for k, v in blob.items() if k not in ("dialogues_today", "dialogue_day")}
    assert Record.from_dict(old).dialogues_today == 0
    assert Record.from_dict(blob).dialogues_today == 1


@pytest.mark.req("REQ-SOC-001")
def test_the_daily_count_resets_on_a_new_day(registry: Registry, make_world: MakeWorld) -> None:
    """AC3: the count is per day: on the next day the villager may talk again."""
    rules = [plans("ada", talk_to("bo")), said("ada", 1, LEAVE)]
    sim = Sim(registry, make_world, pair(), rules, dialogues_per_day=1)
    per_day = sim.engine.context.config.calendar.ticks_per_day
    sim.mind().records["ada"] = Record(dialogues_today=1, dialogue_day=0)
    sim.state.tick = per_day  # day 1
    sim.step()
    assert len(sim.noted("dialogue_started")) == 1
    assert sim.mind().records["ada"].dialogues_today == 1
    assert sim.mind().records["ada"].dialogue_day == 1


@pytest.mark.req("REQ-SOC-001")
def test_dialogue_rounds_batch_speakers_across_dialogues(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: each round puts the next speaker of every live dialogue in one call: two
    dialogues of three turns are three calls of two requests, not six of one."""
    villagers = [
        Villager("a", "Ada", Coord(2, 2), model="m"),
        Villager("b", "Bo", Coord(3, 2), model="m"),
        Villager("c", "Cy", Coord(12, 12), model="m"),
        Villager("d", "Di", Coord(13, 12), model="m"),
    ]
    rules = [
        plans("a", talk_to("b")),
        plans("c", talk_to("d")),
        said("a", 1, CHAT),
        said("c", 1, CHAT),
        said("b", 2, CHAT),
        said("d", 2, CHAT),
        said("a", 3, LEAVE),
        said("c", 3, LEAVE),
    ]
    sim = Sim(registry, make_world, villagers, rules)
    sim.step()
    assert [[r.villager for r in batch] for batch in sim.batches] == [
        ["a", "c"],
        ["b", "d"],
        ["a", "c"],
    ]
    first = sim.batches[0][0]
    assert first.kind == "dialogue" and first.model == "m" and first.template == "dialogue.v5"


@pytest.mark.req("REQ-SOC-003")
def test_teaching_in_dialogue_teaches_after_teach_hours(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a lesson agreed in dialogue gives the learner the knowledge after teach_hours."""
    rules = [
        plans("ada", talk_to("bo")),
        said("ada", 1, turn("let me show you", "teach", about="metallurgy")),
        said("bo", 2, ACCEPT),
        said("ada", 3, LEAVE),
    ]
    villagers = pair()
    villagers[0].knowledge.add("metallurgy")
    sim = Sim(registry, make_world, villagers, rules, engine_config={"teach_hours": 0.5})
    sim.step()
    (started,) = [e for e in sim.events if e.kind == "lesson_started"]
    assert started.data["teacher"] == "ada" and started.data["learner"] == "bo"
    sim.step(29)
    assert "metallurgy" not in sim.state.villagers["bo"].knowledge
    sim.step()
    assert "metallurgy" in sim.state.villagers["bo"].knowledge


@pytest.mark.req("REQ-SOC-001")
def test_dialogue_with_outcomes_fires_the_dialogue_trigger(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a dialogue that agreed something fires `dialogue` for both parties once the
    initiator's busy time (3 turns x 5 minutes) is over, when the talk step completes."""
    sim = Sim(registry, make_world, pair({"wood": 2}, {"berries": 6}), TRADE)
    sim.step()
    assert sim.mind().records["bo"].dialogue_at == sim.mind().records["ada"].dialogue_at == 15
    blob = sim.mind().records["bo"].to_dict()
    assert blob["dialogue_at"] == 15
    old = {k: v for k, v in blob.items() if k != "dialogue_at"}
    assert Record.from_dict(old).dialogue_at is None
    sim.step(14)
    assert all("dialogue" not in d["triggers"] for d in sim.noted("plan_made"))
    sim.step(5)
    fired = [(t, d["actor"]) for t, d in sim.noted_at("plan_made") if "dialogue" in d["triggers"]]
    assert ("bo", 15) in [(vid, t) for t, vid in fired]  # the partner is made due then
    ((ada_at, _),) = [f for f in fired if f[1] == "ada"]
    ((done_at, _),) = [
        (t, d)
        for t, d in sim.noted_at("plan_step")
        if d["action"] == "talk" and d["status"] == "done"
    ]
    assert 15 <= ada_at == done_at  # the step completes, then the trigger asks again
    assert sim.mind().records["ada"].dialogue_at is None


def test_without_dialogues_talk_steps_fail(registry: Registry, make_world: MakeWorld) -> None:
    sim = Sim(registry, make_world, pair(), [plans("ada", talk_to("bo"))], with_dialogues=False)
    sim.step()
    (failed,) = [d for d in sim.noted("plan_step") if d["status"] == "failed"]
    assert failed["actor"] == "ada" and failed["reason"] == "Bo cannot talk now"
    assert sim.noted("dialogue_started") == []


# -- executor steps ------------------------------------------------------------------------


def test_talk_walks_toward_a_partner_out_of_reach_then_asks_to_talk(
    make_world: MakeWorld, run: Run
) -> None:
    ada = Villager("a", "Ada", Coord(0, 0), model="m")
    state = make_world(ROWS, [ada, Villager("b", "Bo", Coord(8, 0), model="m")])
    step = Step(action="talk", target="b")
    outcome, p = run(state, "a", step)
    assert outcome.decision is not None and outcome.talk is None
    assert isinstance(outcome.decision.intent, MoveTo)
    assert outcome.decision.intent.target.manhattan(Coord(8, 0)) <= 1
    state.villagers["a"].pos = Coord(5, 0)  # within dialogue_radius 3
    outcome, _ = run(state, "a", step, p)
    assert outcome == Outcome(talk="b")


def test_talk_waits_out_the_turns_after_the_dialogue(make_world: MakeWorld, run: Run) -> None:
    ada = Villager("a", "Ada", Coord(0, 0), model="m")
    state = make_world(ROWS, [ada, Villager("b", "Bo", Coord(1, 0), model="m")])
    step = Step(action="talk", target="b")
    p = Progress(start=10, issued=True, count=4)  # 4 turns x 5 minutes = 20 ticks
    state.tick = 29
    outcome, _ = run(state, "a", step, p)
    assert outcome.decision is not None and isinstance(outcome.decision.intent, Wait)
    state.tick = 30
    assert run(state, "a", step, p)[0].done


@pytest.mark.parametrize("change", ["dead", "asleep", "child", "no_model", "far"])
def test_talk_with_a_partner_who_cannot_talk_fails_at_once(
    make_world: MakeWorld, run: Run, change: str
) -> None:
    bo = Villager("b", "Bo", Coord(8, 0), model="m")
    if change == "asleep":
        bo.activity = Activity("sleep", "sleep", None, 0.0, 0.0, 0.0)
    elif change == "child":
        bo.adult = False
    elif change == "no_model":
        bo.model = None
    elif change == "far":
        bo.pos = Coord(13, 0)  # beyond perception_radius 12
    people = [Villager("a", "Ada", Coord(0, 0), model="m")] + ([] if change == "dead" else [bo])
    state = make_world(ROWS, people)
    outcome, _ = run(state, "a", Step(action="talk", target="b"))
    want = "b cannot talk now" if change == "dead" else "Bo cannot talk now"
    assert outcome == Outcome(failed=want)


def test_give_walks_within_reach_then_hands_the_items_over(make_world: MakeWorld, run: Run) -> None:
    ada = Villager("a", "Ada", Coord(0, 0), inventory=Inventory({"wood": 3}))
    state = make_world(ROWS, [ada, Villager("b", "Bo", Coord(8, 0))])
    step = Step(action="give", target="b", item="wood", qty=2)
    outcome, p = run(state, "a", step)
    assert outcome.decision is not None and isinstance(outcome.decision.intent, MoveTo)
    state.villagers["a"].pos = Coord(5, 0)
    outcome, p = run(state, "a", step, p)
    assert outcome.decision is not None
    assert outcome.decision.intent == Give("a", "b", (("wood", 2),))
    assert run(state, "a", step, p)[0].done
    one = Step(action="give", target="b", item="wood")
    outcome, _ = run(state, "a", one)
    assert outcome.decision is not None
    assert outcome.decision.intent == Give("a", "b", (("wood", 1),))


def test_give_fails_without_the_items_or_the_receiver(make_world: MakeWorld, run: Run) -> None:
    ada = Villager("a", "Ada", Coord(0, 0), inventory=Inventory({"wood": 1}))
    state = make_world(ROWS, [ada, Villager("b", "Bo", Coord(1, 0))])
    outcome, _ = run(state, "a", Step(action="give", target="b", item="wood", qty=2))
    assert outcome == Outcome(failed="you do not carry 2 wood")
    outcome, _ = run(state, "a", Step(action="give", target="z", item="wood"))
    assert outcome == Outcome(failed="z is not here")


@pytest.mark.req("REQ-ECO-002")
@pytest.mark.parametrize("own", ["sleep", "eat"])
def test_the_agreed_trade_lands_whatever_the_partner_does_that_tick(
    registry: Registry, make_world: MakeWorld, own: str
) -> None:
    """AC1: the partner's own plan that tick (sleep, or eat the very berries) cannot void the
    agreement: the engine runs it first, against the state the dialogue saw."""
    rules = [plans("bo", plan({"action": own})), *TRADE]
    for seed in range(8):
        villagers = pair({"wood": 2}, {"berries": 6})
        villagers[1].needs = {"hunger": 60.0}
        sim = Sim(
            registry, make_world, villagers, rules, seed=seed, routine=RoutineConfig(enabled=False)
        )
        sim.step()
        assert [d["steps"][0]["action"] for d in sim.noted("plan_made") if d["actor"] == "bo"] == [
            own
        ]
        assert [e for e in sim.events if e.kind == "trade_executed"], seed
        assert sim.state.villagers["ada"].inventory.count("berries") == 6


def test_fall_back_drops_a_pending_talk(registry: Registry, make_world: MakeWorld) -> None:
    """A villager whose re-plan fails falls back to the scripted mind, and the talk step of
    the dropped plan does not start a dialogue."""
    rules = [plans("ada", FakeError("down"))]
    sim = Sim(registry, make_world, pair(), rules, mode="live")
    sim.mind().records["ada"] = Record(
        plan=Plan.model_validate_json(talk_to("bo")), pending=["idle"]
    )
    sim.step()
    assert [d["actor"] for d in sim.noted("mind_fallback")] == ["ada"]
    assert sim.noted("dialogue_started") == []


def test_cannot_reach_fails_talk_and_give_before_any_dialogue(
    make_world: MakeWorld, view_of: Callable[..., View], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no move that helps and the partner beyond dialogue_radius, both steps fail.
    (`View.go` only returns None next to the target, so this guards a future pathing change.)"""
    ada = Villager("a", "Ada", Coord(0, 0), model="m", inventory=Inventory({"wood": 1}))
    state = make_world(ROWS, [ada, Villager("b", "Bo", Coord(5, 0), model="m")])
    view = view_of(state)
    monkeypatch.setattr(view, "go", lambda villager, tiles: None)
    for step in (Step(action="talk", target="b"), Step(action="give", target="b", item="wood")):
        outcome = advance(view, state.villagers["a"], step, Progress())
        assert outcome == Outcome(failed="cannot reach Bo")


def test_a_turn_with_neither_value_nor_error_is_retried(
    make_world: MakeWorld, view_of: Callable[..., View]
) -> None:
    state = make_world(ROWS, pair())
    seen: list[Request] = []

    def complete(requests: Sequence[Request]) -> list[Result]:
        seen.extend(requests)
        return [Result(r, "", None, None, None, 0, 0, 0.0, False) for r in requests]

    dialogues = Dialogues(complete, AgentConfig(max_retries=1), 7, Social(), None)
    assert dialogues.run(view_of(state), [("ada", "bo", "")]) == []
    assert [r.attempt for r in seen] == [0, 1]
    assert "no valid output" in seen[1].messages[-1].content
    invalid = [d for k, d in dialogues.take_events() if k == "dialogue_turn_invalid"]
    assert [d["error"] for d in invalid] == ["no valid output", "no valid output"]


@pytest.mark.req("REQ-SOC-001")
def test_the_initiators_plan_goal_reaches_only_the_initiators_dialogue_prompt(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: the goal of the plan holding the talk step is shown to the initiator as why they
    started the conversation; the partner's prompt does not carry it."""
    goal = json.dumps(
        {
            "goal": "swap wood for berries",
            "steps": [{"action": "talk", "target": "bo"}],
            "reason": "r",
        }
    )
    rules = [plans("ada", goal, REST), said("ada", 1, LEAVE)]
    sim = Sim(registry, make_world, pair(), rules)
    sim.step()
    (ada_call, *_) = [r for r in sim.dialogue_calls() if r.villager == "ada"]
    assert "## Why you came to talk\nswap wood for berries" in ada_call.messages[1].content
    sim = Sim(registry, make_world, pair(), [*rules, said("bo", 2, CHAT), said("ada", 3, LEAVE)])
    sim.step()
    for call in sim.dialogue_calls():
        shown = "swap wood for berries" in call.messages[1].content
        assert shown == (call.villager == "ada")


@pytest.mark.req("REQ-AGT-003")
def test_turn_schema_restricts_terms_items_and_about() -> None:
    """AC3: a dialogue call's schema limits trade items to the item ids and about to the ids
    the speaker may name; above the limit the original schema stays."""
    original = Turn.model_json_schema()
    schema = turn_schema(["berries", "wood"], ["ada", "smelting"], 64)
    for side in ("give", "get"):
        assert schema["$defs"]["Terms"]["properties"][side] == {
            "type": "object",
            "properties": {
                "berries": {"type": "integer", "minimum": 1},
                "wood": {"type": "integer", "minimum": 1},
            },
            "additionalProperties": False,
        }
    assert schema["properties"]["about"] == {
        "anyOf": [{"enum": ["ada", "smelting"]}, {"type": "null"}]
    }
    assert Turn.model_json_schema() == original  # the model's own schema is untouched
    big = turn_schema(["berries", "wood"], ["ada", "smelting"], 1, contracts=True)
    assert big["$defs"]["Terms"] == original["$defs"]["Terms"]
    assert big["properties"]["about"] == original["properties"]["about"]
    none = turn_schema([], [], 64)
    assert none["$defs"]["Terms"]["properties"]["give"]["properties"] == {}
    assert none["properties"]["about"] == {"type": "null"}


@pytest.mark.req("REQ-AGT-003")
def test_dialogue_requests_carry_the_speakers_schema(
    registry: Registry, make_world: MakeWorld, view_of: Callable[..., View]
) -> None:
    """AC3: about is the speaker's knowledge plus every villager but the speaker (a report may
    be about the listener; REQ-SOC-012), sorted; the items are every item in the registry; the
    limit comes from the constructor."""
    people = [*pair(), Villager("cy", "Cy", Coord(4, 2), model="m")]
    people[0].knowledge.add("smelting")
    state = make_world(ROWS, people)
    state.village_knowledge.add("fire")
    seen: list[Request] = []

    def complete(requests: Sequence[Request]) -> list[Result]:
        seen.extend(requests)
        return [Result(r, "", None, None, None, 0, 0, 0.0, False) for r in requests]

    dialogues = Dialogues(complete, AgentConfig(max_retries=0), 7, Social(), None)
    dialogues.run(view_of(state), [("ada", "bo", "")])
    schema = seen[0].schema
    assert schema is not None
    assert schema["properties"]["about"]["anyOf"][0]["enum"] == ["bo", "cy", "fire", "smelting"]
    give = schema["$defs"]["Terms"]["properties"]["give"]["properties"]
    assert sorted(give) == sorted(registry.items)
    seen.clear()
    Dialogues(complete, AgentConfig(max_retries=0), 7, Social(), None, 2).run(
        view_of(state), [("ada", "bo", "")]
    )
    assert seen[0].schema is not None
    assert seen[0].schema["properties"]["about"] == Turn.model_json_schema()["properties"]["about"]


@pytest.mark.req("REQ-SOC-012")
def test_dialogue_v3_turn_schema_keeps_the_m3b_acts() -> None:
    """REQ-SOC-012 AC1: the dialogue.v3 turn schema offers exactly took_from, broke_promise and
    other; broke_law arrives with dialogue.v4."""
    props = turn_schema(["berries"], ["ada"], 64)["properties"]
    assert props["act"]["anyOf"][0]["enum"] == ["took_from", "broke_promise", "other"]
