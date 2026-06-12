from datetime import date, datetime, time

from app.models.calendar import CalendarEvent
from app.services.agenda import build_day_agenda


def test_day_agenda_filters_sorts_and_clips_events() -> None:
    agenda = build_day_agenda(
        [
            CalendarEvent(
                id="next",
                title="Demain",
                start=datetime(2026, 6, 7, 9, 0),
                end=datetime(2026, 6, 7, 10, 0),
            ),
            CalendarEvent(
                id="meeting",
                title="Réunion",
                start=datetime(2026, 6, 6, 10, 0),
                end=datetime(2026, 6, 6, 11, 0),
            ),
            CalendarEvent(
                id="overnight",
                title="Garde",
                start=datetime(2026, 6, 5, 23, 0),
                end=datetime(2026, 6, 6, 8, 0),
            ),
        ],
        day=date(2026, 6, 6),
        day_start=time(7, 0),
        day_end=time(22, 0),
    )

    assert [slot.id for slot in agenda.slots] == ["overnight", "meeting"]
    assert agenda.slots[0].start == datetime(2026, 6, 6, 7, 0)
    assert agenda.slots[0].end == datetime(2026, 6, 6, 8, 0)
    assert agenda.slots[1].render() == "10:00-11:00 · Réunion"


def test_day_agenda_render_handles_empty_day() -> None:
    agenda = build_day_agenda([], day=date(2026, 6, 6))

    assert "Agenda du 2026-06-06" in agenda.render()
    assert "Aucun événement" in agenda.render()


def test_day_agenda_computes_free_windows_with_event_buffers() -> None:
    agenda = build_day_agenda(
        [
            CalendarEvent(
                id="first",
                title="Réunion 1",
                start=datetime(2026, 6, 6, 10, 0),
                end=datetime(2026, 6, 6, 11, 0),
            ),
            CalendarEvent(
                id="second",
                title="Réunion 2",
                start=datetime(2026, 6, 6, 11, 20),
                end=datetime(2026, 6, 6, 12, 0),
            ),
        ],
        day=date(2026, 6, 6),
        day_start=time(9, 0),
        day_end=time(13, 0),
        buffer_minutes=10,
        min_window_minutes=15,
    )

    assert [(window.start, window.end) for window in agenda.free_windows] == [
        (datetime(2026, 6, 6, 9, 0), datetime(2026, 6, 6, 9, 50)),
        (datetime(2026, 6, 6, 12, 10), datetime(2026, 6, 6, 13, 0)),
    ]
    assert agenda.free_windows[0].render() == "09:00-09:50 · libre (50 min)"


def test_day_agenda_filters_tiny_free_windows() -> None:
    agenda = build_day_agenda(
        [
            CalendarEvent(
                id="busy",
                title="Bloc",
                start=datetime(2026, 6, 6, 9, 10),
                end=datetime(2026, 6, 6, 9, 50),
            ),
        ],
        day=date(2026, 6, 6),
        day_start=time(9, 0),
        day_end=time(10, 0),
        buffer_minutes=0,
        min_window_minutes=15,
    )

    assert agenda.free_windows == ()
