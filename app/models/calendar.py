from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime




@dataclass(frozen=True)
class CalendarSource:
    id: str
    summary: str
    primary: bool = False
    selected: bool = False
    access_role: str = ""
    background_color: str = ""


@dataclass(frozen=True)
class CalendarEvent:
    id: str
    title: str
    start: datetime
    end: datetime
    calendar: str = "default"


@dataclass(frozen=True)
class PlanningBlock:
    title: str
    duration_minutes: int
    reason: str


@dataclass(frozen=True)
class AgendaSlot:
    id: str
    title: str
    start: datetime
    end: datetime
    calendar: str = "default"

    @property
    def duration_minutes(self) -> int:
        return max(0, int((self.end - self.start).total_seconds() // 60))

    def render(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M} · {self.title}"


@dataclass(frozen=True)
class AgendaWindow:
    start: datetime
    end: datetime

    @property
    def duration_minutes(self) -> int:
        return max(0, int((self.end - self.start).total_seconds() // 60))

    def render(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M} · libre ({self.duration_minutes} min)"


@dataclass(frozen=True)
class DayAgenda:
    day: date
    slots: tuple[AgendaSlot, ...] = field(default_factory=tuple)
    free_windows: tuple[AgendaWindow, ...] = field(default_factory=tuple)
    buffer_minutes: int = 0

    def render(self) -> str:
        lines = [f"Agenda du {self.day.isoformat()}", "", "Événements:"]
        if not self.slots:
            lines.append("- Aucun événement agenda.")
        else:
            lines.extend(f"- {slot.render()}" for slot in self.slots)
        lines.extend(["", f"Fenêtres libres (buffer {self.buffer_minutes} min):"])
        if not self.free_windows:
            lines.append("- Aucune fenêtre libre exploitable.")
        else:
            lines.extend(f"- {window.render()}" for window in self.free_windows)
        return "\n".join(lines)
