"""Daily reflection: memories, opinion updates and goals from one call (REQ-AGT-007; ADR-0019)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from pydantic import BaseModel, ConfigDict, Field

from pericles.agents.config import MAX_IMPORTANCE, AgentConfig
from pericles.agents.memories import Embed, MemoryItem
from pericles.agents.prompt import (
    ALWAYS,
    Section,
    Template,
    _memories,
    _needs,
    _opinions,
    _traits,
    _you,
    fit,
    involved,
    render,
)
from pericles.agents.social import Social
from pericles.agents.view import View
from pericles.core.state import Villager, WorldState
from pericles.llm.types import Message

REFLECT_KIND = "reflection"
REFLECT_PARTS = ("system", "user")  # a reflection is not retried
SOURCE = "reflection"
RECENT = "Since your last reflection"
KNOWN = "Villagers you know of"


class NewMemory(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1)
    importance: int = Field(ge=1, le=MAX_IMPORTANCE)


class OpinionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    villager: str
    trust_delta: float = Field(allow_inf_nan=False)
    note: str


class Reflection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    memories: tuple[NewMemory, ...]
    opinion_updates: tuple[OpinionUpdate, ...]
    goals: tuple[str, ...]


def _name(state: WorldState, vid: str) -> str:
    if vid in state.villagers:
        return state.villagers[vid].name
    dead = state.dead.get(vid)
    return dead.name if dead is not None else vid


def _known(view: View, villager: Villager, recent: Sequence[MemoryItem], social: Social) -> Section:
    """Everyone named in `recent`, held an opinion of, family or in sight, as `Name (id)`."""
    state = view.state
    found = set(involved(view, villager, None, view.config.perception_radius))
    found.update(vid for item in recent for vid in item.about)
    found.update(social.opinions.of(villager.id))
    ids = sorted(v for v in found if v != villager.id and (v in state.villagers or v in state.dead))
    lines = tuple(f"- {_name(state, vid)} ({vid})" for vid in ids)
    return Section(KNOWN, lines or ("- none",), ALWAYS)


def reflection_messages(
    view: View, villager: Villager, social: Social, template: Template
) -> tuple[Message, Message]:
    """You, traits, needs; the most recent memories, oldest first and trimmed oldest first;
    every opinion; the villagers it knows of, with their ids; the goals."""
    config, state = view.config, view.state
    held = social.memories.of(villager.id)
    recent = held[-config.reflection_recent :] if config.reflection_recent else []
    opinions = [
        (other, _name(state, other), opinion)
        for other, opinion in sorted(social.opinions.of(villager.id).items())
    ]
    goals = tuple(f"- {g}" for g in social.goals.get(villager.id, ()))
    parts = [
        _you(view, villager),
        _traits(view, villager),
        _needs(view, villager),
        replace(_memories(view, recent, RECENT), trim_front=True),  # keep the newest
        _opinions(opinions),
        _known(view, villager, recent, social),
        Section("Your goals", goals or ("- none yet",), ALWAYS),
    ]
    system = template.system.substitute(
        name=villager.name,
        max_memories=config.reflection_max_memories,
        max_goals=config.reflection_max_goals,
    )
    frame = template.user.substitute(sections="")
    fixed = len(system) + 1 + len(frame)  # the joining newline as estimate_tokens counts it
    kept = fit(parts, config.prompt_budget_tokens, config.chars_per_token, fixed)
    user = template.user.substitute(sections=render(kept))
    return Message("system", system), Message("user", user)


def check_reflection(
    value: Reflection, villager: Villager, state: WorldState, config: AgentConfig
) -> str | None:
    """The first reason `value` cannot be applied, or None."""
    if len(value.memories) > config.reflection_max_memories:
        return f"{len(value.memories)} memories; at most {config.reflection_max_memories} allowed"
    if len(value.goals) > config.reflection_max_goals:
        return f"{len(value.goals)} goals; at most {config.reflection_max_goals} allowed"
    if any(not m.text.strip() for m in value.memories):
        return "a blank memory text"
    if any(not g.strip() for g in value.goals):
        return "a blank goal"
    seen: set[str] = set()
    for update in value.opinion_updates:
        if update.villager == villager.id:
            return f"an opinion update about yourself ({villager.id})"
        if update.villager not in state.villagers and update.villager not in state.dead:
            return f"an opinion update about unknown villager {update.villager!r}"
        if update.villager in seen:  # updates would add up past opinion_max_delta
            return f"a second opinion update about {update.villager!r}"
        seen.add(update.villager)
    return None


def apply_reflection(
    value: Reflection,
    vid: str,
    tick: int,
    social: Social,
    state: WorldState,
    config: AgentConfig,
    embed: Embed | None,
) -> None:
    """Apply a checked reflection.

    The new memories are embedded first, so a failing embedder applies nothing. Updates
    about the dead are dropped (`living_updates`); goals are cut to `reflection_goal_chars`.
    """
    social.ensure_vectors((m.text for m in value.memories), tick, embed)
    for memory in value.memories:
        item = MemoryItem(tick, memory.text, memory.importance, (), SOURCE)
        social.memories.add(vid, item, config.memory_max)
    for update in living_updates(value, state):
        social.opinions.adjust(vid, update.villager, update.trust_delta, update.note, config)
    social.goals[vid] = tuple(dict.fromkeys(g[: config.reflection_goal_chars] for g in value.goals))


def living_updates(value: Reflection, state: WorldState) -> list[OpinionUpdate]:
    """The opinion updates about living villagers; those about the dead are dropped."""
    return [u for u in value.opinion_updates if u.villager in state.villagers]
