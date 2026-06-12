from __future__ import annotations

from app.models.task import Task

SENSITIVE_KEYWORDS = {
    "classifié",
    "classified",
    "confidentiel",
    "secret",
    "opération",
    "operation",
    "ops",
    "otan",
    "marine nationale",
    "industriel protégé",
    "restricted",
}


def is_sensitive_text(text: str) -> bool:
    normalized = text.casefold()
    return any(keyword in normalized for keyword in SENSITIVE_KEYWORDS)


def is_sensitive_task(task: Task) -> bool:
    return is_sensitive_text(task.content) or "@sensible" in task.labels


def visible_tasks(tasks: list[Task]) -> list[Task]:
    return [task for task in tasks if not is_sensitive_task(task)]


def assert_email_action_allowed(action: str) -> None:
    forbidden = {"send", "delete", "archive", "mark_read", "forward"}
    if action in forbidden:
        raise ValueError(f"Action Gmail interdite au MVP: {action}")


def assert_calendar_write_allowed(approved: bool) -> None:
    if not approved:
        raise ValueError("Modification Google Agenda bloquée sans validation explicite.")
