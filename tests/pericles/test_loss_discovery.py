"""Owners discover losses from their stores, never the thief (M3b; REQ-SOC-023)."""

from collections.abc import Callable, Sequence

import pytest

from pericles.agents.config import AgentConfig
from pericles.agents.plan import Plan, Step, catalog_for, check_plan
from pericles.agents.social import Social
from pericles.core.buildings import Building, Ownership
from pericles.core.content.registry import Registry
from pericles.core.engine import Engine
from pericles.core.events import Event
from pericles.core.geometry import Coord
from pericles.core.inspection import seed_views
from pericles.core.intents import Deposit, Inspect, Intent, Sleep, Take
from pericles.core.inventory import Inventory
from pericles.core.state import Villager, WorldState
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
ROWS = ("......", "......", "..~...")
MINUTES = 10  # EngineConfig.take_unowned_minutes, with one-minute ticks


def setup(
    make_world: MakeWorld, econ: Registry, extra: Sequence[Villager] = ()
) -> tuple[WorldState, Building]:
    """Cora (a, at 1,0) owns the hut at (2,0) and carries 8 berries and 1 wood. Hugo (b, at 4,0)
    stands beside it. Anyone in `extra` joins them."""
    cora = Villager("a", "Cora", Coord(1, 0))
    cora.inventory.add(econ, "berries", 8)
    cora.inventory.add(econ, "wood", 1)
    hugo = Villager("b", "Hugo", Coord(4, 0))
    state = make_world(ROWS, [cora, hugo, *extra])
    hut = Building("b0", "hut", Coord(2, 0), Ownership("personal", ("a",)), complete=True)
    state.buildings["b0"] = hut
    state.next_building = 1
    return state, hut


def run(engine: Engine, state: WorldState, intents: Sequence[Intent], ticks: int) -> list[Event]:
    events = list(engine.step(state, intents)[1])
    for _ in range(ticks - 1):
        events += engine.step(state, [])[1]
    return events


def losses(events: Sequence[Event]) -> list[dict[str, object]]:
    return [dict(e.data) for e in events if e.kind == "loss_discovered"]


def steal(engine: Engine, state: WorldState, thief: str, qty: int, item: str = "berries") -> None:
    run(engine, state, [Take(thief, "b0", item, qty)], MINUTES + 1)


@pytest.mark.req("REQ-SOC-023")
def test_owner_discovers_loss_on_use(econ: Registry, make_world: MakeWorld) -> None:
    """AC1, AC2: the owner depositing into her store finds what went missing since her last view."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    steal(engine, state, "b", 3)
    assert hut.storage.items == {"berries": 5}
    events = run(engine, state, [Deposit("a", "b0", "wood", 1)], 1)
    assert losses(events) == [
        {"owner": "a", "store": "b0", "items": {"berries": 3}, "since_tick": 0, "until_tick": 12}
    ]
    assert set(next(e for e in events if e.kind == "loss_discovered").data) == {
        "owner",
        "store",
        "items",
        "since_tick",
        "until_tick",
    }
    # the loss is now seen: using the store again finds nothing new
    assert losses(run(engine, state, [Take("a", "b0", "wood", 1)], 1)) == []


@pytest.mark.req("REQ-SOC-023")
def test_owner_discovers_loss_on_taking(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: an owner's own instant take is an inspection too, and is not itself a loss."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    steal(engine, state, "b", 3)
    events = run(engine, state, [Take("a", "b0", "berries", 2)], 1)
    assert [e["items"] for e in losses(events)] == [{"berries": 3}]
    assert losses(run(engine, state, [Take("a", "b0", "berries", 1)], 1)) == []


@pytest.mark.req("REQ-SOC-023")
def test_own_take_is_never_a_loss(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: what the owner takes herself is explained."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    assert losses(run(engine, state, [Take("a", "b0", "berries", 5)], 1)) == []
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []


@pytest.mark.req("REQ-SOC-023")
def test_explicit_inspect_discovers(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: the explicit `inspect` action at the store does the same."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    steal(engine, state, "b", 3)
    events = run(engine, state, [Inspect("a", "b0")], 1)
    assert losses(events) == [
        {"owner": "a", "store": "b0", "items": {"berries": 3}, "since_tick": 0, "until_tick": 12}
    ]


@pytest.mark.req("REQ-SOC-023")
def test_first_view_records_a_baseline_only(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: with nothing seen before, an inspection records the contents and finds no loss."""
    state, hut = setup(make_world, econ)
    hut.storage.add(econ, "wood", 4)
    engine = Engine(econ)
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []
    assert state.store_seen == {"a": {"b0": {"wood": 4}}}


@pytest.mark.req("REQ-SOC-023")
def test_partner_takes_are_explained(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a partner using the household store is never a loss: the partner's take and
    deposit shift the owner's baseline and the partner never discovers."""
    state, hut = setup(make_world, econ)
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    state.villagers["b"].inventory.add(econ, "wood", 2)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    events = run(engine, state, [Take("b", "b0", "berries", 3)], 1)
    events += run(engine, state, [Deposit("b", "b0", "wood", 2)], 1)
    assert hut.storage.items == {"berries": 5, "wood": 2}
    assert losses(events) == []
    assert "b" not in state.store_seen
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []
    assert state.store_seen["a"]["b0"] == {"berries": 5, "wood": 2}


@pytest.mark.req("REQ-SOC-023")
def test_partner_use_does_not_hide_an_earlier_theft(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a partner's move must not reset the baseline, or an earlier theft would be hidden."""
    thief = Villager("c", "Cleo", Coord(3, 1))
    state, _ = setup(make_world, econ, [thief])
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    steal(engine, state, "c", 2)
    run(engine, state, [Take("b", "b0", "berries", 1)], 1)
    assert state.store_seen["a"]["b0"] == {"berries": 7}
    events = run(engine, state, [Inspect("a", "b0")], 1)
    assert [e["items"] for e in losses(events)] == [{"berries": 2}]


@pytest.mark.req("REQ-SOC-023")
def test_co_owner_use_shifts_the_other_owners_baseline(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1 note: a co-owner's use is explained for the other owner and refreshes only their own."""
    state, hut = setup(make_world, econ)
    hut.ownership = Ownership("shared", ("a", "b"))
    state.villagers["b"].inventory.add(econ, "wood", 1)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    run(engine, state, [Deposit("b", "b0", "wood", 1)], 1)
    assert state.store_seen["a"]["b0"] == {"berries": 8, "wood": 1}
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []


@pytest.mark.req("REQ-SOC-023")
def test_an_interrupted_take_changes_no_baseline(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: an interrupted slow take moves nothing, so the owner finds no loss."""
    state, hut = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    run(engine, state, [Take("b", "b0", "berries", 3)], 3)
    run(engine, state, [Sleep("b")], 1)
    run(engine, state, [], MINUTES + 2)
    assert hut.storage.items == {"berries": 8}
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []


@pytest.mark.req("REQ-SOC-023")
def test_non_owner_never_discovers(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: neither a non-owner nor a child owner discovers, by use or by inspecting."""
    state, hut = setup(make_world, econ)
    kid = Villager("k", "Kit", Coord(1, 1), adult=False)
    kid.inventory.add(econ, "wood", 1)
    state.villagers["k"] = kid
    hut.ownership = Ownership("shared", ("a", "k"))
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    run(engine, state, [Deposit("k", "b0", "wood", 1)], 1)
    steal(engine, state, "b", 3)
    events = run(engine, state, [Inspect("b", "b0")], 1)
    events += run(engine, state, [Inspect("k", "b0")], 1)
    events += run(engine, state, [Take("b", "b0", "berries", 1)], MINUTES + 1)
    assert losses(events) == []
    assert "b" not in state.store_seen and "k" not in state.store_seen
    # a non-owner depositing into the store is no inspection either
    state.villagers["b"].inventory.add(econ, "wood", 1)
    assert losses(run(engine, state, [Deposit("b", "b0", "wood", 1)], 1)) == []
    assert "b" not in state.store_seen


@pytest.mark.req("REQ-SOC-023")
def test_communal_store_has_no_discoverer(econ: Registry, make_world: MakeWorld) -> None:
    """Out of scope (M3d): nobody owns a communal store, so nothing is seen or discovered."""
    state, hut = setup(make_world, econ)
    hut.ownership = Ownership("communal")
    engine = Engine(econ)
    events = run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    events += run(engine, state, [Inspect("a", "b0")], 1)
    assert losses(events) == [] and state.store_seen == {}


@pytest.mark.req("REQ-SOC-023")
def test_inspect_needs_to_be_at_the_store(econ: Registry, make_world: MakeWorld) -> None:
    """AC2: the explicit inspection happens at the store."""
    state, _ = setup(make_world, econ)
    state.villagers["a"].pos = Coord(0, 2)
    events = Engine(econ).step(state, [Inspect("a", "b0")])[1]
    assert [(e.kind, e.data["reason"]) for e in events if e.kind == "intent_rejected"] == [
        ("intent_rejected", "not_at_location")
    ]
    assert state.store_seen == {}


@pytest.mark.req("REQ-SOC-023")
def test_store_seen_round_trips(econ: Registry, make_world: MakeWorld) -> None:
    """The baseline is world state: saved and restored."""
    state, _ = setup(make_world, econ)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 2)
    again = WorldState.from_dict(state.to_dict())
    assert again.store_seen == {"a": {"b0": {"berries": 8}}} == state.store_seen
    assert again.store_seen_at == state.store_seen_at == {"a": {"b0": 0}}
    assert again.digest() == state.digest()


@pytest.mark.req("REQ-SOC-023")
def test_old_snapshot_without_store_seen_loads(econ: Registry, make_world: MakeWorld) -> None:
    """An M3a snapshot without the baselines loads with both empty."""
    state, _ = setup(make_world, econ)
    old = state.to_dict()
    del old["store_seen"]
    del old["store_seen_at"]
    loaded = WorldState.from_dict(old)
    assert loaded.store_seen == {} and loaded.store_seen_at == {}


@pytest.mark.req("REQ-SOC-023")
def test_ex_partner_take_is_a_loss(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: once the couple has split (partner links cleared, as a death also does), the
    ex-partner's slow take is a loss the owner finds on next use."""
    state, hut = setup(make_world, econ)
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 8)], 1)
    run(engine, state, [Take("b", "b0", "berries", 1)], 1)  # live partner: explained
    state.villagers["a"].partner = None
    state.villagers["b"].partner = None
    run(engine, state, [Take("b", "b0", "berries", 2)], MINUTES + 1)
    assert hut.storage.items == {"berries": 5}
    events = run(engine, state, [Inspect("a", "b0")], 1)
    assert [e["items"] for e in losses(events)] == [{"berries": 2}]


@pytest.mark.req("REQ-SOC-023")
def test_partner_shift_is_exact_without_a_clamp(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: baseline 3, a stranger deposits 5, the partner takes 6 and deposits 4, a thief takes
    3. Held is 3+5-6+4-3 = 3 and the view is 3-6+4 = 1 (plus the stranger's 5 unseen): no loss."""
    thief = Villager("c", "Cleo", Coord(3, 1))
    state, hut = setup(make_world, econ, [thief])
    state.villagers["a"].partner = "b"
    state.villagers["b"].partner = "a"
    state.villagers["a"].inventory = Inventory()
    state.villagers["a"].inventory.add(econ, "berries", 3)
    thief.inventory.add(econ, "berries", 5)
    state.villagers["b"].inventory.add(econ, "berries", 4)
    engine = Engine(econ)
    run(engine, state, [Deposit("a", "b0", "berries", 3)], 1)
    run(engine, state, [Deposit("c", "b0", "berries", 5)], 1)
    run(engine, state, [Take("b", "b0", "berries", 6)], 1)
    run(engine, state, [Deposit("b", "b0", "berries", 4)], 1)
    run(engine, state, [Take("c", "b0", "berries", 3)], MINUTES + 1)
    assert hut.storage.items == {"berries": 3}
    assert losses(run(engine, state, [Inspect("a", "b0")], 1)) == []
    assert state.store_seen["a"]["b0"] == {"berries": 3}


@pytest.mark.req("REQ-SOC-023")
def test_theft_before_the_owners_first_use_is_discovered(
    econ: Registry, make_world: MakeWorld
) -> None:
    """AC1: a stocked store the owner has never touched is robbed; the first use finds it."""
    state, hut = setup(make_world, econ)
    hut.storage.add(econ, "berries", 6)
    seed_views(state)
    engine = Engine(econ)
    steal(engine, state, "b", 2)
    events = run(engine, state, [Inspect("a", "b0")], 1)
    assert [e["items"] for e in losses(events)] == [{"berries": 2}]
    assert losses(events)[0]["since_tick"] == 0


@pytest.mark.req("REQ-SOC-023")
def test_completed_store_seeds_its_owners_baseline(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: a store's owners have seen it from the tick it completes."""
    state, hut = setup(make_world, econ)
    hut.complete = False
    state.tick = 7
    kid = Villager("k", "Kit", Coord(1, 1), adult=False)
    state.villagers["k"] = kid
    hut.ownership = Ownership("shared", ("a", "k"))
    seed_views(state, hut)
    assert state.store_seen == {"a": {"b0": {}}} and state.store_seen_at == {"a": {"b0": 7}}


def discovery(owner: str = "a", tick: int = 12) -> Event:
    items = {"berries": 3}
    return Event(
        tick,
        0,
        "loss_discovered",
        dict(owner=owner, store="b0", items=items, since_tick=0, until_tick=tick),
    )


@pytest.mark.req("REQ-SOC-023")
def test_loss_memory_names_no_culprit(econ: Registry, make_world: MakeWorld) -> None:
    """AC1: the owner's memory has the item, amount and window, no villager name, no `about`;
    nobody else remembers it and the thief earns no opinion."""
    state, _ = setup(make_world, econ)
    social = Social()
    calendar = default_config().calendar
    config = AgentConfig()
    # the thief stands right beside the owner: still nobody is named
    state.villagers["b"].pos = Coord(1, 1)
    social.observe(state, [discovery()], config, calendar=calendar)
    assert set(social.memories.items) == {"a"}
    (memory,) = social.memories.items["a"]
    assert memory.text == (
        "3 berries missing from your hut, sometime between day 1 00:00 and day 1 00:12."
    )
    assert memory.about == ()
    for name in ("Cora", "Hugo", "Cleo"):
        assert name not in memory.text
    assert memory.importance == config.memory_importance["loss_discovered"]
    assert social.opinions.of("a") == {} and social.opinions.of("b") == {}


@pytest.mark.req("REQ-SOC-023")
def test_loss_memory_skips_a_dead_owner(econ: Registry, make_world: MakeWorld) -> None:
    """A discovery by an owner who has since died forms no memory."""
    state, _ = setup(make_world, econ)
    social = Social()
    social.observe(
        state, [discovery(owner="gone")], AgentConfig(), calendar=default_config().calendar
    )
    assert social.memories.items == {}


def own_store_state(make_world: MakeWorld, registry: Registry) -> WorldState:
    ada = Villager("ada", "Ada", Coord(1, 1))
    state = make_world(["." * 12] * 12, [ada, Villager("bo", "Bo", Coord(2, 1))])
    mine = Building("s1", "storehouse", Coord(4, 1), Ownership("personal", ("ada",)), complete=True)
    other = Building("s2", "storehouse", Coord(1, 3), Ownership("personal", ("bo",)), complete=True)
    commons = Building("s3", "storehouse", Coord(2, 3), Ownership("communal"), complete=True)
    for building in (mine, other, commons):
        building.storage = Inventory({"wood": 1})
        state.buildings[building.id] = building
    return state


@pytest.mark.req("REQ-SOC-023")
def test_inspect_is_offered_for_own_stores_only(
    registry: Registry, make_world: MakeWorld, view_of: Callable[..., object]
) -> None:
    """AC2: the plan action `inspect` targets only stores the villager owns."""
    state = own_store_state(make_world, registry)
    view = view_of(state)
    catalog = catalog_for(view, state.villagers["ada"])  # type: ignore[arg-type]
    assert catalog.targets["inspect"] == ("s1",)
    assert any(line.startswith("- inspect") for line in catalog.lines())
    ok = Plan(goal="g", steps=(Step(action="inspect", target="s1"),), reason="r")
    assert check_plan(ok, catalog, 5) is None
    bad = Plan(goal="g", steps=(Step(action="inspect", target="s2"),), reason="r")
    assert check_plan(bad, catalog, 5) is not None
    nothing = catalog_for(view, state.villagers["bo"])  # type: ignore[arg-type]
    assert nothing.targets["inspect"] == ("s2",)
    state.buildings["s2"].ownership = Ownership("communal")
    nothing = catalog_for(view_of(state), state.villagers["bo"])  # type: ignore[arg-type]
    assert not any(line.startswith("- inspect") for line in nothing.lines())


@pytest.mark.req("REQ-SOC-023")
def test_inspect_step_walks_then_inspects_then_is_done(
    registry: Registry, make_world: MakeWorld, run: Callable[..., tuple[object, object]]
) -> None:
    """AC2: the executor walks to the store, sends one Inspect, and is then done."""
    state = own_store_state(make_world, registry)
    step = Step(action="inspect", target="s1")
    out, progress = run(state, "ada", step)
    assert out.decision is not None and out.decision.intent.kind == "move_to"  # type: ignore[attr-defined]
    state.villagers["ada"].pos = Coord(3, 1)
    out, progress = run(state, "ada", step, progress)
    assert out.decision is not None and out.decision.intent == Inspect("ada", "s1")  # type: ignore[attr-defined]
    assert run(state, "ada", step, progress)[0].done  # type: ignore[attr-defined]
    stranger = Step(action="inspect", target="s2")
    assert run(state, "ada", stranger)[0].failed == "s2 is not your store"  # type: ignore[attr-defined]
