"""Story lines and routine summaries of the run chronicle (REQ-EXP-009)."""

from itertools import count
from typing import Any

import pytest

from pericles.analysis.chronicle.load import Calendar
from pericles.analysis.chronicle.story import (
    KINDS,
    ROUTINE_KINDS,
    TROUBLE_KINDS,
    Day,
    StoryLine,
    narrate,
)
from pericles.core.events import Event

CAL = Calendar(tick_minutes=10, ticks_per_day=144)
NAMES = {
    "ada": "Ada",
    "bram": "Bram",
    "cora": "Cora",
    "dov": "Dov",
    "elin": "Elin",
    "fenn": "Fenn",
}


def name_of(vid: str) -> str:
    return NAMES.get(vid, vid)


class Log:
    """Builds events with increasing `seq` per tick, in the order they are added."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self._seq = count()

    def add(self, tick: int, event_kind: str, /, **data: Any) -> None:
        self.events.append(Event(tick, next(self._seq), event_kind, data))

    def days(self) -> list[Day]:
        return narrate(sorted(self.events, key=lambda e: (e.tick, e.seq)), CAL, name_of)


def all_lines(days: list[Day]) -> list[StoryLine]:
    return [line for day in days for line in day.lines]


def of_kind(days: list[Day], kind: str) -> list[StoryLine]:
    return [line for line in all_lines(days) if line.kind == kind]


def dialogue(log: Log, tick: int, ident: str, initiator: str, partner: str) -> None:
    log.add(tick, "dialogue_started", dialogue=ident, initiator=initiator, partner=partner)


def turn(log: Log, tick: int, ident: str, n: int, speaker: str, intent: str, **extra: Any) -> None:
    log.add(
        tick,
        "dialogue_turn",
        dialogue=ident,
        turn=n,
        speaker=speaker,
        say=extra.get("say", f"{speaker} says {intent}"),
        intent=intent,
        terms=extra.get("terms"),
        about=extra.get("about"),
    )


def ended(log: Log, tick: int, ident: str, turns: int, reason: str, outcomes: list[str]) -> None:
    log.add(
        tick,
        "dialogue_ended",
        dialogue=ident,
        turns=turns,
        reason=reason,
        error=None,
        outcomes=outcomes,
    )


def plan(
    log: Log, tick: int, actor: str, goal: str, reason: str, steps: list[dict[str, Any]]
) -> None:
    log.add(
        tick,
        "plan_made",
        actor=actor,
        goal=goal,
        reason=reason,
        steps=steps,
        triggers=["idle"],
        model="llama",
        template="plan.v4",
        retries=0,
    )


def test_constants_name_the_kinds() -> None:
    assert KINDS == (
        "talk",
        "trade",
        "gift",
        "family",
        "building",
        "learning",
        "promise",
        "mind",
        "trouble",
    )
    assert "moved" in ROUTINE_KINDS and "ate" in ROUTINE_KINDS
    assert "intent_rejected" in TROUBLE_KINDS and "plan_invalid" in TROUBLE_KINDS
    assert not ROUTINE_KINDS & TROUBLE_KINDS


@pytest.mark.req("REQ-EXP-009")
def test_routine_kinds_are_summarised_not_told() -> None:
    """AC2: routine event kinds never appear as story lines; they fold into a summary."""
    log = Log()
    for i in range(50):
        log.add(i, "moved", actor="ada", to=[i, 0])
    for i in range(3):
        log.add(
            60 + i,
            "work_done",
            actor="ada",
            work="action",
            ident="gather_berries",
            target="n1",
            created={"berries": 3},
            destroyed={},
        )
    log.add(70, "ate", actor="ada", item="berries", qty=1, nutrition=15.0, destroyed={"berries": 1})
    log.add(75, "ate", actor="ada", item="berries", qty=1, nutrition=15.0, destroyed={"berries": 1})
    log.add(80, "fell_asleep", actor="ada", at_home=False)
    log.add(128, "woke", actor="ada")
    days = log.days()
    assert len(days) == 1
    assert all(line.kind not in ROUTINE_KINDS for line in all_lines(days))
    assert all_lines(days) == []
    summary = days[0].routine["ada"]
    assert "Ada" in summary
    assert "ate 2 times" in summary
    assert "50" in summary  # steps walked
    assert "gather berries" in summary and "3" in summary
    assert "slept 8 h" in summary  # 48 ticks of 10 minutes


@pytest.mark.req("REQ-EXP-009")
def test_dialogue_with_a_failed_trade() -> None:
    """AC3: a failed trade reads as failed, with the engine's reason; invalid turns are retries."""
    log = Log()
    dialogue(log, 10, "10-cora", "cora", "elin")
    terms = {"give": {"berries": 10, "wood": 2}, "get": {"fish": 2}}
    turn(log, 10, "10-cora", 1, "cora", "offer", terms=terms, say="Fish for berries?")
    log.add(
        10,
        "dialogue_turn_invalid",
        dialogue="10-cora",
        speaker="elin",
        attempt=0,
        error="accept: nothing to accept",
    )
    turn(log, 10, "10-cora", 2, "elin", "accept", say="Deal.")
    log.add(
        10,
        "trade_failed",
        dialogue="10-cora",
        a="cora",
        b="elin",
        gives={"berries": 10, "wood": 2},
        gets={"fish": 2},
        reason="missing:elin:fish",
    )
    ended(log, 10, "10-cora", 2, "leave", ["trade"])
    talks = of_kind(log.days(), "talk")
    assert len(talks) == 1
    line = talks[0]
    assert line.who == ("cora", "elin")
    for word in ("Cora", "Elin", "fish", "failed", "10 berries", "2 wood"):
        assert word in line.text
    assert "traded" not in line.text
    assert any("Elin" in d and "not have" in d and "fish" in d for d in line.details)
    assert len(line.transcript) == 3
    first, middle, last = line.transcript
    assert (first.speaker, first.intent, first.say) == ("cora", "offer", "Fish for berries?")
    assert first.terms == terms and first.invalid is None
    assert middle.invalid == "accept: nothing to accept"
    assert middle.say == "" and middle.speaker == "elin"
    assert last.intent == "accept" and last.invalid is None
    assert of_kind(log.days(), "trade") == []  # folded into the talk line


@pytest.mark.req("REQ-EXP-009")
def test_trade_event_before_the_dialogue_events_still_folds() -> None:
    """AC3: the engine logs the outcome before the dialogue's own events; it still folds."""
    log = Log()
    log.add(
        5,
        "trade_failed",
        dialogue="5-elin",
        a="elin",
        b="fenn",
        gives={"berries": 2},
        gets={"wood": 2},
        reason="carry_limit:elin",
    )
    dialogue(log, 5, "5-elin", "elin", "fenn")
    turn(log, 5, "5-elin", 1, "fenn", "offer")
    turn(log, 5, "5-elin", 2, "elin", "accept")
    ended(log, 5, "5-elin", 2, "max_turns", ["trade"])
    lines = all_lines(log.days())
    assert len(lines) == 1
    assert "failed" in lines[0].text
    assert any("Elin could not carry" in d for d in lines[0].details)


@pytest.mark.req("REQ-EXP-009")
def test_dialogue_without_agreement_is_one_short_line() -> None:
    """AC3: a talk without an outcome is one short line stating there was no agreement."""
    log = Log()
    dialogue(log, 20, "20-ada", "ada", "bram")
    for n in range(1, 7):
        turn(log, 20, "20-ada", n, "ada" if n % 2 else "bram", "inform" if n % 2 else "ask")
    ended(log, 20, "20-ada", 6, "max_turns", [])
    lines = all_lines(log.days())
    assert len(lines) == 1
    line = lines[0]
    assert line.kind == "talk"
    assert "no agreement" in line.text and "6" in line.text
    assert "Ada" in line.text and "Bram" in line.text
    assert len(line.transcript) == 6
    assert any("turn limit" in d for d in line.details)


@pytest.mark.req("REQ-EXP-009")
def test_talk_line_carries_the_initiators_reason() -> None:
    """AC3: the talk line names the initiator's plan goal and reason for talking."""
    log = Log()
    plan(log, 5, "cora", "get fish", "I am hungry", [{"action": "talk", "target": "elin"}])
    dialogue(log, 9, "9-cora", "cora", "elin")
    turn(log, 9, "9-cora", 1, "cora", "ask")
    ended(log, 9, "9-cora", 1, "leave", [])
    talk = of_kind(log.days(), "talk")[0]
    assert any("get fish" in d and "I am hungry" in d for d in talk.details)


@pytest.mark.req("REQ-EXP-009")
def test_no_reason_when_the_latest_plan_is_routine() -> None:
    """AC3: a routine plan after the LLM plan means the talk has no stated reason."""
    log = Log()
    plan(log, 5, "cora", "get fish", "I am hungry", [{"action": "talk", "target": "elin"}])
    log.add(
        7,
        "plan_routine",
        actor="cora",
        goal="relieve eat",
        rule="need",
        triggers=["need"],
        steps=[{"action": "talk", "target": "elin"}],
    )
    dialogue(log, 9, "9-cora", "cora", "elin")
    ended(log, 9, "9-cora", 0, "leave", [])
    talk = of_kind(log.days(), "talk")[0]
    assert not any("I am hungry" in d for d in talk.details)


@pytest.mark.req("REQ-EXP-009")
def test_executed_trade_states_both_bundles() -> None:
    """AC3: an executed trade names what each side gave."""
    log = Log()
    dialogue(log, 30, "30-ada", "ada", "dov")
    turn(log, 30, "30-ada", 1, "ada", "offer")
    turn(log, 30, "30-ada", 2, "dov", "accept")
    log.add(
        30,
        "trade_executed",
        dialogue="30-ada",
        a="ada",
        b="dov",
        a_gives={"berries": 10},
        b_gives={"fish": 2},
        rates={"berries/fish": 0.2},
    )
    ended(log, 30, "30-ada", 2, "leave", ["trade"])
    line = of_kind(log.days(), "talk")[0]
    assert "10 berries" in line.text and "2 fish" in line.text
    assert "traded" in line.text
    assert "failed" not in line.text


@pytest.mark.req("REQ-EXP-009")
def test_other_dialogue_outcomes_fold_into_the_talk_line() -> None:
    """AC3: gifts, promises, lessons and refused outcomes of a dialogue are stated in its line."""
    log = Log()
    dialogue(log, 40, "40-ada", "ada", "bram")
    turn(log, 40, "40-ada", 1, "ada", "offer")
    turn(log, 40, "40-ada", 2, "bram", "accept")
    log.add(40, "gift", dialogue="40-ada", giver="ada", receiver="bram", items={"wood": 3})
    log.add(
        40,
        "promise_made",
        id="p40-bram-0",
        promisor="bram",
        promisee="ada",
        give={"fish": 1},
        due_tick=200,
        dialogue="40-ada",
    )
    log.add(
        40,
        "lesson_started",
        teacher="ada",
        learner="bram",
        knowledge="fishing",
        done_tick=60,
        dialogue="40-ada",
    )
    log.add(
        40,
        "gift_failed",
        giver="bram",
        receiver="ada",
        items={"gold": 1},
        dialogue="40-ada",
        reason="bad_items",
    )
    ended(log, 40, "40-ada", 2, "leave", ["gift", "promise", "teach", "gift"])
    lines = all_lines(log.days())
    assert len(lines) == 1
    text = lines[0].text
    assert "3 wood" in text and "promised" in text and "fishing" in text
    assert "gold" in text and "failed" in text


@pytest.mark.req("REQ-EXP-009")
def test_declined_dialogue_reads_as_declined() -> None:
    """AC3: a partner who leaves at once declined; their note folds into the line."""
    log = Log()
    dialogue(log, 50, "50-ada", "ada", "bram")
    turn(log, 50, "50-ada", 1, "ada", "ask")
    turn(log, 50, "50-ada", 2, "bram", "leave", say="Not now.")
    log.add(50, "dialogue_declined", actor="bram", target="ada", reason="Not now.")
    ended(log, 50, "50-ada", 2, "declined", [])
    lines = all_lines(log.days())
    assert len(lines) == 1
    assert "declined" in lines[0].text and "Bram" in lines[0].text


@pytest.mark.req("REQ-EXP-009")
def test_gifts_from_one_plan_are_one_line() -> None:
    """AC2: one plan's gifts fold into one line naming every receiver."""
    log = Log()
    receivers = ["bram", "cora", "dov", "elin", "fenn"]
    plan(
        log,
        0,
        "ada",
        "help others",
        "I am altruistic",
        [{"action": "give", "target": r, "item": "berries", "qty": 1} for r in receivers],
    )
    for i, r in enumerate(receivers):
        log.add(1 + i, "gift", dialogue=None, giver="ada", receiver=r, items={"berries": 1})
    plan(log, 100, "ada", "help Bram", "he is hungry", [])  # hours later: a new spree
    log.add(101, "gift", dialogue=None, giver="ada", receiver="bram", items={"berries": 2})
    gifts = of_kind(log.days(), "gift")
    assert len(gifts) == 2
    first = gifts[0]
    assert first.who == ("ada", *receivers)
    for r in receivers:
        assert NAMES[r] in first.text
    assert "1 berries" in first.text
    assert any("help others" in d and "I am altruistic" in d for d in first.details)
    assert gifts[1].who == ("ada", "bram")
    assert "2 berries" in gifts[1].text


@pytest.mark.req("REQ-EXP-009")
def test_repeated_failures_fold_into_one_line_per_villager_per_day() -> None:
    """AC2: a villager's failures for a day are one 'rough day' line, never one per event."""
    log = Log()
    log.add(0, "moved", actor="bram", to=[1, 1])
    for i in range(100):
        log.add(i, "intent_rejected", actor="elin", intent="give", reason="carry_limit")
    for i in range(4):
        log.add(
            10 + i,
            "plan_invalid",
            actor="elin",
            attempt=0,
            model="llama",
            error="gather needs a target",
        )
    log.add(15, "plan_invalid", actor="elin", attempt=0, model="llama", error="other error")
    days = log.days()
    trouble = of_kind(days, "trouble")
    assert len(trouble) == 1
    line = trouble[0]
    assert line.who == ("elin",)
    assert "Elin" in line.text
    assert "100" in line.text and "5" in line.text
    assert "gather needs a target" in line.text
    assert "other error" not in line.text  # only the most common error is quoted
    assert any("other error" in d for d in line.details)
    assert line.tick == 0
    assert not [x for x in trouble if "bram" in x.who]


@pytest.mark.req("REQ-EXP-009")
def test_failures_on_two_days_give_two_lines() -> None:
    """AC2: the rough-day line is per villager per day; failed plan steps count too."""
    log = Log()
    log.add(3, "move_failed", actor="dov", target=[1, 1], reason="no_path")
    log.add(
        150,
        "plan_step",
        actor="dov",
        index=0,
        action="go_home",
        target=None,
        item=None,
        status="failed",
        reason="no home",
    )
    log.add(
        151, "plan_step", actor="dov", index=1, action="eat", target=None, item=None, status="done"
    )
    days = log.days()
    assert [len(d.lines) for d in days] == [1, 1]
    assert "no path" in days[0].lines[0].text
    assert "no home" in days[1].lines[0].text


@pytest.mark.req("REQ-EXP-009")
def test_family_building_learning_promise_lines() -> None:
    """AC2: family, building, learning and promise events each become a line of their kind."""
    log = Log()
    log.add(1, "couple_formed", villagers=["ada", "bram"])
    log.add(2, "conceived", mother="ada", father="bram", due_tick=400)
    log.add(3, "born", child="v9", mother="ada", father="bram", sex="f")
    log.add(4, "died", villager="dov", cause="starvation", age_days=3)
    log.add(
        5,
        "site_placed",
        actor="cora",
        building="b1",
        kind="mill",
        origin=[2, 3],
        ownership={"kind": "communal", "owners": []},
    )
    log.add(6, "building_completed", building="b1", kind="mill", destroyed={"wood": 10})
    log.add(
        7,
        "lesson_started",
        teacher="cora",
        learner="elin",
        knowledge="fishing",
        done_tick=20,
        dialogue="7-cora",
    )
    log.add(20, "taught", teacher="cora", learner="elin", knowledge="fishing")
    log.add(
        8,
        "promise_made",
        id="p8-ada-0",
        promisor="ada",
        promisee="bram",
        give={"fish": 2},
        due_tick=100,
        dialogue="8-ada",
    )
    log.add(100, "promise_kept", id="p8-ada-0", promisor="ada", promisee="bram", give={"fish": 2})
    log.add(
        101,
        "promise_broken",
        id="p9",
        promisor="bram",
        promisee="ada",
        delivered={},
        owed={"wood": 1},
    )
    log.add(102, "promise_void", id="p10", reason="died:dov")
    lines = all_lines(log.days())
    kinds = [line.kind for line in lines]
    assert kinds.count("family") == 4
    assert kinds.count("building") == 2
    assert kinds.count("learning") == 2
    assert kinds.count("promise") == 4
    died = next(line for line in lines if "dov" in line.who and line.kind == "family")
    assert "starvation" in died.text and "Dov" in died.text
    conceived = next(line for line in lines if line.tick == 2)
    assert "day 3" in conceived.text  # due tick 400 is day index 2, shown 1-based
    finished = next(line for line in lines if line.tick == 6)
    assert "mill" in finished.text
    broken = next(line for line in lines if line.tick == 101)
    assert "broke" in broken.text and "Bram" in broken.text
    assert [line.tick for line in lines] == sorted(line.tick for line in lines)


@pytest.mark.req("REQ-EXP-009")
def test_critical_need_is_a_trouble_line_of_its_own() -> None:
    """AC2: a critical need is told as its own trouble line."""
    log = Log()
    log.add(9, "need_critical", actor="ada", need="hunger")
    lines = all_lines(log.days())
    assert [(x.kind, x.who) for x in lines] == [("trouble", ("ada",))]
    assert "hunger" in lines[0].text


@pytest.mark.req("REQ-EXP-009")
def test_reflection_is_a_mind_line() -> None:
    """AC2: a reflection is a mind line naming the new goals."""
    log = Log()
    log.add(
        140,
        "reflected",
        actor="ada",
        memories=2,
        opinion_updates=1,
        goals=["find a partner"],
        model="llama",
    )
    lines = all_lines(log.days())
    assert len(lines) == 1
    assert lines[0].kind == "mind" and "find a partner" in lines[0].text


@pytest.mark.req("REQ-EXP-009")
def test_first_plan_of_the_day_is_a_mind_line() -> None:
    """AC2: only a villager's first plan of each day is told, with its goal and reason."""
    log = Log()
    plan(log, 0, "ada", "gather berries", "I am hungry", [])
    plan(log, 30, "ada", "build a hut", "I need shelter", [])
    plan(log, 150, "ada", "find fish", "variety", [])
    minds = of_kind(log.days(), "mind")
    assert [m.tick for m in minds] == [0, 150]
    assert "gather berries" in minds[0].text
    assert any("I am hungry" in d for d in minds[0].details)


@pytest.mark.req("REQ-EXP-009")
def test_unknown_kinds_count_as_other_routine() -> None:
    """AC5: unknown event kinds are counted as 'other' routine, never told, never raise."""
    log = Log()
    log.add(1, "spaceship_landed", actor="ada")
    log.add(2, "spaceship_landed")
    log.add(3, "spaceship_landed", actor=None, weird=[1, 2])
    days = log.days()
    assert all_lines(days) == []
    assert "other" in days[0].routine["ada"]


@pytest.mark.req("REQ-EXP-009")
def test_missing_fields_never_raise() -> None:
    """AC5: events from older runs with missing fields still narrate."""
    log = Log()
    for kind in (
        "dialogue_started",
        "dialogue_turn",
        "dialogue_turn_invalid",
        "dialogue_ended",
        "trade_executed",
        "trade_failed",
        "gift",
        "gift_failed",
        "couple_formed",
        "conceived",
        "born",
        "died",
        "site_placed",
        "building_completed",
        "lesson_started",
        "taught",
        "promise_made",
        "promise_kept",
        "promise_broken",
        "promise_void",
        "reflected",
        "plan_made",
        "plan_step",
        "need_critical",
        "intent_rejected",
        "fell_asleep",
        "woke",
    ):
        log.add(1, kind)
    days = log.days()
    assert len(days) == 1


def test_empty_run_has_no_days() -> None:
    assert narrate([], CAL, name_of) == []


@pytest.mark.req("REQ-EXP-009")
def test_lines_are_in_time_order_and_days_are_complete() -> None:
    """AC2: every day from 0 to the last is present; lines within a day are in time order."""
    log = Log()
    log.add(300, "building_completed", building="b2", kind="hut", destroyed={})
    log.add(50, "building_completed", building="b1", kind="hut", destroyed={})
    log.add(10, "died", villager="dov", cause="age", age_days=60)
    days = narrate(sorted(log.events, key=lambda e: (e.tick, e.seq)), CAL, name_of)
    assert len(days) == 3
    assert [d.index for d in days] == [0, 1, 2]
    assert days[1].lines == ()
    assert [line.tick for line in days[0].lines] == [10, 50]
    assert all(line.day == 0 for line in days[0].lines)
    assert days[2].lines[0].day == 2


@pytest.mark.req("REQ-EXP-009")
def test_gifts_from_rapid_replans_fold_into_one_line() -> None:
    """AC2: a giver re-planning every few minutes still gets one gift line for the spree."""
    log = Log()
    give = [{"action": "give", "target": "fenn", "item": "berries", "qty": 2}]
    for i in range(12):
        plan(log, 10 + 2 * i, "ada", "court Hugo", f"reason {i}", give)
        if i == 5:  # a plan without a give step, just before a gift
            plan(log, 11 + 2 * i, "ada", "walk about", "restless", [{"action": "go_home"}])
        log.add(
            11 + 2 * i, "gift", dialogue=None, giver="ada", receiver="fenn", items={"berries": 2}
        )
    gifts = of_kind(log.days(), "gift")
    assert len(gifts) == 1
    assert "24 berries" in gifts[0].text and "Fenn" in gifts[0].text
    assert any("12 gifts" in d for d in gifts[0].details)
    assert any("reason 0" in d for d in gifts[0].details)
    assert any("reason 11" in d for d in gifts[0].details)
    assert not any("restless" in d for d in gifts[0].details)  # a plan without a give step


@pytest.mark.req("REQ-EXP-009")
def test_dialogue_without_a_valid_turn_reads_as_failed() -> None:
    """AC3: a talk whose every turn was invalid did not happen as speech."""
    log = Log()
    dialogue(log, 60, "60-bram", "bram", "ada")
    log.add(
        60,
        "dialogue_turn_invalid",
        dialogue="60-bram",
        speaker="bram",
        attempt=0,
        error="terms: berries is on both sides",
    )
    log.add(
        60,
        "dialogue_ended",
        dialogue="60-bram",
        turns=0,
        reason="leave",
        error="invalid output after 3 attempts: terms: berries is on both sides",
        outcomes=[],
    )
    line = all_lines(log.days())[0]
    assert "Bram" in line.text and "Ada" in line.text
    assert "talked" not in line.text
    assert "no valid" in line.text
    assert any("berries is on both sides" in d for d in line.details)


@pytest.mark.req("REQ-EXP-009")
def test_sentences_have_no_doubled_punctuation_or_bad_plurals() -> None:
    """AC2: goals ending in a full stop and single failures still read as plain sentences."""
    log = Log()
    log.add(
        140,
        "reflected",
        actor="ada",
        goals=["Find a partner.", "Eat."],
        memories=1,
        opinion_updates=0,
    )
    log.add(141, "mind_fallback", actor="ada", reason="the plan gave nothing to do")
    plan(log, 142, "bram", "Eat well.", "hungry", [])
    texts = [line.text for line in all_lines(log.days())]
    assert all(".." not in t and ".;" not in t for t in texts)
    assert any("1 fallback to the scripted mind" in t for t in texts)
