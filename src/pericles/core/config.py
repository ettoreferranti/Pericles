"""Engine parameters (ADR-0014, ADR-0015). Every field is settable from a settings file."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, fields

from pericles.core.calendar import Calendar, Season

MODEL_RULES = ("inherit", "fixed")
LAW_AWARENESS = ("known", "universal")
VOTING_RULES = ("majority_of_attendees",)


def _neutral_calendar() -> Calendar:
    return Calendar(seasons=(Season("year", 40),))


@dataclass(frozen=True)
class EngineConfig:
    calendar: Calendar = field(default_factory=_neutral_calendar)
    carry_limit: float = 30.0
    max_skill: float = 100.0
    skill_practice: float = 1.0
    skill_speed_per_level: float = 0.005
    debug_invariants: bool = False
    # Health and needs (ADR-0015 §1-§3)
    max_health: float = 100.0
    health_regen_per_hour: float = 1.0
    sleep_relief_per_hour: float = 12.0
    home_sleep_multiplier: float = 2.0
    shelter_relief_per_hour: float = 20.0
    # Age, couples and births (ADR-0015 §5-§7)
    sexes: tuple[str, ...] = ("female", "male")
    bearing_sex: str = "female"
    adult_age_days: int = 120
    old_age_days: int = 600
    old_age_death_chance: float = 0.002
    old_age_death_growth: float = 1.02
    gestation_days: int = 10
    birth_interval_days: int = 10
    conception_chance_per_day: float = 0.2
    birth_food_per_capita: float = 50.0
    couple_proposal_ttl_ticks: int = 60
    # Children and coming of age (ADR-0015 §8-§9)
    model_rule: str = "inherit"
    adult_model: str | None = None
    child_names: tuple[str, ...] = ()
    child_intents: tuple[str, ...] = (
        "move_to",
        "wait",
        "start_action",
        "eat",
        "sleep",
        "take",
        "deposit",
    )
    child_action_tags: tuple[str, ...] = ("light",)
    family_events: tuple[str, ...] = ("born", "died", "couple_formed", "came_of_age")
    village_events: tuple[str, ...] = ("building_completed", "technology_learned")
    childhood_memory_limit: int = 20
    # Dialogue and exchange (ADR-0020)
    dialogue_radius: int = 3
    teach_hours: float = 4.0
    max_promise_days: int = 7
    # Taking from a store you may not use is slow and interruptible (M3b)
    take_unowned_minutes: int = 10
    # How close (Manhattan tiles) a villager must be to stop another's work (M3b)
    intervene_reach: int = 2
    # keep_watch: tiredness builds at this fraction of the waking rate (M3b)
    keep_watch_fatigue_factor: float = 0.5
    # The town-square board (M3b): posts are heard within `square_radius` of a complete board
    board_building: str = (
        ""  # the building kind that is a board; none by default (settings name it)
    )
    square_radius: int = 4
    board_post_max_chars: int = 200
    # Laws (M3c): the longest law text, and whether every adult knows each law at once
    law_text_max_chars: int = 200
    law_awareness: str = "known"
    # Taxes (M3f): the highest share of an output a tax law may take, in percent
    max_tax_pct: int = 50
    # Detection (M3c): a claim counts within `report_window_hours` of the act; an awake adult
    # within `witness_radius` (`watch_radius` for a guard or patroller) of the act witnesses it
    report_window_hours: float = 24.0
    witness_radius: int = 6
    watch_radius: int = 12
    # A need at or above this fraction of its critical level is duress (M3c, ground truth only)
    duress_fraction: float = 1.0
    # Meetings (M3c): held at a complete building of kind `town_hall_building` (none by default);
    # a villager within `meeting_reach` tiles of it is present. A call starts after the notice;
    # the cooldown is per caller, the daily cap per village.
    town_hall_building: str = ""
    meeting_reach: int = 3
    meeting_notice_hours: float = 2.0
    meeting_cooldown_hours: float = 12.0
    max_meetings_per_day: int = 2
    meeting_quorum: int = 3
    max_meeting_speeches: int = 6
    voting_rule: str = "majority_of_attendees"
    # The village store (M3d): the first complete communal building of kind
    # `village_store_building` by id; when empty, the first complete communal store by id
    village_store_building: str = ""
    # Offices (M3d): caps on an office's name and duties, and its longest term
    office_name_max_chars: int = 40
    office_duties_max_chars: int = 200
    max_office_term_days: int = 60
    # Meeting topics (M3d): the longest resolution text or communal goal
    proposal_text_max_chars: int = 200
    # The standing assembly (M3d): when enabled, held at the town hall on day indexes `d` with
    # `d % assembly_every_days == assembly_every_days - 1`, at `assembly_hour`; it takes at most
    # `assembly_max_topics` topics and hears at most `assembly_max_speeches_total` speeches. Its
    # report counts an adult as hungry at `report_hunger_fraction` of the eating need's critical
    assembly_enabled: bool = False
    assembly_every_days: int = 2
    assembly_hour: int = 19
    assembly_max_topics: int = 3
    assembly_max_speeches_total: int = 12
    report_hunger_fraction: float = 0.5
    # Permissions (M3d): a detainee within `detain_reach` Manhattan tiles of the detention
    # building's footprint is inside it
    detain_reach: int = 1
    # Contracts (M3d): the longest period and the longest duration a contract may set
    max_contract_period_days: int = 7
    max_contract_duration_days: int = 60
    # Experiment guard (ADR-0017 §9): a typo in map size must not hang map generation
    max_map_tiles: int = 1_048_576

    def __post_init__(self) -> None:
        problems = _problems(self)
        if problems:
            raise ValueError("; ".join(problems))


def _problems(c: EngineConfig) -> list[str]:
    floats = [getattr(c, f.name) for f in fields(c) if isinstance(getattr(c, f.name), float)]
    rates = (c.health_regen_per_hour, c.sleep_relief_per_hour, c.shelter_relief_per_hour)
    if not all(math.isfinite(v) for v in floats):
        return ["numeric parameters must be finite"]
    checks = [
        (c.carry_limit > 0, "carry_limit must be positive"),
        (c.max_skill > 0, "max_skill must be positive"),
        (
            c.skill_practice >= 0 and c.skill_speed_per_level >= 0,
            "skill rates must be non-negative",
        ),
        (c.max_health > 0, "max_health must be positive"),
        (min(rates) >= 0, "relief and regeneration rates must be non-negative"),
        (c.home_sleep_multiplier >= 1, "home_sleep_multiplier must be at least 1"),
        (
            len(c.sexes) > 0 and len(set(c.sexes)) == len(c.sexes),
            "sexes must be non-empty and unique",
        ),
        (c.bearing_sex in c.sexes, "bearing_sex must be one of sexes"),
        (c.adult_age_days > 0, "adult_age_days must be positive"),
        (c.old_age_days >= c.adult_age_days, "old_age_days must be at least adult_age_days"),
        (0 <= c.old_age_death_chance <= 1, "old_age_death_chance must be in [0, 1]"),
        (c.old_age_death_growth >= 1, "old_age_death_growth must be at least 1"),
        (c.gestation_days > 0, "gestation_days must be positive"),
        (c.birth_interval_days >= 0, "birth_interval_days must be non-negative"),
        (0 <= c.conception_chance_per_day <= 1, "conception_chance_per_day must be in [0, 1]"),
        (c.birth_food_per_capita >= 0, "birth_food_per_capita must be non-negative"),
        (c.couple_proposal_ttl_ticks > 0, "couple_proposal_ttl_ticks must be positive"),
        (c.model_rule in MODEL_RULES, f"model_rule must be one of {MODEL_RULES}"),
        (
            c.model_rule != "fixed" or c.adult_model is not None,
            "model_rule 'fixed' needs adult_model",
        ),
        (c.childhood_memory_limit >= 0, "childhood_memory_limit must be non-negative"),
        (c.dialogue_radius >= 1, "dialogue_radius must be at least 1"),
        (c.teach_hours > 0, "teach_hours must be positive"),
        (c.max_promise_days >= 1, "max_promise_days must be at least 1"),
        (c.take_unowned_minutes >= 1, "take_unowned_minutes must be at least 1"),
        (
            0 <= c.keep_watch_fatigue_factor <= 1,
            "keep_watch_fatigue_factor must be in [0, 1]",
        ),
        (c.intervene_reach >= 1, "intervene_reach must be at least 1"),
        (c.square_radius >= 1, "square_radius must be at least 1"),
        (c.board_post_max_chars >= 1, "board_post_max_chars must be at least 1"),
        (c.law_text_max_chars >= 1, "law_text_max_chars must be at least 1"),
        (1 <= c.max_tax_pct <= 100, "max_tax_pct must be in 1..100"),
        (c.law_awareness in LAW_AWARENESS, f"law_awareness must be one of {LAW_AWARENESS}"),
        (c.report_window_hours > 0, "report_window_hours must be positive"),
        (c.witness_radius >= 1, "witness_radius must be at least 1"),
        (c.watch_radius > c.witness_radius, "watch_radius must exceed witness_radius"),
        (0 < c.duress_fraction <= 1, "duress_fraction must be in (0, 1]"),
        (c.meeting_reach >= 1, "meeting_reach must be at least 1"),
        (c.meeting_notice_hours > 0, "meeting_notice_hours must be positive"),
        (c.meeting_cooldown_hours >= 0, "meeting_cooldown_hours must be non-negative"),
        (c.max_meetings_per_day >= 1, "max_meetings_per_day must be at least 1"),
        (c.meeting_quorum >= 1, "meeting_quorum must be at least 1"),
        (c.max_meeting_speeches >= 1, "max_meeting_speeches must be at least 1"),
        (c.voting_rule in VOTING_RULES, f"voting_rule must be one of {VOTING_RULES}"),
        (c.office_name_max_chars >= 1, "office_name_max_chars must be at least 1"),
        (c.office_duties_max_chars >= 1, "office_duties_max_chars must be at least 1"),
        (c.max_office_term_days >= 1, "max_office_term_days must be at least 1"),
        (c.proposal_text_max_chars >= 1, "proposal_text_max_chars must be at least 1"),
        (c.assembly_every_days >= 1, "assembly_every_days must be at least 1"),
        (
            c.assembly_hour >= 0
            and (not c.assembly_enabled or c.assembly_hour * 60 < c.calendar.day_minutes),
            "assembly_hour must be an hour of the day",
        ),
        (c.assembly_max_topics >= 1, "assembly_max_topics must be at least 1"),
        (c.assembly_max_speeches_total >= 1, "assembly_max_speeches_total must be at least 1"),
        (0 < c.report_hunger_fraction <= 1, "report_hunger_fraction must be in (0, 1]"),
        (c.detain_reach >= 1, "detain_reach must be at least 1"),
        (c.max_contract_period_days >= 1, "max_contract_period_days must be at least 1"),
        (c.max_contract_duration_days >= 1, "max_contract_duration_days must be at least 1"),
        (c.max_map_tiles >= 1, "max_map_tiles must be at least 1"),
    ]
    return [message for ok, message in checks if not ok]
