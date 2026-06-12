from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.models.calendar import AgendaSlot, AgendaWindow, CalendarEvent, DayAgenda

DEFAULT_DAY_START = time(7, 0)
DEFAULT_DAY_END = time(22, 0)
DEFAULT_EVENT_BUFFER_MINUTES = 10
DEFAULT_MIN_WINDOW_MINUTES = 15


def build_day_agenda(
    events: list[CalendarEvent],
    *,
    day: date | None = None,
    day_start: time = DEFAULT_DAY_START,
    day_end: time = DEFAULT_DAY_END,
    buffer_minutes: int = DEFAULT_EVENT_BUFFER_MINUTES,
    min_window_minutes: int = DEFAULT_MIN_WINDOW_MINUTES,
) -> DayAgenda:
    target_day = day or date.today()
    window_start = datetime.combine(target_day, day_start)
    window_end = datetime.combine(target_day, day_end)
    slots = [
        slot
        for event in events
        if (slot := _event_to_day_slot(event, window_start, window_end)) is not None
    ]
    sorted_slots = tuple(sorted(slots, key=lambda item: (item.start, item.end, item.title.casefold())))
    return DayAgenda(
        day=target_day,
        slots=sorted_slots,
        free_windows=_free_windows(
            sorted_slots,
            window_start,
            window_end,
            buffer_minutes=max(0, buffer_minutes),
            min_window_minutes=max(0, min_window_minutes),
        ),
        buffer_minutes=max(0, buffer_minutes),
    )


def _event_to_day_slot(
    event: CalendarEvent, window_start: datetime, window_end: datetime
) -> AgendaSlot | None:
    if event.end <= window_start or event.start >= window_end:
        return None
    start = max(event.start, window_start)
    end = min(event.end, window_end)
    if end <= start:
        return None
    return AgendaSlot(
        id=event.id,
        title=event.title,
        start=start,
        end=end,
        calendar=event.calendar,
    )


def _free_windows(
    slots: tuple[AgendaSlot, ...],
    window_start: datetime,
    window_end: datetime,
    *,
    buffer_minutes: int,
    min_window_minutes: int,
) -> tuple[AgendaWindow, ...]:
    buffer = timedelta(minutes=buffer_minutes)
    busy_ranges = [
        (max(window_start, slot.start - buffer), min(window_end, slot.end + buffer))
        for slot in slots
    ]
    merged = _merge_ranges(
        [(start, end) for start, end in busy_ranges if end > start]
    )
    min_duration = timedelta(minutes=min_window_minutes)
    cursor = window_start
    windows: list[AgendaWindow] = []
    for busy_start, busy_end in merged:
        if busy_start > cursor and busy_start - cursor >= min_duration:
            windows.append(AgendaWindow(start=cursor, end=busy_start))
        if busy_end > cursor:
            cursor = busy_end
    if window_end > cursor and window_end - cursor >= min_duration:
        windows.append(AgendaWindow(start=cursor, end=window_end))
    return tuple(windows)


def _merge_ranges(ranges: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    if not ranges:
        return []
    ranges = sorted(ranges, key=lambda item: (item[0], item[1]))
    merged = [ranges[0]]
    for start, end in ranges[1:]:
        current_start, current_end = merged[-1]
        if start <= current_end:
            merged[-1] = (current_start, max(current_end, end))
        else:
            merged.append((start, end))
    return merged
