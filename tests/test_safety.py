import pytest

from app.clients.calendar import CalendarClient
from app.clients.gmail import GmailClient
from app.services.approvals import ApprovalPolicy
from app.services.safety import assert_calendar_write_allowed, assert_email_action_allowed


def test_email_send_archive_delete_are_forbidden() -> None:
    gmail = GmailClient()

    with pytest.raises(ValueError):
        gmail.send()
    with pytest.raises(ValueError):
        gmail.archive()
    with pytest.raises(ValueError):
        gmail.delete()


def test_calendar_write_needs_explicit_approval() -> None:
    with pytest.raises(ValueError):
        assert_calendar_write_allowed(False)
    with pytest.raises(ValueError):
        CalendarClient().create_event(explicitly_approved=False)


def test_approval_policy_defaults_to_dry_run_read_only() -> None:
    policy = ApprovalPolicy()

    assert policy.can_modify_todoist() is False
    assert policy.can_create_todoist_from_email() is False
    assert policy.can_create_gmail_draft() is False
    assert policy.can_write_calendar(explicitly_approved=True) is False


def test_email_action_guard_blocks_forbidden_action() -> None:
    with pytest.raises(ValueError):
        assert_email_action_allowed("send")



from app.models.task import Task
from app.services.brief import build_daily_brief
from app.services.next_action import choose_next_task


def test_sensitive_tasks_are_hidden_from_brief() -> None:
    brief = build_daily_brief(
        [
            Task(id="1", content="préparer réunion marine nationale", priority=4),
            Task(id="2", content="payer assurance maison", priority=1),
        ]
    )

    rendered = brief.render()
    assert "marine nationale" not in rendered.casefold()
    assert "payer assurance maison" in rendered


def test_sensitive_tasks_are_not_chosen_as_next_action() -> None:
    task = choose_next_task(
        [
            Task(id="1", content="dossier confidentiel", priority=4),
            Task(id="2", content="payer assurance maison", priority=1),
        ]
    )

    assert task is not None
    assert task.id == "2"
