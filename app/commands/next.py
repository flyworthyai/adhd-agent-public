from __future__ import annotations

from app.commands.common import base_parser, load_tasks
from app.config import Settings
from app.storage.db import AuditStore
from app.services.next_action import build_next_action, choose_next_task


def main() -> None:
    parser = base_parser("Retourne exactement une prochaine action.")
    args = parser.parse_args()
    settings = Settings.from_env()
    tasks = load_tasks(args, settings)
    task = choose_next_task(tasks)

    if task is None:
        print(
            "\n".join(
                [
                    "Next action: ouvrir Todoist Inbox pendant 5 minutes",
                    "Duration: 5 min",
                    "Why this: point de reprise minimal.",
                    "Stop condition: s'arrêter après avoir choisi une tâche.",
                ]
            )
        )
        return

    next_action = build_next_action(task)
    AuditStore(settings.database_path).record(
        source="next",
        action="propose_next_action",
        dry_run=True,
        confidence=0.8,
        payload={"task_id": task.id},
    )
    print(next_action.render())


if __name__ == "__main__":
    main()

