from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.clients.local_llm import LocalLLMError
from app.models.task import Task, TriageDecision
from app.services.llm_triage import JsonChatClient


@dataclass(frozen=True)
class ClarificationQuestion:
    task_id: str
    question: str
    options: tuple[str, ...]
    reason: str
    source: str = "fallback"


def build_clarification_question(
    task: Task,
    decision: TriageDecision,
    client: JsonChatClient | None = None,
    *,
    allow_sensitive_llm: bool = False,
) -> ClarificationQuestion:
    if client is None or (decision.sensitive and not allow_sensitive_llm):
        return _fallback_question(task, decision)
    try:
        raw = client.chat_json(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Tu es l'agent IA local d'une application TDAH personnelle. "
                        "Une tâche Todoist a été classée à valider ou reste ambiguë. "
                        "Le contenu sensible peut être traité uniquement si la validation utilisateur est active. "
                        "Pose UNE seule question courte pour clarifier la nature de la tâche. "
                        "La question doit aider à choisir le projet, les labels, la priorité ou l'échéance. "
                        "Propose 2 à 4 options courtes si cela aide. "
                        "Ne reclasse pas la tâche dans cette réponse. "
                        "Réponds uniquement en JSON valide, sans markdown."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "Retourne ce schéma exact: {task_id, question, options, reason}.\n"
                        f"Tâche: id={task.id!r}, contenu={task.content!r}, "
                        f"projet_actuel={task.project!r}, labels_actuels={list(task.labels)!r}, "
                        f"priorité_actuelle={task.priority!r}.\n"
                        f"Décision actuelle: projet={decision.project!r}, labels={list(decision.labels)!r}, "
                        f"priorité={decision.priority!r}, confiance={decision.confidence!r}, "
                        f"raison={decision.reason!r}."
                    ),
                },
            ],
            max_tokens=300,
            temperature=0.2,
            top_p=0.8,
        )
        return validate_clarification_question(raw, task, decision)
    except LocalLLMError:
        return _fallback_question(task, decision)


def validate_clarification_question(
    raw: dict[str, Any], task: Task, decision: TriageDecision
) -> ClarificationQuestion:
    task_id = str(raw.get("task_id") or task.id)
    if task_id != task.id:
        raise LocalLLMError("Question de clarification pour une autre tâche.")
    question = _short_text(raw.get("question"), limit=180)
    if not question:
        return _fallback_question(task, decision)
    options = _clean_options(raw.get("options"))
    return ClarificationQuestion(
        task_id=task.id,
        question=question,
        options=options,
        reason=_short_text(raw.get("reason"), fallback="Ambiguïté à lever avant validation.", limit=240),
        source="llm",
    )


def _fallback_question(task: Task, decision: TriageDecision) -> ClarificationQuestion:
    if decision.sensitive:
        question = "Peux-tu préciser la nature générale de la tâche sans ajouter de détail sensible?"
        options = ("personnel", "administratif", "à ignorer pour l'agent")
    elif decision.project == "Inbox":
        question = "Cette tâche correspond plutôt à quel domaine?"
        options = ("famille", "courses", "santé", "admin/finance")
    else:
        question = "Qu'est-ce qui manque pour valider ce classement?"
        options = ("bon projet", "bons labels", "échéance", "priorité")
    return ClarificationQuestion(
        task_id=task.id,
        question=question,
        options=options,
        reason=decision.reason or "Validation nécessaire.",
    )


def _clean_options(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    options: list[str] = []
    for item in value[:4]:
        text = _short_text(item, limit=48)
        if text and text not in options:
            options.append(text)
    return tuple(options)


def _short_text(value: Any, *, fallback: str = "", limit: int) -> str:
    text = str(value or fallback).strip()
    return text[:limit]
