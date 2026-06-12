from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DailyBrief:
    top_priorities: tuple[str, ...] = field(default_factory=tuple)
    small_actions: tuple[str, ...] = field(default_factory=tuple)
    family: str = ""
    avoid: str = ""
    first_action: str = ""
    reduced: bool = False
    agenda: tuple[str, ...] = field(default_factory=tuple)
    overdue: tuple[str, ...] = field(default_factory=tuple)
    due_today: tuple[str, ...] = field(default_factory=tuple)
    context: tuple[str, ...] = field(default_factory=tuple)
    focus: tuple[str, ...] = field(default_factory=tuple)
    schedule_pressure: str = ""
    user_priorities: tuple[str, ...] = field(default_factory=tuple)

    def render(self) -> str:
        lines = ["Today", "", "Brief du jour:"]
        lines.append(f"- {self.schedule_pressure}" if self.schedule_pressure else "- Journée à piloter sobrement")
        if self.user_priorities:
            lines.extend(["", "Tes priorités déclarées:"])
            lines.extend(f"- {item}" for item in self.user_priorities)
        lines.extend(["", "Agenda:"])
        lines.extend(f"- {item}" for item in self.agenda or ("Aucun événement bloquant détecté",))
        lines.extend(["", "Échéances:"])
        lines.extend(f"- En retard: {item}" for item in self.overdue[:3])
        lines.extend(f"- Aujourd'hui: {item}" for item in self.due_today[:3])
        if not self.overdue and not self.due_today:
            lines.append("- Rien d'évident aujourd'hui")
        lines.extend(["", "Top priorities:"])
        lines.extend(f"{index}. {item}" for index, item in enumerate(self.top_priorities, start=1))
        lines.extend(["", "Focus proposé:"])
        lines.extend(f"- {item}" for item in self.focus or (self.first_action or "Choisir une micro-action",))
        lines.extend(["", "Small actions:"])
        lines.extend(f"- {item}" for item in self.small_actions or ("Aucune micro-action claire",))
        lines.extend(["", "Contexte tâches:"])
        lines.extend(f"- {item}" for item in self.context or ("Pas assez de contexte Todoist",))
        lines.extend(["", "Family:", f"- {self.family}" if self.family else "- Rien de plus"])
        lines.extend(["", "Avoid:", f"- {self.avoid}" if self.avoid else "- Ne pas ouvrir de nouveau chantier"])
        lines.extend(["", "First action:", f"- {self.first_action}" if self.first_action else "- Choisir une micro-action"])
        if self.reduced:
            lines.extend(["", "Liste réduite volontairement."])
        return "\n".join(lines)
