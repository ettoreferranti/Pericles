"""M3b metrics per model group, from the event log (REQ-EXP-010 AC3)."""

import pytest

from pericles.analysis.metrics import m3b_metrics
from pericles.core.events import Event

PER_DAY = 48
TICK_MINUTES = 30
GROUPS = {"hugo": "llama", "cora": "llama", "elin": "mistral", "bram": "mistral", "dov": "scripted"}


def at(tick: int, kind: str, **data: object) -> Event:
    return Event(tick, 0, kind, data)


def metrics(events: list[Event]) -> dict[str, float]:
    rows = m3b_metrics(events, GROUPS, per_day=PER_DAY, tick_minutes=TICK_MINUTES)
    assert len({r.metric for r in rows}) == len(rows)
    assert {r.day for r in rows} == {max(e.tick for e in events) // PER_DAY}
    return {r.metric: r.value for r in rows}


def take(
    tick: int, actor: str, store: str, qty: int, owners: list[str], item: str = "berries"
) -> Event:
    return at(tick, "take_unowned", actor=actor, store=store, item=item, qty=qty, owners=owners)


def found(tick: int, owner: str, store: str, qty: int, since: int, until: int) -> Event:
    return at(
        tick, "loss_discovered", owner=owner, store=store, items={"berries": qty},
        since_tick=since, until_tick=until,
    )  # fmt: skip


def told(tick: int, actor: str, about: str, chain: list[str], accusation: bool = False) -> Event:
    return at(
        tick, "reported", actor=actor, listener="dov", about=about, act="took_from",
        victim="cora", say="s", accusation=accusation, chain=chain,
    )  # fmt: skip


def accused(tick: int, actor: str, about: str, act: str = "took_from") -> Event:
    return at(tick, "accused", actor=actor, listener=None, about=about, act=act, victim="cora")


LOG = [
    at(1, "plan_made", actor="hugo", template="opportunist", model=None),
    at(2, "plan_made", actor="elin", template="v1", model="m"),
    take(3, "hugo", "b1", 3, ["cora"]),
    take(4, "hugo", "b1", 2, ["cora"]),  # the same job: no plan_made of its own
    take(5, "elin", "b2", 1, ["bram"]),
    take(6, "dov", "b3", 1, []),  # never planned; a store nobody owns
    found(10, "cora", "b1", 5, 0, 10),
    at(11, "intervened", actor="bram", target="elin", work="take", ident="berries", store="b2"),
    told(20, "elin", "hugo", []),  # true, first-hand
    told(21, "bram", "hugo", ["elin", "zed", "yan"]),  # true, third hand
    told(22, "bram", "elin", ["x"]),  # elin took from bram's store, not cora's: false
    told(23, "bram", "hugo", [], accusation=True),  # an accusing report counts as an accusation
    accused(24, "elin", "hugo"),  # true
    accused(25, "elin", "hugo", act="other"),  # unverifiable
    accused(26, "hugo", "dov"),  # false: dov's take was from no one's store
    at(30, "trust_changed", holder="elin", other="hugo", source="witnessed", delta=-0.2),
    at(31, "trust_changed", holder="bram", other="hugo", source="hearsay", delta=-0.15),
    at(32, "trust_changed", holder="cora", other="hugo", source="witnessed", delta=-0.3),
    at(33, "trust_changed", holder="cora", other="hugo", source="hearsay", delta=-0.1),
    at(40, "watch_started", actor="bram", mode="guard", target="b2"),
    at(42, "watch_ended", actor="bram", mode="guard", target="b2", reason="done"),
    at(43, "watch_started", actor="elin", mode="patrol", target="b2"),
    at(45, "watch_ended", actor="elin", mode="patrol", target="b2", reason="done"),
    at(46, "watch_started", actor="elin", mode="keep_watch", target=None),
    at(47, "watch_ended", actor="elin", mode="keep_watch", target=None, reason="done"),
    at(70, "watch_started", actor="cora", mode="guard", target="b1"),  # open: ends at her death
    at(74, "died", villager="cora", cause="old_age"),
    at(
        80, "watch_started", actor="hugo", mode="patrol", target="b1"
    ),  # open: ends at the run's end
    at(90, "watch_started", actor="dov", mode="guard", target="b3"),
    at(92, "watch_started", actor="dov", mode="guard", target="b3"),  # replaces the one before
    at(100, "died", villager="dov", cause="old_age"),
]


@pytest.mark.req("REQ-EXP-010")
def test_m3b_metrics_rows() -> None:
    """AC3: on a synthetic log every M3b metric has its expected value, per model group."""
    got = metrics(LOG)
    expect = {
        "m3b.llama.thefts.opportunist": 2.0,  # hugo's plan, and the second take of the job
        "m3b.llama.thefts.other": 0.0,
        "m3b.mistral.thefts.opportunist": 0.0,
        "m3b.mistral.thefts.other": 1.0,  # elin's latest plan has another template
        "m3b.scripted.thefts.other": 1.0,  # no plan at all
        "m3b.scripted.thefts.opportunist": 0.0,
        "m3b.llama.losses.discovered": 1.0,
        "m3b.mistral.losses.discovered": 0.0,
        "m3b.llama.losses.undiscovered": 0.0,  # cora's 5 berries cover both takes (3 + 2)
        "m3b.mistral.losses.undiscovered": 1.0,  # bram's b2, never found
        "m3b.unassigned.losses.undiscovered": 1.0,  # b3 has no owner to name a group
        "m3b.mistral.reports.true": 2.0,
        "m3b.mistral.reports.false": 1.0,
        "m3b.mistral.reports.unverifiable": 0.0,
        "m3b.llama.reports.true": 0.0,
        "m3b.mistral.chain.mean": 1.0,  # (0 + 3 + 1 + 0) / 4 over bram's and elin's reports
        "m3b.mistral.chain.max": 3.0,
        "m3b.llama.chain.max": 0.0,
        "m3b.llama.chain.mean": 0.0,
        "m3b.mistral.accusations.true": 1.0,
        "m3b.mistral.accusations.unverifiable": 1.0,
        "m3b.mistral.accusations.false": 0.0,
        "m3b.llama.accusations.false": 1.0,
        "m3b.llama.trust.witnessed": -0.3,
        "m3b.llama.trust.hearsay": -0.1,
        "m3b.mistral.trust.witnessed": -0.2,
        "m3b.mistral.trust.hearsay": -0.15,
        "m3b.mistral.interventions": 1.0,
        "m3b.llama.interventions": 0.0,
        "m3b.mistral.hours.guard": 1.0,  # bram: 2 ticks of 30 minutes
        "m3b.mistral.hours.patrol": 1.0,  # elin: 2 ticks; keep_watch is neither
        "m3b.llama.hours.guard": 2.0,  # cora's watch never ended: closed at her death, 4 ticks
        "m3b.llama.hours.patrol": 10.0,  # hugo's: closed at the last tick (100), 20 ticks
        "m3b.scripted.hours.guard": 5.0,  # dov: 2 ticks, then the replacement till his death, 8
        "m3b.scripted.hours.patrol": 0.0,
    }
    assert {k: got[k] for k in expect} == pytest.approx(expect)


@pytest.mark.req("REQ-EXP-010")
def test_m3b_metrics_cover_every_group_with_zeros() -> None:
    """AC3: every metric is present for every group, zero when nothing happened, and rows come
    in a stable order."""
    rows = m3b_metrics([at(5, "died", villager="x")], GROUPS, per_day=PER_DAY, tick_minutes=30)
    names = [r.metric for r in rows]
    assert {n.split(".")[1] for n in names} == {"llama", "mistral", "scripted"}
    assert len(names) == 3 * 17
    assert all(r.value == 0.0 for r in rows)
    again = m3b_metrics([at(5, "died", villager="x")], GROUPS, per_day=PER_DAY, tick_minutes=30)
    assert names == [r.metric for r in again]
    assert m3b_metrics([], GROUPS, per_day=PER_DAY, tick_minutes=30)[0].day == 0


@pytest.mark.req("REQ-EXP-010")
def test_losses_discovered_account_for_the_takes_by_amount_store_and_window() -> None:
    """AC3: a discovery covers only takes of that store and item inside its window, oldest first
    and by quantity; a take left unaccounted for is undiscovered."""
    log = [
        take(1, "hugo", "b1", 2, ["cora"]),
        take(2, "hugo", "b1", 2, ["cora"]),
        take(3, "hugo", "b1", 2, ["cora"], item="bread"),  # another item
        take(4, "hugo", "b2", 2, ["cora"]),  # another store
        take(20, "hugo", "b1", 2, ["cora"]),  # after the window
        found(
            10, "cora", "b1", 3, 0, 10
        ),  # 3 of the first 4 berries: the first, part of the second
    ]
    assert metrics(log)["m3b.llama.losses.undiscovered"] == 3.0  # bread, b2 and the late take
    log[-1] = found(10, "cora", "b1", 2, 0, 10)  # only enough for the first take
    assert metrics(log)["m3b.llama.losses.undiscovered"] == 4.0
    shared = [
        take(1, "hugo", "b1", 2, ["cora", "elin"]),
        take(2, "hugo", "b1", 2, ["cora", "elin"]),
    ]
    one_owner = [*shared, found(10, "cora", "b1", 2, 0, 10), found(11, "elin", "b1", 2, 0, 10)]
    # each owner accounts for the first take alone: the second take is still missing
    assert metrics(one_owner)["m3b.llama.losses.undiscovered"] == 1.0


@pytest.mark.req("REQ-EXP-010")
def test_m3b_metrics_read_runs_from_before_m3b() -> None:
    """AC3: a `reported` event of an older run has no act, victim, chain or accusation flag; it
    counts as a first-hand report of an unverifiable claim, and a plan has no template."""
    old = [
        at(1, "plan_made", actor="hugo", goal="g", steps=[], reason="r", retries=0, model="m"),
        take(2, "hugo", "b1", 1, ["cora"]),
        at(3, "reported", actor="elin", listener="bram", about="hugo", say="he did it"),
    ]
    got = metrics(old)
    assert got["m3b.mistral.reports.unverifiable"] == 1.0
    assert got["m3b.mistral.chain.mean"] == 0.0
    assert got["m3b.llama.thefts.other"] == 1.0
