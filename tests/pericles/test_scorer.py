"""The needs scorer: self-directed moments without the LLM (REQ-AGT-014)."""

import random
from collections.abc import Callable
from dataclasses import replace

import pytest

from pericles.agents import rules
from pericles.agents.config import AgentConfig, ScorerConfig
from pericles.agents.expand import Unexpandable, expand
from pericles.agents.intents import INTENT_KINDS, SELF_INTENTS, Intent
from pericles.agents.plan import Plan, catalog_for
from pericles.agents.planmind import seed_for
from pericles.agents.scorer import SCORER_REASON, score
from pericles.agents.view import NodeIndex, View
from pericles.core.buildings import Building, Ownership, may_use
from pericles.core.content.registry import Registry
from pericles.core.content.schema import RecipeDef
from pericles.core.context import Context
from pericles.core.geometry import Coord
from pericles.core.inventory import Inventory
from pericles.core.laws import RULE_ACTIONS, Law, Rule, Scope
from pericles.core.nodes import Node
from pericles.core.state import Villager, WorldState
from pericles.core.violations import _rule_matches
from pericles.experiment.defaults import default_config

MakeWorld = Callable[..., WorldState]
SIZE = 14
ROWS = ["." * SIZE] * SIZE
CONFIG = AgentConfig(storage_per_capita=0.0)  # these tests are not about storehouses
ACT = CONFIG.act_at
NOON = 12 * 60  # a tick, with one-minute ticks
DAY = {"hunger": 0.0, "fatigue": 0.0, "cold": 0.0}
WORLDS = 200


def view_of(
    registry: Registry, state: WorldState, config: AgentConfig = CONFIG, **cfg: object
) -> View:
    ctx = Context.build(registry, default_config(**cfg))
    return View(ctx, state, config, NodeIndex(state.nodes.values(), config.index_cell), {})


def ana_in(
    make_world: MakeWorld,
    needs: dict[str, float] | None = None,
    nodes: tuple[Node, ...] = (),
    home: str | None = "h0",
    carrying: dict[str, int] | None = None,
    tick: int = NOON,
) -> tuple[WorldState, Villager]:
    """Ana at the middle, with a communal house h0 (her home unless `home` is None)."""
    ana = Villager(
        "a",
        "Ana",
        Coord(3, 3),
        needs={**DAY, **(needs or {})},
        inventory=Inventory(dict(carrying or {})),
        home=home,
    )
    state = make_world(ROWS, [ana], nodes)
    state.buildings["h0"] = Building(
        "h0", "house", Coord(10, 10), Ownership("communal"), complete=True
    )
    state.tick = tick
    return state, ana


def choose(
    registry: Registry, state: WorldState, config: AgentConfig = CONFIG
) -> tuple[Intent | None, View]:
    view = view_of(registry, state, config)
    ana = state.villagers["a"]
    return score(view, ana, catalog_for(view, ana), config), view


def only(kind: str, **fields: object) -> Intent:
    return Intent(kind=kind, fields=fields, reason=SCORER_REASON)


BUSHES = (Node("n0", "berry_bush", Coord(5, 3), 20),)


@pytest.mark.req("REQ-AGT-014")
def test_scorer_relieves_the_most_pressing_need(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: of the needs past act_at, the one furthest past it is relieved: hunger, then
    (with hunger just past act_at) tiredness; reason is the scorer's."""
    state, _ = ana_in(
        make_world, {"hunger": ACT["eat"] + 30, "fatigue": ACT["sleep"] + 15}, carrying={"fish": 2}
    )
    assert choose(registry, state)[0] == only("eat")
    state.villagers["a"].needs["hunger"] = ACT["eat"] + 1
    assert choose(registry, state)[0] == only("sleep")
    state.villagers["a"].needs["fatigue"] = ACT["sleep"] - 1
    chosen = choose(registry, state)[0]
    assert chosen == only("eat")  # only hunger is past its act_at


@pytest.mark.req("REQ-AGT-014")
def test_scorer_shelters_when_cold(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a need past act_at scores w_need times how far; cold is relieved at home."""
    state, _ = ana_in(make_world, {"cold": ACT["shelter"] + 5}, nodes=BUSHES)
    assert choose(registry, state)[0] == only("shelter")
    state.villagers["a"].needs["cold"] = ACT["shelter"] - 1
    chosen = choose(registry, state)[0]
    assert chosen is not None and chosen.kind == "work"


@pytest.mark.req("REQ-AGT-014")
def test_need_score_uses_the_configured_weight(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: weights come from config.scorer: with work's weights raised, work beats a small
    need; with the need weight raised it wins again."""
    state, _ = ana_in(make_world, {"hunger": ACT["eat"] + 1}, nodes=BUSHES, carrying={"fish": 1})
    heavy = replace(CONFIG, scorer=ScorerConfig(w_stock=40.0))
    assert choose(registry, state, heavy)[0] == only("work", job="berries")
    both = replace(CONFIG, scorer=ScorerConfig(w_stock=40.0, w_need=100.0))
    assert choose(registry, state, both)[0] == only("eat")


@pytest.mark.req("REQ-AGT-014")
def test_scorer_works_when_nothing_presses(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: with no need past act_at, the villager does the job the village wants."""
    state, _ = ana_in(make_world, nodes=BUSHES)
    assert choose(registry, state)[0] == only("work", job="berries")


@pytest.mark.req("REQ-AGT-014")
def test_work_prefers_the_nearer_node_and_the_skilled_job(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: a job scores w_stock * demand + w_skill * skill - w_distance * distance."""
    near_wood = Node("t0", "tree", Coord(4, 3), 10)
    far_bush = Node("n0", "berry_bush", Coord(12, 12), 20)
    state, _ = ana_in(make_world, nodes=(near_wood, far_bush))
    site = Building("s1", "house", Coord(8, 8), Ownership("communal"))
    state.buildings["s1"] = site  # an open site: the village wants its wood
    assert choose(registry, state)[0] == only("work", job="wood")
    # the far bush loses on distance alone: with no distance weight, equal demand and skill
    # leave the tie to the field values, so berries come first
    flat = replace(CONFIG, scorer=ScorerConfig(w_distance=0.0))
    assert choose(registry, state, flat)[0] == only("work", job="berries")


@pytest.mark.req("REQ-AGT-014")
def test_scorer_builds_a_house_when_homeless(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a villager with no home, when a house is wanted, scores w_build for building one."""
    trees = tuple(Node(f"t{i}", "tree", Coord(4 + i, 3), 10) for i in range(3))
    state, ana = ana_in(make_world, nodes=trees, home=None)
    state.buildings["h0"].ownership = Ownership("personal", ("zz",))  # no free bed for Ana
    build = replace(CONFIG, scorer=ScorerConfig(w_build=50.0))
    chosen, _ = choose(registry, state, build)
    assert chosen == only("build_my_house")
    ana.home = "h0"
    assert choose(registry, state, replace(CONFIG, scorer=ScorerConfig(w_build=50.0)))[0] != (
        only("build_my_house")
    )


@pytest.mark.req("REQ-AGT-014")
def test_night_adds_to_sleep(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: sleep adds w_need during the night hours (from night_from, before night_to)."""
    state, _ = ana_in(make_world, nodes=BUSHES, tick=22 * 60)
    assert choose(registry, state)[0] == only("sleep")
    for hour in (21, 23, 0, 5):
        state.tick = hour * 60
        assert choose(registry, state)[0] == only("sleep"), hour
    for hour in (6, 12, 20):
        state.tick = hour * 60
        chosen = choose(registry, state)[0]
        assert chosen is not None and chosen.kind == "work", hour
    daytime = replace(CONFIG, scorer=ScorerConfig(night_from=8, night_to=10))
    state.tick = 9 * 60
    assert choose(registry, state, daytime)[0] == only("sleep")
    state.tick = 11 * 60
    assert choose(registry, state, daytime)[0] != only("sleep")


@pytest.mark.req("REQ-AGT-014")
def test_full_hands_are_stored(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: past deposit_load of what can be carried, a villager with a store puts it away."""
    state, ana = ana_in(make_world, nodes=BUSHES)
    state.buildings["st"] = Building(
        "st", "storehouse", Coord(2, 2), Ownership("communal"), complete=True
    )
    ctx = Context.build(registry, default_config())
    room = int(CONFIG.deposit_load * ctx.config.carry_limit / registry.items["wood"].weight)
    ana.inventory.add(registry, "wood", room + 1)
    assert choose(registry, state)[0] == only("store")
    ana.inventory.items["wood"] = 1
    chosen = choose(registry, state)[0]
    assert chosen is not None and chosen.kind == "work"


@pytest.mark.req("REQ-AGT-013")
@pytest.mark.req("REQ-AGT-014")
def test_a_full_store_is_not_chosen_or_expanded(registry: Registry, make_world: MakeWorld) -> None:
    """AC3 (013) / AC2 (014): with every store the villager may use full, `store` does not
    expand (the reason says so) and the scorer does not choose it."""
    state, ana = ana_in(make_world, nodes=BUSHES)
    storehouse = Building("st", "storehouse", Coord(2, 2), Ownership("communal"), complete=True)
    state.buildings["st"] = storehouse
    ctx = Context.build(registry, default_config())
    room = int(CONFIG.deposit_load * ctx.config.carry_limit / registry.items["wood"].weight)
    ana.inventory.add(registry, "wood", room + 1)
    view = view_of(registry, state)
    assert isinstance(expand(view, ana, only("store"), catalog_for(view, ana), CONFIG), Plan)
    for building in state.buildings.values():  # the house h0 is a store she may use too
        building.storage.add(registry, "berries", view.room(building))
    view = view_of(registry, state)
    assert all(view.room(b) == 0 for b in state.buildings.values())
    assert expand(view, ana, only("store"), catalog_for(view, ana), CONFIG) == Unexpandable(
        "no store with room"
    )
    chosen = choose(registry, state)[0]
    assert chosen is None or chosen.kind != "store"


@pytest.mark.req("REQ-AGT-014")
def test_scorer_returns_none_when_hungry_and_no_food_it_may_use(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: hungry, with no food carried, none in a store it may use and none to gather,
    nothing qualifies: the LLM decides (the router's job)."""
    state, _ = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    state.buildings["other"] = Building(
        "other",
        "storehouse",
        Coord(4, 4),
        Ownership("personal", ("zz",)),
        complete=True,
        storage=Inventory({"fish": 9}),
    )
    assert choose(registry, state)[0] is None


@pytest.mark.req("REQ-AGT-014")
def test_scorer_skips_forbidden_actions(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: with a known law forbidding gather and gather the best job, the result is not
    gather; a law Ana does not know does not stop her."""
    state, _ = ana_in(make_world, nodes=BUSHES)
    law = Law(
        "law-1", 1, "No gathering.", "villagers", 0, "by_villagers", rule=Rule("forbid", "gather")
    )
    state.laws["law-1"] = law
    assert choose(registry, state)[0] == only("work", job="berries")  # not known yet
    state.law_knowledge["a"] = {"law-1": 1}
    assert choose(registry, state)[0] is None
    scoped = replace(law, rule=Rule("forbid", "gather", Scope(building_type="storehouse")))
    state.laws["law-1"] = scoped  # a rule about stores does not stop gathering
    assert choose(registry, state)[0] == only("work", job="berries")


@pytest.mark.req("REQ-AGT-014")
def test_forbidden_eating_or_taking_from_a_store_is_skipped(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a known law forbidding take rules out eating from a store (it is a take first);
    carried food is still eaten, and a law on another building kind does not apply."""
    state, ana = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(4, 4),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 9}),
    )
    assert choose(registry, state)[0] == only("eat")
    state.laws["law-1"] = Law(
        "law-1", 1, "No taking.", "villagers", 0, "by_villagers", rule=Rule("forbid", "take")
    )
    state.law_knowledge["a"] = {"law-1": 1}
    assert choose(registry, state)[0] is None
    ana.inventory.add(registry, "fish", 1)
    assert choose(registry, state)[0] == only("eat")
    state.laws["law-1"] = replace(
        state.laws["law-1"], rule=Rule("forbid", "take", Scope(building_type="house"))
    )
    ana.inventory.items.clear()
    assert choose(registry, state)[0] == only("eat")
    state.laws["law-1"] = replace(
        state.laws["law-1"], rule=Rule("forbid", "take", Scope(building_type="storehouse"))
    )
    assert choose(registry, state)[0] is None
    state.laws["law-1"] = replace(state.laws["law-1"], rule=Rule("forbid", "eat"))
    assert choose(registry, state)[0] is None


@pytest.mark.req("REQ-AGT-014")
def test_scorer_is_deterministic(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: the same world gives the same intention, however often it is asked."""
    state, _ = ana_in(make_world, {"hunger": ACT["eat"] + 5}, nodes=BUSHES, carrying={"fish": 1})
    first = choose(registry, state)[0]
    assert first is not None
    assert all(choose(registry, state)[0] == first for _ in range(3))


@pytest.mark.req("REQ-AGT-014")
def test_scorer_breaks_ties_by_kind_order(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: equal scores go to the kind earlier in INTENT_KINDS (eat before sleep)."""
    assert INTENT_KINDS.index("eat") < INTENT_KINDS.index("sleep")
    state, _ = ana_in(
        make_world, {"hunger": ACT["eat"] + 10, "fatigue": ACT["sleep"] + 10}, carrying={"fish": 1}
    )
    assert choose(registry, state)[0] == only("eat")


def random_world(
    registry: Registry, make_world: MakeWorld, seed: int
) -> tuple[WorldState, View, Villager]:
    """A small seeded world: Ana in the middle of others, stores of others full of food,
    some stores she may use, nodes, and laws she may know."""
    rng = random.Random(seed_for(seed, "a", 0))

    def at() -> Coord:
        return Coord(rng.randrange(SIZE), rng.randrange(SIZE))

    ana = Villager(
        "a",
        "Ana",
        at(),
        needs={n: rng.choice((0.0, 40.0, 60.0, 80.0, 99.0)) for n in ("hunger", "fatigue", "cold")},
        inventory=Inventory({"fish": rng.randrange(3)} if rng.random() < 0.5 else {}),
        home=rng.choice((None, "h0")),
    )
    others = [Villager(f"v{i}", f"V{i}", at()) for i in range(rng.randrange(4))]
    nodes = [
        Node(f"n{i}", rng.choice(("berry_bush", "tree")), at(), 10) for i in range(rng.randrange(4))
    ]
    state = make_world(ROWS, [ana, *others], nodes, seed=seed)
    state.tick = rng.randrange(24 * 60)
    state.buildings["h0"] = Building("h0", "house", at(), Ownership("communal"), complete=True)
    for i in range(rng.randrange(1, 4)):  # stores of others (and sometimes hers), full of food
        owners = rng.choice((("v0",), ("zz",), ("a",), ()))
        ownership = Ownership("personal", owners) if owners else Ownership("communal")
        state.buildings[f"s{i}"] = Building(
            f"s{i}",
            rng.choice(("storehouse", "lumber_camp")),
            at(),
            ownership,
            complete=True,
            storage=Inventory({"berries": 9, "fish": 9}),
        )
    for i in range(rng.randrange(3)):
        action = rng.choice(RULE_ACTIONS)
        scope = rng.choice(
            (
                None,
                Scope(not_may_use=True),
                Scope(building_type="storehouse"),
                Scope(building_type="lumber_camp"),
                Scope(building_tag="industry"),
            )
        )
        state.laws[f"law-{i}"] = Law(
            f"law-{i}",
            1,
            "A rule.",
            "villagers",
            0,
            "by_villagers",
            rule=Rule("forbid", action, scope),
        )
        if rng.random() < 0.7:
            state.law_knowledge.setdefault("a", {})[f"law-{i}"] = 1
    view = view_of(registry, state)
    return state, view, ana


def broken_by(view: View, villager: Villager, plan: Plan) -> list[str]:
    """The acts of `plan`'s real steps that a known law forbids, by core's own matching. A
    store step names no store (the executor picks one with room), so every store it might
    use is tried."""
    rules = [law.rule for law in view.known_laws(villager) if law.rule is not None]
    state, found = view.state, []
    for step in plan.steps:
        named = state.buildings.get(str(step.target))
        tried: list[tuple[str, Building | None]] = [(step.action, None)]
        if step.action == "take" or (step.action == "eat" and step.target is not None):
            tried = [("take", named), ("eat", None)] if step.action == "eat" else [("take", named)]
        elif step.action == "store":
            tried = [("deposit", b) for b in view.stores(villager) if view.room(b) > 0]
            tried = tried or [("deposit", None)]
        found += [
            act
            for act, store in tried
            for rule in rules
            if _rule_matches(view.ctx, state, rule, villager, act, store)
        ]
    return found


@pytest.mark.req("REQ-AGT-014")
def test_scorer_only_returns_self_intents(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: over 200 seeded worlds (stores of others full of food, people near, laws), every
    result is None or a self-directed intention that expands, and is never carry_on."""
    chosen_kinds = set()
    for seed in range(WORLDS):
        _, view, ana = random_world(registry, make_world, seed)
        catalog = catalog_for(view, ana)
        result = score(view, ana, catalog, CONFIG)
        if result is None:
            continue
        chosen_kinds.add(result.kind)
        assert result.kind in SELF_INTENTS and result.kind != "carry_on", seed
        assert result.reason == SCORER_REASON
        assert isinstance(expand(view, ana, result, catalog, CONFIG), Plan), seed
    assert len(chosen_kinds) >= 3  # the worlds are varied enough to mean something


@pytest.mark.req("REQ-AGT-014")
def test_scorer_never_takes_from_others_stores(registry: Registry, make_world: MakeWorld) -> None:
    """AC2: in the same worlds, no expansion has a take, or an eat, at a store Ana may not
    use, and none has a step an unscoped known law forbids."""
    for seed in range(WORLDS):
        state, view, ana = random_world(registry, make_world, seed)
        catalog = catalog_for(view, ana)
        result = score(view, ana, catalog, CONFIG)
        if result is None:
            continue
        plan = expand(view, ana, result, catalog, CONFIG)
        assert not isinstance(plan, Unexpandable)
        forbidden = {
            law.rule.action for law in view.known_laws(ana) if law.rule and law.rule.scope is None
        }
        for step in plan.steps:
            at = state.buildings.get(str(step.target)) if step.action in ("take", "eat") else None
            if step.action == "take" or (step.action == "eat" and step.target is not None):
                assert at is not None and may_use(ana, at, state), seed
            act = "deposit" if step.action == "store" else step.action
            assert act not in forbidden, seed
        assert not broken_by(view, ana, plan), seed


def two_stores(make_world: MakeWorld, near: str, far: str, covered: str) -> WorldState:
    """Ana, loaded with wood, with a near store of kind `near` and a farther one of kind
    `far`, both communal with room, and a known law forbidding deposit at kind `covered`."""
    state, ana = ana_in(make_world)
    for bid, kind, at in (("n1", near, Coord(4, 3)), ("f1", far, Coord(9, 9))):
        state.buildings[bid] = Building(bid, kind, at, Ownership("communal"), complete=True)
    ana.inventory.items["wood"] = 99
    rule = Rule("forbid", "deposit", Scope(building_type=covered))
    state.laws["law-1"] = Law("law-1", 1, "No.", "villagers", 0, "by_villagers", rule=rule)
    state.law_knowledge["a"] = {"law-1": 1}
    return state


@pytest.mark.req("REQ-AGT-014")
def test_store_is_judged_against_every_store_it_may_use(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: a store step names no store, so a scoped deposit law covering the nearer or the
    farther of two stores rules it out, and a law covering neither lets it through."""
    for covered in ("lumber_camp", "storehouse"):  # the near store, then the far one
        state = two_stores(make_world, "lumber_camp", "storehouse", covered)
        assert choose(registry, state)[0] != only("store"), covered
    state = two_stores(make_world, "lumber_camp", "storehouse", "mill")
    assert choose(registry, state)[0] == only("store")


@pytest.mark.req("REQ-AGT-014")
def test_scoped_law_on_take_covers_only_that_store_kind(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: eating from a store is judged at that store: a law on the other kind lets it be."""
    state, _ = ana_in(make_world, {"hunger": ACT["eat"] + 20})
    state.buildings["s0"] = Building(
        "s0",
        "storehouse",
        Coord(4, 4),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 9}),
    )
    rule = Rule("forbid", "take", Scope(building_type="lumber_camp"))
    state.laws["law-1"] = Law("law-1", 1, "No.", "villagers", 0, "by_villagers", rule=rule)
    state.law_knowledge["a"] = {"law-1": 1}
    assert choose(registry, state)[0] == only("eat")
    state.laws["law-1"] = replace(
        state.laws["law-1"], rule=Rule("forbid", "take", Scope(building_type="storehouse"))
    )
    assert choose(registry, state)[0] is None


def bakery_world(
    make_world: MakeWorld, bakery_at: Coord | None, bush_at: Coord | None, skill: float = 0.0
) -> WorldState:
    """Ana, carrying the inputs of bake_bread, with a bakery and a berry bush where given."""
    nodes = () if bush_at is None else (Node("n0", "berry_bush", bush_at, 20),)
    state, ana = ana_in(make_world, nodes=nodes, carrying={"flour": 2, "wood": 1})
    ana.skills["baking"] = skill
    if bakery_at is not None:
        state.buildings["bk"] = Building(
            "bk", "bakery", bakery_at, Ownership("communal"), complete=True
        )
    return state


BREAD = only("work", job="bake_bread")
BERRIES = only("work", job="berries")


@pytest.mark.req("REQ-AGT-014")
def test_a_recipe_job_with_its_workplace_is_chosen(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: bread is wanted (no food stored) and a bakery stands: baking is the work."""
    state = bakery_world(make_world, Coord(5, 3), None)
    assert choose(registry, state)[0] == BREAD
    plan = expand(*_expand_args(registry, state, BREAD))
    assert isinstance(plan, Plan) and "craft" in [s.action for s in plan.steps]


def _expand_args(registry: Registry, state: WorldState, intent: Intent):  # type: ignore[no-untyped-def]
    view = view_of(registry, state)
    ana = state.villagers["a"]
    return view, ana, intent, catalog_for(view, ana), CONFIG


@pytest.mark.req("REQ-AGT-014")
def test_a_recipe_without_a_workplace_is_not_chosen(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC1: with no bakery standing, baking is no job (it would score as if at hand)."""
    state = bakery_world(make_world, None, None)
    assert choose(registry, state)[0] is None
    state = bakery_world(make_world, None, Coord(5, 3))
    assert choose(registry, state)[0] == BERRIES


@pytest.mark.req("REQ-AGT-014")
def test_distance_to_the_workplace_counts(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: bush and bakery alike in demand and skill, the nearer wins by w_distance; a tie
    goes to the field values (bake_bread before berries)."""
    equal = Coord(3, 8)  # 5 away
    assert choose(registry, bakery_world(make_world, equal, Coord(8, 3)))[0] == BREAD  # tie
    assert choose(registry, bakery_world(make_world, Coord(3, 9), Coord(8, 3)))[0] == BERRIES
    assert choose(registry, bakery_world(make_world, Coord(3, 7), Coord(8, 3)))[0] == BREAD
    # the nearest of two bakeries counts
    state = bakery_world(make_world, Coord(3, 12), Coord(8, 3))
    state.buildings["bk2"] = Building(
        "bk2", "bakery", Coord(3, 7), Ownership("communal"), complete=True
    )
    assert choose(registry, state)[0] == BREAD
    # without the distance weight the far bakery ties and wins by name
    flat = replace(CONFIG, scorer=ScorerConfig(w_distance=0.0))
    assert choose(registry, bakery_world(make_world, Coord(3, 12), Coord(8, 3)), flat)[0] == BREAD


@pytest.mark.req("REQ-AGT-014")
def test_recipe_skill_counts(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a baker's skill raises the recipe's score by w_skill * skill_score: one tile
    farther loses to the bush unskilled, wins when skilled."""
    scorer = ScorerConfig(w_skill=1.0, w_distance=0.1)
    config = replace(CONFIG, scorer=scorer)
    far = Coord(3, 9)  # 6 away; the bush is 5
    assert choose(registry, bakery_world(make_world, far, Coord(8, 3)), config)[0] == BERRIES
    assert choose(registry, bakery_world(make_world, far, Coord(8, 3), 100.0), config)[0] == BREAD
    half = choose(registry, bakery_world(make_world, far, Coord(8, 3), 5.0), config)[0]
    assert half == BERRIES  # 5/100 of a skill_weight is less than the 0.1 of a tile


@pytest.mark.req("REQ-AGT-014")
def test_recipe_demand_is_its_best_output(registry: Registry, make_world: MakeWorld) -> None:
    """AC1: a recipe's demand is that of its most wanted output, not its first or least.
    Bread is wanted by 0.4 (a stocked store); an open site wants wood fully (1.0); `twin`
    makes an unwanted plank first and wood second, so it beats bread only on its best output."""
    twin = RecipeDef(
        id="twin", building="bakery", inputs={}, outputs={"plank": 1, "wood": 1}, work_ticks=5
    )
    custom = replace(registry, recipes={**registry.recipes, "twin": twin})
    state = bakery_world(make_world, Coord(5, 3), None)
    state.buildings["st"] = Building(
        "st",
        "storehouse",
        Coord(1, 1),
        Ownership("communal"),
        complete=True,
        storage=Inventory({"berries": 4}),
    )
    state.buildings["site"] = Building("site", "house", Coord(8, 8), Ownership("communal"))
    config = replace(CONFIG, food_reserve_per_capita=100.0)
    view = view_of(custom, state, config)
    wants = rules.demands(view, state.villagers["a"])
    assert wants["bread"] == pytest.approx(0.4)
    assert (wants["plank"], wants["wood"]) == (0.0, 1.0)
    assert choose(custom, state, config)[0] == only("work", job="twin")


NEAR_STORE = Coord(4, 4)


def stocked_store(state: WorldState, held: dict[str, int], at: Coord = NEAR_STORE) -> None:
    """A communal storehouse `s0` at `at`, holding `held`."""
    state.buildings["s0"] = Building(
        "s0", "storehouse", at, Ownership("communal"), complete=True, storage=Inventory(held)
    )


def take_law(state: WorldState, building_type: str) -> None:
    """Ana knows a law forbidding take at buildings of `building_type`."""
    rule = Rule("forbid", "take", Scope(building_type=building_type))
    state.laws["law-1"] = Law("law-1", 1, "No.", "villagers", 0, "by_villagers", rule=rule)
    state.law_knowledge["a"] = {"law-1": 1}


@pytest.mark.req("REQ-AGT-014")
def test_a_craft_whose_inputs_a_known_law_forbids_taking_is_not_chosen(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: baking fetches flour and wood with a take step naming the item, not a store, so it
    is judged at every store Ana may use that holds them: a known law forbidding take at
    storehouses rules it out; a law on another kind lets her bake."""
    state = bakery_world(make_world, Coord(5, 3), None)
    state.villagers["a"].inventory.items.clear()
    stocked_store(state, {"flour": 2, "wood": 1})
    assert choose(registry, state)[0] == BREAD
    take_law(state, "storehouse")
    assert choose(registry, state)[0] != BREAD
    take_law(state, "lumber_camp")
    assert choose(registry, state)[0] == BREAD


@pytest.mark.req("REQ-AGT-014")
def test_a_take_forbidden_at_any_store_holding_the_item_rules_the_work_out(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: the executor takes from the nearest store holding the item and goes on to the
    next when it runs short, so a fetch is forbidden when any usable store holding the item
    is covered: here the nearer house is free to take from, the farther storehouse is not."""
    state = bakery_world(make_world, Coord(5, 3), None)
    state.villagers["a"].inventory.items.clear()
    state.buildings["h0"].storage = Inventory({"flour": 2, "wood": 1})  # 14 away
    stocked_store(state, {"flour": 2, "wood": 1}, Coord(12, 12))  # 18 away
    assert choose(registry, state)[0] == BREAD
    take_law(state, "storehouse")
    assert choose(registry, state)[0] != BREAD
    state.buildings["s0"].storage = Inventory({"wood": 1})  # a single unit is enough
    assert choose(registry, state)[0] != BREAD
    state.buildings["s0"].storage = Inventory({"stone": 1})  # holds none of the inputs
    assert choose(registry, state)[0] == BREAD


@pytest.mark.req("REQ-AGT-014")
def test_a_house_whose_materials_a_known_law_forbids_taking_is_not_built(
    registry: Registry, make_world: MakeWorld
) -> None:
    """AC2: building her house fetches wood and stone from the storehouse; a known law
    forbidding take at storehouses rules it out, a law on another kind does not."""
    state, _ = ana_in(make_world, home=None)
    state.buildings["h0"].ownership = Ownership("personal", ("zz",))  # no free bed for Ana
    stocked_store(state, {"wood": 10, "stone": 4})
    build = replace(CONFIG, scorer=ScorerConfig(w_build=50.0))
    assert choose(registry, state, build)[0] == only("build_my_house")
    take_law(state, "storehouse")
    assert choose(registry, state, build)[0] != only("build_my_house")
    take_law(state, "lumber_camp")
    assert choose(registry, state, build)[0] == only("build_my_house")
