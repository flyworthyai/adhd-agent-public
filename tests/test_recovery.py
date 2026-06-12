from datetime import date

from app.models.task import Task
from app.services.recovery import build_recovery_plan


def test_recovery_limits_still_relevant_and_parks_stale_tasks() -> None:
    tasks = [
        Task(id=str(index), content=f"active {index}")
        for index in range(8)
    ] + [Task(id="stale", content="ancienne vague", postponed_count=4)]

    plan = build_recovery_plan(tasks, today=date(2026, 6, 4))

    assert len(plan.still_relevant) <= 5
    assert "ancienne vague" in plan.parked
    assert plan.first_restart_action


def test_recovery_marks_due_tasks_as_urgent() -> None:
    plan = build_recovery_plan(
        [Task(id="1", content="payer facture", due=date(2026, 6, 1))],
        today=date(2026, 6, 4),
    )

    assert plan.urgent == ("payer facture",)

