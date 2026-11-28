"""Knowledge passed on in dialogue after a teaching time (REQ-SOC-003)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pericles.core.context import Context, knows
from pericles.core.events import EventSink
from pericles.core.life import MINUTES_PER_HOUR
from pericles.core.state import WorldState


@dataclass(frozen=True)
class Lesson:
    teacher: str
    learner: str
    knowledge: str
    done_tick: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "teacher": self.teacher,
            "learner": self.learner,
            "knowledge": self.knowledge,
            "done_tick": self.done_tick,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Lesson:
        return cls(
            str(data["teacher"]),
            str(data["learner"]),
            str(data["knowledge"]),
            int(data["done_tick"]),
        )


def _problem(ctx: Context, state: WorldState, teacher: str, learner: str, ident: str) -> str | None:
    registry = ctx.registry
    if not (
        ident in registry.recipes or ident in registry.buildings or ident in registry.technologies
    ):
        return "not_teachable"
    if ident in state.village_knowledge:
        return "village_knowledge"
    if not knows(state, state.villagers[teacher], ident):
        return "unknown_to_teacher"
    pending = Lesson(teacher, learner, ident, 0)
    if knows(state, state.villagers[learner], ident) or any(
        (x.learner, x.knowledge) == (pending.learner, ident) for x in state.lessons
    ):
        return "already_known"
    return None


def start(
    ctx: Context,
    state: WorldState,
    teacher: str,
    learner: str,
    knowledge: str,
    dialogue: str,
    sink: EventSink,
) -> None:
    """Begin a lesson, or reject it; the learner knows `knowledge` once it is done."""
    reason = _problem(ctx, state, teacher, learner, knowledge)
    if reason is not None:
        sink.emit(
            "lesson_rejected",
            teacher=teacher,
            learner=learner,
            knowledge=knowledge,
            dialogue=dialogue,
            reason=reason,
        )
        return
    config = ctx.config
    duration = max(1, round(config.teach_hours * MINUTES_PER_HOUR / config.calendar.tick_minutes))
    done = state.tick + duration
    state.lessons.append(Lesson(teacher, learner, knowledge, done))
    sink.emit(
        "lesson_started",
        teacher=teacher,
        learner=learner,
        knowledge=knowledge,
        done_tick=done,
        dialogue=dialogue,
    )


def finish(ctx: Context, state: WorldState, sink: EventSink) -> None:
    """Complete due lessons; a lesson with a dead party is void."""
    remaining: list[Lesson] = []
    for lesson in state.lessons:
        dead = next((v for v in (lesson.teacher, lesson.learner) if v not in state.villagers), None)
        if dead is not None:
            sink.emit(
                "lesson_void",
                teacher=lesson.teacher,
                learner=lesson.learner,
                knowledge=lesson.knowledge,
                reason=f"died:{dead}",
            )
        elif lesson.done_tick <= state.tick:
            state.villagers[lesson.learner].knowledge.add(lesson.knowledge)
            sink.emit(
                "taught",
                teacher=lesson.teacher,
                learner=lesson.learner,
                knowledge=lesson.knowledge,
            )
        else:
            remaining.append(lesson)
    state.lessons = remaining
