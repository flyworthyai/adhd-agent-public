from app.models.task import Task
from app.services.next_action import build_next_action, choose_next_task


def test_next_action_has_exact_expected_fields() -> None:
    rendered = build_next_action(Task(id="1", content="avancer thèse")).render().splitlines()

    assert len(rendered) == 4
    assert rendered[0].startswith("Next action:")
    assert rendered[1].startswith("Duration:")
    assert rendered[2].startswith("Why this:")
    assert rendered[3].startswith("Stop condition:")


def test_choose_next_task_prefers_due_then_priority() -> None:
    task = choose_next_task(
        [
            Task(id="later", content="plus tard", priority=4),
            Task(id="now", content="urgent", priority=1),
        ]
    )

    assert task is not None
    assert task.id == "later"

