from app.models.calendar import CalendarEvent
from app.models.task import Task
from app.services.scheduling import propose_day_plan
from datetime import datetime


def test_planning_proposes_blocks_without_calendar_write() -> None:
    proposal = propose_day_plan([Task(id="1", content="avancer thèse", project="Thèse")])

    assert len(proposal.blocks) == 1
    assert "aucune écriture Agenda" in proposal.blocks[0].reason


def test_dense_calendar_keeps_margin() -> None:
    events = [
        CalendarEvent(
            id=str(index),
            title="Bloc",
            start=datetime(2026, 6, 4, 8, 0),
            end=datetime(2026, 6, 4, 9, 0),
        )
        for index in range(6)
    ]

    proposal = propose_day_plan([Task(id="1", content="avancer thèse", project="Thèse")], events)

    assert proposal.blocks == ()
    assert "dense" in proposal.avoid



def test_planning_proposes_shopping_when_list_is_long() -> None:
    proposal = propose_day_plan(
        [
            Task(id="1", content="acheter lait", project="Liste de courses"),
            Task(id="2", content="acheter pain", project="Liste de courses"),
            Task(id="3", content="acheter légumes", project="Liste de courses"),
            Task(id="4", content="Acheter deux pots de skyr"),
        ]
    )

    assert any(block.title == "Aller faire les courses" for block in proposal.blocks)
