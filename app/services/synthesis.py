from __future__ import annotations

import json
from datetime import date
from typing import Protocol

from app.clients.local_llm import LocalLLMError
from app.models.task import Task
from app.services.safety import is_sensitive_task


class TextChatClient(Protocol):
    def chat_text(
        self,
        *,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.2,
        top_p: float = 0.85,
    ) -> str:
        ...


def build_task_synthesis(
    tasks: list[Task],
    *,
    client: TextChatClient | None,
    allow_sensitive_llm: bool = False,
    today: date | None = None,
) -> str:
    active_tasks = [task for task in tasks if not task.completed]
    sensitive_tasks = [task for task in active_tasks if is_sensitive_task(task)]
    if sensitive_tasks and not allow_sensitive_llm:
        raise LocalLLMError(
            "Synthèse complète bloquée: active 'Autoriser contenu sensible' dans Config pour inclure toutes les tâches."
        )
    if client is None:
        raise LocalLLMError("Synthèse indisponible: active le LLM local dans Config.")

    raw = client.chat_text(
        messages=[
            {
                "role": "system",
                "content": (
                    "Tu es l'agent IA local de synthèse globale d'une application TDAH. "
                    "Tu dois produire un point de situation fidèle sur l'ensemble des tâches fournies. "
                    "Ne priorise pas arbitrairement, ne décide pas à la place de l'utilisateur, "
                    "ne propose aucune écriture Todoist, Gmail ou Google Agenda. "
                    "Réponds uniquement par la synthèse en français, sans JSON."
                ),
            },
            {"role": "user", "content": _synthesis_prompt(active_tasks, allow_sensitive_llm, today or date.today())},
        ],
        max_tokens=1800,
        temperature=0.2,
        top_p=0.85,
    ).strip()
    if not raw:
        raise LocalLLMError("Synthèse indisponible: réponse LLM vide.")
    return raw


def _synthesis_prompt(tasks: list[Task], allow_sensitive_llm: bool, today: date) -> str:
    payload = {
        "date": today.isoformat(),
        "task_count": len(tasks),
        "sensitive_content_allowed": allow_sensitive_llm,
        "tasks": [_task_payload(task) for task in tasks],
    }
    return (
        "Contexte Todoist complet, au format JSON:\n"
        f"{json.dumps(payload, ensure_ascii=False, sort_keys=True)}\n\n"
        "Consigne de sortie:\n"
        "- Produis un point de situation global, pas un brief quotidien.\n"
        "- Regroupe les tâches par sujets en cours, dossiers, courses, famille, admin, travail, idées, etc.\n"
        "- N'oublie aucune tâche fournie: chaque identifiant Todoist doit apparaître exactement une fois dans la synthèse.\n"
        "- Pour chaque sujet, décris ce qui est en cours et cite les identifiants couverts sous la forme Tâches: id1, id2.\n"
        "- Mentionne les échéances, les tâches floues, les doublons possibles et les zones qui demandent clarification.\n"
        "- Ne transforme pas la synthèse en classement de priorités.\n"
        "- Si la liste est vide, dis simplement qu'aucune tâche active n'est disponible."
    )


def _task_payload(task: Task) -> dict[str, object]:
    return {
        "id": task.id,
        "content": task.content,
        "project": task.project,
        "labels": list(task.labels),
        "priority": task.priority,
        "due": task.due.isoformat() if task.due else None,
        "postponed_count": task.postponed_count,
    }
