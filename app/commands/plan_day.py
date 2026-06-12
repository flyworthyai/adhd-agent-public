from __future__ import annotations

from pathlib import Path

from app.clients.calendar import CalendarClient, CalendarError
from app.commands.common import base_parser, load_calendar_events, load_tasks
from app.config import Settings
from app.services.scheduling import propose_day_plan
from app.storage.db import AuditStore


def main() -> None:
    parser = base_parser("Propose un planning sans écrire dans Google Agenda.")
    parser.add_argument("--calendar-fixture", type=Path, help="JSON fixture d'événements Agenda")
    args = parser.parse_args()
    settings = Settings.from_env()
    tasks = load_tasks(args, settings)
    fixture_path = args.calendar_fixture or settings.calendar_fixture_path
    if fixture_path:
        events = load_calendar_events(fixture_path)
    else:
        try:
            events = CalendarClient(settings).list_events_read_only()
        except CalendarError as exc:
            print(f"Agenda indisponible: {exc}")
            events = []
    proposal = propose_day_plan(tasks, events)
    AuditStore(settings.database_path).record(
        source="plan_day",
        action="propose_calendar_plan",
        dry_run=True,
        confidence=0.8,
        payload={"task_count": len(tasks), "event_count": len(events), "blocks": len(proposal.blocks)},
    )
    print(proposal.render())
    print("")
    print("Dry-run: aucun événement Google Agenda créé.")


if __name__ == "__main__":
    main()
