from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from app.clients.local_llm import LocalLLMError
from app.models.task import Task, TriageDecision

ALLOWED_PROJECTS = {
    "Inbox",
    "Famille",
    "Liste de courses",
    "Santé",
    "Startup",
    "Thèse",
    "Finances",
    "Administratif",
    "Idées",
}
ALLOWED_LABELS = {
    "@action",
    "@next",
    "@idee",
    "@attente",
    "@faible_energie",
    "@forte_energie",
    "@a_valider",
    "@sensible",
    "@courses",
    "@urgent",
}
PROJECT_BY_DOMAIN = {
    "family": "Famille",
    "shopping": "Liste de courses",
    "groceries": "Liste de courses",
    "health": "Santé",
    "startup": "Startup",
    "thesis": "Thèse",
    "finance": "Finances",
    "admin": "Administratif",
    "ideas": "Idées",
    "marine_sas": "Inbox",
    "unknown": "Inbox",
}
PROJECT_ALIASES = {
    "family": "Famille",
    "famille": "Famille",
    "shopping": "Liste de courses",
    "groceries": "Liste de courses",
    "courses": "Liste de courses",
    "liste de courses": "Liste de courses",
    "sante": "Santé",
    "santé": "Santé",
    "health": "Santé",
    "startup": "Startup",
    "these": "Thèse",
    "thèse": "Thèse",
    "thesis": "Thèse",
    "finance": "Finances",
    "finances": "Finances",
    "admin": "Administratif",
    "administratif": "Administratif",
    "ideas": "Idées",
    "idées": "Idées",
    "idees": "Idées",
    "inbox": "Inbox",
}


class JsonChatClient(Protocol):
    def chat_json(
        self,
        *,
        messages: list[dict[str, str]],
        max_tokens: int = 512,
        temperature: float = 0.2,
        top_p: float = 0.8,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class LLMTaskClassification:
    task_id: str
    target_project: str
    labels: tuple[str, ...]
    priority: int
    confidence: float
    sensitive: bool
    reason: str
    proposed_due: date | None = None
    proposed_due_reason: str = ""

    def to_decision(self, task: Task) -> TriageDecision:
        return TriageDecision(
            task_id=task.id,
            content=task.content,
            project=self.target_project,
            labels=self.labels,
            priority=self.priority,
            confidence=self.confidence,
            sensitive=self.sensitive,
            reason=self.reason,
            proposed_due=self.proposed_due,
            proposed_due_reason=self.proposed_due_reason,
        )


def classify_task_with_llm(
    task: Task,
    client: JsonChatClient,
    *,
    extra_context: str | None = None,
    allow_sensitive: bool = False,
) -> TriageDecision:
    today = date.today().isoformat()
    system_prompt = (
        "Tu es l'agent IA local d'une application TDAH personnelle. "
        "Le modèle tourne sur le serveur local de l'utilisateur. "
        "Ta mission principale est de trier une tâche Todoist d'Inbox. "
        "Raisonne sémantiquement: ne te limite pas à des mots-clés. "
        "Réponds uniquement en JSON valide, sans markdown, sans texte autour.\n\n"
        "Projets autorisés, exactement: "
        "Inbox, Famille, Liste de courses, Santé, Startup, Thèse, Finances, Administratif, Idées. "
        "Utilise Inbox seulement si la tâche est trop vague, insuffisante, ou doit rester à valider. "
        "Liste de courses sert aux achats alimentaires, produits du quotidien, supermarché, drive, liste de courses. "
        "Santé sert aux médecins, pharmacie, ordonnance, rendez-vous médicaux. "
        "Administratif sert aux formulaires, attestations, dossiers, papiers non médicaux. "
        "Finances sert aux paiements, factures, banque, assurance, impôts. "
        "Idées sert aux notes, concepts, pistes non actionnables.\n\n"
        "Labels autorisés: @action, @next, @idee, @attente, @faible_energie, "
        "@forte_energie, @a_valider, @sensible, @courses, @urgent. "
        "Ajoute @courses pour Liste de courses. Ajoute @faible_energie si c'est court/simple. "
        "Ajoute @forte_energie pour thèse, réflexion, rédaction longue. "
        "Ajoute @a_valider si tu n'es pas sûr.\n\n"
        "Priorité: entier 1 à 4, où 4 est très urgent/important. "
        "Conserve l'urgence si l'échéance actuelle est proche ou dépassée.\n\n"
        "Échéance proposée: si la tâche n'a pas d'échéance, propose due_date au format YYYY-MM-DD "
        "quand cela aide l'utilisateur à agir. Si inutile, due_date=null. "
        "Pour courses ou famille concrète: proche. Santé/admin/finance: proche. Idées: plus tard. "
        f"Date du jour: {today}.\n\n"
        "Si le contenu est sensible, indique sensitive=true mais classe quand même la tâche si la demande est claire. "
        "Ne propose jamais d'envoyer un mail, supprimer, archiver, ou écrire dans Google Agenda."
    )
    context_line = ""
    if extra_context and extra_context.strip():
        context_line = f"\nPrécision utilisateur: {extra_context.strip()!r}."
    user_prompt = (
        "Retourne ce schéma exact: "
        "{task_id, domain, type, confidence, labels, target_project, priority, "
        "next_action, energy, due_date, due_date_reason, sensitive, reason}.\n"
        f"Tâche Todoist reçue: id={task.id!r}, contenu={task.content!r}, "
        f"projet_actuel={task.project!r}, labels_actuels={list(task.labels)!r}, "
        f"priorité_actuelle={task.priority!r}, échéance_actuelle={task.due.isoformat() if task.due else None!r}, "
        f"reports={task.postponed_count!r}."
        f"{context_line}"
    )
    raw = client.chat_json(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=700,
        temperature=0.15,
        top_p=0.8,
    )
    return validate_task_classification(raw, task, allow_sensitive=allow_sensitive).to_decision(task)


def validate_task_classification(
    raw: dict[str, Any], task: Task, *, allow_sensitive: bool = False
) -> LLMTaskClassification:
    task_id = str(raw.get("task_id") or task.id)
    if task_id != task.id:
        raise LocalLLMError("Classification LLM pour une autre tâche.")

    confidence = _bounded_float(raw.get("confidence"), default=0.0)
    sensitive = bool(raw.get("sensitive", False))
    domain = str(raw.get("domain") or "unknown")
    target_project = raw.get("target_project") or PROJECT_BY_DOMAIN.get(domain, "Inbox")
    target_project = PROJECT_ALIASES.get(str(target_project).strip().casefold(), str(target_project))
    if target_project not in ALLOWED_PROJECTS:
        target_project = PROJECT_BY_DOMAIN.get(domain, "Inbox")
        if target_project == "Inbox":
            confidence = min(confidence, 0.5)
    if target_project not in ALLOWED_PROJECTS:
        target_project = "Inbox"
        confidence = min(confidence, 0.5)

    labels = _clean_labels(raw.get("labels"))
    if sensitive and not allow_sensitive:
        return LLMTaskClassification(
            task_id=task.id,
            target_project="Inbox",
            labels=("@sensible", "@a_valider"),
            priority=1,
            confidence=max(confidence, 0.9),
            sensitive=True,
            reason=_reason(raw, "Contenu marqué sensible par le modèle local."),
        )

    if sensitive and allow_sensitive and "@sensible" not in labels:
        labels = tuple([*labels, "@sensible"])

    if confidence < 0.55:
        target_project = "Inbox"
        labels = ("@a_valider",)
    elif not labels:
        labels = _default_labels(target_project)
    elif "@a_valider" not in labels and confidence < 0.75:
        labels = tuple([*labels, "@a_valider"])

    if sensitive and allow_sensitive and "@sensible" not in labels:
        labels = tuple([*labels, "@sensible"])

    priority = _priority(raw.get("priority"), target_project, confidence)
    proposed_due = None if task.due is not None else parse_due_date(raw.get("due_date"))
    proposed_due_reason = _short_text(raw.get("due_date_reason"), limit=180)
    return LLMTaskClassification(
        task_id=task.id,
        target_project=target_project,
        labels=labels,
        priority=priority,
        confidence=confidence,
        sensitive=sensitive,
        reason=_reason(raw, "Classification proposée par le modèle local."),
        proposed_due=proposed_due,
        proposed_due_reason=proposed_due_reason,
    )


def _bounded_float(value: Any, *, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(1.0, number))


def _clean_labels(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    labels: list[str] = []
    for item in value[:8]:
        label = str(item).strip()
        if not label:
            continue
        if not label.startswith("@"):
            label = "@" + label
        if label in ALLOWED_LABELS and label not in labels:
            labels.append(label)
    return tuple(labels)


def _default_labels(project: str) -> tuple[str, ...]:
    if project == "Idées":
        return ("@idee",)
    if project == "Liste de courses":
        return ("@courses", "@faible_energie")
    if project == "Inbox":
        return ("@a_valider",)
    return ("@action", "@next") if project in {"Famille", "Startup", "Thèse"} else ("@action",)


def _priority(value: Any, project: str, confidence: float) -> int:
    try:
        priority = int(value)
    except (TypeError, ValueError):
        priority = 2 if project in {"Famille", "Startup", "Thèse", "Liste de courses"} else 1
    if confidence < 0.55:
        priority = min(priority, 1)
    return max(1, min(4, priority))


def _reason(raw: dict[str, Any], fallback: str) -> str:
    return _short_text(raw.get("reason"), fallback=fallback, limit=500)


def _short_text(value: Any, *, fallback: str = "", limit: int) -> str:
    text = str(value or fallback).strip()
    return text[:limit]


def parse_due_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
