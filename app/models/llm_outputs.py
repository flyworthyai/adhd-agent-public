from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NextAction:
    action: str
    duration: str
    why_this: str
    stop_condition: str

    def render(self) -> str:
        return "\n".join(
            [
                f"Next action: {self.action}",
                f"Duration: {self.duration}",
                f"Why this: {self.why_this}",
                f"Stop condition: {self.stop_condition}",
            ]
        )

