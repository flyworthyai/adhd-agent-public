from datetime import date

from app.clients.todoist import TodoistClient, _from_todoist_priority, _parse_todoist_due_date, _to_todoist_priority


def test_parse_todoist_due_accepts_date() -> None:
    assert _parse_todoist_due_date("2026-06-05") == date(2026, 6, 5)


def test_parse_todoist_due_accepts_datetime() -> None:
    assert _parse_todoist_due_date("2026-06-05T21:23:00") == date(2026, 6, 5)


def test_parse_task_accepts_todoist_datetime_due() -> None:
    task = TodoistClient("token")._parse_task(
        {
            "id": "1",
            "content": "payer facture",
            "project_id": "project-1",
            "labels": [],
            "priority": 1,
            "due": {"date": "2026-06-05T21:23:00"},
        },
        {"project-1": "Inbox"},
    )

    assert task.due == date(2026, 6, 5)


def test_todoist_priority_is_not_inverted() -> None:
    assert _from_todoist_priority(1) == 1
    assert _from_todoist_priority(4) == 4
    assert _to_todoist_priority(1) == 1
    assert _to_todoist_priority(4) == 4


def test_parse_task_keeps_unprioritized_todoist_task_as_priority_1() -> None:
    task = TodoistClient("token")._parse_task(
        {
            "id": "normal",
            "content": "tâche inbox normale",
            "project_id": "inbox",
            "labels": [],
            "priority": 1,
        },
        {"inbox": "Inbox"},
    )

    assert task.priority == 1
