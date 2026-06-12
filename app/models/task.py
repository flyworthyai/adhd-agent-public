from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Task:
    id: str
    content: str
    project: str = "Inbox"
    labels: tuple[str, ...] = ()
    priority: int = 1
    due: date | None = None
    postponed_count: int = 0
    completed: bool = False


@dataclass(frozen=True)
class TriageDecision:
    task_id: str
    project: str
    content: str = ""
    labels: tuple[str, ...] = field(default_factory=tuple)
    priority: int = 1
    confidence: float = 0.0
    sensitive: bool = False
    reason: str = ""
    proposed_due: date | None = None
    proposed_due_reason: str = ""
