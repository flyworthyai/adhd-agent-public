from __future__ import annotations

from dataclasses import dataclass, field

from app.models.calendar import CalendarEvent, PlanningBlock
from app.models.task import Task
from app.services.next_action import build_next_action
from app.services.triage import GROCERY_KEYWORDS
from app.services.safety import visible_tasks


@dataclass(frozen=True)
class PlanningProposal:
    blocks: tuple[PlanningBlock, ...] = field(default_factory=tuple)
    avoid: str = "Ne pas remplir plus de 60% du temps libre."

    def render(self) -> str:
        lines = ["Planning proposé", ""]
        if not self.blocks:
            lines.append("- Aucun bloc proposé aujourd'hui.")
        else:
            for block in self.blocks:
                lines.append(f"- {block.title} ({block.duration_minutes} min): {block.reason}")
        lines.extend(["", "À garder:", f"- {self.avoid}"])
        return "\n".join(lines)


def propose_day_plan(tasks: list[Task], events: list[CalendarEvent] | None = None) -> PlanningProposal:
    events = events or []
    shopping_tasks = _shopping_tasks(tasks)
    blocks: list[PlanningBlock] = []
    if len(shopping_tasks) >= 3:
        blocks.append(
            PlanningBlock(
                title="Aller faire les courses",
                duration_minutes=45,
                reason=f"Liste de courses longue: {len(shopping_tasks)} élément(s) détecté(s).",
            )
        )
    if len(events) >= 6:
        return PlanningProposal(
            blocks=tuple(blocks),
            avoid="Agenda déjà dense: garder de la marge et limiter les courses au strict nécessaire."
            if blocks
            else "Agenda déjà dense: garder de la marge.",
        )

    candidates = [
        task
        for task in visible_tasks(tasks)
        if not task.completed and task.project not in {"Inbox", "Liste de courses"}
    ][:3]
    for task in candidates:
        next_action = build_next_action(task)
        duration = 25 if task.project == "Thèse" else 15
        if task.project == "Startup":
            duration = 45
        blocks.append(
            PlanningBlock(
                title=next_action.action,
                duration_minutes=duration,
                reason="Bloc proposé, aucune écriture Agenda.",
            )
        )
    return PlanningProposal(blocks=tuple(blocks))


def _shopping_tasks(tasks: list[Task]) -> list[Task]:
    return [
        task
        for task in visible_tasks(tasks)
        if not task.completed
        and (
            task.project == "Liste de courses"
            or "@courses" in task.labels
            or any(keyword in task.content.casefold() for keyword in GROCERY_KEYWORDS)
        )
    ]
