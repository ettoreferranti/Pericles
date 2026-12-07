"""Claims, reports and hearsay: who told whom what, and through whom (M3b; REQ-SOC-012)."""

from collections.abc import Callable
from typing import Any

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.dialogue import CLAIM_ACTS, Talk, Turn, apply_turn, check_turn, turn_schema
from pericles.agents.memories import MemoryItem
from pericles.agents.plan import Catalog, Plan, Step, check_plan, plan_schema, step_payload
from pericles.agents.prompt import _memories
from pericles.agents.social import Social
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.context import Context
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.state import Deceased, Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
CALENDAR = default_config().calendar
ROWS = ("..............", "..............", "..............")
ACT = "took_from"


def people() -> list[Villager]:
    return [
        Villager("elin", "Elin", Coord(0, 0)),
        Villager("bram", "Bram", Coord(1, 0)),
        Villager("dov", "Dov", Coord(2, 0)),
        Villager("hugo", "Hugo", Coord(3, 0)),
        Villager("cora", "Cora", Coord(4, 0)),
    ]


@pytest.fixture
def world(make_world: MakeWorld) -> WorldState:
    state = make_world(ROWS, people())
    state.dead["old"] = Deceased("old", "Olaf", None, 0, 5, "age", (), None)
    return state


def view_with(registry: Registry, state: WorldState, social: Social | None = None) -> View:
    config = AgentConfig()
    ctx = Context.build(registry, default_config())
    index = NodeIndex(state.nodes.values(), config.index_cell)
    return View(ctx, state, config, index, {}, social=social)


def claim(
    about: str = "hugo", victim: str | None = "cora", intent: Any = "report", **kw: Any
) -> Turn:
    return Turn(say="it was so", intent=intent, about=about, act=ACT, victim=victim, **kw)


def tell(
    social: Social,
    view: View,
    speaker: str,
    listener: str,
    turn: Turn,
    config: AgentConfig | None = None,
) -> Event:
    """`speaker` tells `listener` the claim; the `reported` note reaches the listener's memories."""
    talk = Talk("t", speaker, listener)
    assert check_turn(talk, speaker, turn, view) is None
    apply_turn(talk, speaker, turn, view)
    (kind, data) = next(n for n in talk.notes if n[0] == "reported")
    event = Event(view.state.tick, 0, kind, data)
    social.observe(view.state, [event], config or AgentConfig(), calendar=CALENDAR)
    return event


def hearsay(social: Social, vid: str) -> list[MemoryItem]:
    return [m for m in social.memories.of(vid) if m.source == "hearsay"]


@pytest.mark.req("REQ-SOC-012")
def test_report_and_accuse_carry_a_claim(registry: Registry, world: WorldState) -> None:
    """AC1: a report or accusation names who (about), what (act) and to whom (victim); act is
    required, about may be the listener but not the speaker, victim may be anyone known."""
    view = view_with(registry, world)
    talk = Talk("t", "elin", "bram")
    for intent in ("report", "accuse"):
        assert check_turn(talk, "elin", claim(intent=intent), view) is None
        no_act = Turn(say="x", intent=intent, about="hugo", victim="cora")
        assert str(check_turn(talk, "elin", no_act, view)).startswith(f"act: {intent} needs act")
    assert check_turn(talk, "elin", claim(about="bram"), view) is None  # the listener
    problem = check_turn(talk, "elin", claim(about="elin"), view)
    assert problem is not None and problem.startswith("about:")
    for victim in ("elin", "bram", "old", None):  # speaker, listener, a dead villager, nobody
        assert check_turn(talk, "elin", claim(victim=victim), view) is None
    problem = check_turn(talk, "elin", claim(victim="zz"), view)
    assert problem is not None and problem.startswith("victim:")
    # an unknown act does not parse
    with pytest.raises(ValueError):
        Turn(say="x", intent="report", about="hugo", act="stole")
    assert CLAIM_ACTS == ("took_from", "broke_promise", "broke_law", "other")


@pytest.mark.req("REQ-SOC-012")
def test_turn_schema_limits_victim_like_about() -> None:
    """AC1: the turn schema offers only known ids for about and victim, and only the three acts."""
    schema = turn_schema(["wood"], ["hugo"], 10, victims=["cora", "elin"])
    props = schema["properties"]
    assert props["about"]["anyOf"][0] == {"enum": ["hugo"]}
    assert props["victim"]["anyOf"][0] == {"enum": ["cora", "elin"]}
    assert "took_from" in str(props["act"]) and "broke_promise" in str(props["act"])


@pytest.mark.req("REQ-SOC-012")
def test_listener_stores_hearsay(registry: Registry, world: WorldState) -> None:
    """AC2: after a report the listener holds a hearsay memory with the speaker as source,
    the claim, a chain of the speaker, and text naming the speaker; the speaker holds none."""
    social = Social()
    view = view_with(registry, world, social)
    event = tell(social, view, "elin", "bram", claim())
    assert event.data["act"] == ACT and event.data["victim"] == "cora"
    assert event.data["chain"] == []
    (item,) = hearsay(social, "bram")
    assert item.source == "hearsay" and item.about == ("hugo",)
    assert item.chain == ("elin",) and item.claim == (ACT, "cora")
    assert "Elin" in item.text and "Hugo" in item.text and "Cora" in item.text
    assert "it was so" in item.text
    assert hearsay(social, "elin") == []
    # an accusation is stored the same way; a claim about the listener and a dead victim too
    tell(social, view, "elin", "bram", claim(about="bram", victim="old", intent="accuse"))
    assert len(hearsay(social, "bram")) == 2


@pytest.mark.req("REQ-SOC-012")
def test_hearsay_passes_on_with_its_chain(registry: Registry, world: WorldState) -> None:
    """AC4: Elin tells Bram, Bram tells Dov; Dov's chain is (bram, elin) and the second
    `reported` event carries the speaker's chain, ["elin"]. A different claim starts afresh."""
    social = Social()
    view = view_with(registry, world, social)
    tell(social, view, "elin", "bram", claim())
    event = tell(social, view, "bram", "dov", claim())
    assert event.data["chain"] == ["elin"]
    (item,) = hearsay(social, "dov")
    assert item.chain == ("bram", "elin")
    # Bram saw nothing first-hand about Cora: that report has an empty chain
    other = tell(social, view, "bram", "dov", claim(about="cora", victim=None))
    assert other.data["chain"] == []


@pytest.mark.req("REQ-SOC-012")
def test_chain_is_capped_and_loops_kept(registry: Registry, world: WorldState) -> None:
    """AC4: a chain is cut to hearsay_chain_max; a chain that already holds the listener is
    kept as it is, with no dedupe and no crash."""
    assert AgentConfig().hearsay_chain_max == 4
    with pytest.raises(ValueError, match="hearsay_chain_max"):
        AgentConfig(hearsay_chain_max=0)
    config = AgentConfig(hearsay_chain_max=2)
    social = Social()
    view = view_with(registry, world, social)
    long = MemoryItem(0, "x", 5, ("hugo",), "hearsay", ("hugo", "cora", "old"), (ACT, "cora"))
    social.memories.add("bram", long, 50)
    tell(social, view, "bram", "dov", claim(), config)
    (item,) = hearsay(social, "dov")
    assert item.chain == ("bram", "hugo")
    # a loop: Dov tells Elin, whose chain already holds Elin
    social = Social()
    view = view_with(registry, world, social)
    looped = MemoryItem(0, "x", 5, ("hugo",), "hearsay", ("elin",), (ACT, "cora"))
    social.memories.add("dov", looped, 50)
    tell(social, view, "dov", "elin", claim())
    (item,) = hearsay(social, "elin")
    assert item.chain == ("dov", "elin")


@pytest.mark.req("REQ-SOC-012")
def test_memory_chain_and_claim_serialise_only_when_set() -> None:
    """AC2: old memories keep their exact dict; hearsay round-trips its chain and claim."""
    plain = MemoryItem(1, "t", 3, ("a",), "witnessed")
    assert set(plain.to_dict()) == {"tick", "text", "importance", "about", "source"}
    assert MemoryItem.from_dict(plain.to_dict()) == plain
    heard = MemoryItem(1, "t", 3, ("a",), "hearsay", ("b", "c"), (ACT, None))
    assert MemoryItem.from_dict(heard.to_dict()) == heard


@pytest.mark.req("REQ-SOC-012")
def test_prompt_marks_hearsay_with_its_chain(registry: Registry, world: WorldState) -> None:
    """AC2: a hearsay memory is shown as '(heard from Bram, who heard from Elin)'."""
    view = view_with(registry, world, Social())
    item = MemoryItem(0, "Bram told you something.", 5, ("hugo",), "hearsay", ("bram", "elin"))
    (line,) = _memories(view, [item]).lines
    assert line.endswith("(heard from Bram, who heard from Elin)")
    bare = MemoryItem(0, "Word is so.", 5, (), "hearsay")
    assert _memories(view, [bare]).lines[0].endswith("(heard)")


def board_world(make_world: MakeWorld) -> WorldState:
    people = [
        Villager("p", "Pia", Coord(2, 0)),
        Villager("r", "Rex", Coord(1, 1)),
        Villager("f", "Far", Coord(13, 2)),
        Villager("x", "Xan", Coord(3, 0)),
    ]
    state = make_world(ROWS, people)
    state.buildings["b0"] = Building(
        "b0", "board", Coord(0, 0), Ownership("communal"), complete=True
    )
    return state


def post_event(accusation: bool = True, post_id: str = "post-0-0") -> Event:
    data = {
        "actor": "p",
        "post_id": post_id,
        "text": "Xan emptied the store",
        "accusation": accusation,
        "about": "x" if accusation else None,
        "act": ACT if accusation else None,
        "victim": "r" if accusation else None,
    }
    return Event(0, 0, "board_posted", data)


@pytest.mark.req("REQ-SOC-012")
def test_accusation_post_becomes_hearsay_for_readers(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1, AC2: a reader who visits the square gets one hearsay memory per accusation post,
    with the poster as source; the poster and a plain post give none; it survives a snapshot."""
    state = board_world(make_world)
    ctx = Context.build(registry, default_config())
    config = AgentConfig()
    social = Social()
    social.observe(state, [post_event(), post_event(False, "post-0-1")], config, calendar=CALENDAR)
    state.tick = 1
    social.visit_square(state, ctx, config)
    assert hearsay(social, "p") == [] and hearsay(social, "f") == []
    (item,) = hearsay(social, "r")
    assert item.source == "hearsay" and item.about == ("x",) and item.chain == ("p",)
    assert item.claim == (ACT, "r") and "Pia" in item.text and "Xan" in item.text
    assert len(hearsay(social, "x")) == 1  # the accused reads about themselves
    # reading again, even from a restored snapshot, adds nothing
    state.tick = 2
    social.visit_square(state, ctx, config)
    restored = Social.from_dict(social.to_dict())
    restored.visit_square(state, ctx, config)
    assert len(hearsay(social, "r")) == 1 and len(hearsay(restored, "r")) == 1
    # a villager who arrives later reads it then, once
    state.villagers["f"].pos = Coord(2, 1)
    state.tick = 3
    restored.visit_square(state, ctx, config)
    restored.visit_square(state, ctx, config)
    assert len(hearsay(restored, "f")) == 1
    # an old snapshot without the record of readers loads
    old = social.to_dict()
    del old["read_posts"]
    assert Social.from_dict(old).read_posts == set()


@pytest.mark.req("REQ-SOC-012")
def test_accused_event_for_dialogue_and_board(registry: Registry, world: WorldState) -> None:
    """AC1: `accused` fires for an accusation by dialogue (via dialogue) and when a post is made
    (via board, no listener, once); a plain report or post fires none."""
    view = view_with(registry, world, Social())
    talk = Talk("t", "elin", "bram")
    apply_turn(talk, "elin", claim(intent="accuse"), view)
    apply_turn(talk, "bram", claim(intent="report"), view)
    accused = [d for k, d in talk.notes if k == "accused"]
    assert accused == [
        {
            "actor": "elin",
            "listener": "bram",
            "about": "hugo",
            "act": ACT,
            "victim": "cora",
            "via": "dialogue",
        }
    ]
    reported = [d for k, d in talk.notes if k == "reported"]
    assert [d["accusation"] for d in reported] == [True, False]

    social = Social()
    social.observe(
        world, [post_event(), post_event(False, "post-0-1")], AgentConfig(), calendar=CALENDAR
    )
    assert social.take_events() == [
        (
            "accused",
            {
                "actor": "p",
                "listener": None,
                "about": "x",
                "act": ACT,
                "victim": "r",
                "via": "board",
            },
        )
    ]
    assert social.take_events() == []


@pytest.mark.req("REQ-SOC-012")
def test_post_step_carries_claim_fields(registry: Registry) -> None:
    """AC1: a post step may carry accusation, about, act and victim, checked against the
    villagers and acts; old steps keep their payload; the schema limits the ids."""
    catalog = Catalog({"post": ()}, villagers=("cora", "hugo"), victims=("cora", "hugo", "me"))

    def check(**fields: Any) -> str | None:
        step = Step(action="post", text="Hugo took bread", **fields)
        return check_plan(Plan(goal="g", steps=(step,), reason="r"), catalog, 5)

    assert check(accusation=True, about="hugo", act=ACT, victim="me") is None
    assert check() is None
    assert "about" in str(check(accusation=True, act=ACT))
    assert "act" in str(check(accusation=True, about="hugo"))
    assert "about" in str(check(accusation=True, about="me", act=ACT))  # never oneself
    assert "victim" in str(check(accusation=True, about="hugo", act=ACT, victim="zz"))
    with pytest.raises(ValueError):
        Step(action="post", text="t", act="stole")
    assert step_payload(Step(action="post", text="t")) == {
        "action": "post",
        "target": None,
        "item": None,
        "qty": None,
        "text": "t",
    }
    assert step_payload(Step(action="gather", target="berries")) == {
        "action": "gather",
        "target": "berries",
        "item": None,
        "qty": None,
    }
    props = plan_schema(catalog, 10)["$defs"]["Step"]["properties"]
    assert props["about"]["anyOf"][0] == {"enum": ["cora", "hugo"]}
    assert props["victim"]["anyOf"][0] == {"enum": ["cora", "hugo", "me"]}


@pytest.mark.req("REQ-SOC-012")
def test_accusation_false_on_a_non_post_step_is_ignored() -> None:
    """AC1: models fill the accusation boolean on every step; false on a step other than post
    is the same as null, while true there is still invalid."""
    catalog = Catalog({"gather": ("berries",)}, villagers=("cora",), victims=("cora",))

    def check(**fields: Any) -> str | None:
        step = Step(action="gather", target="berries", **fields)
        return check_plan(Plan(goal="g", steps=(step,), reason="r"), catalog, 5)

    assert check(accusation=False) is None
    assert check(accusation=None) is None
    assert "accusation" in str(check(accusation=True))
    assert "about" in str(check(accusation=False, about="cora"))
