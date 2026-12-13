"""The rendered run chronicle page (REQ-EXP-009), checked by parsing its HTML."""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser

import pytest

from pericles.analysis.chronicle.common import KINDS, Day, StoryLine, Turn
from pericles.analysis.chronicle.load import Calendar, RunRecord, Terrain
from pericles.analysis.chronicle.portray import Memory, Opinion, Verdicts, VillagerPage
from pericles.analysis.chronicle.render import CSS, SCRIPT, Chronicle, render
from pericles.analysis.chronicle.story import narrate
from pericles.analysis.chronicle.trails import DayMap, Marker
from pericles.core.events import Event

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
            markers=(
                Marker(
                    (2, 1), d.index * 144 + 5, "Ada and Bram talked.", ("ada", "bram"), ("talk",)
                ),
            ),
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
    (mark,) = with_class(nodes, "mark")
    assert mark.attrs["data-who"] == "ada bram"
    assert mark.attrs["data-kind"] == "talk"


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


def hostile(field: str) -> str:
    """A string that breaks out of text and attributes unless escaped, unique per field."""
    return f'"><script>x</script><img src=x onerror=1>\' onmouseover="y {field}'


@pytest.mark.req("REQ-EXP-009")
def test_every_run_field_is_escaped() -> None:
    """REQ-EXP-009 AC5: one hostile string in every run-supplied field never becomes markup."""
    h = hostile
    turns = (
        Turn("ada", h("say"), h("intent"), {h("termkey"): {h("item"): h("qty")}}, h("about"), None),
        Turn("ada", "", "", None, None, h("retry")),
    )
    line = StoryLine(0, 5, "talk", ("ada", "bram"), h("line"), (h("detail"),), turns,
                     (h("tag"),))  # fmt: skip
    days = (Day(0, (line,), {"ada": h("routine")}),)
    vpage = page(
        "ada",
        h("vname"),
        sex=h("sex"),
        traits=(h("trait"),),
        model=h("pagemodel"),
        partner=h("partner"),
        fate=h("fate"),
        needs=((0, {h("need"): 1.0}),),
        goals=((0, (h("goal"),)),),
        opinions=((0, (Opinion("bram", 0.5, h("note")),)),),
        memories=(Memory(5, h("memory"), 3, h("source")),),
        lines=(line,),
    )
    record = RunRecord(
        name=h("run"),
        events=(),
        snapshots={},
        calendar=Calendar(10, 144),
        names={"ada": h("vname"), "bram": "Bram"},
        models={"llama": h("model")},
        seed=1,
        terrain=Terrain(2, 1, ("grass", h("terrain"))),
    )
    day_map = DayMap(
        day=0,
        trails={"ada": ((0, 0), (1, 0))},
        ends={"ada": (1, 0)},
        buildings=((h("building"), (0, 0)),),
        nodes=((h("node"), (1, 0)),),
        markers=(Marker((1, 0), 5, h("marker"), ("ada",), ("talk",)),),
    )
    nodes = parse(render(Chronicle(record, days, (day_map,), (vpage,))))
    assert len(tagged(nodes, "script")) == 1
    assert not tagged(nodes, "img")
    assert not [n for n in nodes for a in n.attrs if a.startswith("on")]
    texts = [n.text() for n in nodes]
    values = [v for n in nodes for v in n.attrs.values()]
    shown = ("say", "intent", "termkey", "item", "qty", "about", "retry", "line", "detail",
             "routine", "vname", "sex", "trait", "pagemodel", "partner", "fate", "need",
             "goal", "note", "memory", "source", "run", "model", "building", "node",
             "marker")  # fmt: skip
    for name in shown:
        assert any(h(name) in t for t in texts), name
    assert h("run") in tagged(nodes, "title")[0].text()
    assert h("run") in tagged(nodes, "h1")[0].text()
    assert any(h("vname") == n.text() for n in tagged(nodes, "text"))
    (mark,) = with_class(nodes, "mark")
    assert h("marker") in mark.text()
    assert h("note") in values
    assert any(h("tag") in v for v in values)  # an extra tag lives only in data-kind


@pytest.mark.req("REQ-EXP-009")
def test_script_matches_the_markup() -> None:
    """REQ-EXP-009 AC2: the filter script's selectors exist in the page; pages stay unfiltered."""
    pages = (page("ada", "Ada"),)
    tree = _Tree()
    tree.feed(render(chronicle(simple_days(2), pages)))
    nodes = tree.root.walk()
    assert [n for n in tagged(nodes, "select") if n.attrs.get("id") == "who"]
    (bar,) = [n for n in tagged(nodes, "nav") if "filter" in n.classes()]
    boxes = [n for n in tagged(bar.walk(), "input") if n.attrs.get("type") == "checkbox"]
    assert [n.attrs["value"] for n in boxes] == list(KINDS)
    (days,) = [n for n in tagged(nodes, "div") if "days" in n.classes()]
    inside = days.walk()
    lines = with_class(nodes, "line")
    assert lines and all(any(x is line for x in inside) for line in lines)
    articles = tagged(nodes, "article")
    assert articles and not any(any(x is a for x in inside) for a in articles)
    for selector in ('getElementById("who")', ".filter input[type=checkbox]",
                     ".days [data-who]", "dataset.kind", "dataset.who"):  # fmt: skip
        assert selector in SCRIPT, selector


@pytest.mark.req("REQ-EXP-009")
def test_filter_applies_on_load() -> None:
    """REQ-EXP-009 AC2: restored control state is applied once the listeners are wired."""
    assert SCRIPT.rindex("apply();") > SCRIPT.rindex("addEventListener")


@pytest.mark.req("REQ-EXP-009")
def test_trust_rises_use_the_good_colour_token() -> None:
    """REQ-EXP-009 AC4: rising trust uses a themed colour token, defined for light and dark."""
    assert CSS.count("--good:") == 2
    assert ".up{color:var(--good)}" in CSS


@pytest.mark.req("REQ-EXP-009")
def test_villager_header_shows_the_life_stage() -> None:
    """REQ-EXP-009 AC4: the villager header lists the life stage beside the sex."""
    nodes = parse(render(chronicle(simple_days(1), (page("ada", "Ada", stage="child"),))))
    (facts,) = with_class(nodes, "facts")
    assert "female · child" in facts.text()


@pytest.mark.req("REQ-EXP-009")
def test_long_unbroken_text_wraps_inside_its_column() -> None:
    """REQ-EXP-009 AC2: a long token in a line, details, transcript, routine or villager page
    wraps instead of overflowing the story column."""
    rule = next(r for r in CSS.split("}") if "overflow-wrap:anywhere" in r)
    for selector in (".line", ".details", ".transcript", ".routine", ".villager"):
        assert selector in [s.strip() for s in rule.split("{")[0].split(",")], selector


@pytest.mark.req("REQ-EXP-009")
def test_villager_without_a_model_is_marked_as_scripted() -> None:
    """REQ-EXP-009 AC4: a villager with no model is shown as running the scripted mind, and one
    with no traits says so, instead of leaving the facts out."""
    pages = (page("ada", "Ada"), page("hugo", "Hugo", model=None, traits=()))
    nodes = parse(render(chronicle(simple_days(1), pages)))
    ada, hugo = (n.text() for n in with_class(nodes, "facts"))
    assert "mistral-small3.2:24b" in ada and "kind" in ada and "scripted" not in ada
    assert "scripted mind (no LLM)" in hugo and "no traits" in hugo


@pytest.mark.req("REQ-EXP-009")
def test_villager_select_marks_scripted_villagers() -> None:
    """REQ-EXP-009 AC2: the villager select tells scripted villagers apart from LLM ones."""
    pages = (page("ada", "Ada"), page("hugo", "Hugo", model=None))
    nodes = parse(render(chronicle(simple_days(1), pages)))
    labels = [n.text() for n in tagged(nodes, "option")]
    assert labels[1:] == ["Ada", "Hugo (scripted)"]


@pytest.mark.req("REQ-EXP-009")
def test_crime_and_board_kinds_filterable() -> None:
    """REQ-EXP-009 AC2: crime and board lines have their own toggles and carry their kind for
    the filter script."""
    assert "crime" in KINDS and "board" in KINDS
    lines = (
        StoryLine(0, 5, "crime", ("hugo", "cora"), "Hugo took 3 berries from Cora's house.", ()),
        StoryLine(0, 6, "board", ("elin",), "Elin posted on the board: 'Hi'", ()),
    )
    out = render(chronicle((Day(0, lines, {}),)))
    nodes = parse(out)
    toggles = [n.attrs["value"] for n in tagged(nodes, "input") if "value" in n.attrs]
    assert "crime" in toggles and "board" in toggles
    shown = with_class(nodes, "line")
    assert [n.attrs["data-kind"] for n in shown] == ["crime", "board"]
    assert "k-crime .tag" in CSS


@pytest.mark.req("REQ-EXP-009")
def test_villager_page_shows_theft_and_accusation_counts() -> None:
    """REQ-EXP-009 AC4: the page states times stolen from, losses discovered and accusations
    made and received with their verdict counts, labelled as the analyst's."""
    cora = page(
        "cora",
        "Cora",
        stolen_from=2,
        losses_discovered=1,
        accusations_made=Verdicts(1, 2, 3),
        accusations_received=Verdicts(0, 1, 0),
    )
    text = " ".join(
        n.text() for n in with_class(parse(render(chronicle(simple_days(1), (cora,)))), "tally")
    )
    assert "Stolen from: 2 times" in text
    assert "Losses discovered: 1" in text
    assert "Accusations made: 6 (analyst: 1 true, 2 false, 3 unverifiable)" in text
    assert "Accusations received: 1 (analyst: 0 true, 1 false, 0 unverifiable)" in text
    quiet = render(chronicle(simple_days(1), (page("ada", "Ada"),)))
    assert not with_class(parse(quiet), "tally")  # nothing happened: no section


@pytest.mark.req("REQ-EXP-009")
def test_meeting_and_law_kinds_filterable() -> None:
    """AC2: meeting and law lines have their own toggles and carry their kinds for the filter
    script; a trial line carries both."""
    assert KINDS[-5:-3] == ("meeting", "law")
    lines = (
        StoryLine(0, 5, "meeting", ("elin",), "Elin called a meeting at the town hall.", ()),
        StoryLine(0, 6, "law", (), "The villagers enacted law-1: 'No taking.'", ()),
        StoryLine(0, 7, "meeting", ("dov",), "Trial of Dov for taking.", (), tags=("law",)),
    )
    nodes = parse(render(chronicle((Day(0, lines, {}),))))
    toggles = [n.attrs["value"] for n in tagged(nodes, "input") if "value" in n.attrs]
    assert "meeting" in toggles and "law" in toggles
    shown = with_class(nodes, "line")
    assert [n.attrs["data-kind"] for n in shown] == ["meeting", "law", "meeting law"]
    assert [n.attrs["data-who"] for n in shown] == ["elin", "", "dov"]
    assert "k-meeting .tag" in CSS and "k-law .tag" in CSS


@pytest.mark.req("REQ-EXP-009")
def test_m3b_run_still_renders() -> None:
    """AC5: the events of an M3b run (thefts, reports, board posts) narrate to a page with no
    meeting or law line, byte for byte the same each time, and the page still lists the new
    kinds in its filter."""
    log = [
        Event(5, 0, "take_unowned", {"actor": "ada", "store": "b1", "item": "wood", "qty": 2,
                                     "owners": ["bram"]}),
        Event(9, 1, "board_posted", {"actor": "bram", "post_id": "p0", "text": "Ada took wood",
                                     "accusation": True, "about": "ada", "act": "took_from",
                                     "victim": "bram"}),
        Event(12, 2, "reported", {"actor": "bram", "listener": "ada", "about": "ada",
                                  "act": "took_from", "victim": "bram", "say": "x",
                                  "accusation": False, "chain": []}),
    ]  # fmt: skip
    names = {"ada": "Ada", "bram": "Bram"}
    days = tuple(narrate(log, Calendar(10, 144), lambda v: names.get(v, v)))
    page_text = render(chronicle(days))
    assert page_text == render(chronicle(days))
    nodes = parse(page_text)
    kinds = {k for n in with_class(nodes, "line") for k in n.attrs["data-kind"].split()}
    assert kinds >= {"crime", "board"} and not kinds & {"meeting", "law"}
    toggles = [n.attrs["value"] for n in tagged(nodes, "input") if "value" in n.attrs]
    assert toggles == list(KINDS)


@pytest.mark.req("REQ-EXP-009")
def test_new_kinds_filterable() -> None:
    """AC2: assembly, office and contract lines have their own toggles, after the M3c ones, and
    carry their kinds for the filter script; a project line carries the building kind too."""
    assert KINDS[-3:] == ("assembly", "office", "contract")
    lines = (
        StoryLine(0, 5, "assembly", ("ada", "bram"), "Assembly at the town hall: 2 came.", ()),
        StoryLine(0, 6, "office", ("bram", "dov"), "Bram, as Guard, fined Dov 3 berries.", ()),
        StoryLine(0, 7, "contract", ("ada",), "Ada and the village made contract-1.", ()),
        StoryLine(0, 8, "assembly", (), "The assembly placed a communal storehouse site.", (),
                  tags=("building",)),
    )  # fmt: skip
    nodes = parse(render(chronicle((Day(0, lines, {}),))))
    toggles = [n.attrs["value"] for n in tagged(nodes, "input") if "value" in n.attrs]
    assert toggles == list(KINDS)
    shown = with_class(nodes, "line")
    assert [n.attrs["data-kind"] for n in shown] == [
        "assembly",
        "office",
        "contract",
        "building assembly",
    ]
    assert "k-assembly .tag" in CSS and "k-office .tag" in CSS and "k-contract .tag" in CSS


@pytest.mark.req("REQ-EXP-009")
def test_m3c_run_still_renders() -> None:
    """AC5: the events of an M3c run (a meeting with votes but no `item`, a law, a penalty, a
    `meeting_called` without `assembly`) narrate to a page with no assembly, office or contract
    line, byte for byte the same each time."""
    log = [
        Event(5, 0, "meeting_called", {"meeting": "meeting-1", "caller": "ada", "topic": "law",
                                       "text": "Rule.", "payload": {"op": "enact", "law": {
                                           "text": "No taking."}}, "at_tick": 17,
                                       "town_hall": "h0", "invited": ["ada", "bram"]}),
        Event(17, 1, "meeting_vote", {"meeting": "meeting-1", "voter": "ada", "vote": "yes"}),
        Event(17, 2, "meeting_vote", {"meeting": "meeting-1", "voter": "bram", "vote": "yes"}),
        Event(17, 3, "meeting_result", {"meeting": "meeting-1", "passed": True, "yes": 2,
                                        "no": 0, "abstain": 0, "attendees": 2}),
        Event(17, 4, "law_enacted", {"law": {"id": "law-1", "version": 1, "text": "No taking.",
                                             "author": "villagers", "mode": "on_detection"},
                                     "by": "villagers", "meeting": "meeting-1"}),
        Event(30, 5, "penalty_applied", {"target": "bram", "law_id": "law-1", "kind": "fine",
                                         "items": {"berries": 1}, "applied": {"berries": 1},
                                         "shortfall": {}, "beneficiary": "victim",
                                         "cause": "seen"}),
    ]  # fmt: skip
    names = {"ada": "Ada", "bram": "Bram"}
    days = tuple(narrate(log, Calendar(10, 144), lambda v: names.get(v, v)))
    page_text = render(chronicle(days))
    assert page_text == render(chronicle(days))
    nodes = parse(page_text)
    kinds = {k for n in with_class(nodes, "line") for k in n.attrs["data-kind"].split()}
    assert kinds == {"meeting", "law"}
    texts = [n.text() for n in with_class(nodes, "text")]
    assert "Meeting on a law: 2 came; passed 2\u20130 (0 abstained)." in texts
