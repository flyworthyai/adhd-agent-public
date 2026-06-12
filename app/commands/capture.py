from __future__ import annotations

from app.clients.local_llm import LocalLLMClient
from app.clients.todoist import TodoistClient, TodoistError
from app.commands.common import base_parser
from app.config import Settings
from app.services.approvals import ApprovalPolicy
from app.services.capture import capture_to_todoist
from app.storage.db import AuditStore


def main() -> None:
    parser = base_parser("Capture une pensée vers Todoist Inbox.")
    parser.add_argument("content", nargs="+", help="Texte à capturer")
    parser.add_argument("--apply", action="store_true", help="Ajoute réellement la tâche Todoist")
    parser.add_argument("--yes", action="store_true", help="Validation humaine explicite pour --apply")
    parser.add_argument("--no-llm", action="store_true", help="Désactive le modèle local pour ce run")
    args = parser.parse_args()
    settings = Settings.from_env()
    dry_run = True if args.dry_run else settings.dry_run or not args.apply or not args.yes
    llm_client = None
    if settings.enable_local_llm and not args.no_llm:
        llm_client = LocalLLMClient(
            base_url=settings.local_llm_base_url,
            model=settings.local_llm_model,
            timeout_seconds=settings.local_llm_timeout_seconds,
        )

    proposal = capture_to_todoist(
        " ".join(args.content),
        client=TodoistClient(settings.todoist_api_token),
        policy=ApprovalPolicy(dry_run=dry_run, approval_level=settings.approval_level),
        inbox_project_id=settings.todoist_inbox_project_id,
        llm_client=llm_client,
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    AuditStore(settings.database_path).record(
        source="capture",
        action="capture_todoist_inbox",
        dry_run=dry_run,
        confidence=proposal.triage.confidence,
        user_approval="--yes" if args.apply and args.yes else None,
        payload={
            "content": proposal.content,
            "project": proposal.triage.project,
            "labels": list(proposal.triage.labels),
            "sensitive": proposal.triage.sensitive,
            "created_task_id": proposal.created_task_id,
            "llm_model": settings.local_llm_model if llm_client is not None else None,
        },
    )
    print(proposal.render())


if __name__ == "__main__":
    try:
        main()
    except TodoistError as exc:
        print(f"Todoist indisponible: {exc}")
