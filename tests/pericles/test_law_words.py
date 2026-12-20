"""A tax or quota rule in plain words (REQ-SOC-005, REQ-SOC-007, REQ-SOC-008)."""

import pytest

from pericles.agents import law_words


def _name(office_id: str) -> str:
    return f"Name of {office_id}"


@pytest.mark.req("REQ-SOC-008")
def test_craft_tax_scope_is_in_the_words() -> None:
    """AC4 (agents): a scoped craft tax is told with its scope, so it does not read as
    village-wide; an unscoped one is unchanged."""
    rule = {"hook": "tax", "action": "craft", "item": None, "pct": 20, "beneficiary": "village",
            "scope": {"building_type": "workshop"}}  # fmt: skip
    assert law_words.terms(rule, _name) == (
        "takes 20% of everything crafted in workshop for the village store"
    )
    assert law_words.terms({**rule, "scope": {"building_tag": "craft"}}, _name) == (
        "takes 20% of everything crafted in buildings tagged craft for the village store"
    )
    assert law_words.terms({**rule, "scope": None}, _name) == (
        "takes 20% of everything crafted for the village store"
    )
