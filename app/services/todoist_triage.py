from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.clients.todoist import TodoistClient
from app.models.task import TriageDecision
from app.services.approvals import ApprovalPolicy


@dataclass(frozen=True)
class TodoistMutationPlan:
    task_id: str
    project: str
    project_id: str | None
    labels: tuple[str, ...]
    missing_labels: tuple[str, ...]
    priority: int
    confidence: float
    sensitive: bool
    ready: bool
    reason: str
    proposed_due: date | None = None
    proposed_due_reason: str = ""

    @property
    def normalized_labels(self) -> list[str]:
        return [normalize_label(label) for label in self.labels]


def normalize_label(label: str) -> str:
    return label.strip().lstrip("@")


def build_todoist_plans(
    decisions: list[TriageDecision],
    *,
    projects_by_name: dict[str, str] | None = None,
    existing_labels: set[str] | None = None,
    create_missing_labels: bool = False,
) -> list[TodoistMutationPlan]:
    projects_by_name = projects_by_name or {}
    existing_labels = existing_labels or set()
    plans: list[TodoistMutationPlan] = []
    for decision in decisions:
        project_id = projects_by_name.get(decision.project)
        project_ready = decision.project == "Inbox" or project_id is not None
        desired_labels = tuple(normalize_label(label) for label in decision.labels)
        missing_labels = tuple(label for label in desired_labels if label not in existing_labels)
        labels_ready = create_missing_labels or not missing_labels
        ready = project_ready and labels_ready
        reasons = [decision.reason]
        if decision.proposed_due is not None:
            reasons.append(f"Échéance proposée: {decision.proposed_due.isoformat()} ({decision.proposed_due_reason})")
        if not project_ready:
            reasons.append(f"Projet Todoist introuvable: {decision.project}")
        if missing_labels and not create_missing_labels:
            reasons.append("Labels manquants: " + ", ".join(missing_labels))
        plans.append(
            TodoistMutationPlan(
                task_id=decision.task_id,
                project=decision.project,
                project_id=project_id,
                labels=desired_labels,
                missing_labels=missing_labels,
                priority=decision.priority,
                confidence=decision.confidence,
                sensitive=decision.sensitive,
                ready=ready,
                reason=" ".join(part for part in reasons if part),
                proposed_due=decision.proposed_due,
                proposed_due_reason=decision.proposed_due_reason,
            )
        )
    return plans


def apply_todoist_plans(
    client: TodoistClient,
    plans: list[TodoistMutationPlan],
    *,
    policy: ApprovalPolicy,
    create_missing_labels: bool = False,
) -> int:
    if not policy.can_modify_todoist():
        raise ValueError("Application Todoist bloquée: dry-run actif ou approval level < 1.")

    created_labels: set[str] = set()
    applied = 0
    for plan in plans:
        if not plan.ready:
            continue
        if create_missing_labels:
            for label in plan.missing_labels:
                if label not in created_labels:
                    client.create_label(label)
                    created_labels.add(label)
        client.update_task(
            plan.task_id,
            project_id=plan.project_id,
            labels=plan.normalized_labels,
            priority=plan.priority,
            due_date=plan.proposed_due,
        )
        applied += 1
    return applied
