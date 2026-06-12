from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalPolicy:
    dry_run: bool = True
    approval_level: int = 0

    def can_modify_todoist(self) -> bool:
        return not self.dry_run and self.approval_level >= 1

    def can_create_todoist_from_email(self) -> bool:
        return not self.dry_run and self.approval_level >= 2

    def can_create_gmail_draft(self) -> bool:
        return not self.dry_run and self.approval_level >= 3

    def can_write_calendar(self, explicitly_approved: bool) -> bool:
        return not self.dry_run and self.approval_level >= 4 and explicitly_approved

