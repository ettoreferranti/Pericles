"""The rendered run chronicle page (REQ-EXP-009), checked by parsing its HTML."""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser

import pytest

from pericles.analysis.chronicle.load import Calendar, RunRecord, Terrain
from pericles.analysis.chronicle.portray import Memory, Opinion, VillagerPage
from pericles.analysis.chronicle.render import Chronicle, render
from pericles.analysis.chronicle.story import KINDS, Day, StoryLine, Turn
from pericles.analysis.chronicle.trails import DayMap, Marker

VOID = frozenset({"meta", "input", "br", "hr", "img", "link", "use", "rect", "circle"})


@dataclass
class Node:
    tag: str
    attrs: dict[str, str]
    children: list[Node | str] = field(default_factory=list)

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def walk(self) -> list[Node]:
        found = [self]
        for child in self.children:
            if isinstance(child, Node):
                found += child.walk()
        return found

    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Node(tag, {k: v or "" for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        assert self.stack[-1].tag == tag, f"</{tag}> closes <{self.stack[-1].tag}>"
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def parse(page: str) -> list[Node]:
    tree = _Tree()
    tree.feed(page)
    tree.close()
    assert tree.stack == [tree.root], "unclosed elements"
    return tree.root.walk()


def tagged(nodes: list[Node], tag: str) -> list[Node]:
    return [n for n in nodes if n.tag == tag]


def with_class(nodes: list[Node], cls: str) -> list[Node]:
    return [n for n in nodes if cls in n.classes()]


def talk(day: int, tick: int, who: tuple[str, ...], *turns: Turn) -> StoryLine:
    return StoryLine(
        day, tick, "talk", who, "Ada and Bram talked.", ("Ended: turn limit",), tuple(turns)
    )


def page(vid: str, name: str, **kw: object) -> VillagerPage:
    base: dict[str, object] = {
        "id": vid,
        "name": name,
        "sex": "female",
        "traits": ("kind",),
        "model": "mistral-small3.2:24b",
        "partner": None,
        "fate": None,
        "needs": ((0, {"hunger": 10.0, "fatigue": 2.5}),),
        "goals": ((0, ("find food",)),),
        "opinions": ((0, (Opinion("bram", 0.2, "friendly"),)),),
        "memories": (Memory(5, "saw Bram", 3, "own"),),
        "lines": (),
    }
    base.update(kw)
    return VillagerPage(**base)  # type: ignore[arg-type]


def chronicle(
    days: tuple[Day, ...],
    pages: tuple[VillagerPage, ...] = (),
    names: dict[str, str] | None = None,
) -> Chronicle:
    terrain = Terrain(3, 2, ("grass", "grass", "water", "rock", "mystery", "mystery"))
    record = RunRecord(
        name="test-run",
        events=(),
        snapshots={},
        calendar=Calendar(10, 144),
        names=names or {"ada": "Ada", "bram": "Bram"},
        models={"llama": "mistral-small3.2:24b"},
        seed=1,
        terrain=terrain,
    )
    maps = tuple(
        DayMap(
            day=d.index,
            trails={"ada": ((0, 0), (2, 1))},
            ends={"ada": (2, 1)},
            buildings=(("hut", (1, 1)),),
            nodes=(("tree", (0, 1)),),
            markers=(Marker((2, 1), d.index * 144 + 5, "Ada and Bram talked."),),
        )
        for d in days
    )
    return Chronicle(record=record, days=days, maps=maps, pages=pages)


def simple_days(n: int) -> tuple[Day, ...]:
    return tuple(
        Day(
            i,
            (talk(i, i * 144 + 5, ("ada", "bram"), Turn("ada", "hi", "chat", None, None, None)),),
            {"ada": "Ada walked 3 steps."},
        )
        for i in range(n)
    )


@pytest.mark.req("REQ-EXP-009")
def test_page_is_self_contained() -> None:
    """REQ-EXP-009 AC1: one self-contained file: no external URL, one style and one script."""
    out = render(chronicle(simple_days(2), (page("ada", "Ada"),)))
    nodes = parse(out)
    assert out.startswith("<!doctype html>")
    assert len(tagged(nodes, "style")) == 1
    assert len(tagged(nodes, "script")) == 1
    for node in nodes:
        for attr in ("src", "href"):
            if attr in node.attrs:
                assert node.attrs[attr].startswith("#"), node.attrs
    assert "://" not in out


@pytest.mark.req("REQ-EXP-009")
def test_render_is_deterministic() -> None:
    """REQ-EXP-009 AC1: the same chronicle gives byte-identical HTML."""
    assert render(chronicle(simple_days(2))) == render(chronicle(simple_days(2)))


@pytest.mark.req("REQ-EXP-009")
def test_run_text_is_escaped_everywhere() -> None:
    """REQ-EXP-009 AC5: names, speech and goals from the run are escaped, never markup."""
    evil_say = '</details><script>alert(1)</script> & "x"'
    evil_goal = "<img src=x>"
    evil_name = "<b>Bo</b>"
    line = talk(0, 5, ("ada", "bo"), Turn("bo", evil_say, "chat", {"give": {"<i>": 1}}, None, None))
    days = (Day(0, (line,), {"bo": f"{evil_name} walked 1 steps."}),)
    pages = (page("bo", evil_name, goals=((0, (evil_goal,)),), lines=(line,)),)
    out = render(chronicle(days, pages, names={"ada": "Ada", "bo": evil_name}))
    nodes = parse(out)
    assert len(tagged(nodes, "script")) == 1
    assert not tagged(nodes, "img")
    assert not tagged(nodes, "b")
    assert not tagged(nodes, "i")
    text = nodes[0].text()
    assert evil_say in text
    assert evil_goal in text
    assert evil_name in text


@pytest.mark.req("REQ-EXP-009")
def test_attribute_values_are_escaped() -> None:
    """REQ-EXP-009 AC5: run text inside attributes (ids, tooltips) cannot break out."""
    days = (Day(0, (talk(0, 5, ('a"b', "bram")),), {}),)
    out = render(chronicle(days, names={'a"b': 'A"B', "bram": "Bram"}))
    lines = with_class(parse(out), "line")
    assert lines[0].attrs["data-who"] == 'a"b bram'


@pytest.mark.req("REQ-EXP-009")
def test_lines_carry_filter_data() -> None:
    """REQ-EXP-009 AC2: each line element carries its tags and villagers for the filter."""
    tagged_line = StoryLine(
        0, 7, "talk", ("ada", "bram"), "Ada gave Bram 1 berry.", (), tags=("gift",)
    )
    family = StoryLine(
        1, 150, "family", ("bram",), "Bram died of starvation.", (), tags=("trouble",)
    )
    days = (Day(0, (tagged_line,), {}), Day(1, (family,), {}))
    expected = [tagged_line, family]
    elements = with_class(parse(render(chronicle(days))), "line")
    assert len(elements) == len(expected)
    for element, line in zip(elements, expected, strict=True):
        kinds = element.attrs["data-kind"].split()
        assert set(kinds) <= set(KINDS)
        assert line.kind in kinds
        assert kinds == list(line.tags)
        assert element.attrs["data-who"].split() == list(line.who)


@pytest.mark.req("REQ-EXP-009")
def test_filter_bar_has_every_kind_and_villager() -> None:
    """REQ-EXP-009 AC2: a toggle per kind and a villager select listing every villager."""
    pages = (page("ada", "Ada"), page("bram", "Bram"))
    nodes = parse(render(chronicle(simple_days(1), pages)))
    toggles = [n.attrs["value"] for n in tagged(nodes, "input") if "value" in n.attrs]
    assert toggles == list(KINDS)
    options = [n.attrs["value"] for n in tagged(nodes, "option")]
    assert options == ["", "ada", "bram"]


@pytest.mark.req("REQ-EXP-009")
def test_days_are_numbered_from_one() -> None:
    """REQ-EXP-009 AC2: day index 0 is shown as Day 1; lines show their HH:MM time."""
    nodes = parse(render(chronicle(simple_days(2))))
    headings = [n.text() for n in tagged(nodes, "h2") if n.text().startswith("Day")]
    assert headings == ["Day 1", "Day 2"]
    times = [n.text() for n in tagged(nodes, "time")]
    assert "00:50" in times


@pytest.mark.req("REQ-EXP-009")
def test_terrain_is_drawn_once() -> None:
    """REQ-EXP-009 AC2: the terrain symbol is defined once and reused by each day's map."""
    nodes = parse(render(chronicle(simple_days(3))))
    symbols = [n for n in tagged(nodes, "symbol") if n.attrs.get("id") == "terrain"]
    assert len(symbols) == 1
    uses = [n for n in tagged(nodes, "use") if n.attrs.get("href") == "#terrain"]
    assert len(uses) == 3
    # runs of equal cells merge: rows "grass grass water" and "rock mystery mystery"
    assert len(tagged(symbols[0].walk(), "rect")) == 4


@pytest.mark.req("REQ-EXP-009")
def test_maps_draw_trails_markers_and_labels() -> None:
    """REQ-EXP-009 AC2: each map shows trails, story markers with tooltips and end labels."""
    nodes = parse(render(chronicle(simple_days(1))))
    assert len(tagged(nodes, "polyline")) == 1
    titles = [n.text() for n in tagged(nodes, "title")]
    assert any("Ada and Bram talked." in t for t in titles)
    labels = [n.text() for n in tagged(nodes, "text")]
    assert "Ada" in labels


@pytest.mark.req("REQ-EXP-009")
def test_invalid_turns_are_labelled_as_retries() -> None:
    """REQ-EXP-009 AC3: an invalid turn reads as a rejected retry, never as speech."""
    error = "about: you do not know 'fenn'"
    line = talk(
        0,
        5,
        ("ada", "bram"),
        Turn("ada", "", "", None, None, error),
        Turn("ada", "Hello Bram", "chat", {"give": {"berries": 2}}, None, None),
    )
    nodes = parse(render(chronicle((Day(0, (line,), {}),))))
    turns = with_class(nodes, "turn")
    assert len(turns) == 2
    invalid, valid = turns
    assert "invalid" in invalid.classes()
    assert f"retry, rejected: {error}" in invalid.text()
    assert "invalid" not in valid.classes()
    assert "Hello Bram" in valid.text()
    assert "2 berries" in valid.text()


@pytest.mark.req("REQ-EXP-009")
def test_villager_pages_show_needs_goals_opinions_memories() -> None:
    """REQ-EXP-009 AC4: each villager has a section with needs table, goals, opinions, memories."""
    line = talk(0, 5, ("ada", "bram"))
    pages = (page("ada", "Ada", lines=(line,), fate="died on day 2: starvation"),)
    nodes = parse(render(chronicle((Day(0, (line,), {}),), pages)))
    (section,) = [n for n in tagged(nodes, "article") if n.attrs.get("id") == "v-ada"]
    text = section.text()
    for expected in (
        "Ada",
        "hunger",
        "10",
        "find food",
        "Bram",
        "0.2",
        "saw Bram",
        "died on day 2: starvation",
        "Ada and Bram talked.",
    ):
        assert expected in text, expected
    assert tagged(section.walk(), "table")


@pytest.mark.req("REQ-EXP-009")
def test_empty_run_renders() -> None:
    """REQ-EXP-009 AC5: a run with no days, terrain or villagers still renders a page."""
    record = RunRecord(name="empty", events=(), snapshots={}, calendar=Calendar())
    nodes = parse(render(Chronicle(record=record, days=(), maps=(), pages=())))
    assert len(tagged(nodes, "script")) == 1
    assert not tagged(nodes, "symbol")
