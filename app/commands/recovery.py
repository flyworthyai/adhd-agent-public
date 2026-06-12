from __future__ import annotations

from app.commands.common import base_parser, load_tasks
from app.config import Settings
from app.storage.db import AuditStore
from app.services.recovery import build_recovery_plan


def main() -> None:
    parser = base_parser("Mode reprise après interruption.")
    args = parser.parse_args()
    settings = Settings.from_env()
    tasks = load_tasks(args, settings)
    plan = build_recovery_plan(tasks)
    AuditStore(settings.database_path).record(
        source="recovery",
        action="generate_recovery_plan",
        dry_run=True,
        confidence=1.0,
        payload={"task_count": len(tasks)},
    )
    print(plan.render())


if __name__ == "__main__":
    main()

