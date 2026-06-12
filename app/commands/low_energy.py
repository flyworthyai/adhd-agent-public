from __future__ import annotations

from app.commands.common import base_parser, load_tasks
from app.config import Settings
from app.services.brief import build_daily_brief


def main() -> None:
    parser = base_parser("Plan minimal jour faible énergie.")
    args = parser.parse_args()
    settings = Settings.from_env()
    brief = build_daily_brief(load_tasks(args, settings))
    obligation = brief.top_priorities[0] if brief.top_priorities else "aucune obligation claire"
    small = brief.small_actions[0] if brief.small_actions else brief.first_action
    print(
        "\n".join(
            [
                "Low energy plan",
                "",
                "One obligation:",
                f"- {obligation}",
                "",
                "One family action:",
                f"- {brief.family or 'un geste maison de 5 minutes'}",
                "",
                "One micro-action:",
                f"- {small}",
                "",
                "Ignore today:",
                "- le reste de la liste",
            ]
        )
    )


if __name__ == "__main__":
    main()
