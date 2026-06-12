from __future__ import annotations

from dataclasses import dataclass

from app.clients.todoist import TodoistClient
from app.models.task import Task, TriageDecision
from app.services.approvals import ApprovalPolicy
from app.services.llm_triage import JsonChatClient
from app.services.next_action import build_next_action
from app.services.triage import classify_task


@dataclass(frozen=True)
class CaptureProposal:
    content: str
    destination: str
    triage: TriageDecision
    next_action: str
    status: str
    created_task_id: str | None = None

    def render(self) -> str:
        lines = [
            "Capture",
            "",
            "Saved to:",
            f"- {self.destination}",
            "",
            "Proposed triage:",
            f"- {self.triage.project} {' '.join(self.triage.labels)}".rstrip(),
            "",
            "Next action:",
            f"- {self.next_action}",
            "",
            "Status:",
            f"- {self.status}",
        ]
        if self.created_task_id:
            lines.extend(["", "Todoist task:", f"- {self.created_task_id}"])
        return "\n".join(lines)


def build_capture_proposal(
    content: str,
    *,
    llm_client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
    status: str = "Dry-run: rien ajouté à Todoist.",
    created_task_id: str | None = None,
) -> CaptureProposal:
    normalized = " ".join(content.strip().split())
    if not normalized:
        normalized = "ouvrir Todoist Inbox 5 minutes"
    task = Task(id="capture", content=normalized)
    triage = classify_task(
        task, llm_client=llm_client, allow_sensitive_llm=allow_sensitive_llm
    )
    next_action = build_next_action(task).action
    if triage.sensitive and not allow_sensitive_llm:
        next_action = "mettre l'élément en revue manuelle sans le détailler"
    return CaptureProposal(
        content=normalized,
        destination="Todoist Inbox",
        triage=triage,
        next_action=next_action,
        status=status,
        created_task_id=created_task_id,
    )


def capture_to_todoist(
    content: str,
    *,
    client: TodoistClient,
    policy: ApprovalPolicy,
    inbox_project_id: str | None = None,
    llm_client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
) -> CaptureProposal:
    if not policy.can_modify_todoist():
        return build_capture_proposal(
            content, llm_client=llm_client, allow_sensitive_llm=allow_sensitive_llm
        )
    proposal = build_capture_proposal(
        content,
        llm_client=llm_client,
        allow_sensitive_llm=allow_sensitive_llm,
        status="Ajouté à Todoist Inbox.",
    )
    task_id = client.create_task(proposal.content, project_id=inbox_project_id)
    return build_capture_proposal(
        proposal.content,
        llm_client=llm_client,
        allow_sensitive_llm=allow_sensitive_llm,
        status="Ajouté à Todoist Inbox.",
        created_task_id=task_id,
    )
