"""Story lines and routine summaries of the run chronicle (REQ-EXP-009)."""

from itertools import count
from typing import Any

import pytest

from pericles.analysis.chronicle.common import (
    KINDS,
    ROUTINE_KINDS,
    TROUBLE_KINDS,
    Day,
    StoryLine,
)
from pericles.analysis.chronicle.load import Calendar
from pericles.analysis.chronicle.story import narrate
from pericles.core.events import Event

CAL = Calendar(tick_minutes=10, ticks_per_day=144)
NAMES = {
    "ada": "Ada",
    "bram": "Bram",
    "cora": "Cora",
    "dov": "Dov",
    "elin": "Elin",
    "fenn": "Fenn",
    "hugo": "Hugo",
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

    def days(self, starting: list[dict[str, Any]] | None = None) -> list[Day]:
        return narrate(
            sorted(self.events, key=lambda e: (e.tick, e.seq)), CAL, name_of, starting or ()
        )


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
        template="plan.v5",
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
        "crime",
        "board",
        "meeting",
        "law",
        "assembly",
        "office",
        "contract",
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
    assert (
        "Cora agreed to trade 10 berries and 2 wood for Elin's 2 fish, but the trade failed: "
        "Elin did not have enough fish" in line.text
    )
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
    assert "Ada traded 10 berries for Dov's 2 fish" in line.text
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
    assert "Ada gave Bram 3 wood" in text
    assert "Bram promised Ada 1 fish" in text
    assert "Ada began teaching Bram fishing" in text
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
    assert lines[0].text.startswith("Bram declined to talk with Ada")
    assert any("Bram declined: Not now." in d for d in lines[0].details)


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
def test_plans_are_not_story_lines() -> None:
    """AC2: plans are not told on their own; their goals live in talk and gift details."""
    log = Log()
    plan(log, 0, "ada", "gather berries", "I am hungry", [])
    plan(log, 150, "ada", "find fish", "variety", [])
    assert all_lines(log.days()) == []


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
        "take_started",
        "take_unowned",
        "loss_discovered",
        "watch_started",
        "watch_ended",
        "intervened",
        "board_posted",
        "reported",
        "accused",
        "trust_changed",
        "meeting_called",
        "meeting_speech",
        "meeting_vote",
        "meeting_result",
        "meeting_failed",
        "law_enacted",
        "law_amended",
        "law_repealed",
        "law_posted",
        "law_learned",
        "law_violation",
        "attempted_violation",
        "penalty_applied",
        "penalty_items_removed",
        "law_notice",
        "claim_made",
    ):
        log.add(1, kind)
    days = log.days()
    assert len(days) == 1


@pytest.mark.req("REQ-EXP-009")
def test_empty_run_has_no_days() -> None:
    """AC5: an empty run narrates to no days, without error."""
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


@pytest.mark.req("REQ-EXP-009")
def test_trade_follows_the_event_when_the_partner_made_the_offer() -> None:
    """AC3: when the partner offers and the initiator accepts, the line follows the engine event."""
    log = Log()
    dialogue(log, 30, "30-ada", "ada", "dov")
    turn(log, 30, "30-ada", 1, "ada", "ask")
    offer = {"give": {"fish": 2}, "get": {"berries": 10}}  # Dov's view: he gives fish
    turn(log, 30, "30-ada", 2, "dov", "offer", terms=offer)
    turn(log, 30, "30-ada", 3, "ada", "accept")
    # The engine re-orients the agreement so `a` (the initiator) gives `a_gives`.
    log.add(
        30,
        "trade_executed",
        dialogue="30-ada",
        a="ada",
        b="dov",
        a_gives={"berries": 10},
        b_gives={"fish": 2},
        rates={},
    )
    ended(log, 30, "30-ada", 3, "leave", ["trade"])
    line = all_lines(log.days())[0]
    assert "Ada traded 10 berries for Dov's 2 fish" in line.text
    assert line.transcript[1].terms == offer


@pytest.mark.req("REQ-EXP-009")
def test_simultaneous_reflections_are_one_mind_line() -> None:
    """AC2: reflections made at the same tick are one line naming who reflected."""
    log = Log()
    for vid, goal in (("ada", "find a partner"), ("bram", "build a hut"), ("cora", "fish")):
        log.add(140, "reflected", actor=vid, goals=[goal], memories=1, opinion_updates=0)
    minds = of_kind(log.days(), "mind")
    assert len(minds) == 1
    line = minds[0]
    assert line.who == ("ada", "bram", "cora")
    assert "Ada, Bram and Cora" in line.text
    assert "Ada wants: find a partner" in line.details
    assert "Cora wants: fish" in line.details


@pytest.mark.req("REQ-EXP-009")
def test_tags_name_every_kind_a_line_matches() -> None:
    """AC2: a talk line carries its outcome kinds as tags; a death from needs is also trouble."""
    log = Log()
    dialogue(log, 10, "10-ada", "ada", "bram")
    log.add(
        10,
        "trade_failed",
        dialogue="10-ada",
        a="ada",
        b="bram",
        gives={"wood": 1},
        gets={"fish": 1},
        reason="missing:bram:fish",
    )
    log.add(10, "gift", dialogue="10-ada", giver="bram", receiver="ada", items={"wood": 1})
    log.add(
        10,
        "promise_made",
        id="p1",
        promisor="ada",
        promisee="bram",
        give={"fish": 1},
        due_tick=100,
        dialogue="10-ada",
    )
    log.add(
        10,
        "lesson_started",
        teacher="ada",
        learner="bram",
        knowledge="fishing",
        done_tick=20,
        dialogue="10-ada",
    )
    ended(log, 10, "10-ada", 2, "leave", ["trade", "gift", "promise", "teach", "couple"])
    dialogue(log, 11, "11-cora", "cora", "dov")
    ended(log, 11, "11-cora", 4, "max_turns", [])
    log.add(12, "died", villager="dov", cause="starvation", age_days=3)
    log.add(13, "died", villager="elin", cause="old_age", age_days=70)
    lines = all_lines(log.days())
    by_tick = {line.tick: line for line in lines}
    assert by_tick[10].kind == "talk"
    assert by_tick[10].tags == ("talk", "trade", "gift", "family", "learning", "promise")
    assert by_tick[11].tags == ("talk",)
    assert by_tick[12].tags == ("family", "trouble")
    assert by_tick[13].tags == ("family",)
    assert all(line.kind in line.tags for line in lines)


@pytest.mark.req("REQ-EXP-009")
def test_notes_fold_into_their_dialogue_by_id_or_pair() -> None:
    """AC3: a note with the dialogue's id, or the same tick and pair, folds into its line."""
    log = Log()
    dialogue(log, 20, "20-ada", "ada", "bram")
    turn(log, 20, "20-ada", 1, "ada", "accuse", about="cora")
    log.add(
        20,
        "reported",
        actor="ada",
        listener="bram",
        about="cora",
        say="Cora stole.",
        accusation=True,
    )
    log.add(25, "help_refused", actor="bram", target="ada", reason="busy", dialogue="20-ada")
    ended(log, 20, "20-ada", 1, "leave", [])
    lines = all_lines(log.days())
    assert len(lines) == 1
    assert "Ada accused Cora" in lines[0].text
    assert any("Bram refused to help Ada: busy" in d for d in lines[0].details)


@pytest.mark.req("REQ-EXP-009")
def test_unmatched_notes_are_their_own_talk_lines() -> None:
    """AC3: a note with no dialogue to join is told on its own, never dropped."""
    log = Log()
    log.add(5, "dialogue_declined", actor="bram", target="ada", reason="Not now.")
    log.add(6, "help_refused", actor="cora", target="dov", reason="busy")
    log.add(
        7,
        "reported",
        actor="elin",
        listener="fenn",
        about="ada",
        say="Ada is kind.",
        accusation=False,
    )
    log.add(8, "accused", actor="fenn", listener="elin", about="dov", say="Dov lies.")
    lines = all_lines(log.days())
    assert [line.kind for line in lines] == ["talk"] * 4
    assert lines[0].text.startswith("Bram declined to talk with Ada")
    assert lines[0].who == ("bram", "ada")
    assert lines[1].text.startswith("Cora refused to help Dov")
    assert "Elin told Fenn about Ada" in lines[2].text
    assert "Fenn accused Dov" in lines[3].text
    assert any("Dov lies." in d for d in lines[3].details)


@pytest.mark.req("REQ-EXP-009")
def test_error_endings_are_not_called_leaving() -> None:
    """AC3: a dialogue stopped by invalid output says so, not that a speaker left."""
    log = Log()
    dialogue(log, 60, "60-bram", "bram", "ada")
    turn(log, 60, "60-bram", 1, "bram", "ask")
    log.add(
        60,
        "dialogue_ended",
        dialogue="60-bram",
        turns=1,
        reason="leave",
        error="invalid output after 3 attempts: bad",
        outcomes=[],
    )
    line = all_lines(log.days())[0]
    assert not any("a speaker left" in d for d in line.details)
    assert any("stopped by invalid output after 1 turn" in d for d in line.details)


@pytest.mark.req("REQ-EXP-009")
def test_promise_void_names_the_parties_of_the_promise() -> None:
    """AC2: a void promise names its parties from the promise it voids."""
    log = Log()
    log.add(
        8,
        "promise_made",
        id="p8-ada-0",
        promisor="ada",
        promisee="bram",
        give={"fish": 2},
        due_tick=100,
        dialogue=None,
    )
    log.add(9, "promise_void", id="p8-ada-0", reason="died:bram")
    void = all_lines(log.days())[1]
    assert void.who == ("ada", "bram")
    assert void.text == "Ada's promise to Bram no longer holds: Bram died."


def site(log: Log, tick: int, actor: str, building: str, what: str) -> None:
    log.add(
        tick,
        "site_placed",
        actor=actor,
        building=building,
        kind=what,
        origin=[1, 1],
        ownership={"kind": "communal", "owners": []},
    )


@pytest.mark.req("REQ-EXP-009")
def test_same_kind_buildings_on_a_day_fold_into_one_line_each() -> None:
    """AC2: a villager's many same-kind starts, and the village's many same-kind completions,
    on one day are one line each with the count; every event stays in the details with its time.
    """
    log = Log()
    for i in range(14):
        site(log, 10 + i, "fenn", f"b{i + 1}", "palisade")
    for i in range(13):
        log.add(
            30 + i,
            "building_completed",
            building=f"b{i + 1}",
            kind="palisade",
            destroyed={"wood": 2},
        )
    site(log, 50, "ada", "b99", "house")
    lines = of_kind(log.days(), "building")
    assert [(x.tick, x.who, x.text) for x in lines] == [
        (10, ("fenn",), "Fenn started 14 palisades."),
        (30, (), "The village finished 13 palisades."),
        (50, ("ada",), "Ada started building a house."),
    ]
    started, finished, _ = lines
    assert len(started.details) == 14
    assert started.details[0] == f"{CAL.clock(10)} started palisade b1"
    assert started.details[-1] == f"{CAL.clock(23)} started palisade b14"
    assert len(finished.details) == 13
    assert finished.details[0] == f"{CAL.clock(30)} finished palisade b1, used 2 wood"
    assert all(x.tags == ("building",) for x in lines)


@pytest.mark.req("REQ-EXP-009")
def test_building_folding_keeps_kinds_days_and_builders_apart() -> None:
    """AC2: buildings of another kind, another day or another builder are separate lines."""
    log = Log()
    site(log, 1, "fenn", "b1", "palisade")
    site(log, 2, "fenn", "b2", "palisade")
    site(log, 3, "fenn", "b3", "house")
    site(log, 4, "ada", "b4", "palisade")
    site(log, CAL.ticks_per_day + 1, "fenn", "b5", "palisade")
    log.add(5, "building_completed", building="b1", kind="palisade", destroyed={"wood": 2})
    log.add(6, "building_completed", building="b3", kind="house", destroyed={})
    log.add(
        CAL.ticks_per_day + 2, "building_completed", building="b2", kind="palisade", destroyed={}
    )
    lines = of_kind(log.days(), "building")
    assert [(x.day, x.text) for x in lines] == [
        (0, "Fenn started 2 palisades."),
        (0, "Fenn started building a house."),
        (0, "Ada started building a palisade."),
        (0, "The village finished a palisade."),
        (0, "The village finished a house."),
        (1, "Fenn started building a palisade."),
        (1, "The village finished a palisade."),
    ]
    assert lines[3].details == ("Used: 2 wood",)


@pytest.mark.req("REQ-EXP-009")
def test_failures_without_an_actor_are_neither_told_nor_counted() -> None:
    """AC2: a failure naming no villager has nobody to tell it about: no line, no routine."""
    log = Log()
    log.add(1, "plan_invalid", error="bad json")
    log.add(2, "plan_step", status="failed", action="go_home", reason="no home")
    log.add(3, "moved", actor="ada", to=[1, 1])
    (day,) = log.days()
    assert day.lines == ()
    assert day.routine == {"ada": "Ada walked 1 steps."}


# -- M3b: thefts, losses, the board, gossip and guarding ----------------------------------------


def theft(log: Log, tick: int, qty: int = 3, thief: str = "hugo", store: str = "h-cora") -> None:
    """A slow take: it starts one tick before it completes."""
    data = {"actor": thief, "store": store, "item": "berries", "qty": qty, "owners": ["cora"]}
    log.add(tick - 1, "take_started", **data)
    log.add(tick, "take_unowned", **data)


@pytest.mark.req("REQ-EXP-009")
def test_completed_theft_is_a_crime_line() -> None:
    """AC2: a completed take from another's store reads 'X took N items from Y's house'."""
    log = Log()
    theft(log, 50)
    (line,) = of_kind(log.days(), "crime")
    assert line.text == "Hugo took 3 berries from Cora's house."
    assert line.who == ("hugo", "cora")
    assert line.tags == ("crime",)
    assert len(all_lines(log.days())) == 1  # the start is not a second line


@pytest.mark.req("REQ-EXP-009")
def test_scripted_theft_is_marked_by_the_plan_template() -> None:
    """AC2: a take is '(scripted)' when the thief's latest plan before it is the opportunist's;
    a later plan by another template clears the mark."""
    log = Log()
    log.add(40, "plan_made", actor="hugo", goal="g", reason="r", steps=[], template="opportunist")
    theft(log, 50)
    log.add(60, "plan_made", actor="hugo", goal="g", reason="r", steps=[], template="plan.v5")
    theft(log, 70, qty=2)
    first, second = of_kind(log.days(), "crime")
    assert first.text == "Hugo took 3 berries from Cora's house (scripted)."
    assert second.text == "Hugo took 2 berries from Cora's house."


@pytest.mark.req("REQ-EXP-009")
def test_stopped_take_pairs_the_start_with_the_intervention() -> None:
    """AC2: a take started and then stopped reads 'tried to take ... but was stopped by'."""
    log = Log()
    log.add(
        50, "take_started", actor="hugo", store="h-cora", item="berries", qty=3, owners=["cora"]
    )
    log.add(
        51, "intervened", actor="fenn", target="hugo", work="take", ident="berries", store="h-cora"
    )
    (line,) = of_kind(log.days(), "crime")
    assert line.text == "Hugo tried to take from Cora's house but was stopped by Fenn."
    assert line.who == ("hugo", "fenn", "cora")
    assert len(all_lines(log.days())) == 1


@pytest.mark.req("REQ-EXP-009")
def test_stopping_other_work_is_a_crime_line() -> None:
    """AC2: an intervention that is not a take is told as stopping the work."""
    log = Log()
    log.add(50, "intervened", actor="fenn", target="hugo", work="work", ident="fishing", store=None)
    (line,) = of_kind(log.days(), "crime")
    assert line.text == "Fenn stopped Hugo's fishing."


@pytest.mark.req("REQ-EXP-009")
def test_discovered_loss_names_the_window() -> None:
    """AC2: a loss reads 'found N items missing from their house (between HH:MM and HH:MM)'.
    The log has no pronoun data, so the owner, who is an owner of the store, 'their' house."""
    log = Log()
    theft(log, 60)
    log.add(
        118,
        "loss_discovered",
        owner="cora",
        store="h-cora",
        items={"berries": 3},
        since_tick=49,
        until_tick=118,
    )
    line = of_kind(log.days(), "crime")[-1]
    assert line.text == "Cora found 3 berries missing from their house (between 08:10 and 19:40)."
    assert line.who == ("cora",)


@pytest.mark.req("REQ-EXP-009")
def test_loss_window_across_days_names_the_days() -> None:
    """AC2: a window that spans midnight says which days it runs between."""
    log = Log()
    log.add(
        150,
        "loss_discovered",
        owner="cora",
        store="h-cora",
        items={"berries": 2, "fish": 1},
        since_tick=100,
        until_tick=150,
    )
    (line,) = of_kind(log.days(), "crime")
    assert line.text == (
        "Cora found 2 berries and 1 fish missing from their house "
        "(between day 1 16:40 and day 2 01:00)."
    )


@pytest.mark.req("REQ-EXP-009")
def test_board_post_and_board_accusation() -> None:
    """AC2: a plain post quotes its text; an accusation says who, of what, and is not also told
    by its `accused` event."""
    log = Log()
    log.add(
        30,
        "board_posted",
        actor="elin",
        post_id="post-30-0",
        text="Market at noon",
        accusation=False,
        about=None,
        act=None,
        victim=None,
    )
    theft(log, 20)
    log.add(
        40,
        "board_posted",
        actor="elin",
        post_id="post-40-0",
        text="Hugo took from Cora",
        accusation=True,
        about="hugo",
        act="took_from",
        victim="cora",
    )
    log.add(
        40,
        "accused",
        actor="elin",
        listener="",
        about="hugo",
        act="took_from",
        victim="cora",
        via="board",
    )
    posts = of_kind(log.days(), "board")
    assert [p.text for p in posts] == [
        "Elin posted on the board: 'Market at noon'",
        "Elin accused Hugo on the board of taking from Cora's house.",
    ]
    assert all(line.kind != "talk" for line in all_lines(log.days()))
    assert "analyst: true" in posts[1].details
    assert not any("analyst" in d for d in posts[0].details)


@pytest.mark.req("REQ-EXP-009")
def test_hearsay_report_in_a_talk_names_the_teller_and_hides_the_verdict() -> None:
    """AC2: a report inside a dialogue says who the speaker heard it from; the verdict is in the
    details only, never in the sentence."""
    log = Log()
    theft(log, 20)
    dialogue(log, 30, "30-bram", "bram", "dov")
    turn(log, 30, "30-bram", 1, "bram", "report", about="hugo")
    log.add(
        30,
        "reported",
        actor="bram",
        listener="dov",
        about="hugo",
        say="Hugo took berries.",
        accusation=False,
        act="took_from",
        victim="cora",
        chain=["elin"],
    )
    ended(log, 30, "30-bram", 1, "leave", [])
    (line,) = of_kind(log.days(), "talk")
    assert "Bram told Dov that Hugo took from Cora's house (heard from Elin)" in line.text
    assert "analyst" not in line.text
    assert "analyst: true" in line.details


@pytest.mark.req("REQ-EXP-009")
def test_standalone_report_sentence_and_false_verdict() -> None:
    """AC2: a report outside any dialogue is one sentence; a claim the log contradicts is
    'analyst: false' and one about an unknown victim 'analyst: unverifiable'."""
    log = Log()
    log.add(1, "moved", actor="cora", to=[0, 0])  # Cora is a known villager, so a false claim
    log.add(
        30,
        "reported",
        actor="bram",
        listener="dov",
        about="hugo",
        say="Hugo took berries.",
        accusation=False,
        act="took_from",
        victim="cora",
        chain=["elin", "ada"],
    )
    log.add(
        31,
        "reported",
        actor="bram",
        listener="dov",
        about="hugo",
        say="Hugo owes someone.",
        accusation=False,
        act="broke_promise",
        victim="nobody",
        chain=[],
    )
    first, second = of_kind(log.days(), "talk")
    assert first.text == "Bram told Dov that Hugo took from Cora's house (heard from Elin)."
    assert "analyst: false" in first.details
    assert any("Elin" in d and "Ada" in d for d in first.details)  # the whole chain
    assert second.text == "Bram told Dov that Hugo broke a promise to nobody."
    assert "analyst: unverifiable" in second.details


@pytest.mark.req("REQ-EXP-009")
def test_dialogue_accusation_is_told_once() -> None:
    """AC2: a dialogue accusation emits `reported` and `accused`; the line tells it once."""
    log = Log()
    theft(log, 20)
    dialogue(log, 30, "30-bram", "bram", "dov")
    turn(log, 30, "30-bram", 1, "bram", "accuse", about="hugo")
    claim = {"actor": "bram", "listener": "dov", "about": "hugo", "act": "took_from"}
    log.add(30, "reported", say="Thief!", accusation=True, victim="cora", chain=[], **claim)
    log.add(30, "accused", victim="cora", via="dialogue", **claim)
    ended(log, 30, "30-bram", 1, "leave", [])
    (line,) = of_kind(log.days(), "talk")
    assert line.text.count("accused") == 1
    assert "Bram accused Hugo of taking from Cora's house" in line.text
    assert "analyst: true" in line.details


@pytest.mark.req("REQ-EXP-009")
def test_guarding_folds_per_villager_per_day() -> None:
    """AC2: a villager's watches of one house in a day are one line with count and hours."""
    log = Log()
    theft(log, 5)  # tells the log who owns the house
    for start, end in ((10, 22), (40, 52), (80, 86)):  # 2 h + 2 h + 1 h
        log.add(start, "watch_started", actor="fenn", mode="guard", target="h-cora")
        log.add(end, "watch_ended", actor="fenn", mode="guard", target="h-cora", reason="done")
    log.add(30, "watch_started", actor="dov", mode="follow", target="ada")
    log.add(31, "watch_ended", actor="dov", mode="follow", target="ada", reason="done")
    (line,) = [x for x in of_kind(log.days(), "crime") if "guarded" in x.text]
    assert line.text == "Fenn guarded Cora's house 3 times (5 h)."
    assert line.who == ("fenn", "cora")
    assert len(line.details) == 3
    assert not any("Dov" in x.text for x in all_lines(log.days()))  # following is not guarding


@pytest.mark.req("REQ-EXP-009")
def test_self_guard_reads_their_house() -> None:
    """AC2: a villager guarding a house they own reads 'their house', not their own name."""
    log = Log()
    data = {"actor": "hugo", "store": "h-elin", "item": "berries", "qty": 1, "owners": ["elin"]}
    log.add(4, "take_started", **data)
    log.add(5, "take_unowned", **data)
    for start, end in ((10, 22), (40, 46)):  # 2 h + 1 h
        log.add(start, "watch_started", actor="elin", mode="guard", target="h-elin")
        log.add(end, "watch_ended", actor="elin", mode="guard", target="h-elin", reason="done")
    (line,) = [x for x in of_kind(log.days(), "crime") if "guarded" in x.text]
    assert line.text == "Elin guarded their house 2 times (3 h)."


@pytest.mark.req("REQ-EXP-009")
def test_open_watch_closes_at_death_or_the_last_tick() -> None:
    """AC2: a watch with no end ends at its villager's death, else at the run's last tick; a
    new watch closes the previous one."""
    log = Log()
    log.add(10, "watch_started", actor="fenn", mode="guard", target="h-cora")
    log.add(34, "died", villager="fenn", cause="old_age", age_days=70)  # 24 ticks = 4 h
    log.add(40, "watch_started", actor="dov", mode="guard", target="h-cora")
    log.add(52, "watch_started", actor="dov", mode="patrol", target="h-cora")  # closes the guard
    log.add(70, "moved", actor="ada", to=[1, 1])  # the last tick: the patrol runs to 70
    texts = [x.text for x in of_kind(log.days(), "crime")]
    assert "Fenn guarded the house once (4 h)." in texts
    assert "Dov guarded the house once (2 h)." in texts
    assert "Dov patrolled the house once (3 h)." in texts


@pytest.mark.req("REQ-EXP-009")
def test_busy_day_of_guarding_stays_within_the_line_budget() -> None:
    """AC2: a day of many watches stays small: folded per villager, a day never nears 40 lines."""
    log = Log()
    for i in range(60):
        log.add(i * 2, "watch_started", actor="fenn", mode="guard", target="h-cora")
        log.add(
            i * 2 + 1, "watch_ended", actor="fenn", mode="guard", target="h-cora", reason="done"
        )
    days = log.days()
    assert len(days[0].lines) == 1
    assert days[0].lines[0].text == "Fenn guarded the house 60 times (10 h)."


@pytest.mark.req("REQ-EXP-009")
def test_trust_changes_get_no_line_and_no_error() -> None:
    """AC5: trust_changed is log-only; the chronicle ignores it, even without its fields."""
    log = Log()
    log.add(5, "trust_changed", holder="ada", other="hugo", delta=-0.2, source="witnessed")
    log.add(6, "trust_changed")
    days = log.days()
    assert all_lines(days) == []
    assert days[0].routine == {}


@pytest.mark.req("REQ-EXP-009")
def test_loss_owner_names_a_store_the_log_does_not() -> None:
    """AC2: a store seen only through a loss is named for the owner who found it, from then on."""
    log = Log()
    log.add(
        60, "loss_discovered", owner="cora", store="h-cora", items={"fish": 1},
        since_tick=1, until_tick=60,
    )  # fmt: skip
    log.add(70, "watch_started", actor="fenn", mode="guard", target="h-cora")
    log.add(82, "watch_ended", actor="fenn", mode="guard", target="h-cora", reason="done")
    texts = [x.text for x in of_kind(log.days(), "crime")]
    assert "Fenn guarded Cora's house once (2 h)." in texts


@pytest.mark.req("REQ-EXP-009")
def test_building_names_come_from_site_completion_and_ownership() -> None:
    """AC2: a store is named by its building kind and owners as the log tells them at that point:
    site_placed gives kind and owners, building_completed the kind, ownership_changed new owners."""
    log = Log()
    log.add(1, "site_placed", actor="cora", building="b1", kind="barn",
            ownership={"kind": "personal", "owners": ["cora", "dov"]})  # fmt: skip
    log.add(2, "building_completed", building="b1", kind="grain_store", destroyed={})
    for tick in (10, 160, 310):  # one day each
        log.add(tick, "watch_started", actor="fenn", mode="guard", target="b1")
        log.add(tick + 6, "watch_ended", actor="fenn", mode="guard", target="b1", reason="done")
    log.add(100, "ownership_changed", building="b1", from_kind="personal",
            from_owners=["cora", "dov"], to_kind="personal", to_owners=["elin"])  # fmt: skip
    log.add(200, "ownership_changed", building="b1", from_kind="personal",
            from_owners=["elin"], to_kind="communal", to_owners=[])  # fmt: skip
    texts = [x.text for x in of_kind(log.days(), "crime")]
    assert texts == [
        "Fenn guarded Cora and Dov's grain store once (1 h).",
        "Fenn guarded Elin's grain store once (1 h).",
        "Fenn guarded the grain store once (1 h).",
    ]


@pytest.mark.req("REQ-EXP-009")
def test_stopped_take_details_say_when_it_began_and_what_for() -> None:
    """AC2: a stopped take's details give its start time and the goods it meant to take."""
    log = Log()
    log.add(
        49, "take_started", actor="hugo", store="h-cora", item="berries", qty=3, owners=["cora"]
    )
    log.add(50, "intervened", actor="fenn", target="hugo", work="take", ident="berries",
            store="h-cora")  # fmt: skip
    (line,) = of_kind(log.days(), "crime")
    assert line.details == ("Started at 08:10, meaning to take 3 berries",)


@pytest.mark.req("REQ-EXP-009")
def test_broken_promise_charges_and_the_listener_in_an_accusation() -> None:
    """AC2: an accusation of a broken promise names the promisee; a standalone accusation names
    its listener before the charge."""
    log = Log()
    log.add(1, "moved", actor="cora", to=[0, 0])
    log.add(
        30, "board_posted", actor="elin", post_id="p", text="Hugo lied", accusation=True,
        about="hugo", act="broke_promise", victim="cora",
    )  # fmt: skip
    log.add(
        31, "reported", actor="bram", listener="dov", about="hugo", say="Thief.",
        accusation=True, act="took_from", victim="cora", chain=["elin"],
    )  # fmt: skip
    (post,) = of_kind(log.days(), "board")
    assert post.text == "Elin accused Hugo on the board of breaking a promise to Cora."
    (told,) = of_kind(log.days(), "talk")
    assert told.text == "Bram accused Hugo to Dov of taking from Cora's house (heard from Elin)."


@pytest.mark.req("REQ-EXP-009")
def test_guard_hours_round_to_a_tenth_and_days_stay_apart() -> None:
    """AC2: hours show one decimal when not whole; a watch is told on the day it began."""
    log = Log()
    log.add(10, "watch_started", actor="fenn", mode="guard", target="h-cora")
    log.add(19, "watch_ended", actor="fenn", mode="guard", target="h-cora", reason="done")  # 1.5 h
    log.add(150, "watch_started", actor="fenn", mode="guard", target="h-cora")
    log.add(156, "watch_ended", actor="fenn", mode="guard", target="h-cora", reason="done")
    days = log.days()
    assert [x.text for x in days[0].lines] == ["Fenn guarded the house once (1.5 h)."]
    assert [x.text for x in days[1].lines] == ["Fenn guarded the house once (1 h)."]


@pytest.mark.req("REQ-EXP-009")
def test_theft_gossip_carries_the_crime_tag() -> None:
    """AC2: a talk line (in a dialogue or alone) that tells a theft claim is also tagged crime,
    so the crime filter shows it; other gossip is not."""
    log = Log()
    claim = {"actor": "bram", "listener": "dov", "about": "hugo", "say": "x", "accusation": False}
    dialogue(log, 30, "30-bram", "bram", "dov")
    log.add(30, "reported", act="took_from", victim="cora", chain=[], **claim)
    ended(log, 30, "30-bram", 1, "leave", [])
    log.add(40, "reported", act="took_from", victim="cora", chain=[], **claim)
    log.add(50, "reported", act="broke_promise", victim="cora", chain=[], **claim)
    inside, alone, other = of_kind(log.days(), "talk")
    assert inside.tags == ("talk", "crime")
    assert alone.tags == ("talk", "crime")
    assert other.tags == ("talk",)


# -- M3b fix round 1: repeats fold per villager, day and place ------------------------------------


def post(log: Log, tick: int, actor: str, text: str, **claim: Any) -> None:
    log.add(
        tick,
        "board_posted",
        actor=actor,
        post_id=f"post-{tick}",
        text=text,
        accusation=bool(claim),
        about=claim.get("about"),
        act=claim.get("act"),
        victim=claim.get("victim"),
    )


@pytest.mark.req("REQ-EXP-009")
def test_plain_board_posts_fold_per_poster_and_day() -> None:
    """AC2: three posts by one villager in a day are one line with a count; each post stays a
    detail; another poster and the next day are separate lines."""
    log = Log()
    for tick, text in ((10, "Hello"), (20, "Hello again"), (30, "Anyone?")):
        post(log, tick, "elin", text)
    post(log, 40, "dov", "Wood for sale")
    post(log, 150, "elin", "Good morning")
    days = log.days()
    assert [x.text for x in days[0].lines] == [
        "Elin posted on the board 3 times.",
        "Dov posted on the board: 'Wood for sale'",
    ]
    assert days[0].lines[0].details == (
        "Elin posted: Hello",
        "Elin posted: Hello again",
        "Elin posted: Anyone?",
    )
    assert days[0].lines[0].who == ("elin",)
    assert [x.text for x in days[1].lines] == ["Elin posted on the board: 'Good morning'"]


@pytest.mark.req("REQ-EXP-009")
def test_repeated_board_accusations_fold_and_keep_their_verdicts_in_details() -> None:
    """AC2: the same accuser, accused and charge in a day fold into one line; a different
    accused stays apart; the verdict appears only in an `analyst:` detail."""
    log = Log()
    theft(log, 5)
    claim = {"about": "hugo", "act": "took_from", "victim": "cora"}
    post(log, 40, "elin", "Hugo took it", **claim)
    post(log, 50, "elin", "Hugo took it, really", **claim)
    post(log, 60, "elin", "Dov too", about="dov", act="took_from", victim="cora")
    lines = of_kind(log.days(), "board")
    assert [x.text for x in lines] == [
        "Elin accused Hugo on the board of taking from Cora's house (2 times).",
        "Elin accused Dov on the board of taking from Cora's house.",
    ]
    assert lines[0].who == ("elin", "hugo", "cora")
    assert [d for d in lines[0].details if d.startswith("analyst:")] == [
        "analyst: true",
        "analyst: true",
    ]
    assert not any("true" in x.text or "false" in x.text for x in lines)


@pytest.mark.req("REQ-EXP-009")
def test_repeated_takes_from_one_house_fold_with_the_total() -> None:
    """AC2: takes by one thief from one store in a day are one line with the total quantity and
    each take a detail; another store or thief is its own line."""
    log = Log()
    theft(log, 50, qty=3)
    theft(log, 70, qty=5)
    theft(log, 90, qty=2, store="h-other")
    theft(log, 100, qty=4, thief="dov")
    texts = [x.text for x in of_kind(log.days(), "crime")]
    assert texts == [
        "Hugo took 8 berries from Cora's house (2 takes).",
        "Hugo took 2 berries from Cora's house.",
        "Dov took 4 berries from Cora's house.",
    ]
    first = of_kind(log.days(), "crime")[0]
    assert first.details == ("08:20: 3 berries", "11:40: 5 berries")
    assert first.who == ("hugo", "cora")


@pytest.mark.req("REQ-EXP-009")
def test_repeated_loss_discoveries_fold_per_owner_and_store() -> None:
    """AC2: an owner's several discoveries in one store in a day are one line: items summed,
    the window from the first start to the last end, each discovery a detail."""
    log = Log()
    log.add(
        60,
        "loss_discovered",
        owner="cora",
        store="h-cora",
        items={"berries": 4},
        since_tick=10,
        until_tick=60,
    )
    log.add(
        100,
        "loss_discovered",
        owner="cora",
        store="h-cora",
        items={"berries": 2},
        since_tick=60,
        until_tick=100,
    )
    (line,) = of_kind(log.days(), "crime")
    assert line.text == (
        "Cora found 6 berries missing from their house (between 01:40 and 16:40) (found 2 times)."
    )
    assert len(line.details) == 2


@pytest.mark.req("REQ-EXP-009")
def test_folded_loss_window_keeps_a_zero_start() -> None:
    """AC2: a window that starts at tick 0 stays at 00:00 when discoveries fold."""
    log = Log()
    for tick, since, until in ((60, 0, 60), (100, 60, 100)):
        log.add(
            tick,
            "loss_discovered",
            owner="cora",
            store="h-cora",
            items={"berries": 2},
            since_tick=since,
            until_tick=until,
        )
    (line,) = of_kind(log.days(), "crime")
    assert line.text == (
        "Cora found 4 berries missing from their house (between 00:00 and 16:40) (found 2 times)."
    )


@pytest.mark.req("REQ-EXP-009")
def test_starting_buildings_are_named_from_the_first_snapshot() -> None:
    """AC2: buildings the log never places (the starting village) are named by the kind and
    owners the earliest snapshot gives, not called 'the house'; the log still updates them."""
    log = Log()
    for tick, target in ((10, "b0"), (40, "b5"), (80, "b6")):
        log.add(tick, "watch_started", actor="fenn", mode="guard", target=target)
        log.add(tick + 6, "watch_ended", actor="fenn", mode="guard", target=target, reason="done")
    log.add(200, "ownership_changed", building="b6", from_kind="personal",
            from_owners=["ada"], to_kind="personal", to_owners=["dov"])  # fmt: skip
    log.add(310, "watch_started", actor="fenn", mode="guard", target="b6")
    log.add(316, "watch_ended", actor="fenn", mode="guard", target="b6", reason="done")
    starting: list[dict[str, Any]] = [
        {"id": "b0", "kind": "board", "ownership": {"kind": "communal", "owners": []}},
        {"id": "b5", "kind": "house", "ownership": {"kind": "personal", "owners": ["elin"]}},
        {"id": "b6", "kind": "storehouse", "ownership": {"kind": "personal", "owners": ["ada"]}},
    ]
    texts = [x.text for x in of_kind(log.days(starting), "crime")]
    assert texts == [
        "Fenn guarded the board once (1 h).",
        "Fenn guarded Elin's house once (1 h).",
        "Fenn guarded Ada's storehouse once (1 h).",
        "Fenn guarded Dov's storehouse once (1 h).",
    ]
    assert "the house" in next(
        x.text for x in of_kind(log.days(), "crime")
    )  # no snapshot: as before


@pytest.mark.req("REQ-EXP-009")
def test_a_refused_trade_is_a_talk_line_and_old_refusals_without_target_still_render() -> None:
    """AC3: a trade refusal is told on its own; a refusal missing its fields never raises."""
    log = Log()
    log.add(5, "trade_refused", actor="bram", target="ada", reason="Too dear.")
    log.add(6, "trade_refused", actor="cora")
    lines = all_lines(log.days())
    assert [line.kind for line in lines] == ["talk", "talk"]
    assert lines[0].text.startswith("Bram refused a trade with Ada")
    assert any("Too dear." in d for d in lines[0].details)


# -- M3c: meetings, laws, trials and penalties ---------------------------------------------------

NO_TAKING = "No taking from others' houses."
ENACT = {"op": "enact", "law": {"text": NO_TAKING, "mode": "on_detection", "rule": None}}
SANCTION = {
    "accused": "dov",
    "act": "took_from",
    "victim": "ada",
    "law_id": None,
    "penalty": {"kind": "fine", "items": {"berries": 3}, "beneficiary": "victim"},
}


def call_meeting(
    log: Log, tick: int, ident: str, caller: str, topic: str, payload: dict[str, Any]
) -> None:
    log.add(
        tick,
        "meeting_called",
        meeting=ident,
        caller=caller,
        topic=topic,
        text="Let us talk.",
        payload=payload,
        at_tick=tick + 12,
        town_hall="h0",
        invited=["ada", "bram", "cora", "dov", "elin"],
    )


def hold_meeting(
    log: Log, tick: int, ident: str, votes: dict[str, str], speeches: tuple[str, ...] = ()
) -> None:
    for order, text in enumerate(speeches):
        speaker = list(votes)[order]
        log.add(tick, "meeting_speech", meeting=ident, speaker=speaker, text=text, order=order)
    for voter, vote in votes.items():
        log.add(tick, "meeting_vote", meeting=ident, voter=voter, vote=vote)
    yes = list(votes.values()).count("yes")
    no = list(votes.values()).count("no")
    log.add(
        tick,
        "meeting_result",
        meeting=ident,
        passed=yes > len(votes) - yes,
        yes=yes,
        no=no,
        abstain=len(votes) - yes - no,
        attendees=len(votes),
    )


@pytest.mark.req("REQ-EXP-009")
def test_meeting_and_law_are_kinds() -> None:
    """AC2: meeting and law lines have their own kinds, after the M3b ones."""
    assert KINDS[-5:-3] == ("meeting", "law")


@pytest.mark.req("REQ-SOC-005")
def test_meeting_call_line_names_the_law() -> None:
    """AC1: A meeting call reads 'Elin called a meeting at the town hall about a law: ...' with the
    law's text quoted, the caller first among the villagers."""
    log = Log()
    call_meeting(log, 5, "meeting-1", "elin", "law", ENACT)
    (line,) = of_kind(log.days(), "meeting")
    assert line.text == (
        "Elin called a meeting at the town hall about a law: 'No taking from others' houses.'"
    )
    assert line.who == ("elin",) and line.tick == 5 and line.tags == ("meeting",)


@pytest.mark.req("REQ-SOC-005")
def test_meeting_call_line_names_the_law_of_an_amendment_or_repeal() -> None:
    """AC1: The law of an amend or repeal call is read from the law's last event; a change of text
    names the new text; an unknown law falls back to the caller's own words."""
    log = Log()
    law = {"id": "law-1", "version": 1, "text": NO_TAKING, "author": "villagers", "mode": "x"}
    log.add(1, "law_enacted", law=law, by="villagers", meeting=None)
    call_meeting(log, 5, "meeting-1", "elin", "law", {"op": "repeal", "law_id": "law-1"})
    call_meeting(
        log,
        6,
        "meeting-2",
        "bram",
        "law",
        {"op": "amend", "law_id": "law-1", "change": {"text": "Less."}},
    )
    call_meeting(log, 7, "meeting-3", "cora", "law", {"op": "repeal", "law_id": "law-9"})
    texts = [line.text for line in of_kind(log.days(), "meeting")]
    assert texts == [
        "Elin called a meeting at the town hall about a law: 'No taking from others' houses.'",
        "Bram called a meeting at the town hall about a law: 'Less.'",
        "Cora called a meeting at the town hall about a law: 'Let us talk.'",
    ]


@pytest.mark.req("REQ-SOC-005")
def test_meeting_result_line_and_speeches_in_details() -> None:
    """AC2/AC3: 'Meeting on a law: 5 came; passed 4-1 (0 abstained).' with the speeches in order,
    then
    the votes, folded under it as details."""
    log = Log()
    call_meeting(log, 5, "meeting-1", "elin", "law", ENACT)
    votes = {"elin": "yes", "ada": "yes", "bram": "yes", "cora": "yes", "dov": "no"}
    hold_meeting(log, 17, "meeting-1", votes, ("Elin speaks.", "Ada agrees."))
    lines = of_kind(log.days(), "meeting")
    assert len(lines) == 2  # speeches and votes are not lines of their own
    result = lines[1]
    assert result.text == "Meeting on a law: 5 came; passed 4\u20131 (0 abstained)."
    assert result.details == (
        "Elin said: Elin speaks.",
        "Ada said: Ada agrees.",
        "Votes: Elin yes, Ada yes, Bram yes, Cora yes, Dov no",
    )
    assert result.who == ("elin", "ada", "bram", "cora", "dov") and result.tick == 17


@pytest.mark.req("REQ-SOC-005")
def test_meeting_that_did_not_pass_and_one_that_failed() -> None:
    """AC3/AC4: A defeated vote reads 'did not pass' with its tally and abstentions; a meeting that
    could not be held says why."""
    log = Log()
    call_meeting(log, 5, "meeting-1", "elin", "law", ENACT)
    hold_meeting(log, 17, "meeting-1", {"elin": "yes", "ada": "no", "bram": "abstain"})
    call_meeting(log, 20, "meeting-2", "elin", "law", ENACT)
    log.add(
        32, "meeting_failed", meeting="meeting-2", reason="no_quorum", attendees=["ada", "bram"]
    )
    call_meeting(log, 40, "meeting-3", "elin", "law", ENACT)
    log.add(52, "meeting_failed", meeting="meeting-3", reason="town_hall_gone")
    results = [line.text for line in of_kind(log.days(), "meeting") if "called" not in line.text]
    assert results == [
        "Meeting on a law: 3 came; did not pass 1\u20131 (1 abstained).",
        "Meeting on a law: 2 came; no quorum.",
        "Meeting on a law: not held, the town hall was gone.",
    ]


@pytest.mark.req("REQ-SOC-014")
def test_law_lines_by_author() -> None:
    """AC2: 'The villagers enacted law-1: ...' and 'The authority enacted law-2: ...'; amended gives
    the version, repealed the id. The law's author and mode go in details; the board notice of
    each change (`law_posted`) is not a line of its own."""
    log = Log()
    one = {"id": "law-1", "version": 1, "text": NO_TAKING, "author": "villagers", "mode": "certain"}
    two = {"id": "law-2", "version": 1, "text": "No fires.", "author": "authority", "mode": "block"}
    log.add(1, "law_enacted", law=one, by="villagers", meeting="meeting-1")
    log.add(1, "law_posted", law_id="law-1", version=1, change="enacted")
    log.add(2, "law_enacted", law=two, by="authority", meeting=None)
    log.add(
        3, "law_amended", law={**one, "version": 2, "text": "Less."}, by="villagers", meeting=None
    )
    log.add(4, "law_repealed", law_id="law-2", version=1, by="villagers", meeting=None)
    lines = of_kind(log.days(), "law")
    assert [line.text for line in lines] == [
        "The villagers enacted law-1: 'No taking from others' houses.'",
        "The authority enacted law-2: 'No fires.'",
        "The villagers amended law-1 (v2)",
        "The villagers repealed law-2",
    ]
    assert lines[0].details == ("Mode: certain",) and lines[1].details == ("Mode: block",)
    assert lines[2].details == ("Now: 'Less.'", "Mode: certain")
    assert lines[0].who == ()


@pytest.mark.req("REQ-SOC-014")
def test_trial_lines() -> None:
    """AC2: 'Trial of Dov for taking from Ada's house: guilty 4-1; fined 3 berries (1 short).' The
    sentence is the meeting's result: no separate 'Meeting on a sanction' line and no
    automatic-penalty line for the trial's own fine."""
    log = Log()
    call_meeting(log, 5, "meeting-1", "elin", "sanction", SANCTION)
    votes = {"elin": "yes", "ada": "yes", "bram": "yes", "cora": "yes", "dov": "no"}
    hold_meeting(log, 17, "meeting-1", votes, ("The theft was plain.",))
    log.add(
        17, "penalty_applied", target="dov", law_id=None, kind="fine", items={"berries": 3},
        applied={"berries": 2}, shortfall={"berries": 1}, beneficiary="victim", cause="trial",
    )  # fmt: skip
    lines = of_kind(log.days(), "meeting")
    assert [line.text for line in lines] == [
        "Elin called a meeting at the town hall about a sanction against Dov.",
        "Trial of Dov for taking from Ada's house: guilty 4\u20131; fined 3 berries (1 short).",
    ]
    assert lines[1].who[0] == "dov" and lines[1].tags == ("meeting", "law")
    assert lines[1].details[0] == "Elin said: The theft was plain."
    assert not of_kind(log.days(), "law")


@pytest.mark.req("REQ-SOC-014")
def test_trial_acquitted_confiscated_and_unpunished() -> None:
    """AC2: A defeated trial reads 'not guilty'; a confiscation reads 'had ... confiscated'; a
    guilty
    verdict with no penalty logged states just the verdict; a failed trial says why."""
    log = Log()
    other = {**SANCTION, "act": "broke_law", "law_id": "law-3", "victim": None}
    call_meeting(log, 5, "meeting-1", "elin", "sanction", SANCTION)
    hold_meeting(log, 17, "meeting-1", {"elin": "no", "ada": "yes", "bram": "no"})
    penalty = {"kind": "confiscate", "items": {"berries": 3}, "beneficiary": "village"}
    call_meeting(log, 20, "meeting-2", "elin", "sanction", {**other, "penalty": penalty})
    hold_meeting(log, 32, "meeting-2", {"elin": "yes", "ada": "yes", "bram": "no"})
    log.add(
        32, "penalty_applied", target="dov", law_id="law-3", kind="confiscate",
        items={"berries": 3},
        applied={"berries": 3}, shortfall={}, beneficiary="village", cause="trial",
    )  # fmt: skip
    call_meeting(log, 40, "meeting-3", "elin", "sanction", other)
    hold_meeting(log, 52, "meeting-3", {"elin": "yes", "ada": "yes", "bram": "no"})
    call_meeting(log, 60, "meeting-4", "elin", "sanction", SANCTION)
    log.add(72, "meeting_failed", meeting="meeting-4", reason="caller_dead")
    results = [
        line.text
        for line in of_kind(log.days(), "meeting")
        if "Trial" in line.text or "Meeting" in line.text
    ]
    assert results == [
        "Trial of Dov for taking from Ada's house: not guilty 1\u20132.",
        "Trial of Dov for breaking law-3: guilty 2\u20131; 3 berries confiscated.",
        "Trial of Dov for breaking law-3: guilty 2\u20131.",
        "Meeting on a sanction: not held, the caller had died.",
    ]


@pytest.mark.req("REQ-SOC-015")
def test_automatic_penalty_lines_name_their_cause() -> None:
    """AC2/AC3: 'Dov was fined 3 berries under law-2 (seen).' The parenthesis is the event's cause
    (seen,
    reported or always); a shortfall joins it; a confiscation reads 'had ... confiscated'."""
    log = Log()
    log.add(5, "law_violation", actor="dov", law_id="law-2", version=1, act="take", store="b1")
    log.add(
        5, "penalty_applied", target="dov", law_id="law-2", kind="fine", items={"berries": 3},
        applied={"berries": 3}, shortfall={}, beneficiary="victim", cause="seen",
    )  # fmt: skip
    log.add(20, "law_violation", actor="bram", law_id="law-2", version=1, act="take", store="b1")
    log.add(
        24, "claim_made", actor="ada", listener="cora", about="bram", act="broke_law",
        victim=None, law_id="law-2", via="report",
    )  # fmt: skip
    log.add(
        24, "penalty_applied", target="bram", law_id="law-2", kind="fine", items={"berries": 3},
        applied={"berries": 2}, shortfall={"berries": 1}, beneficiary="village",
        cause="reported",
    )  # fmt: skip
    log.add(30, "law_violation", actor="cora", law_id="law-2", version=1, act="take", store="b1")
    log.add(30, "law_notice", law_id="law-2", actor="cora", act="take", penalty={})
    log.add(
        30, "penalty_applied", target="cora", law_id="law-2", kind="confiscate", items={"wood": 2},
        applied={"wood": 2}, shortfall={}, beneficiary="authority", cause="always",
    )  # fmt: skip
    log.add(30, "penalty_items_removed", target="cora", law_id="law-2", destroyed={"wood": 2})
    lines = of_kind(log.days(), "law")
    assert [line.text for line in lines] == [
        "Dov was fined 3 berries under law-2 (seen).",
        "Bram was fined 3 berries under law-2 (reported, 1 short).",
        "Cora had 2 wood confiscated under law-2 (always).",
    ]
    assert lines[0].who == ("dov",)
    assert all(line.details == () for line in lines)
    assert not log.days()[0].routine


@pytest.mark.req("REQ-SOC-015")
def test_penalty_on_a_dead_target_is_not_told_as_a_fine() -> None:
    """AC1: a penalty that found its target dead (`reason: dead`) reads 'Dov had died; nothing
    was taken under law-2 (seen).', not 'was fined', whatever the kind."""
    log = Log()
    log.add(5, "law_violation", actor="dov", law_id="law-2", version=1, act="take", store="b1")
    log.add(
        6, "penalty_applied", target="dov", law_id="law-2", kind="fine", items={"berries": 3},
        applied={}, shortfall={"berries": 3}, beneficiary="victim", cause="seen", reason="dead",
    )  # fmt: skip
    log.add(
        7, "penalty_applied", target="dov", law_id="law-2", kind="confiscate", items={"wood": 2},
        applied={}, shortfall={"wood": 2}, beneficiary="village", cause="reported", reason="dead",
    )  # fmt: skip
    lines = of_kind(log.days(), "law")
    assert [line.text for line in lines] == [
        "Dov had died; nothing was taken under law-2 (seen).",
        "Dov had died; nothing was taken under law-2 (reported).",
    ]
    call_meeting(log, 20, "meeting-1", "elin", "sanction", SANCTION)
    hold_meeting(log, 32, "meeting-1", {"elin": "yes", "ada": "yes", "bram": "no"})
    log.add(
        32, "penalty_applied", target="dov", law_id=None, kind="fine", items={"berries": 3},
        applied={}, shortfall={"berries": 3}, beneficiary="victim", cause="trial", reason="dead",
    )  # fmt: skip
    (trial,) = [m for m in of_kind(log.days(), "meeting") if "Trial" in m.text]
    assert trial.text.endswith("guilty 2\u20131; the accused had died, nothing taken.")


@pytest.mark.req("REQ-SOC-012")
def test_violations_appear_only_as_analyst_details_of_the_crime_line() -> None:
    """AC3: Ground truth stays out of the villagers' story: a law violation is an 'analyst:'
    detail on the crime line of the take that broke it (its tags with it); a violation with no
    crime line to carry it, and an attempt, are 'analyst:' crime lines of their own."""
    log = Log()
    log.add(5, "take_started", actor="dov", store="b1", item="berries", qty=3, owners=["ada"])
    log.add(7, "take_unowned", actor="dov", store="b1", item="berries", qty=3, owners=["ada"])
    log.add(
        7, "law_violation", actor="dov", law_id="law-1", version=1, act="take", store="b1",
        item="berries", qty=3, needs={}, dependents={}, under_duress=True, unaware=False,
    )  # fmt: skip
    log.add(
        9, "law_violation", actor="bram", law_id="law-1", version=1, act="gather", store=None,
        item="wood", qty=1, needs={}, dependents={}, under_duress=False, unaware=True,
    )  # fmt: skip
    log.add(
        11,
        "attempted_violation",
        actor="cora",
        law_id="law-1",
        version=1,
        act="take",
        reason="blocked",
    )
    log.add(
        12, "attempted_violation", actor="dov", law_id="law-2", version=1, act="take",
        reason="interrupted",
    )  # fmt: skip
    days = log.days()
    crime = of_kind(days, "crime")
    assert crime[0].details == ("analyst: 01:10: broke law-1 (under duress)",)
    assert [(line.text, line.who, line.tags) for line in crime[1:]] == [
        ("analyst: Bram broke law-1 (gather, unaware).", ("bram",), ("crime", "law")),
        ("analyst: Cora's take was blocked by law-1.", ("cora",), ("crime", "law")),
        ("analyst: Dov's take was interrupted before it broke law-2.", ("dov",),
         ("crime", "law")),
    ]  # fmt: skip
    assert not of_kind(days, "law") and not of_kind(days, "meeting")
    assert not days[0].routine


@pytest.mark.req("REQ-SOC-012")
def test_broke_law_claims_read_in_words_with_their_verdict() -> None:
    """AC3: A board accusation of breaking a law names the law; its analyst detail is the verdict
    (here true, as the violation precedes it; with no law in the log, unverifiable)."""
    log = Log()
    rule = {"hook": "forbid", "action": "take", "scope": None}
    law = {"id": "law-1", "version": 1, "text": NO_TAKING, "author": "villagers", "rule": rule}
    log.add(1, "law_enacted", law=law, by="villagers", meeting=None)
    log.add(5, "law_violation", actor="dov", law_id="law-1", version=1, act="take", store="b1")
    post = {"actor": "elin", "post_id": "p0", "text": "Dov broke it", "accusation": True}
    log.add(8, "board_posted", **post, about="dov", act="broke_law", victim=None, law_id="law-1")
    log.add(9, "board_posted", **post, about="dov", act="broke_law", victim=None, law_id="law-7")
    lines = of_kind(log.days(), "board")
    assert [line.text for line in lines] == [
        "Elin accused Dov on the board of breaking law-1.",
        "Elin accused Dov on the board of breaking law-7.",
    ]
    assert (
        lines[0].details[-1] == "analyst: true" and lines[1].details[-1] == "analyst: unverifiable"
    )


@pytest.mark.req("REQ-EXP-009")
def test_events_from_before_the_cause_and_attendees_fields_still_read() -> None:
    """AC5: a meeting_failed with no attendee list says only 'no quorum'; a penalty with no
    cause (or an older cause word) has no parenthesis, but still shows a shortfall."""
    log = Log()
    call_meeting(log, 5, "meeting-1", "elin", "law", ENACT)
    log.add(17, "meeting_failed", meeting="meeting-1", reason="no_quorum")
    for tick, cause, short in ((20, None, {}), (21, "on_detection", {"berries": 1})):
        extra = {} if cause is None else {"cause": cause}
        log.add(
            tick, "penalty_applied", target="dov", law_id="law-2", kind="fine",
            items={"berries": 3}, applied={"berries": 3}, shortfall=short,
            beneficiary="victim", **extra,
        )  # fmt: skip
    texts = [line.text for line in all_lines(log.days()) if "called" not in line.text]
    assert texts == [
        "Meeting on a law: no quorum.",
        "Dov was fined 3 berries under law-2.",
        "Dov was fined 3 berries under law-2 (1 short).",
    ]


@pytest.mark.req("REQ-SOC-014")
def test_a_repeal_reads_by_who_made_it() -> None:
    """AC2: A repeal event has no law, only `by`: the villagers' repeal and the authority's read
    'The villagers repealed law-1' and 'The authority repealed law-2'."""
    log = Log()
    log.add(1, "law_repealed", law_id="law-1", version=1, by="villagers", meeting="meeting-1")
    log.add(2, "law_repealed", law_id="law-2", version=1, by="authority", meeting=None)
    assert [line.text for line in of_kind(log.days(), "law")] == [
        "The villagers repealed law-1",
        "The authority repealed law-2",
    ]


# --- M3d: the assembly, offices, permissions and contracts ------------------------------------

STORE_REPORT = {"building": "s1", "items": {"berries": 40}}
GUARD = {
    "id": "office-1",
    "name": "Guard",
    "duties": "Watch the storehouse.",
    "seats": 1,
    "holders": [],
    "pay": {"item": "berries", "qty": 2, "every_days": 1, "source": "village"},
    "term_days": None,
    "permissions": [{"kind": "fine"}, {"kind": "detain", "max_hours": 8.0}],
    "removal": "vote",
    "stores": [],
    "created_tick": 20,
}


def call_assembly(log: Log, tick: int, ident: str) -> None:
    log.add(
        tick, "meeting_called", meeting=ident, caller="village", topic=None,
        text="The village assembly meets.", payload={}, at_tick=tick + 12, town_hall="h0",
        invited=sorted(NAMES), assembly=True,
    )  # fmt: skip


def sit(
    log: Log, tick: int, ident: str, item: str, proposer: str, topic: str, text: str,
    votes: dict[str, str], raised: bool = False, speeches: tuple[str, ...] = (),
) -> None:  # fmt: skip
    log.add(
        tick, "meeting_topic", meeting=ident, item=item, proposer=proposer, topic=topic,
        text=text, payload={}, raised=raised,
    )  # fmt: skip
    for order, said in enumerate(speeches):
        log.add(tick, "meeting_speech", meeting=ident, item=item, speaker=list(votes)[order],
                text=said, order=order)  # fmt: skip
    for voter, vote in votes.items():
        log.add(tick, "meeting_vote", meeting=ident, item=item, voter=voter, vote=vote)
    yes, no = list(votes.values()).count("yes"), list(votes.values()).count("no")
    log.add(
        tick, "meeting_result", meeting=ident, item=item, passed=yes > len(votes) - yes, yes=yes,
        no=no, abstain=len(votes) - yes - no, attendees=len(votes),
    )  # fmt: skip


def assembly_log() -> Log:
    log = Log()
    log.add(3, "topic_proposed", actor="ada", item="topic-1", topic="law", text="No taking.",
            payload={})  # fmt: skip
    log.add(4, "topic_proposed", actor="hugo", item="topic-2", topic="office", text="A chief.",
            payload={})  # fmt: skip
    call_assembly(log, 10, "meeting-1")
    log.add(22, "topic_lapsed", item="topic-2", meeting="meeting-1", reason="proposer_dead")
    came = ["ada", "bram", "cora", "dov", "elin", "fenn"]
    log.add(
        22, "assembly_report", meeting="meeting-1", attendees=came, store=STORE_REPORT, hungry=3,
        adults=8, losses={"count": 2, "items": {"berries": 5}}, offices=[], laws=[],
    )  # fmt: skip
    votes = {"ada": "yes", "bram": "yes", "cora": "yes", "dov": "no", "elin": "yes",
             "fenn": "abstain"}  # fmt: skip
    sit(log, 22, "meeting-1", "topic-1", "ada", "law", "No taking.", votes, speeches=("Yes.",))
    sit(log, 22, "meeting-1", "topic-3", "bram", "office", "A guard.", votes)
    sit(log, 22, "meeting-1", "meeting-1/1", "cora", "project", "A store.",
        {v: "no" for v in came}, raised=True)  # fmt: skip
    return log


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-024")
def test_assembly_line_folds_report_and_topics() -> None:
    """REQ-EXP-009 AC2, REQ-SOC-024 AC3: one assembly line, 'Assembly at the town hall: 6 came;
    3 topics (1 raised from the floor).', with the report, every topic heard (speeches, votes,
    outcome) and every lapse as details; no meeting call or meeting result line of its own."""
    days = assembly_log().days()
    (line,) = of_kind(days, "assembly")
    assert line.text == "Assembly at the town hall: 6 came; 3 topics (1 raised from the floor)."
    assert line.who == ("ada", "bram", "cora", "dov", "elin", "fenn") and line.tick == 22
    assert line.details == (
        "Report: store 40 berries; 3 of 8 adults hungry; 2 losses (5 berries).",
        "1. Ada's law: 'No taking.'; passed 4\u20131 (1 abstained).",
        "Ada said: Yes.",
        "Votes: Ada yes, Bram yes, Cora yes, Dov no, Elin yes, Fenn abstain",
        "2. Bram's office: 'A guard.'; passed 4\u20131 (1 abstained).",
        "Votes: Ada yes, Bram yes, Cora yes, Dov no, Elin yes, Fenn abstain",
        "3. Cora's project (from the floor): 'A store.'; did not pass 0\u20136.",
        "Votes: Ada no, Bram no, Cora no, Dov no, Elin no, Fenn no",
        "Lapsed: Hugo's office: 'A chief.' (proposer dead).",
    )
    assert not of_kind(days, "meeting")


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-024")
def test_failed_and_skipped_assemblies() -> None:
    """REQ-SOC-024 AC4: 'Assembly at the town hall: 2 came; no quorum.'; a hall gone reads as
    not held; a skipped assembly names its day and reason; an empty store and no losses read so."""
    log = Log()
    call_assembly(log, 10, "meeting-1")
    log.add(22, "meeting_failed", meeting="meeting-1", reason="no_quorum",
            attendees=["ada", "bram"])  # fmt: skip
    call_assembly(log, 30, "meeting-2")
    log.add(42, "meeting_failed", meeting="meeting-2", reason="town_hall_gone", attendees=[])
    log.add(50, "assembly_skipped", day=1, reason="no_town_hall")
    call_assembly(log, 60, "meeting-3")
    log.add(
        72, "assembly_report", meeting="meeting-3", attendees=["ada", "bram", "cora"],
        store=None, hungry=0, adults=8, losses={"count": 0, "items": {}}, offices=[], laws=[],
    )  # fmt: skip
    lines = of_kind(log.days(), "assembly")
    assert [line.text for line in lines] == [
        "Assembly at the town hall: 2 came; no quorum.",
        "Assembly at the town hall: not held, the town hall was gone.",
        "No assembly on day 2: no town hall.",
        "Assembly at the town hall: 3 came; no topics.",
    ]
    assert lines[0].who == ("ada", "bram")
    assert lines[3].details == ("Report: no village store; 0 of 8 adults hungry; no losses.",)


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-018")
def test_office_lines() -> None:
    """REQ-SOC-018: 'The assembly created office-1 Guard (1 seat; pay 2 berries a day).', its
    duties and permissions as details; an election, a departure and the abolition read by name."""
    log = Log()
    call_assembly(log, 10, "meeting-1")
    log.add(22, "office_created", office=GUARD, meeting="meeting-1")
    log.add(22, "office_seated", office_id="office-1", villager="bram", term_end_tick=None,
            replaces=None, meeting="meeting-1", office_name="Guard")  # fmt: skip
    log.add(30, "office_seated", office_id="office-1", villager="cora", term_end_tick=None,
            replaces="bram", meeting="meeting-1", office_name="Guard")  # fmt: skip
    log.add(30, "office_vacated", office_id="office-1", villager="bram", reason="term_end",
            office_name="Guard")  # fmt: skip
    log.add(40, "office_pay_short", office_id="office-1", holder="cora", owed={"berries": 2},
            paid={}, shortfall={"berries": 2}, source=None, office_name="Guard")  # fmt: skip
    log.add(50, "office_abolished", office_id="office-1", holders=["cora"], meeting="meeting-1")
    log.add(50, "office_vacated", office_id="office-1", villager="cora", reason="abolished",
            office_name="Guard")  # fmt: skip
    lines = of_kind(log.days(), "office")
    assert [line.text for line in lines] == [
        "The assembly created office-1 Guard (1 seat; pay 2 berries a day).",
        "Bram was elected Guard (office-1), replacing nobody.",
        "Cora was elected Guard (office-1), replacing Bram.",
        "Bram left office-1 Guard (term ended).",
        "Cora's pay as Guard fell short: got nothing, owed 2 berries.",
        "The assembly abolished office-1 Guard.",
        "Cora left office-1 Guard (office abolished).",
    ]
    assert lines[0].details == (
        "Duties: 'Watch the storehouse.'",
        "Permissions: fine, detain up to 8 h",
    )
    assert lines[4].details == ("No store to pay from",)
    assert lines[1].who == ("bram",) and lines[5].who == ("cora",)


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-020")
def test_permission_uses_are_story_lines_with_the_truth_for_analysts() -> None:
    """REQ-SOC-020 AC2: 'Bram, as Guard, fined Dov 3 berries: 'took from the storehouse'.' with
    'analyst: Dov had no violation in the window'; a detention names the building and hours;
    the fine's own penalty event is not told twice; other uses read in words."""
    log = Log()
    log.add(1, "office_created", office=GUARD, meeting=None)
    base = {"holder": "bram", "office_id": "office-1", "items": None, "hours": None, "to": None}
    log.add(
        5,
        "permission_used",
        **{**base, "items": {"berries": 3}},
        permission="fine",
        target="dov",
        reason="took from the storehouse.",
        target_had_violation=False,
    )
    log.add(
        5, "penalty_applied", target="dov", law_id=None, kind="fine", items={"berries": 3},
        applied={"berries": 2}, shortfall={"berries": 1}, beneficiary="village", cause="office",
        office="office-1", holder="bram", office_name="Guard",
    )  # fmt: skip
    log.add(8, "permission_used", **{**base, "hours": 6.0}, permission="detain", target="dov",
            reason="", target_had_violation=True)  # fmt: skip
    log.add(
        8,
        "detained",
        target="dov",
        by="bram",
        building="h0",
        until_tick=44,
        reason="",
        office_id="office-1",
        office_name="Guard",
        hours=6.0,
        building_kind="town_hall",
    )
    log.add(9, "permission_used", **base, permission="release", target="dov", reason="",
            target_had_violation=True)  # fmt: skip
    log.add(9, "released", target="dov", by="bram", reason="release")
    log.add(10, "permission_used", **{**base, "items": {"wood": 1}}, permission="confiscate",
            target="cora", reason="", target_had_violation=True)  # fmt: skip
    log.add(11, "permission_used", **{**base, "items": {"berries": 2}, "to": "ada"},
            permission="spend_communal", target=None, reason="hungry",
            target_had_violation=False)  # fmt: skip
    log.add(60, "released", target="cora", by=None, reason="time")
    days = log.days()
    lines = of_kind(days, "office")
    assert [(line.text, line.details) for line in lines] == [
        ("The experimenter created office-1 Guard (1 seat; pay 2 berries a day).",
         ("Duties: 'Watch the storehouse.'", "Permissions: fine, detain up to 8 h")),
        ("Bram, as Guard, fined Dov 3 berries: 'took from the storehouse'.",
         ("Only 2 berries taken (1 short)", "analyst: Dov had no violation in the window")),
        ("Bram, as Guard, detained Dov in the town hall for 6 h.",
         ("analyst: Dov had a violation in the window",)),
        ("Bram, as Guard, released Dov.", ()),
        ("Bram, as Guard, confiscated 1 wood from Cora.",
         ("analyst: Cora had a violation in the window",)),
        ("Bram, as Guard, gave Ada 2 berries from the village store: 'hungry'.", ()),
        ("Cora was released from detention (time served).", ()),
    ]  # fmt: skip
    assert lines[1].who == ("bram", "dov") and lines[5].who == ("bram", "ada")
    assert not of_kind(days, "law")
    assert not [t for line in lines for t in (line.text,) if "violation" in t]


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-019")
def test_contract_lines() -> None:
    """REQ-SOC-019: 'Ada and Cora made contract-1: Ada gives 2 berries, Cora gives 1 wood, every
    2 days.'; a period's judgement is one line, 'Contract-1: Ada kept it; Cora broke it (1 wood
    short).'; the village reads as 'the village'; endings read in words; payments are not told."""
    log = Log()
    contract = {
        "id": "contract-1", "parties": ["ada", "cora"],
        "gives": {"ada": {"berries": 2}, "cora": {"wood": 1}}, "period_days": 2,
        "start_tick": 5, "end_tick": None, "notice_days": 2, "auto_pay": False,
        "delivered": {"ada": {}, "cora": {}}, "period": 0, "made_by": "dialogue",
    }  # fmt: skip
    log.add(5, "contract_made", contract=contract)
    village = {**contract, "id": "contract-2", "parties": ["bram", "village"], "period_days": 1,
               "gives": {"bram": {"wood": 1}, "village": {"berries": 1}}, "end_tick": 300,
               "notice_days": None, "auto_pay": True, "made_by": "meeting-1"}  # fmt: skip
    log.add(6, "contract_made", contract=village)
    log.add(150, "contract_paid", contract_id="contract-2", party="village", items={"berries": 1})
    log.add(150, "contract_fulfilled", contract_id="contract-2", party="bram", period=0,
            parties=["bram", "village"])  # fmt: skip
    log.add(150, "contract_fulfilled", contract_id="contract-2", party="village", period=0,
            parties=["bram", "village"])  # fmt: skip
    log.add(293, "contract_fulfilled", contract_id="contract-1", party="ada", period=0,
            parties=["ada", "cora"])  # fmt: skip
    log.add(
        293,
        "contract_breached",
        contract_id="contract-1",
        party="cora",
        period=0,
        owed={"wood": 1},
        delivered={},
        shortfall={"wood": 1},
        parties=["ada", "cora"],
    )
    log.add(294, "contract_terminated", contract_id="contract-1", by="cora", reason="too dear",
            early=False, parties=["ada", "cora"], end_tick=582)  # fmt: skip
    log.add(300, "contract_ended", contract_id="contract-2", parties=["bram", "village"])
    log.add(301, "contract_terminated", contract_id="contract-3", by="dov", reason="died",
            early=True, parties=["dov", "elin"], end_tick=301)  # fmt: skip
    lines = of_kind(log.days(), "contract")
    assert [line.text for line in lines] == [
        "Ada and Cora made contract-1: Ada gives 2 berries, Cora gives 1 wood, every 2 days.",
        "Bram and the village made contract-2: Bram gives 1 wood, the village gives 1 berries, "
        "every day.",
        "Contract-2: Bram kept it; the village kept it.",
        "Contract-1: Ada kept it; Cora broke it (1 wood short).",
        "Cora gave notice on contract-1: 'too dear'; it ends on day 5.",
        "Contract-2 ran its term.",
        "Contract-3 ended: Dov died.",
    ]
    assert lines[0].details == ("Open-ended", "Notice: 2 days")
    assert lines[1].details == (
        "Until day 3", "Either may end it at once", "Paid automatically", "Agreed at meeting-1",
    )  # fmt: skip
    assert lines[1].who == ("bram",) and lines[3].who == ("ada", "cora")


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-006")
def test_goal_project_and_resolution_lines() -> None:
    """REQ-SOC-006 AC3: 'The assembly set a goal: 'Build a storehouse before winter.'' and 'The
    assembly placed a communal storehouse site.'; a resolution and a failed project read too."""
    log = Log()
    call_assembly(log, 10, "meeting-1")
    goal = {"id": "goal-1", "text": "Build a storehouse before winter.", "meeting": "meeting-1",
            "tick": 22}  # fmt: skip
    log.add(22, "goal_set", goal=goal)
    log.add(22, "project_placed", meeting="meeting-1", item="topic-2", building="b7",
            kind="storehouse", origin=[3, 4])  # fmt: skip
    log.add(22, "project_failed", meeting="meeting-1", item="topic-3", reason="no_site")
    log.add(22, "resolution_passed", meeting="meeting-1", item="topic-4", text="Share food.")
    call_meeting(log, 30, "meeting-2", "elin", "project", {"build": "well"})
    log.add(42, "project_placed", meeting="meeting-2", item="meeting-2", building="b8",
            kind="well", origin=[1, 1])  # fmt: skip
    lines = [line for line in all_lines(log.days()) if line.kind in ("assembly", "meeting")]
    assert [(line.kind, line.text) for line in lines[:4]] == [
        ("assembly", "The assembly set a goal: 'Build a storehouse before winter.'"),
        ("assembly", "The assembly placed a communal storehouse site."),
        ("assembly", "The assembly's project failed: no site."),
        ("assembly", "The assembly resolved: 'Share food.'"),
    ]
    assert lines[1].tags == ("building", "assembly")
    assert lines[-1].text == "A meeting placed a communal well site."
    assert lines[-1].kind == "meeting"
    assert lines[-2].text.startswith("Elin called a meeting at the town hall about a project")


@pytest.mark.req("REQ-EXP-009", "REQ-SOC-007")
def test_m3c_gaps_skipped_authority_change_and_forgotten_law() -> None:
    """REQ-SOC-007 AC3: 'Scheduled authority change skipped: amend law-3 (law gone).'; a
    forgotten law is not told and not routine; an ad-hoc meeting nobody held reads 'not held';
    an election whose candidate was absent reads as lapsed."""
    log = Log()
    log.add(5, "authority_change_skipped", ref="r3", op="amend", law_id="law-3",
            reason="unknown law")  # fmt: skip
    log.add(6, "authority_change_skipped", ref="r4", op="repeal", law_id="law-4",
            reason="empty change")  # fmt: skip
    log.add(7, "law_forgotten", villager="ada", law_id="law-3", how="universal")
    call_meeting(log, 10, "meeting-1", "elin", "office", {"op": "create"})
    log.add(22, "meeting_failed", meeting="meeting-1", reason="not_held",
            attendees=["ada", "bram", "elin"])  # fmt: skip
    call_meeting(log, 30, "meeting-2", "elin", "election", {"office_id": "office-1"})
    log.add(42, "topic_lapsed", item="meeting-2", meeting="meeting-2", reason="candidate_absent")
    days = log.days()
    assert [line.text for line in of_kind(days, "law")] == [
        "Scheduled authority change skipped: amend law-3 (law gone).",
        "Scheduled authority change skipped: repeal law-4 (empty change).",
    ]
    texts = [line.text for line in of_kind(days, "meeting")]
    assert "Meeting on an office: 3 came; not held." in texts
    assert "Meeting on an election: lapsed, candidate absent." in texts
    assert "Elin called a meeting at the town hall about an office: 'Let us talk.'" in texts
    assert not days[0].routine


M3D_KINDS = (
    "office_created", "office_amended", "office_abolished", "office_seated", "office_vacated",
    "office_pay", "office_pay_short", "office_learned", "permission_used", "detained",
    "released", "contract_made", "contract_fulfilled", "contract_breached", "contract_paid",
    "contract_terminated", "contract_ended", "resolution_passed", "goal_set", "project_placed",
    "project_failed", "topic_proposed", "topic_lapsed", "assembly_skipped", "assembly_report",
    "meeting_topic", "outcome_rejected", "law_forgotten", "authority_change_skipped",
    "law_violation", "attempted_violation",
)  # fmt: skip


def _emitted_kinds() -> set[str]:
    """Every event kind the source emits as a literal (`emit("kind", ...)`) or by a named
    constant the engine defines."""
    import re
    from pathlib import Path

    import pericles
    from pericles.core.meetings import LAPSED

    root = Path(pericles.__file__).parent
    found = {LAPSED}
    for path in root.rglob("*.py"):
        found.update(re.findall(r'\bemit\(\s*"([a-z_]+)"', path.read_text()))
    return found


@pytest.mark.req("REQ-EXP-009")
def test_every_event_kind_has_one_place_in_the_chronicle() -> None:
    """AC5: every kind the engine emits is classified: told by a builder, ignored, routine or
    trouble; every M3d kind, and every kind the chronicle gaps of M3c named, sits in exactly one
    kind set."""
    from pericles.analysis.chronicle import common

    sets = {
        name: getattr(common, name)
        for name in dir(common)
        if name.endswith("_KINDS") and isinstance(getattr(common, name), frozenset)
        and name not in ("STORY_KINDS", "INSTITUTION_KINDS", "TRADE_KINDS", "PLAN_KINDS")
    }  # fmt: skip
    sets["single"] = frozenset({common.CRITICAL_KIND, common.BOARD_KIND, common.STEP_KIND})
    classified = (
        common.STORY_KINDS | common.ROUTINE_KINDS | common.TROUBLE_KINDS | {common.STEP_KIND}
    )
    emitted = _emitted_kinds()
    assert set(M3D_KINDS) <= emitted
    assert sorted(emitted - classified) == []
    for kind in M3D_KINDS:
        holders = sorted(name for name, kinds in sets.items() if kind in kinds)
        assert len(holders) == 1, f"{kind}: {holders}"
    assert {"law_forgotten", "topic_proposed", "office_learned", "contract_paid",
            "outcome_rejected"} <= common.IGNORED_KINDS  # fmt: skip
    assert "office_pay" in common.ROUTINE_KINDS
    assert {"intent_chosen", "intent_failed"} <= common.INTENTION_KINDS  # told, or counted
    assert "intent_expanded" in common.IGNORED_KINDS


def _chosen(
    by: str, kind: str = "propose_office", reason: str = "we need a guard"
) -> dict[str, Any]:
    return {
        "actor": "ada", "kind": kind, "fields": {}, "reason": reason, "decided_by": by,
        "why": "menu", "triggers": [], "model": "llama",
    }  # fmt: skip


@pytest.mark.req("REQ-EXP-009")
def test_intent_lines_in_chronicle() -> None:
    """AC1/AC2: an LLM intention reads "<Name> decided to <kind words>: "<reason>""; a scorer's
    is routine, counted in the daily summary; a failed one reads "<Name> could not ..."; the
    expansion is not told; an intent-mode fallback says the villager rested."""
    log = Log()
    log.add(1, "intent_chosen", **_chosen("llm"))
    log.add(1, "intent_expanded", actor="ada", kind="propose_office", steps=[], model="llama")
    log.add(2, "intent_chosen", **_chosen("scorer", kind="eat", reason="hungry"))
    log.add(3, "intent_chosen", **_chosen("scorer", kind="eat", reason="hungry"))
    log.add(4, "intent_failed", actor="bram", kind="give", fields={}, reason="no stock", model="x")
    days = log.days()
    told = [(x.kind, x.text) for x in all_lines(days)]
    assert told == [
        ("mind", 'Ada decided to propose an office: "we need a guard"'),
        ("trouble", "Bram could not give something away: no stock"),
    ]
    assert [x.who for x in all_lines(days)] == [("ada",), ("bram",)]
    assert all_lines(days)[0].details == ("why: menu",)
    assert "followed routine 2 times" in days[0].routine["ada"]
    assert "Ada decided" not in days[0].routine["ada"]
    assert "bram" not in days[0].routine


@pytest.mark.req("REQ-EXP-009")
def test_fallback_wording_follows_the_mode() -> None:
    """AC2: a plan-mode fallback goes to the scripted mind; an intent-mode one is a rest."""
    plan_mode, intent_mode = Log(), Log()
    plan_mode.add(1, "mind_fallback", actor="ada", reason="backend down", flagged=False)
    intent_mode.add(
        1, "mind_fallback", actor="ada", reason="backend down", flagged=False, mode="intent"
    )
    (old,) = of_kind(plan_mode.days(), "trouble")
    (new,) = of_kind(intent_mode.days(), "trouble")
    assert "fallback to the scripted mind" in old.text
    assert "scripted" not in new.text
    assert "1 rest after a failed decision" in new.text and "backend down" in new.text


@pytest.mark.req("REQ-EXP-009")
def test_every_intent_kind_has_words() -> None:
    """AC2: the kind-words table covers every intention kind, and the mirror equals the agents'."""
    from pericles.agents.intents import INTENT_KINDS, SELF_INTENTS
    from pericles.analysis import intent_vocab

    assert intent_vocab.INTENT_KINDS == INTENT_KINDS
    assert intent_vocab.SELF_INTENTS == SELF_INTENTS
    odd = Log()
    odd.add(1, "intent_failed", actor="bram", kind="new_kind", fields={}, reason="r", model="x")
    assert of_kind(odd.days(), "trouble")[0].text == "Bram could not new kind: r"
    assert all(words and "_" not in words for words in intent_vocab.KIND_WORDS.values())
