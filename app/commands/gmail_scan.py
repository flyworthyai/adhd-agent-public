from __future__ import annotations

import argparse
from pathlib import Path

from app.clients.gmail import GmailClient, GmailError
from app.clients.local_llm import LocalLLMClient
from app.commands.common import load_email_messages
from app.config import Settings
from app.services.email_triage import triage_emails
from app.storage.db import AuditStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan Gmail read-only et propose des tâches Todoist.")
    parser.add_argument("--fixture", type=Path, help="JSON fixture de mails")
    args = parser.parse_args()
    settings = Settings.from_env()
    audit = AuditStore(settings.database_path)

    fixture_path = args.fixture or settings.gmail_fixture_path
    if fixture_path:
        messages = load_email_messages(fixture_path)
    else:
        try:
            messages = GmailClient(settings).scan_read_only()
        except GmailError as exc:
            print(f"Gmail indisponible: {exc}")
            messages = []
    llm_client = None
    if settings.enable_local_llm:
        llm_client = LocalLLMClient(
            base_url=settings.local_llm_base_url,
            model=settings.local_llm_model,
            timeout_seconds=settings.local_llm_timeout_seconds,
        )
    decisions = triage_emails(
        messages,
        client=llm_client,
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )

    useful: list[str] = []
    proposed: list[str] = []
    manual: list[str] = []
    noise_count = 0

    for decision in decisions:
        audit.record(
            source="gmail_scan",
            action="triage_email",
            dry_run=True,
            confidence=decision.confidence or None,
            payload={
                "message_id": decision.message_id,
                "category": decision.category,
                "importance": decision.importance,
                "requires_action": decision.requires_action,
                "sensitive": decision.sensitive,
                "manual_review": decision.manual_review,
                "source": decision.source,
                "action_type": decision.action_type,
                "signal": decision.signal,
                "reason": decision.reason,
                "deadline": decision.deadline,
            },
        )
        if decision.signal == "useful_info":
            useful.append(decision.summary)
        if decision.signal == "noise":
            noise_count += 1
        if decision.manual_review:
            manual.append(decision.summary)
        if decision.signal == "action" and decision.requires_action and decision.suggested_task:
            inserted = audit.remember_dedupe_key(
                key=decision.dedupe_key,
                source="gmail_scan",
                payload={"message_id": decision.message_id},
            )
            if inserted:
                proposed.append(decision.suggested_task)

    print("Mail agent")
    print("")
    print("Actions proposées:")
    for item in proposed[:5] or ["Aucune nouvelle action"]:
        print(f"- Todoist: {item}")
    print("")
    print("Informations utiles:")
    for item in useful[:5] or ["Rien d'utile sans action immédiate"]:
        print(f"- {item}")
    print("")
    print("À revoir:")
    print(f"- {len(manual)} mail(s)")
    print("")
    print("Bruit filtré:")
    print(f"- {noise_count} mail(s)")
    print("")
    print("Dry-run: aucune tâche Todoist créée, aucun mail modifié.")


if __name__ == "__main__":
    main()
