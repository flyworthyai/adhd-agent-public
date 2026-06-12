from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.models.task import Task
from app.services.next_action import build_next_action, choose_next_task
from app.services.safety import visible_tasks


@dataclass(frozen=True)
class RecoveryPlan:
    still_relevant: tuple[str, ...] = field(default_factory=tuple)
    expired_or_obsolete: tuple[str, ...] = field(default_factory=tuple)
    urgent: tuple[str, ...] = field(default_factory=tuple)
    parked: tuple[str, ...] = field(default_factory=tuple)
    first_restart_action: str = ""

    def render(self) -> str:
        lines = ["Reprise", "", "Still relevant:"]
        lines.extend(f"{index}. {item}" for index, item in enumerate(self.still_relevant, start=1))
        lines.extend(["", "Expired or probably obsolete:"])
        lines.extend(f"- {item}" for item in self.expired_or_obsolete or ("Rien d'évident",))
        lines.extend(["", "Urgent:"])
        lines.extend(f"- {item}" for item in self.urgent or ("Rien d'évident",))
        lines.extend(["", "Parked:"])
        lines.extend(f"- {item}" for item in self.parked or ("Rien",))
        lines.extend(["", "First restart action:", f"- {self.first_restart_action}"])
        return "\n".join(lines)


def build_recovery_plan(tasks: list[Task], today: date | None = None) -> RecoveryPlan:
    today = today or date.today()
    active = [task for task in visible_tasks(tasks) if not task.completed]

    urgent_tasks = [
        task for task in active if task.due is not None and task.due <= today and task.postponed_count < 3
    ][:3]
    parked_tasks = [task for task in active if task.postponed_count >= 3]
    relevant_tasks = [
        task for task in active if task not in urgent_tasks and task not in parked_tasks
    ][:5]

    next_task = choose_next_task(urgent_tasks or relevant_tasks or parked_tasks)
    first_action = build_next_action(next_task).action if next_task else "ouvrir Todoist Inbox 5 minutes"

    return RecoveryPlan(
        still_relevant=tuple(task.content for task in relevant_tasks[:5]),
        expired_or_obsolete=tuple(task.content for task in parked_tasks if task.postponed_count >= 5)[:3],
        urgent=tuple(task.content for task in urgent_tasks),
        parked=tuple(task.content for task in parked_tasks[:5]),
        first_restart_action=first_action,
    )
