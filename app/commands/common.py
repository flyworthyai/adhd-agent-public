from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.clients.todoist import TodoistClient, TodoistError
from app.config import Settings
from app.models.calendar import CalendarEvent
from app.models.email import EmailMessage
from app.models.task import Task


def base_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--fixture", type=Path, help="JSON fixture de tâches Todoist")
    parser.add_argument("--dry-run", action="store_true", default=None, help="Force le dry-run")
    return parser


def load_tasks(
    args: argparse.Namespace,
    settings: Settings,
    *,
    inbox_only: bool = False,
) -> list[Task]:
    fixture_path = getattr(args, "fixture", None) or settings.todoist_fixture_path
    if fixture_path:
        tasks = parse_tasks(json.loads(fixture_path.read_text(encoding="utf-8")))
        return _inbox_tasks(tasks) if inbox_only else tasks
    if not settings.enable_todoist:
        return []
    try:
        project_id = settings.todoist_inbox_project_id if inbox_only else None
        tasks = TodoistClient(settings.todoist_api_token).list_tasks(project_id)
        return _inbox_tasks(tasks) if inbox_only else tasks
    except TodoistError as exc:
        print(f"Todoist indisponible: {exc}")
        return []


def _inbox_tasks(tasks: list[Task]) -> list[Task]:
    return [task for task in tasks if task.project.casefold() == "inbox"]


def parse_tasks(items: list[dict[str, Any]]) -> list[Task]:
    tasks: list[Task] = []
    for item in items:
        due = item.get("due")
        due_date = date.fromisoformat(due) if isinstance(due, str) and due else None
        tasks.append(
            Task(
                id=str(item["id"]),
                content=str(item["content"]),
                project=str(item.get("project", "Inbox")),
                labels=tuple(item.get("labels", [])),
                priority=int(item.get("priority", 1)),
                due=due_date,
                postponed_count=int(item.get("postponed_count", 0)),
                completed=bool(item.get("completed", False)),
            )
        )
    return tasks


def parse_email_messages(items: list[dict[str, Any]]) -> list[EmailMessage]:
    messages: list[EmailMessage] = []
    for item in items:
        received_at = item.get("received_at")
        parsed_received = datetime.fromisoformat(received_at) if received_at else None
        messages.append(
            EmailMessage(
                id=str(item["id"]),
                subject=str(item.get("subject", "")),
                sender=str(item.get("sender", "")),
                snippet=str(item.get("snippet", "")),
                account=str(item.get("account", "gmail")),
                received_at=parsed_received,
            )
        )
    return messages


def load_email_messages(path: Path | None) -> list[EmailMessage]:
    if path is None:
        return []
    return parse_email_messages(json.loads(path.read_text(encoding="utf-8")))


def parse_calendar_events(items: list[dict[str, Any]]) -> list[CalendarEvent]:
    events: list[CalendarEvent] = []
    for item in items:
        events.append(
            CalendarEvent(
                id=str(item["id"]),
                title=str(item.get("title", "")),
                start=datetime.fromisoformat(str(item["start"])),
                end=datetime.fromisoformat(str(item["end"])),
                calendar=str(item.get("calendar", "default")),
            )
        )
    return events


def load_calendar_events(path: Path | None) -> list[CalendarEvent]:
    if path is None:
        return []
    return parse_calendar_events(json.loads(path.read_text(encoding="utf-8")))
