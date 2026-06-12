import pytest

from app.models.task import Task, TriageDecision
from app.services.approvals import ApprovalPolicy
from app.services.todoist_triage import apply_todoist_plans, build_todoist_plans, normalize_label
from app.services.triage_sessions import TRIAGED_LABEL, build_apply_plans_from_session, create_triage_session
from app.storage.db import AuditStore


class FakeTodoistClient:
    def __init__(self) -> None:
        self.created_labels: list[str] = []
        self.updated_tasks: list[dict] = []

    def create_label(self, name: str) -> None:
        self.created_labels.append(name)

    def update_task(self, task_id: str, **payload) -> None:
        self.updated_tasks.append({"task_id": task_id, **payload})


def test_normalize_label_removes_at_prefix() -> None:
    assert normalize_label("@action") == "action"


def test_build_plan_requires_existing_project_and_labels() -> None:
    plans = build_todoist_plans(
        [TriageDecision(task_id="1", project="Famille", labels=("@action",), confidence=0.8)],
        projects_by_name={},
        existing_labels=set(),
    )

    assert plans[0].ready is False
    assert plans[0].missing_labels == ("action",)


def test_apply_plan_is_blocked_by_dry_run_policy() -> None:
    plans = build_todoist_plans(
        [TriageDecision(task_id="1", project="Inbox", labels=("@action",), confidence=0.8)],
        existing_labels={"action"},
    )

    with pytest.raises(ValueError):
        apply_todoist_plans(FakeTodoistClient(), plans, policy=ApprovalPolicy(dry_run=True, approval_level=1))


def test_apply_plan_updates_todoist_when_policy_allows() -> None:
    client = FakeTodoistClient()
    plans = build_todoist_plans(
        [TriageDecision(task_id="1", project="Famille", labels=("@action",), priority=2, confidence=0.8)],
        projects_by_name={"Famille": "project-1"},
        existing_labels={"action"},
    )

    applied = apply_todoist_plans(
        client,
        plans,
        policy=ApprovalPolicy(dry_run=False, approval_level=1),
    )

    assert applied == 1
    assert client.updated_tasks == [
        {
            "task_id": "1",
            "project_id": "project-1",
            "labels": ["action"],
            "priority": 2,
            "due_date": None,
        }
    ]



def test_build_plan_keeps_proposed_due_visible() -> None:
    from datetime import date

    plans = build_todoist_plans(
        [
            TriageDecision(
                task_id="1",
                project="Inbox",
                labels=("@action",),
                confidence=0.8,
                proposed_due=date(2026, 6, 8),
                proposed_due_reason="Action administrative à dater rapidement.",
            )
        ],
        existing_labels={"action"},
    )

    assert plans[0].proposed_due == date(2026, 6, 8)
    assert "Échéance proposée" in plans[0].reason



def test_apply_plan_updates_todoist_due_date_when_present() -> None:
    from datetime import date

    client = FakeTodoistClient()
    plans = build_todoist_plans(
        [
            TriageDecision(
                task_id="1",
                project="Inbox",
                labels=("@action",),
                priority=2,
                confidence=0.8,
                proposed_due=date(2026, 6, 8),
            )
        ],
        existing_labels={"action"},
    )

    applied = apply_todoist_plans(
        client,
        plans,
        policy=ApprovalPolicy(dry_run=False, approval_level=1),
    )

    assert applied == 1
    assert client.updated_tasks[0]["due_date"] == date(2026, 6, 8)



def test_session_apply_adds_triaged_label(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")
    task = Task(id="1", content="payer assurance", project="Inbox")
    base_plans = build_todoist_plans(
        [TriageDecision(task_id="1", project="Inbox", labels=("action",), confidence=0.8)],
        existing_labels={"action"},
        create_missing_labels=True,
    )
    view = create_triage_session(store, tasks=[task], plans=base_plans)

    plans = build_apply_plans_from_session(
        view,
        projects_by_name={},
        existing_labels={"action"},
        create_missing_labels=True,
        task_ids=["1"],
    )

    assert TRIAGED_LABEL in plans[0].labels
    assert TRIAGED_LABEL in plans[0].missing_labels
    assert plans[0].ready is True
