from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from app.clients.local_llm import LocalLLMError
from app.models.task import Task, TriageDecision
from app.services.llm_triage import JsonChatClient, classify_task_with_llm
from app.services.safety import is_sensitive_text


GROCERY_KEYWORDS = (
    "liste de courses",
    "faire les courses",
    "courses",
    "supermarché",
    "drive",
    "lait",
    "pain",
    "skyr",
    "yaourt",
    "fromage",
    "beurre",
    "oeuf",
    "œuf",
    "jambon",
    "poulet",
    "légume",
    "legume",
    "fruit",
    "banane",
    "pomme",
    "pâtes",
    "pates",
    "riz",
    "café",
    "cafe",
)

PROJECT_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("Liste de courses", GROCERY_KEYWORDS, "@courses"),
    ("Famille", ("famille", "enfant", "crèche", "ecole", "école", "maison", "nounou"), "@action"),
    ("Santé", ("santé", "medecin", "médecin", "dentiste", "ordonnance", "pharmacie"), "@action"),
    ("Thèse", ("these", "thèse", "article", "papier", "recherche", "doctorat", "chapitre"), "@forte_energie"),
    ("Startup", ("startup", "client", "produit", "sas", "pitch", "pricing", "devis", "prospect"), "@action"),
    ("Finances", ("impôt", "taxe", "banque", "compta", "paiement", "assurance", "facture"), "@action"),
    ("Administratif", ("admin", "papier", "rdv", "rendez-vous", "formulaire", "attestation"), "@action"),
    ("Idées", ("idée", "idee", "concept", "penser à", "noter"), "@idee"),
)

LOW_ENERGY_HINTS = ("acheter", "ranger", "appeler", "scanner", "imprimer", "déposer", "deposer")


def classify_task(
    task: Task,
    llm_client: JsonChatClient | None = None,
    *,
    extra_context: str | None = None,
    allow_sensitive_llm: bool = False,
) -> TriageDecision:
    sensitive = is_sensitive_text(_combined_text(task, extra_context))
    if sensitive and not allow_sensitive_llm:
        return _sensitive_decision(task)
    if sensitive and llm_client is None:
        return _sensitive_decision(task)
    if llm_client is not None:
        try:
            return _finalize_decision(
                task,
                classify_task_with_llm(
                    task,
                    llm_client,
                    extra_context=extra_context,
                    allow_sensitive=allow_sensitive_llm,
                ),
            )
        except LocalLLMError:
            if sensitive:
                return _sensitive_decision(task)
    return _classify_task_with_rules(task, extra_context=extra_context)


def _combined_text(task: Task, extra_context: str | None = None) -> str:
    if extra_context and extra_context.strip():
        return f"{task.content}\n{extra_context.strip()}"
    return task.content


def _sensitive_decision(task: Task) -> TriageDecision:
    return TriageDecision(
        task_id=task.id,
        content=task.content,
        project="Inbox",
        labels=("@sensible", "@a_valider"),
        priority=1,
        confidence=0.95,
        sensitive=True,
        reason="Contenu professionnel sensible; revue manuelle sans LLM.",
    )


def _classify_task_with_rules(task: Task, *, extra_context: str | None = None) -> TriageDecision:
    text = _combined_text(task, extra_context).casefold()
    for project, keywords, label in PROJECT_RULES:
        if any(keyword in text for keyword in keywords):
            labels = _enrich_labels(task, (label, "@next") if project in {"Famille", "Startup", "Thèse"} else (label,))
            decision = TriageDecision(
                task_id=task.id,
                content=task.content,
                project=project,
                labels=labels,
                priority=_priority_for(task, project),
                confidence=0.74,
                reason=f"Fallback règles: mot-clé reconnu pour {project}.",
            )
            return _finalize_decision(task, decision)

    decision = TriageDecision(
        task_id=task.id,
        content=task.content,
        project="Inbox",
        labels=_enrich_labels(task, ("@a_valider",)),
        priority=_priority_for(task, "Inbox"),
        confidence=0.35,
        reason="Fallback règles: classification incertaine.",
    )
    return _finalize_decision(task, decision)


def _finalize_decision(task: Task, decision: TriageDecision) -> TriageDecision:
    if task.due is not None or decision.proposed_due is not None:
        return decision
    proposed_due, reason = _suggest_due_date(task, decision.project)
    if proposed_due is None:
        return decision
    return replace(decision, proposed_due=proposed_due, proposed_due_reason=reason)


def _suggest_due_date(task: Task, project: str, today: date | None = None) -> tuple[date | None, str]:
    if task.due is not None:
        return None, ""
    today = today or date.today()
    text = task.content.casefold()

    if any(word in text for word in ("aujourd'hui", "urgent", "avant ce soir")):
        return today, "Urgence explicite dans la tâche."
    if "demain" in text:
        return _next_business_day(today + timedelta(days=1)), "Demain mentionné dans la tâche."
    if project in {"Santé", "Administratif", "Finances"} or any(
        word in text for word in ("rdv", "rendez-vous", "payer", "facture", "assurance", "formulaire")
    ):
        return _next_business_day(today + timedelta(days=2)), "Action administrative à dater rapidement."
    if project == "Liste de courses":
        return _next_business_day(today + timedelta(days=1)), "Courses à regrouper rapidement."
    if project == "Famille":
        return _next_business_day(today + timedelta(days=1)), "Tâche famille à garder proche."
    if project in {"Thèse", "Startup"}:
        return _next_business_day(today + timedelta(days=3)), "Bloc de travail à planifier cette semaine."
    if project == "Idées":
        return _next_business_day(today + timedelta(days=14)), "Idée à revoir plus tard sans urgence."
    return _next_business_day(today + timedelta(days=7)), "Échéance de revue proposée par défaut."


def _next_business_day(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _enrich_labels(task: Task, labels: tuple[str, ...]) -> tuple[str, ...]:
    enriched = list(labels)
    text = task.content.casefold().strip()
    if task.due is not None and task.due <= date.today() and "@urgent" not in enriched:
        enriched.append("@urgent")
    if any(text.startswith(hint) for hint in LOW_ENERGY_HINTS) and "@faible_energie" not in enriched:
        enriched.append("@faible_energie")
    return tuple(enriched)


def _priority_for(task: Task, project: str) -> int:
    if task.due is not None and task.due <= date.today():
        return 4
    if project in {"Famille", "Thèse", "Startup", "Liste de courses"}:
        return 2
    return max(1, min(task.priority, 3))


def triage_tasks(
    tasks: list[Task],
    llm_client: JsonChatClient | None = None,
    *,
    extra_contexts: dict[str, str] | None = None,
    allow_sensitive_llm: bool = False,
) -> list[TriageDecision]:
    decisions: list[TriageDecision] = []
    active_llm = llm_client
    extra_contexts = extra_contexts or {}
    for task in tasks:
        if task.completed:
            continue
        extra_context = extra_contexts.get(task.id)
        sensitive = is_sensitive_text(_combined_text(task, extra_context))
        if sensitive and not allow_sensitive_llm:
            decisions.append(_sensitive_decision(task))
            continue
        if sensitive and active_llm is None:
            decisions.append(_sensitive_decision(task))
            continue
        if active_llm is None:
            decisions.append(_classify_task_with_rules(task, extra_context=extra_context))
            continue
        try:
            decisions.append(
                _finalize_decision(
                    task,
                    classify_task_with_llm(
                        task,
                        active_llm,
                        extra_context=extra_context,
                        allow_sensitive=allow_sensitive_llm,
                    )
                )
            )
        except LocalLLMError:
            active_llm = None
            if sensitive:
                decisions.append(_sensitive_decision(task))
            else:
                decisions.append(_classify_task_with_rules(task, extra_context=extra_context))
    return decisions
