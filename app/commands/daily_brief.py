from __future__ import annotations

from pathlib import Path

from app.clients.calendar import CalendarClient, CalendarError
from app.commands.common import base_parser, load_calendar_events, load_tasks
from app.config import Settings
from app.services.brief import build_daily_brief
from app.storage.db import AuditStore


def main() -> None:
    parser = base_parser("Génère un brief quotidien ultra-court.")
    parser.add_argument("--calendar-fixture", type=Path, help="JSON fixture d'événements Agenda")
    args = parser.parse_args()
    settings = Settings.from_env()
    dry_run = settings.dry_run if args.dry_run is None else True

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
    brief = build_daily_brief(tasks, events)
    AuditStore(settings.database_path).record(
        source="daily_brief",
        action="generate_brief",
        dry_run=dry_run,
        confidence=1.0,
        payload={"task_count": len(tasks), "event_count": len(events), "reduced": brief.reduced},
    )
    print(brief.render())


if __name__ == "__main__":
    main()
