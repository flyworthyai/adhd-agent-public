from __future__ import annotations

import re

from app.models.llm_outputs import NextAction
from app.models.task import Task
from app.services.safety import is_sensitive_task, visible_tasks


VAGUE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(payer|r[eé]gler|paiement|facture|assurance)\b", "ouvrir le paiement et décider: payer maintenant ou programmer une date"),
    (r"\b(appeler|t[eé]l[eé]phoner|rappeler)\b", "ouvrir le contact, préparer une phrase, appeler une fois"),
    (r"\b(rdv|rendez-vous|prendre rendez-vous)\b", "ouvrir l'agenda et proposer deux créneaux possibles"),
    (r"\b(r[eé]pondre|reply|devis|client)\b", "écrire une réponse brouillon de 5 lignes sans l'envoyer"),
    (r"\b(th[eè]se|doctorat|recherche)\b", "ouvrir le document de thèse et écrire 5 lignes"),
    (r"\b(mail|email|gmail|mails)\b", "ouvrir les 10 derniers mails non lus et noter uniquement les échéances"),
    (r"\b(startup|produit|pricing|pitch)\b", "ouvrir la note produit et ajouter un titre de section"),
    (r"\b(compta|banque|finance|imp[oô]t)\b", "ouvrir le relevé et identifier 3 lignes inconnues"),
    (r"\b(maison|courses|famille|enfant|cr[eè]che)\b", "faire une action visible de 5 minutes pour la maison"),
)

DIRECT_ACTION_VERBS = {
    "acheter",
    "appeler",
    "envoyer",
    "faire",
    "lire",
    "ouvrir",
    "payer",
    "prendre",
    "répondre",
    "repondre",
    "réserver",
    "reserver",
    "signer",
}


def build_next_action(task: Task) -> NextAction:
    if is_sensitive_task(task):
        return NextAction(
            action="mettre l'élément sensible en revue manuelle",
            duration="5 min",
            why_this="Le contenu ne doit pas être traité automatiquement.",
            stop_condition="S'arrêter après l'avoir isolé pour revue.",
        )

    text = task.content.strip()
    lowered = text.casefold()
    action = ""

    for pattern, replacement in VAGUE_PATTERNS:
        if re.search(pattern, lowered):
            action = replacement
            break

    if not action:
        first_word = lowered.split(" ", 1)[0] if lowered else ""
        if first_word in DIRECT_ACTION_VERBS:
            action = text
        else:
            action = f"ouvrir la tâche et écrire la première étape concrète: {text}"

    return NextAction(
        action=action,
        duration="5-15 min",
        why_this="Action courte avec un arrêt visible.",
        stop_condition="S'arrêter dès que le premier résultat visible existe.",
    )


def choose_next_task(tasks: list[Task]) -> Task | None:
    candidates = [task for task in visible_tasks(tasks) if not task.completed]
    if not candidates:
        return None
    return sorted(
        candidates,
        key=lambda task: (
            task.due is None,
            task.due.isoformat() if task.due else "9999-12-31",
            -task.priority,
            task.postponed_count,
        ),
    )[0]
