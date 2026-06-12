from __future__ import annotations

from app.commands.common import base_parser, load_tasks
from app.config import Settings
from app.services.shutdown import build_shutdown_plan
from app.storage.db import AuditStore


def main() -> None:
    parser = base_parser("Clôture courte de la journée.")
    args = parser.parse_args()
    settings = Settings.from_env()
    tasks = load_tasks(args, settings)
    plan = build_shutdown_plan(tasks)
    AuditStore(settings.database_path).record(
        source="shutdown",
        action="generate_shutdown_plan",
        dry_run=True,
        confidence=1.0,
        payload={"task_count": len(tasks)},
    )
    print(plan.render())


if __name__ == "__main__":
    main()
