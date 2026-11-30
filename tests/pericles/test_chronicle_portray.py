"""Villager pages of the run chronicle (REQ-EXP-009)."""

from pathlib import Path
from typing import Any

import pytest
from chronicle_fixtures import make_run, villager_snapshot

from pericles.analysis.chronicle.load import RunRecord, load_run
from pericles.analysis.chronicle.portray import Memory, Opinion, VillagerPage, portray
from pericles.analysis.chronicle.story import Day, StoryLine

CONFIG = {
    "engine": {"tick_minutes": 10, "calendar": {"day_minutes": 1440}},
    "llm": {"models": {"llama": {"name": "mistral-small3.2:24b"}}},
}
TPD = 144


def record(tmp_path: Path, events: list[Any], snapshots: dict[int, Any]) -> RunRecord:
    return load_run(make_run(tmp_path, events, snapshots, config=CONFIG))


def person(vid: str, **extra: Any) -> dict[str, Any]:
    return {"id": vid, "name": vid.title(), "sex": "female", "traits": ["kind"], **extra}


def page_of(pages: list[VillagerPage], vid: str) -> VillagerPage:
    return next(p for p in pages if p.id == vid)


@pytest.mark.req("REQ-EXP-009")
def test_page_reads_needs_goals_opinions_per_day(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: needs, goals and opinions per day, from the daily snapshots."""
    day0 = villager_snapshot(
        0,
        [person("ada", needs={"hunger": 10.0, "fatigue": 1.0}, partner="bram")],
        social={
            "goals": {"ada": ["find food"]},
            "opinions": {"ada": {"bram": {"trust": 0.2, "note": "friendly"}}},
        },
    )
    day1 = villager_snapshot(
        TPD,
        [person("ada", needs={"hunger": 40.0, "fatigue": 5.0})],
        social={
            "goals": {"ada": ["build a hut", "rest"]},
            "opinions": {
                "ada": {
                    "bram": {"trust": 0.5, "note": "helped me"},
                    "cora": {"trust": -0.1, "note": ""},
                }
            },
        },
    )
    rec = record(tmp_path, [], {0: day0, TPD: day1})
    ada = page_of(portray(rec, []), "ada")
    assert ada.name == "Ada" and ada.sex == "female" and ada.traits == ("kind",)
    assert ada.partner == "bram"
    assert ada.needs == (
        (0, {"hunger": 10.0, "fatigue": 1.0}),
        (1, {"hunger": 40.0, "fatigue": 5.0}),
    )
    assert ada.goals == ((0, ("find food",)), (1, ("build a hut", "rest")))
    assert ada.opinions == (
        (0, (Opinion("bram", 0.2, "friendly"),)),
        (1, (Opinion("bram", 0.5, "helped me"), Opinion("cora", -0.1, ""))),
    )


@pytest.mark.req("REQ-EXP-009")
def test_memories_newest_first_from_the_last_snapshot(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: memories come from the last snapshot, newest first."""
    mem = [
        {"about": ["bram"], "importance": 3, "source": "witnessed", "text": "old", "tick": 5},
        {"about": [], "importance": 7, "source": "own", "text": "new", "tick": 90},
        {"about": [], "importance": 1, "source": "own", "text": "mid", "tick": 40},
    ]
    early = villager_snapshot(0, [person("ada")], social={"memories": {"ada": [mem[0]]}})
    late = villager_snapshot(TPD, [person("ada")], social={"memories": {"ada": mem}})
    ada = page_of(portray(record(tmp_path, [], {0: early, TPD: late}), []), "ada")
    assert ada.memories == (
        Memory(90, "new", 7, "own"),
        Memory(40, "mid", 1, "own"),
        Memory(5, "old", 3, "witnessed"),
    )


@pytest.mark.req("REQ-EXP-009")
def test_model_name_and_fate(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: the real model name, and the fate of a villager who died."""
    snap = villager_snapshot(0, [person("ada", model="llama"), person("bram", model="odd")])
    events = [(TPD + 3, "died", {"villager": "ada", "cause": "starvation", "age_days": 20})]
    pages = portray(record(tmp_path, events, {0: snap}), [])
    assert page_of(pages, "ada").model == "mistral-small3.2:24b"
    assert page_of(pages, "ada").fate == "died on day 2: starvation"
    assert page_of(pages, "bram").model == "odd"
    assert page_of(pages, "bram").fate is None


@pytest.mark.req("REQ-EXP-009")
def test_fate_falls_back_to_the_dead_list(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: a death missing from the events is read from `world.dead`."""
    snap = villager_snapshot(TPD * 2, [])
    snap["world"]["dead"] = [
        {"id": "ada", "name": "Ada", "sex": "female", "model": "llama",
         "cause": "cold", "died_tick": TPD + 1}
    ]  # fmt: skip
    ada = page_of(portray(record(tmp_path, [], {TPD * 2: snap}), []), "ada")
    assert ada.fate == "died on day 2: cold"
    assert ada.name == "Ada" and ada.model == "mistral-small3.2:24b"


@pytest.mark.req("REQ-EXP-009")
def test_page_lists_every_line_the_villager_is_in(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: every line with the villager in `who`, in any role."""
    snap = villager_snapshot(0, [person("ada"), person("bram"), person("cora")])
    gift = StoryLine(0, 5, "gift", ("ada", "bram"), "Ada gave Bram a berry.", ())
    other = StoryLine(0, 9, "talk", ("cora", "dov"), "Cora talked.", ())
    days = [Day(0, (gift, other), {})]
    pages = portray(record(tmp_path, [(5, "gift", {})], {0: snap}), days)
    assert page_of(pages, "bram").lines == (gift,)
    assert page_of(pages, "ada").lines == (gift,)
    assert page_of(pages, "cora").lines == (other,)
    assert "dov" in [p.id for p in pages]  # seen only as an actor
    assert [p.id for p in pages] == sorted(p.id for p in pages)


@pytest.mark.req("REQ-EXP-009")
def test_page_without_social_data(tmp_path: Path) -> None:
    """REQ-EXP-009 AC5: a snapshot without `agents.social` gives empty sections."""
    snap = {"world": {"villagers": [{"id": "ada"}]}}
    pages = portray(record(tmp_path, [], {0: snap}), [])
    ada = page_of(pages, "ada")
    assert ada.goals == () and ada.opinions == () and ada.memories == ()
    assert ada.name == "ada" and ada.traits == () and ada.model is None
    assert portray(record(tmp_path / "x", [], {}), []) == []


@pytest.mark.req("REQ-EXP-009")
def test_life_stage_from_the_latest_snapshot(tmp_path: Path) -> None:
    """REQ-EXP-009 AC4: the header's life stage is the latest snapshot's adult flag in words."""
    day0 = villager_snapshot(0, [person("ada", adult=False), person("bram", adult=True),
                                 person("cora")])  # fmt: skip
    day1 = villager_snapshot(TPD, [person("ada", adult=True), person("bram", adult=False)])
    pages = portray(record(tmp_path, [], {0: day0, TPD: day1}), [])
    assert page_of(pages, "ada").stage == "adult"
    assert page_of(pages, "bram").stage == "child"
    assert page_of(pages, "cora").stage is None  # not recorded: no stage is guessed
