from datetime import date

from app.models.task import Task
from app.services.brief import build_daily_brief


def test_daily_brief_respects_hard_limits() -> None:
    tasks = [
        Task(id=str(index), content=f"tâche {index}", priority=1, due=date(2026, 6, index))
        for index in range(1, 9)
    ]

    brief = build_daily_brief(tasks)

    assert len(brief.top_priorities) <= 3
    assert len(brief.small_actions) <= 3
    assert brief.avoid
    assert brief.first_action
    assert brief.reduced is True


def test_daily_brief_keeps_one_family_point() -> None:
    brief = build_daily_brief([Task(id="1", content="ranger sac crèche", project="Famille")])

    assert brief.family == "ranger sac crèche"




def test_daily_brief_includes_agenda_and_global_context() -> None:
    from datetime import datetime

    from app.models.calendar import CalendarEvent

    tasks = [
        Task(id="1", content="payer assurance", project="Finances", due=date(2026, 6, 4), priority=3),
        Task(id="2", content="avancer thèse", project="Thèse", due=date(2026, 6, 5), priority=3),
        Task(id="3", content="ranger sac", project="Famille", priority=1),
    ]
    events = [
        CalendarEvent(
            id="e1",
            title="RDV médecin",
            start=datetime(2026, 6, 5, 9, 0),
            end=datetime(2026, 6, 5, 9, 30),
            calendar="Santé",
        )
    ]

    brief = build_daily_brief(tasks, events, today=date(2026, 6, 5))
    rendered = brief.render()

    assert "Agenda:" in rendered
    assert "09:00-09:30 · RDV médecin" in rendered
    assert "Contexte tâches:" in rendered
    assert "3 tâche(s) actives" in rendered
    assert "En retard: payer assurance" in rendered
    assert "Aujourd'hui: avancer thèse" in rendered



def test_daily_brief_matches_user_priorities_to_tasks() -> None:
    tasks = [
        Task(id="1", content="faire les courses", project="Liste de courses", priority=1),
        Task(id="2", content="traiter dossier assurance", project="Administratif", priority=1),
    ]

    brief = build_daily_brief(tasks, today=date(2026, 6, 5), user_priorities=("je dois absolument faire les courses",))
    rendered = brief.render()

    assert "Tes priorités déclarées" in rendered
    assert "faire les courses" in rendered
    assert brief.top_priorities[0] == "faire les courses"
