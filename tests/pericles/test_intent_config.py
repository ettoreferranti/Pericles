"""The M3e intent-mode settings: validation and defaults (REQ-AGT-014)."""

from typing import Any

import pytest

from pericles.agents.config import MIND_MODES, TRIGGERS, AgentConfig, RouterConfig, ScorerConfig
from pericles.experiment.settings import SettingsError, agent_config_from_mapping


@pytest.mark.req("REQ-AGT-014")
def test_intent_defaults_are_intent_mode() -> None:
    """AC4: the default mode is intent (configs pin plan); router triggers are known."""
    config = AgentConfig()
    assert config.mind_mode == "intent" and MIND_MODES == ("plan", "intent")
    assert set(config.router.llm_triggers) <= set(TRIGGERS)
    assert isinstance(config.router, RouterConfig) and isinstance(config.scorer, ScorerConfig)


@pytest.mark.req("REQ-AGT-014")
def test_unknown_mind_mode_is_a_field_error() -> None:
    """AC4: mind_mode is plan or intent; anything else names the field."""
    with pytest.raises(SettingsError, match=r"agents: mind_mode must be one of"):
        agent_config_from_mapping({"mind_mode": "dream"})
    assert agent_config_from_mapping({"mind_mode": "intent"}).mind_mode == "intent"


@pytest.mark.req("REQ-AGT-014")
def test_router_triggers_must_be_known() -> None:
    """AC1: the router's LLM triggers are among the known triggers."""
    with pytest.raises(SettingsError, match=r"router\.llm_triggers"):
        agent_config_from_mapping({"router": {"llm_triggers": ["nap"]}})
    with pytest.raises(SettingsError, match=r"router\.llm_on_events"):
        agent_config_from_mapping({"router": {"llm_on_events": [""]}})


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize("weight", ["w_need", "w_stock", "w_skill", "w_distance", "w_build"])
def test_scorer_weights_must_be_non_negative(weight: str) -> None:
    """AC2: scorer weights are finite and not negative."""
    with pytest.raises(SettingsError, match=rf"scorer\.{weight}"):
        agent_config_from_mapping({"scorer": {weight: -1.0}})
    with pytest.raises(SettingsError, match=rf"scorer\.{weight}"):
        agent_config_from_mapping({"scorer": {weight: float("inf")}})
    assert agent_config_from_mapping({"scorer": {weight: 0.0}}).scorer is not None


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize("hour", [-1, 24])
def test_scorer_night_hours_are_hours_of_day(hour: int) -> None:
    """AC2: night_from and night_to are hours of day, 0 to 23."""
    for name in ("night_from", "night_to"):
        with pytest.raises(SettingsError, match=rf"scorer\.{name}"):
            agent_config_from_mapping({"scorer": {name: hour}})


@pytest.mark.req("REQ-AGT-014")
@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"intent_watch_max_hours": 0.0}, "intent_watch_max_hours"),
        ({"router": {"fallback_rest_hours": 0.0}}, "router.fallback_rest_hours"),
        ({"router": {"fallback_rest_hours": float("nan")}}, "router.fallback_rest_hours"),
        ({"scorer": {"retry_after_hours": 0.0}}, "scorer.retry_after_hours"),
        ({"scorer": {"retry_after_hours": float("inf")}}, "scorer.retry_after_hours"),
        ({"intent_text_max_chars": 0}, "intent_text_max_chars"),
        ({"intent_reason_max_chars": 0}, "intent_reason_max_chars"),
        ({"intent_give_max_qty": 0}, "intent_give_max_qty"),
        ({"intent_menu_max_checks": 0}, "intent_menu_max_checks"),
        ({"intent_office_max_seats": 0}, "intent_office_max_seats"),
        ({"intent_office_pay_max_days": 0}, "intent_office_pay_max_days"),
        ({"intent_office_detain_hours": 0.0}, "intent_office_detain_hours"),
        ({"intent_office_detain_hours": float("inf")}, "intent_office_detain_hours"),
        ({"intent_office_spend_limit": 0}, "intent_office_spend_limit"),
        ({"intent_office_spend_every_days": 0}, "intent_office_spend_every_days"),
        ({"intent_contract_duration_days": 0}, "intent_contract_duration_days"),
        ({"intent_contract_notice_days": -1}, "intent_contract_notice_days"),
        ({"intent_template": ""}, "intent_template"),
    ],
)
def test_watch_hours_and_fallback_rest_must_be_positive(data: dict[str, Any], field: str) -> None:
    """AC3: fallback_rest_hours, the watch limit and the text limits are positive."""
    with pytest.raises(SettingsError, match=field.replace(".", r"\.")):
        agent_config_from_mapping(data)


@pytest.mark.req("REQ-AGT-013")
def test_civic_defaults_are_neutral_and_the_shipped_yaml_agrees() -> None:
    """AC1: the defaults no intention names; null is open-ended and 0 notice days is valid."""
    from pericles.experiment.defaults import default_agent_config

    c = AgentConfig()
    got = (
        c.intent_office_detain_hours,
        c.intent_office_spend_limit,
        c.intent_office_spend_every_days,
    )
    assert got == (8.0, 5, 1)
    assert (c.intent_contract_duration_days, c.intent_contract_notice_days) == (None, None)
    assert c.intent_contract_auto_pay is True and c.intent_office_pay_max_days == 7
    assert default_agent_config() == c
    set_ = agent_config_from_mapping(
        {"intent_contract_duration_days": 3, "intent_contract_notice_days": 0}
    )
    assert (set_.intent_contract_duration_days, set_.intent_contract_notice_days) == (3, 0)
