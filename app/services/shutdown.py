from __future__ import annotations

from dataclasses import dataclass, field

from app.models.task import Task
from app.services.next_action import build_next_action, choose_next_task
from app.services.safety import visible_tasks


@dataclass(frozen=True)
class ShutdownPlan:
    completed: tuple[str, ...] = field(default_factory=tuple)
    carried_over: tuple[str, ...] = field(default_factory=tuple)
    parked: tuple[str, ...] = field(default_factory=tuple)
    first_action_tomorrow: str = ""

    def render(self) -> str:
        lines = ["Shutdown", "", "Completed:"]
        lines.extend(f"- {item}" for item in self.completed or ("Rien à journaliser",))
        lines.extend(["", "Carried over:"])
        lines.extend(f"- {item}" for item in self.carried_over or ("Rien",))
        lines.extend(["", "Parked:"])
        lines.extend(f"- {item}" for item in self.parked or ("Rien",))
        lines.extend(["", "First action tomorrow:", f"- {self.first_action_tomorrow}"])
        return "\n".join(lines)


def build_shutdown_plan(tasks: list[Task]) -> ShutdownPlan:
    safe_tasks = visible_tasks(tasks)
    completed = tuple(task.content for task in safe_tasks if task.completed)[:3]
    active = [task for task in safe_tasks if not task.completed]
    parked = tuple(task.content for task in active if task.postponed_count >= 3)[:3]
    carried_over = tuple(task.content for task in active if task.content not in parked)[:3]
    next_task = choose_next_task(active)
    first_action = build_next_action(next_task).action if next_task else "ouvrir Todoist Inbox 5 minutes"
    return ShutdownPlan(
        completed=completed,
        carried_over=carried_over,
        parked=parked,
        first_action_tomorrow=first_action,
    )
