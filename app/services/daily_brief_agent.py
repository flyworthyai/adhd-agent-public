from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from app.clients.local_llm import LocalLLMError
from app.models.calendar import AgendaWindow, CalendarEvent, DayAgenda
from app.models.task import Task
from app.services.agenda import build_day_agenda
from app.services.brief import build_daily_brief
from app.services.llm_triage import JsonChatClient
from app.services.safety import visible_tasks
from app.services.scheduling import propose_day_plan


_TIME_RANGE_RE = re.compile(r"\b([01]?\d|2[0-3])[:h]([0-5]\d)\s*[-–—]\s*([01]?\d|2[0-3])[:h]([0-5]\d)\b")


@dataclass(frozen=True)
class BriefPriorityChoice:
    task_id: str | None
    title: str
    why: str
    action: str


@dataclass(frozen=True)
class BriefAgendaBlock:
    period: str
    title: str
    duration_minutes: int
    reason: str


@dataclass(frozen=True)
class PlanningLoadBudget:
    capacity_mode: str
    free_minutes: int
    target_load_ratio: float
    min_load_ratio: float
    max_load_ratio: float
    target_planned_minutes: int
    min_planned_minutes: int
    max_planned_minutes: int

    def to_json(self) -> dict[str, Any]:
        return {
            "capacity_mode": self.capacity_mode,
            "free_minutes": self.free_minutes,
            "target_load_ratio": self.target_load_ratio,
            "min_load_ratio": self.min_load_ratio,
            "max_load_ratio": self.max_load_ratio,
            "target_planned_minutes": self.target_planned_minutes,
            "min_planned_minutes": self.min_planned_minutes,
            "max_planned_minutes": self.max_planned_minutes,
        }


@dataclass(frozen=True)
class DailyBriefProposal:
    priorities: tuple[BriefPriorityChoice, ...] = field(default_factory=tuple)
    agenda: tuple[BriefAgendaBlock, ...] = field(default_factory=tuple)
    rationale: tuple[str, ...] = field(default_factory=tuple)
    question: str = "Que veux-tu ajuster avant de valider?"
    avoid: str = "Ne pas remplir toute la journée."
    source: str = "fallback"

    def render(self) -> str:
        lines = ["Proposition de priorités", ""]
        lines.append("Priorités proposées:")
        if not self.priorities:
            lines.append("- Aucune priorité claire")
        for index, item in enumerate(self.priorities, start=1):
            lines.append(f"{index}. {item.title}")
            lines.append(f"   Pourquoi: {item.why}")
            lines.append(f"   Action: {item.action}")
        lines.extend(["", "Agenda proposé:"])
        if not self.agenda:
            lines.append("- Garder la journée légère")
        for block in self.agenda:
            lines.append(f"- {block.period} · {block.title} ({block.duration_minutes} min): {block.reason}")
        lines.extend(["", "Logique:"])
        lines.extend(f"- {item}" for item in (self.rationale or ("Priorisation sobre avec validation humaine.",)))
        lines.extend(["", "À éviter:", f"- {self.avoid}"])
        lines.extend(["", "Question:", f"- {self.question}"])
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {
            "priorities": [item.__dict__ for item in self.priorities],
            "agenda": [item.__dict__ for item in self.agenda],
            "rationale": list(self.rationale),
            "question": self.question,
            "avoid": self.avoid,
            "source": self.source,
        }


@dataclass(frozen=True)
class DailyBriefFinal:
    brief: str
    agenda: tuple[BriefAgendaBlock, ...] = field(default_factory=tuple)
    first_action: str = "Choisir une micro-action."
    avoid: str = "Ne pas ouvrir de nouveau chantier."
    notes: tuple[str, ...] = field(default_factory=tuple)
    source: str = "fallback"

    def render(self) -> str:
        lines = ["Brief validé", "", self.brief.strip() or "Journée à piloter sobrement."]
        lines.extend(["", "Agenda du jour:"])
        if not self.agenda:
            lines.append("- Aucun bloc supplémentaire proposé")
        for block in self.agenda:
            lines.append(f"- {block.period} · {block.title} ({block.duration_minutes} min): {block.reason}")
        lines.extend(["", "Première action:", f"- {self.first_action}"])
        lines.extend(["", "À éviter:", f"- {self.avoid}"])
        if self.notes:
            lines.extend(["", "Notes:"])
            lines.extend(f"- {note}" for note in self.notes)
        lines.append("\nDry-run: aucun événement Google Agenda créé.")
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {
            "brief": self.brief,
            "agenda": [item.__dict__ for item in self.agenda],
            "first_action": self.first_action,
            "avoid": self.avoid,
            "notes": list(self.notes),
            "source": self.source,
        }


def propose_daily_priorities(
    tasks: list[Task],
    events: list[CalendarEvent] | None,
    *,
    user_request: str = "",
    client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
    previous_proposal: DailyBriefProposal | None = None,
    adjustment: str = "",
    today: date | None = None,
) -> DailyBriefProposal:
    today = today or date.today()
    events = events or []
    day_agenda = build_day_agenda(events, day=today)
    load_budget = planning_load_budget(day_agenda, user_request=user_request, adjustment=adjustment)
    if client is None:
        return _fallback_proposal(tasks, events, user_request=user_request, today=today)
    try:
        raw = client.chat_json(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Tu es l'agent IA local de briefing quotidien d'une application TDAH. "
                        "Tu dois prendre en compte toutes les tâches autorisées, leurs échéances, "
                        "les événements d'agenda, les fenêtres libres et la demande de l'utilisateur. "
                        "Ne limite pas mécaniquement le planning à trois activités: construis une journée selon le budget de charge fourni. "
                        "Les priorités peuvent être des axes et un axe peut regrouper plusieurs tâches courtes compatibles. "
                        "Regroupe les tâches courtes en paquets quand c'est plus réaliste. "
                        "Adapte la densité à la capacité déclarée par l'utilisateur et vise le planning_load_budget: si la personne dit que la journée peut être chargée, ambitieuse, ou qu'elle est en forme, tu peux proposer davantage de blocs. "
                        "Les blocs agenda doivent avoir un period précis HH:MM-HH:MM inclus dans une free_window. "
                        "Sois réaliste: préserver les buffers et les contraintes Agenda, sans imposer une journée légère si l'utilisateur demande explicitement une journée chargée. "
                        "Ne propose jamais d'écriture Google Agenda. "
                        "Si la demande utilisateur mentionne une priorité, essaie de la retrouver dans les tâches. "
                        "Réponds uniquement en JSON valide, sans markdown."
                    ),
                },
                {
                    "role": "user",
                    "content": _proposal_prompt(
                        tasks,
                        events,
                        day_agenda,
                        user_request=user_request,
                        allow_sensitive_llm=allow_sensitive_llm,
                        previous_proposal=previous_proposal,
                        adjustment=adjustment,
                        today=today,
                        load_budget=load_budget,
                    ),
                },
            ],
            max_tokens=1800,
            temperature=0.2,
            top_p=0.8,
        )
        return validate_daily_proposal(raw, tasks, day_agenda=day_agenda, load_budget=load_budget)
    except LocalLLMError:
        return _fallback_proposal(tasks, events, user_request=user_request, today=today)


def build_final_daily_brief(
    tasks: list[Task],
    events: list[CalendarEvent] | None,
    proposal: DailyBriefProposal,
    *,
    user_request: str = "",
    adjustment: str = "",
    client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
    today: date | None = None,
) -> DailyBriefFinal:
    today = today or date.today()
    events = events or []
    day_agenda = build_day_agenda(events, day=today)
    load_budget = planning_load_budget(day_agenda, user_request=user_request, adjustment=adjustment)
    if client is None:
        return _fallback_final(tasks, events, proposal, user_request=user_request, today=today)
    try:
        raw = client.chat_json(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Tu es l'agent IA local de briefing quotidien. "
                        "À partir d'une proposition validée, produis un brief court et un agenda réaliste. "
                        "Le brief doit être lisible sur smartphone, actionnable, et adapté à la capacité déclarée. "
                        "Conserve la densité demandée par le planning_load_budget: une bonne forme autorise une journée plus remplie, une énergie basse impose une journée plus légère. "
                        "Les blocs agenda doivent conserver des créneaux précis HH:MM-HH:MM dans les free_windows. "
                        "N'écris jamais dans Google Agenda; tu proposes seulement. "
                        "Réponds uniquement en JSON valide, sans markdown."
                    ),
                },
                {
                    "role": "user",
                    "content": _final_prompt(
                        tasks,
                        events,
                        day_agenda,
                        proposal,
                        user_request=user_request,
                        allow_sensitive_llm=allow_sensitive_llm,
                        adjustment=adjustment,
                        today=today,
                        load_budget=load_budget,
                    ),
                },
            ],
            max_tokens=1800,
            temperature=0.2,
            top_p=0.8,
        )
        return validate_daily_final(raw, proposal, day_agenda=day_agenda, load_budget=load_budget)
    except LocalLLMError:
        return _fallback_final(tasks, events, proposal, user_request=user_request, today=today)


def validate_daily_proposal(
    raw: dict[str, Any],
    tasks: list[Task],
    *,
    day_agenda: DayAgenda | None = None,
    load_budget: PlanningLoadBudget | None = None,
) -> DailyBriefProposal:
    known_ids = {task.id for task in tasks}
    priorities: list[BriefPriorityChoice] = []
    for item in _list(raw.get("priorities"))[:5]:
        if not isinstance(item, dict):
            continue
        task_id = _optional_text(item.get("task_id"), limit=80)
        if task_id and task_id not in known_ids:
            task_id = None
        title = _short_text(item.get("title"), limit=140)
        action = _short_text(item.get("action"), fallback=title, limit=180)
        why = _short_text(item.get("why"), fallback="Priorité proposée par l'agent local.", limit=240)
        if title:
            priorities.append(BriefPriorityChoice(task_id=task_id, title=title, why=why, action=action))
    agenda = _agenda_blocks(
        raw.get("agenda"),
        day_agenda=day_agenda,
        validate_windows=day_agenda is not None,
        max_planned_minutes=load_budget.max_planned_minutes if load_budget else None,
    )
    rationale = tuple(_short_text(item, limit=220) for item in _list(raw.get("rationale"))[:4] if _short_text(item, limit=220))
    return DailyBriefProposal(
        priorities=tuple(priorities),
        agenda=agenda,
        rationale=rationale,
        question=_short_text(raw.get("question"), fallback="Que veux-tu ajuster avant de valider?", limit=180),
        avoid=_short_text(raw.get("avoid"), fallback="Ne pas remplir toute la journée.", limit=180),
        source="llm",
    )


def validate_daily_final(
    raw: dict[str, Any],
    proposal: DailyBriefProposal,
    *,
    day_agenda: DayAgenda | None = None,
    load_budget: PlanningLoadBudget | None = None,
) -> DailyBriefFinal:
    agenda = _agenda_blocks(
        raw.get("agenda"),
        day_agenda=day_agenda,
        validate_windows=day_agenda is not None,
        max_planned_minutes=load_budget.max_planned_minutes if load_budget else None,
    ) or proposal.agenda
    return DailyBriefFinal(
        brief=_short_text(raw.get("brief"), fallback=_fallback_brief_text(proposal), limit=1200),
        agenda=agenda,
        first_action=_short_text(raw.get("first_action"), fallback=_first_action_from_proposal(proposal), limit=180),
        avoid=_short_text(raw.get("avoid"), fallback=proposal.avoid, limit=180),
        notes=tuple(_short_text(item, limit=220) for item in _list(raw.get("notes"))[:4] if _short_text(item, limit=220)),
        source="llm",
    )


def proposal_from_json(value: dict[str, Any]) -> DailyBriefProposal:
    return DailyBriefProposal(
        priorities=tuple(
            BriefPriorityChoice(
                task_id=_optional_text(item.get("task_id"), limit=80),
                title=_short_text(item.get("title"), limit=140),
                why=_short_text(item.get("why"), limit=240),
                action=_short_text(item.get("action"), limit=180),
            )
            for item in _list(value.get("priorities"))
            if isinstance(item, dict) and _short_text(item.get("title"), limit=140)
        )[:5],
        agenda=_agenda_blocks(value.get("agenda")),
        rationale=tuple(_short_text(item, limit=220) for item in _list(value.get("rationale")) if _short_text(item, limit=220))[:4],
        question=_short_text(value.get("question"), fallback="Que veux-tu ajuster avant de valider?", limit=180),
        avoid=_short_text(value.get("avoid"), fallback="Ne pas remplir toute la journée.", limit=180),
        source=_short_text(value.get("source"), fallback="stored", limit=40),
    )


def final_from_json(value: dict[str, Any]) -> DailyBriefFinal:
    return DailyBriefFinal(
        brief=_short_text(value.get("brief"), limit=1200),
        agenda=_agenda_blocks(value.get("agenda")),
        first_action=_short_text(value.get("first_action"), fallback="Choisir une micro-action.", limit=180),
        avoid=_short_text(value.get("avoid"), fallback="Ne pas ouvrir de nouveau chantier.", limit=180),
        notes=tuple(_short_text(item, limit=220) for item in _list(value.get("notes")) if _short_text(item, limit=220))[:4],
        source=_short_text(value.get("source"), fallback="stored", limit=40),
    )


def _proposal_prompt(
    tasks: list[Task],
    events: list[CalendarEvent],
    day_agenda: DayAgenda,
    *,
    user_request: str,
    allow_sensitive_llm: bool,
    previous_proposal: DailyBriefProposal | None,
    adjustment: str,
    today: date,
    load_budget: PlanningLoadBudget,
) -> str:
    payload: dict[str, Any] = {
        "schema": {
            "priorities": [
                {"task_id": "string|null", "title": "string", "why": "string", "action": "string"}
            ],
            "agenda": [
                {"period": "HH:MM-HH:MM", "title": "string", "duration_minutes": 25, "reason": "string"}
            ],
            "rationale": ["string"],
            "question": "string",
            "avoid": "string",
        },
        "today": today.isoformat(),
        "user_request": user_request,
        "adjustment": adjustment,
        "capacity_mode": _capacity_mode(user_request, adjustment),
        "planning_load_budget": load_budget.to_json(),
        "previous_proposal": previous_proposal.to_json() if previous_proposal else None,
        "calendar_events": [_event_payload(event) for event in events],
        "day_agenda": _day_agenda_payload(day_agenda),
        "agenda_rules": [
            "Chaque bloc proposé doit utiliser period=HH:MM-HH:MM.",
            "Chaque bloc doit être entièrement inclus dans une free_window.",
            "Vise target_planned_minutes dans planning_load_budget et reste sous max_planned_minutes.",
            "Le nombre de blocs n'est pas fixe: utilise autant de blocs que nécessaire pour atteindre le taux de charge adapté à la forme utilisateur.",
            "Regroupe les tâches courtes compatibles dans un même bloc.",
            "Même en mode charged, respecte les buffers et les événements existants.",
        ],
        "sensitive_content_allowed": allow_sensitive_llm,
        "tasks": [_task_payload(task) for task in _active_tasks(tasks, include_sensitive=allow_sensitive_llm)],
    }
    return json.dumps(payload, ensure_ascii=False)


def _final_prompt(
    tasks: list[Task],
    events: list[CalendarEvent],
    day_agenda: DayAgenda,
    proposal: DailyBriefProposal,
    *,
    user_request: str,
    allow_sensitive_llm: bool,
    adjustment: str,
    today: date,
    load_budget: PlanningLoadBudget,
) -> str:
    payload = {
        "schema": {
            "brief": "string",
            "agenda": [
                {"period": "HH:MM-HH:MM", "title": "string", "duration_minutes": 25, "reason": "string"}
            ],
            "first_action": "string",
            "avoid": "string",
            "notes": ["string"],
        },
        "today": today.isoformat(),
        "user_request": user_request,
        "last_adjustment": adjustment,
        "capacity_mode": _capacity_mode(user_request, adjustment),
        "planning_load_budget": load_budget.to_json(),
        "accepted_proposal": proposal.to_json(),
        "calendar_events": [_event_payload(event) for event in events],
        "day_agenda": _day_agenda_payload(day_agenda),
        "agenda_rules": [
            "Chaque bloc final doit utiliser period=HH:MM-HH:MM.",
            "Chaque bloc final doit être entièrement inclus dans une free_window.",
            "Vise target_planned_minutes dans planning_load_budget et reste sous max_planned_minutes.",
            "Ne propose aucune écriture Google Agenda.",
        ],
        "sensitive_content_allowed": allow_sensitive_llm,
        "tasks": [_task_payload(task) for task in _active_tasks(tasks, include_sensitive=allow_sensitive_llm)],
    }
    return json.dumps(payload, ensure_ascii=False)


def _fallback_proposal(
    tasks: list[Task], events: list[CalendarEvent] | None, *, user_request: str, today: date
) -> DailyBriefProposal:
    user_priorities = tuple(line.strip() for line in user_request.replace(";", "\n").splitlines() if line.strip())
    brief = build_daily_brief(tasks, events, today=today, user_priorities=user_priorities)
    plan = propose_day_plan(tasks, events)
    priorities = tuple(
        BriefPriorityChoice(
            task_id=_task_id_for_title(title, tasks),
            title=title,
            why=_fallback_why(title, tasks, today),
            action=title,
        )
        for title in brief.top_priorities[:3]
    )
    agenda = tuple(
        BriefAgendaBlock(
            period="à placer",
            title=block.title,
            duration_minutes=block.duration_minutes,
            reason=block.reason,
        )
        for block in plan.blocks[:4]
    )
    rationale = tuple(item for item in [brief.schedule_pressure, *brief.user_priorities, *brief.focus[:2]] if item)
    return DailyBriefProposal(
        priorities=priorities,
        agenda=agenda,
        rationale=rationale,
        question="Veux-tu déplacer une priorité, alléger la journée, ou ajouter une contrainte?",
        avoid=brief.avoid or plan.avoid,
        source="fallback",
    )


def _fallback_final(
    tasks: list[Task],
    events: list[CalendarEvent] | None,
    proposal: DailyBriefProposal,
    *,
    user_request: str,
    today: date,
) -> DailyBriefFinal:
    user_priorities = tuple(line.strip() for line in user_request.replace(";", "\n").splitlines() if line.strip())
    brief = build_daily_brief(tasks, events, today=today, user_priorities=user_priorities)
    return DailyBriefFinal(
        brief=brief.render(),
        agenda=proposal.agenda,
        first_action=brief.first_action or _first_action_from_proposal(proposal),
        avoid=proposal.avoid or brief.avoid,
        notes=("Proposition générée sans écriture Google Agenda.",),
        source="fallback",
    )


def _capacity_mode(user_request: str, adjustment: str = "") -> str:
    text = f"{user_request} {adjustment}".casefold()
    charged_markers = (
        "journée chargée",
        "journee chargee",
        "journée peut être chargée",
        "journee peut etre chargee",
        "ambitieux",
        "ambitieuse",
        "je peux gérer",
        "je peux gerer",
        "je me sens capable",
        "grosse journée",
        "grosse journee",
        "densifie",
        "plus dense",
        "en forme",
        "bonne forme",
        "très en forme",
        "tres en forme",
        "forme haute",
        "pleine forme",
    )
    light_markers = (
        "énergie basse",
        "energie basse",
        "journée légère",
        "journee legere",
        "allège",
        "allege",
        "fatigué",
        "fatigue",
        "peu d'énergie",
        "peu d'energie",
        "mauvaise forme",
        "pas en forme",
        "forme basse",
    )
    if any(marker in text for marker in charged_markers):
        return "charged"
    if any(marker in text for marker in light_markers):
        return "light"
    return "normal"


def planning_load_budget(day_agenda: DayAgenda, *, user_request: str, adjustment: str = "") -> PlanningLoadBudget:
    mode = _capacity_mode(user_request, adjustment)
    free_minutes = sum(window.duration_minutes for window in day_agenda.free_windows)
    ratios = {
        "light": (0.20, 0.35, 0.45),
        "normal": (0.35, 0.55, 0.68),
        "charged": (0.60, 0.78, 0.90),
    }
    min_ratio, target_ratio, max_ratio = ratios.get(mode, ratios["normal"])
    return PlanningLoadBudget(
        capacity_mode=mode,
        free_minutes=free_minutes,
        min_load_ratio=min_ratio,
        target_load_ratio=target_ratio,
        max_load_ratio=max_ratio,
        min_planned_minutes=_round_to_five(free_minutes * min_ratio),
        target_planned_minutes=_round_to_five(free_minutes * target_ratio),
        max_planned_minutes=_round_to_five(free_minutes * max_ratio),
    )


def _round_to_five(value: float) -> int:
    return max(0, int(round(value / 5) * 5))


def _active_tasks(tasks: list[Task], *, include_sensitive: bool = False) -> list[Task]:
    candidates = tasks if include_sensitive else visible_tasks(tasks)
    return [task for task in candidates if not task.completed]


def _task_payload(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "content": task.content,
        "project": task.project,
        "labels": list(task.labels),
        "priority": task.priority,
        "due": task.due.isoformat() if task.due else None,
        "postponed_count": task.postponed_count,
    }


def _event_payload(event: CalendarEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "title": event.title,
        "start": event.start.isoformat(),
        "end": event.end.isoformat(),
        "calendar": event.calendar,
    }


def _day_agenda_payload(day_agenda: DayAgenda) -> dict[str, Any]:
    return {
        "day": day_agenda.day.isoformat(),
        "buffer_minutes": day_agenda.buffer_minutes,
        "events": [
            {
                "id": slot.id,
                "title": slot.title,
                "start": slot.start.strftime("%H:%M"),
                "end": slot.end.strftime("%H:%M"),
                "duration_minutes": slot.duration_minutes,
            }
            for slot in day_agenda.slots
        ],
        "free_windows": [_window_payload(window) for window in day_agenda.free_windows],
    }


def _window_payload(window: AgendaWindow) -> dict[str, Any]:
    return {
        "start": window.start.strftime("%H:%M"),
        "end": window.end.strftime("%H:%M"),
        "duration_minutes": window.duration_minutes,
    }


def _agenda_blocks(
    value: Any,
    *,
    day_agenda: DayAgenda | None = None,
    validate_windows: bool = False,
    max_planned_minutes: int | None = None,
) -> tuple[BriefAgendaBlock, ...]:
    blocks: list[BriefAgendaBlock] = []
    planned_minutes = 0
    for item in _list(value)[:16]:
        if not isinstance(item, dict):
            continue
        title = _short_text(item.get("title"), limit=160)
        if not title:
            continue
        period = _short_text(item.get("period"), fallback="à placer", limit=40)
        duration = _duration(item.get("duration_minutes"))
        if validate_windows and day_agenda is not None and not _fits_free_window(period, duration, day_agenda):
            continue
        if max_planned_minutes is not None and planned_minutes + duration > max_planned_minutes:
            continue
        blocks.append(
            BriefAgendaBlock(
                period=period,
                title=title,
                duration_minutes=duration,
                reason=_short_text(item.get("reason"), fallback="Bloc proposé par l'agent local.", limit=220),
            )
        )
        planned_minutes += duration
    return tuple(blocks)


def _fits_free_window(period: str, duration_minutes: int, day_agenda: DayAgenda) -> bool:
    period_range = _period_range(period, day_agenda.day)
    if period_range is None:
        return False
    start, end = period_range
    if int((end - start).total_seconds() // 60) < duration_minutes:
        return False
    return any(window.start <= start and end <= window.end for window in day_agenda.free_windows)


def _period_range(period: str, day: date) -> tuple[datetime, datetime] | None:
    match = _TIME_RANGE_RE.search(period.strip())
    if match is None:
        return None
    start_hour, start_minute, end_hour, end_minute = (int(part) for part in match.groups())
    start = datetime.combine(day, time(start_hour, start_minute))
    end = datetime.combine(day, time(end_hour, end_minute))
    if end <= start:
        return None
    return start, end


def _duration(value: Any) -> int:
    try:
        duration = int(value)
    except (TypeError, ValueError):
        duration = 25
    return max(5, min(120, duration))


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _optional_text(value: Any, *, limit: int) -> str | None:
    text = _short_text(value, limit=limit)
    return text or None


def _short_text(value: Any, *, fallback: str = "", limit: int) -> str:
    text = str(value or fallback).strip()
    return text[:limit]


def _task_id_for_title(title: str, tasks: list[Task]) -> str | None:
    for task in tasks:
        if task.content == title:
            return task.id
    return None


def _fallback_why(title: str, tasks: list[Task], today: date) -> str:
    for task in tasks:
        if task.content != title:
            continue
        if task.due is not None and task.due < today:
            return "Échéance dépassée, à sécuriser avant d'ajouter du neuf."
        if task.due == today:
            return "Échéance aujourd'hui."
        if task.priority >= 3:
            return "Priorité Todoist haute."
        return "Tâche visible dans le contexte global."
    return "Priorité issue du contexte du jour."


def _first_action_from_proposal(proposal: DailyBriefProposal) -> str:
    if proposal.priorities:
        return proposal.priorities[0].action
    return "Ouvrir Todoist et choisir une micro-action."


def _fallback_brief_text(proposal: DailyBriefProposal) -> str:
    lines = ["Aujourd'hui, vise peu mais clair."]
    for item in proposal.priorities:
        lines.append(f"- {item.title}: {item.action}")
    return "\n".join(lines)
