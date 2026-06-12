from __future__ import annotations

from app.clients.local_llm import LocalLLMClient
from app.clients.todoist import TodoistClient, TodoistError
from app.commands.common import base_parser, load_tasks
from app.config import Settings
from app.services.approvals import ApprovalPolicy
from app.services.todoist_triage import apply_todoist_plans, build_todoist_plans
from app.services.triage import triage_tasks
from app.storage.db import AuditStore


def main() -> None:
    parser = base_parser("Classe Todoist Inbox et propose les changements.")
    parser.add_argument("--apply", action="store_true", help="Applique les changements Todoist proposés")
    parser.add_argument("--yes", action="store_true", help="Validation humaine explicite pour --apply")
    parser.add_argument(
        "--create-missing-labels",
        action="store_true",
        help="Crée les labels Todoist absents pendant --apply",
    )
    parser.add_argument("--no-llm", action="store_true", help="Désactive le modèle local pour ce run")
    args = parser.parse_args()
    settings = Settings.from_env()
    dry_run = True if args.dry_run else settings.dry_run or not args.apply
    tasks = load_tasks(args, settings, inbox_only=True)
    llm_client = None
    if settings.enable_local_llm and not args.no_llm:
        llm_client = LocalLLMClient(
            base_url=settings.local_llm_base_url,
            model=settings.local_llm_model,
            timeout_seconds=settings.local_llm_timeout_seconds,
        )
    decisions = triage_tasks(
        tasks, llm_client=llm_client, allow_sensitive_llm=settings.allow_sensitive_llm
    )
    audit = AuditStore(settings.database_path)
    client = TodoistClient(settings.todoist_api_token)

    projects_by_name: dict[str, str] = {}
    existing_labels: set[str] = set()
    if settings.todoist_api_token and not args.fixture:
        try:
            projects_by_name = {project.name: project.id for project in client.list_projects()}
            existing_labels = client.list_labels()
        except TodoistError as exc:
            print(f"Metadata Todoist indisponible: {exc}")

    plans = build_todoist_plans(
        decisions,
        projects_by_name=projects_by_name,
        existing_labels=existing_labels,
        create_missing_labels=args.create_missing_labels,
    )

    for plan in plans:
        audit.record(
            source="todoist_triage",
            action="propose_task_triage",
            dry_run=not args.apply or dry_run,
            confidence=plan.confidence,
            payload={
                "task_id": plan.task_id,
                "project": plan.project,
                "labels": list(plan.labels),
                "missing_labels": list(plan.missing_labels),
                "priority": plan.priority,
                "sensitive": plan.sensitive,
                "ready": plan.ready,
                "proposed_due": plan.proposed_due.isoformat() if plan.proposed_due else None,
                "proposed_due_reason": plan.proposed_due_reason,
                "reason": plan.reason,
                "llm_model": settings.local_llm_model if llm_client is not None else None,
            },
        )
        labels = " ".join(f"@{label}" for label in plan.labels)
        state = "ready" if plan.ready else "review"
        due = f", due {plan.proposed_due.isoformat()}" if plan.proposed_due else ""
        print(
            f"{plan.task_id}: {plan.project} {labels} "
            f"(p{plan.priority}{due}, conf {plan.confidence:.2f}, {state})"
        )

    if not args.apply:
        print("Dry-run: aucun changement Todoist appliqué.")
        return

    if args.fixture:
        print("Application bloquée: impossible d'appliquer depuis une fixture.")
        return
    if not args.yes:
        print("Application bloquée: ajoute --yes pour confirmer explicitement.")
        return

    policy = ApprovalPolicy(dry_run=dry_run, approval_level=settings.approval_level)
    try:
        applied = apply_todoist_plans(
            client,
            plans,
            policy=policy,
            create_missing_labels=args.create_missing_labels,
        )
    except (ValueError, TodoistError) as exc:
        print(str(exc))
        return

    audit.record(
        source="todoist_triage",
        action="apply_task_triage",
        dry_run=False,
        confidence=1.0,
        user_approval="--yes",
        payload={"applied": applied},
    )
    print(f"Appliqué: {applied} tâche(s).")


if __name__ == "__main__":
    main()
