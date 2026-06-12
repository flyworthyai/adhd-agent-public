from __future__ import annotations

from collections import Counter
from datetime import date

from app.models.brief import DailyBrief
from app.models.calendar import CalendarEvent
from app.models.task import Task
from app.services.next_action import build_next_action, choose_next_task
from app.services.safety import visible_tasks


def _rank_tasks(tasks: list[Task]) -> list[Task]:
    return sorted(
        [task for task in visible_tasks(tasks) if not task.completed],
        key=lambda task: (
            task.due is None,
            task.due.isoformat() if task.due else "9999-12-31",
            -task.priority,
            task.postponed_count,
        ),
    )


def build_daily_brief(
    tasks: list[Task],
    events: list[CalendarEvent] | None = None,
    *,
    today: date | None = None,
    user_priorities: tuple[str, ...] | list[str] = (),
) -> DailyBrief:
    today = today or date.today()
    events = sorted(events or [], key=lambda event: event.start)
    today_events = [event for event in events if event.start.date() == today]
    ranked = _rank_tasks(tasks)

    overdue_tasks = [task for task in ranked if task.due is not None and task.due < today]
    due_today_tasks = [task for task in ranked if task.due == today]
    normalized_priorities = _normalize_user_priorities(user_priorities)
    matched_priority_tasks, priority_lines = _match_user_priorities(normalized_priorities, ranked)
    top_task_tuple = _top_tasks(ranked, overdue_tasks, due_today_tasks, matched_priority_tasks)
    top = tuple(task.content for task in top_task_tuple)

    top_ids = {task.id for task in top_task_tuple}
    small = tuple(
        task.content
        for task in ranked
        if task.id not in top_ids and (task.priority <= 2 or "@faible_energie" in task.labels)
    )[:3]

    family_task = next((task.content for task in ranked if task.project == "Famille"), "")
    family_event = next((event.title for event in today_events if "famille" in event.calendar.casefold()), "")
    next_task = choose_next_task(ranked)
    first_action = build_next_action(next_task).action if next_task else "ouvrir Todoist Inbox"

    avoid = "Traiter toute la liste d'un coup"
    if len(today_events) >= 5:
        avoid = "Ajouter des blocs à un agenda déjà dense"
    elif len(overdue_tasks) >= 3:
        avoid = "Compenser le retard en lançant trop de chantiers"

    focus = _focus_lines(overdue_tasks, due_today_tasks, ranked, today_events, matched_priority_tasks)
    agenda = tuple(_event_line(event) for event in today_events[:6])
    context = _context_lines(ranked)
    pressure = _schedule_pressure(today_events, ranked, overdue_tasks)

    return DailyBrief(
        top_priorities=top,
        small_actions=small,
        family=family_task or family_event,
        avoid=avoid,
        first_action=first_action,
        reduced=len(ranked) > 6,
        agenda=agenda,
        overdue=tuple(task.content for task in overdue_tasks[:3]),
        due_today=tuple(task.content for task in due_today_tasks[:3]),
        context=context,
        focus=focus,
        schedule_pressure=pressure,
        user_priorities=priority_lines,
    )


def _top_tasks(
    ranked: list[Task],
    overdue_tasks: list[Task],
    due_today_tasks: list[Task],
    priority_tasks: list[Task] | None = None,
) -> tuple[Task, ...]:
    selected: list[Task] = []
    for task in [*(priority_tasks or []), *overdue_tasks, *due_today_tasks, *ranked]:
        if task.id not in {item.id for item in selected}:
            selected.append(task)
        if len(selected) == 3:
            break
    return tuple(selected)


def _focus_lines(
    overdue_tasks: list[Task],
    due_today_tasks: list[Task],
    ranked: list[Task],
    today_events: list[CalendarEvent],
    priority_tasks: list[Task] | None = None,
) -> tuple[str, ...]:
    lines: list[str] = []
    for task in (priority_tasks or [])[:2]:
        lines.append(f"Priorité déclarée: {build_next_action(task).action}")
    if overdue_tasks:
        action = build_next_action(overdue_tasks[0]).action
        lines.append(f"Rattrapage: {action}")
    if due_today_tasks:
        action = build_next_action(due_today_tasks[0]).action
        lines.append(f"À sécuriser aujourd'hui: {action}")
    if len(today_events) <= 4:
        candidate = next((task for task in ranked if task.project in {"Thèse", "Startup"}), None)
        if candidate:
            lines.append(f"Travail profond: {build_next_action(candidate).action}")
    if not lines and ranked:
        lines.append(build_next_action(ranked[0]).action)
    return tuple(lines[:3])


def _normalize_user_priorities(raw_priorities: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    priorities: list[str] = []
    for raw in raw_priorities:
        for line in str(raw).replace(";", "\n").splitlines():
            cleaned = " ".join(line.strip(" -•\t").split())
            if cleaned:
                priorities.append(cleaned)
    return tuple(priorities[:5])


def _match_user_priorities(
    priorities: tuple[str, ...], tasks: list[Task]
) -> tuple[list[Task], tuple[str, ...]]:
    matched: list[Task] = []
    lines: list[str] = []
    for priority in priorities:
        task = _best_priority_match(priority, tasks)
        if task is None:
            lines.append(f"{priority} → aucune tâche Todoist repérée")
            continue
        if task.id not in {item.id for item in matched}:
            matched.append(task)
        lines.append(f"{priority} → {task.content}")
    return matched, tuple(lines)


def _best_priority_match(priority: str, tasks: list[Task]) -> Task | None:
    priority_words = _keywords(priority)
    if not priority_words:
        return None
    best: tuple[int, Task] | None = None
    for task in tasks:
        task_words = _keywords(task.content)
        score = len(priority_words & task_words)
        if priority.casefold() in task.content.casefold():
            score += 3
        if task.content.casefold() in priority.casefold():
            score += 3
        if score > 0 and (best is None or score > best[0]):
            best = (score, task)
    return best[1] if best is not None else None


def _keywords(value: str) -> set[str]:
    stopwords = {"faire", "traiter", "absolument", "aujourd", "hui", "dois", "tel", "dossier", "les", "des", "une", "dans"}
    normalized = value.casefold().replace("'", " ").replace("-", " ")
    return {word for word in normalized.split() if len(word) >= 3 and word not in stopwords}


def _event_line(event: CalendarEvent) -> str:
    start = event.start.strftime("%H:%M")
    end = event.end.strftime("%H:%M")
    return f"{start}-{end} · {event.title}"


def _context_lines(tasks: list[Task]) -> tuple[str, ...]:
    if not tasks:
        return ()
    projects = Counter(task.project or "Inbox" for task in tasks)
    inbox_count = projects.get("Inbox", 0)
    project_summary = ", ".join(
        f"{project}: {count}" for project, count in projects.most_common(4)
    )
    high_priority = sum(1 for task in tasks if task.priority >= 3)
    return (
        f"{len(tasks)} tâche(s) actives, dont {inbox_count} en Inbox",
        f"Répartition: {project_summary}",
        f"{high_priority} tâche(s) à priorité haute ou très haute",
    )


def _schedule_pressure(
    today_events: list[CalendarEvent], tasks: list[Task], overdue_tasks: list[Task]
) -> str:
    if len(today_events) >= 6:
        return "Agenda dense: viser une seule vraie avancée hors rendez-vous."
    if overdue_tasks:
        return "Retard présent: sécuriser une dette avant d'ajouter du neuf."
    if len(tasks) >= 12:
        return "Liste large: choisir trois résultats visibles maximum."
    return "Journée pilotable: garder de la marge et finir petit."
