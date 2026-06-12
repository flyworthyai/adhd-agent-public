from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class EmailMessage:
    id: str
    subject: str
    sender: str = ""
    snippet: str = ""
    account: str = "gmail"
    received_at: datetime | None = None


@dataclass(frozen=True)
class EmailTriageDecision:
    message_id: str
    category: str
    importance: str
    requires_action: bool
    suggested_task: str | None = None
    deadline: str | None = None
    sensitive: bool = False
    manual_review: bool = False
    summary: str = ""
    confidence: float = 0.0
    reason: str = ""
    source: str = "rules"
    action_type: str = "none"
    signal: str = "noise"

    @property
    def dedupe_key(self) -> str:
        task_part = self.suggested_task or "manual-review"
        return f"gmail:{self.message_id}:{task_part.casefold()}"
