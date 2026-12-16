"""The decision router: who decides, the LLM or the scorer (REQ-AGT-014 AC1)."""

import re
from pathlib import Path
from typing import Any

import pytest

import pericles
from pericles.agents.config import RouterConfig
from pericles.agents.intents import Intent
from pericles.agents.router import Route, involving, route
from pericles.core.events import Event

CONFIG = RouterConfig()
CHOICE = Intent(kind="rest", fields={}, reason="scorer")
ME, OTHER = "v1", "v2"
# `made_by` is a source ("dialogue"), never a villager id (core/exchange.py, contracts.DIALOGUE)
CONTRACT = {"id": "c1", "parties": [OTHER, ME], "made_by": "dialogue"}

# each default `llm_on_events` kind with its real payload shape (src/pericles/core emitters);
# the villager at the receiving end is `ME`, the one acting is `OTHER`
PAYLOADS: dict[str, dict[str, Any]] = {
    "gift": {"giver": OTHER, "receiver": ME, "items": {"wheat": 1}},
    "claim_made": {"actor": OTHER, "listener": ME, "about": "v3", "victim": "v4"},
    "penalty_applied": {"target": ME, "holder": OTHER},
    "detained": {"target": ME, "by": OTHER, "building": "b1"},
    "released": {"target": ME, "by": OTHER, "reason": "ordered"},
    "contract_made": {"contract": CONTRACT},
    "contract_breached": {"contract_id": "c1", "party": ME, "parties": [OTHER, ME]},
    "contract_terminated": {"contract_id": "c1", "by": OTHER, "parties": [OTHER, ME]},
    "office_seated": {"office_id": "o1", "villager": ME},
    "office_vacated": {"office_id": "o1", "villager": ME},
    "permission_used": {"holder": OTHER, "office_id": "o1", "target": ME, "to": None},
    "intervened": {"actor": OTHER, "target": ME, "work": "take"},
}


def ev(kind: str, **data: Any) -> Event:
    return Event(0, 0, kind, data)


def decide(**over: Any) -> Route:
    args: dict[str, Any] = {
        "fired": (),
        "involved": False,
        "periodic_due": False,
        "scorer_choice": CHOICE,
        "unrelieved": (),
        "config": CONFIG,
    }
    return route(**{**args, **over})


@pytest.mark.req("REQ-AGT-014")
def test_trigger_in_llm_triggers_goes_to_llm_first() -> None:
    """AC1: a fired trigger the config sends to the LLM decides, ahead of every other row."""
    got = decide(fired=("idle", "dialogue"), involved=True, periodic_due=True)
    assert got == Route("llm", "trigger:dialogue")


@pytest.mark.req("REQ-AGT-014")
def test_trigger_outside_llm_triggers_does_not_route_to_llm() -> None:
    """AC1: idle and need are the scorer's, so they fall through the table."""
    assert decide(fired=("idle", "need")) == Route("scorer", "self")


@pytest.mark.req("REQ-AGT-014")
def test_first_listed_llm_trigger_names_the_reason() -> None:
    """AC1: the reason names the first fired trigger that is in `llm_triggers`."""
    assert decide(fired=("saw_take", "dialogue")).why == "trigger:saw_take"


@pytest.mark.req("REQ-AGT-014")
def test_involved_goes_to_llm() -> None:
    """AC1: someone else's act that involves the villager goes to the LLM."""
    assert decide(involved=True, periodic_due=True) == Route("llm", "involved")


@pytest.mark.req("REQ-AGT-014")
def test_periodic_due_goes_to_llm() -> None:
    """AC1: a due periodic reconsideration goes to the LLM."""
    got = decide(periodic_due=True, unrelieved=("eat",), scorer_choice=None)
    assert got == Route("llm", "periodic")


@pytest.mark.req("REQ-AGT-014")
def test_pressing_without_relief_goes_to_llm() -> None:
    """AC1: a pressing need with no relief the scorer may choose goes to the LLM, whether the
    scorer has nothing to choose or would choose something else (work, say)."""
    assert decide(unrelieved=("eat",), scorer_choice=None) == Route("llm", "no relief: eat")
    got = decide(unrelieved=("eat", "shelter"))
    assert got == Route("llm", "no relief: eat, shelter")  # the reason names each need


@pytest.mark.req("REQ-AGT-014")
def test_nothing_to_do_goes_to_llm() -> None:
    """AC1: a scorer with nothing to choose leaves the decision to the LLM."""
    assert decide(scorer_choice=None) == Route("llm", "nothing to do")


@pytest.mark.req("REQ-AGT-014")
def test_otherwise_the_scorer_decides() -> None:
    """AC1: nothing else applies, so the villager's own moment is the scorer's."""
    assert decide() == Route("scorer", "self")


@pytest.mark.req("REQ-AGT-014")
def test_custom_llm_triggers_are_honoured() -> None:
    """AC1: `llm_triggers` is read from the config, not fixed."""
    config = RouterConfig(llm_triggers=("idle",))
    assert decide(fired=("idle",), config=config) == Route("llm", "trigger:idle")
    assert decide(fired=("dialogue",), config=config).by == "scorer"


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize("kind", RouterConfig().llm_on_events)
def test_involving_each_default_kind(kind: str) -> None:
    """AC1: every default `llm_on_events` kind, in its real payload shape, involves the villager
    it names and not the one who acts."""
    events = [ev(kind, **PAYLOADS[kind])]
    kinds = RouterConfig().llm_on_events
    assert involving(events, ME, kinds)
    # a new contract and a breach bind both parties, the proposer included
    if kind not in {"contract_made", "contract_breached"}:
        assert not involving(events, OTHER, kinds)
    else:
        assert involving(events, OTHER, kinds)
    assert not involving(events, "v9", kinds)


@pytest.mark.req("REQ-AGT-014")
def test_every_default_kind_has_a_payload() -> None:
    """AC1: the payload table covers exactly the default kinds."""
    assert set(PAYLOADS) == set(RouterConfig().llm_on_events)


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize("kind", ["gift", "claim_made", "intervened", "released", "detained"])
def test_actor_is_not_involved_in_own_act(kind: str) -> None:
    """AC1: the actor of an act is not involved in it."""
    events = [ev(kind, **PAYLOADS[kind])]
    actor = PAYLOADS[kind].get("actor") or PAYLOADS[kind].get("giver") or OTHER
    assert not involving(events, actor, RouterConfig().llm_on_events)


@pytest.mark.req("REQ-AGT-014")
def test_involving_ignores_own_acts() -> None:
    """AC1: a gift event whose actor is the villager is not involving, even when it names them."""
    event = ev("gift", actor=ME, receiver="v3", target=ME)
    assert not involving([event], ME, ("gift",))


@pytest.mark.req("REQ-AGT-014")
def test_self_target_is_not_involving() -> None:
    """AC1: an actor who also names themselves as target is not involved."""
    assert not involving([ev("intervened", actor=ME, target=ME)], ME, ("intervened",))


@pytest.mark.req("REQ-AGT-014")
def test_contract_terminated_by_self_is_not_involving() -> None:
    """AC1: the party who ended a contract is not involved by it; the other party is."""
    event = ev("contract_terminated", by=ME, parties=[ME, OTHER])
    assert not involving([event], ME, ("contract_terminated",))
    assert involving([event], OTHER, ("contract_terminated",))


@pytest.mark.req("REQ-AGT-014")
def test_involving_only_listed_kinds() -> None:
    """AC1: an event of a kind not listed does not involve."""
    event = ev("gift", **PAYLOADS["gift"])
    assert not involving([event], ME, ("claim_made",))
    assert not involving([event], ME, ())
    assert not involving([], ME, ("gift",))


@pytest.mark.req("REQ-AGT-014")
def test_involving_any_event_of_several() -> None:
    """AC1: one involving event among others is enough."""
    events = [ev("gift", giver="v5", receiver="v6"), ev("gift", **PAYLOADS["gift"])]
    assert involving(events, ME, ("gift",))


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize(
    "field", ["target", "victim", "about", "to", "villager", "receiver", "listener"]
)
def test_involving_each_scalar_field(field: str) -> None:
    """AC1: each field that can name an affected villager does."""
    assert involving([ev("x", actor=OTHER, **{field: ME})], ME, ("x",))


@pytest.mark.req("REQ-AGT-014")
def test_involving_parties_list() -> None:
    """AC1: a list of parties involves each member."""
    assert involving([ev("x", parties=[OTHER, ME])], ME, ("x",))
    assert not involving([ev("x", parties=[OTHER, "v3"])], ME, ("x",))


@pytest.mark.req("REQ-AGT-014")
def test_involving_party_and_nested_contract() -> None:
    """AC1: `party` and the parties of a nested contract involve."""
    assert involving([ev("x", party=ME)], ME, ("x",))
    assert involving([ev("x", contract={"parties": [OTHER, ME]})], ME, ("x",))
    assert not involving([ev("x", contract={"parties": [OTHER, "v3"]})], ME, ("x",))
    assert not involving([ev("x", contract=None)], ME, ("x",))


@pytest.mark.req("REQ-AGT-014")
def test_involving_tolerates_missing_and_none_fields() -> None:
    """AC1: absent or None fields name nobody."""
    assert not involving([ev("x", target=None, to=None, parties=None)], ME, ("x",))
    assert not involving([ev("x")], ME, ("x",))


@pytest.mark.req("REQ-AGT-014")
def test_every_default_llm_event_kind_is_emitted_by_the_engine() -> None:
    """AC1: each default `llm_on_events` kind is a kind the engine really emits."""
    root = Path(pericles.__file__).parent
    found: set[str] = set()
    for path in root.rglob("*.py"):
        text = path.read_text()
        found.update(re.findall(r'\bemit\(\s*"([a-z_]+)"', text))
    assert set(RouterConfig().llm_on_events) <= found


@pytest.mark.req("REQ-AGT-014")
def test_unlisted_or_own_events_do_not_hide_later_involving_ones() -> None:
    """AC1: an unlisted event, or the villager's own act, before an involving event is skipped."""
    involving_event = ev("gift", **PAYLOADS["gift"])
    unlisted = ev("claim_made", **PAYLOADS["claim_made"])
    own = ev("gift", giver=ME, receiver=ME)
    assert involving([unlisted, involving_event], ME, ("gift",))
    assert involving([own, involving_event], ME, ("gift",))
    own_term = ev("contract_terminated", by=ME, parties=[ME, OTHER])
    assert involving([own_term, involving_event], ME, ("gift", "contract_terminated"))
