from app.models.task import Task
from app.services.approvals import ApprovalPolicy
from app.services.capture import build_capture_proposal, capture_to_todoist


class FakeTodoistClient:
    def __init__(self) -> None:
        self.created: list[dict] = []

    def create_task(self, content: str, *, project_id: str | None = None) -> str:
        self.created.append({"content": content, "project_id": project_id})
        return "task-1"


def test_capture_builds_short_actionable_proposal() -> None:
    proposal = build_capture_proposal("payer assurance maison")

    assert proposal.destination == "Todoist Inbox"
    assert proposal.triage.project == "Famille"
    assert any(fragment in proposal.next_action for fragment in ("ouvrir le relevé", "maison", "paiement"))
    assert proposal.status == "Dry-run: rien ajouté à Todoist."


def test_capture_sensitive_item_stays_manual() -> None:
    proposal = build_capture_proposal("copier mail confidentiel marine nationale")

    assert proposal.triage.sensitive is True
    assert proposal.triage.project == "Inbox"
    assert "revue manuelle" in proposal.next_action


def test_capture_to_todoist_is_blocked_by_dry_run() -> None:
    client = FakeTodoistClient()

    proposal = capture_to_todoist(
        "acheter lait",
        client=client,
        policy=ApprovalPolicy(dry_run=True, approval_level=1),
    )

    assert client.created == []
    assert proposal.created_task_id is None
    assert proposal.status == "Dry-run: rien ajouté à Todoist."


def test_capture_to_todoist_creates_task_when_approved() -> None:
    client = FakeTodoistClient()

    proposal = capture_to_todoist(
        "acheter lait",
        client=client,
        policy=ApprovalPolicy(dry_run=False, approval_level=1),
        inbox_project_id="inbox-1",
    )

    assert client.created == [{"content": "acheter lait", "project_id": "inbox-1"}]
    assert proposal.created_task_id == "task-1"
    assert proposal.status == "Ajouté à Todoist Inbox."
