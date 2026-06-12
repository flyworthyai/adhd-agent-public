from app.models.task import Task
from app.services.shutdown import build_shutdown_plan


def test_shutdown_returns_one_first_action_tomorrow() -> None:
    plan = build_shutdown_plan(
        [
            Task(id="1", content="terminé", completed=True),
            Task(id="2", content="avancer thèse"),
            Task(id="3", content="tâche stale", postponed_count=4),
        ]
    )

    assert plan.completed == ("terminé",)
    assert plan.parked == ("tâche stale",)
    assert plan.first_action_tomorrow
    assert plan.render().count("First action tomorrow:") == 1
