from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from email.utils import parseaddr
from typing import Any

from app.clients.local_llm import LocalLLMError
from app.models.email import EmailMessage, EmailTriageDecision
from app.services.llm_triage import JsonChatClient
from app.services.safety import is_sensitive_text


CATEGORY_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("newsletter", ("newsletter", "désinscription", "unsubscribe"), "low"),
    ("family", ("crèche", "ecole", "école", "famille", "enfant", "nounou"), "high"),
    ("health", ("santé", "medecin", "médecin", "rdv médical", "ordonnance"), "high"),
    ("finance", ("facture", "assurance", "banque", "paiement", "impôt", "échéance"), "medium"),
    ("startup", ("startup", "client", "pricing", "devis", "produit"), "medium"),
    ("admin", ("formulaire", "dossier", "attestation", "document"), "medium"),
    ("delivery", ("livraison", "colis", "commande"), "low"),
)
ALLOWED_CATEGORIES = {
    "admin",
    "calendar",
    "delivery",
    "family",
    "finance",
    "health",
    "newsletter",
    "personal",
    "security",
    "startup",
    "unknown",
    "work",
}
ALLOWED_IMPORTANCE = {"low", "medium", "high"}
ALLOWED_ACTION_TYPES = {
    "none",
    "todoist_task",
    "reply_needed",
    "manual_review",
    "calendar_review",
    "waiting",
    "read_only_info",
}
ALLOWED_SIGNALS = {"action", "useful_info", "noise", "manual_review"}



PROMOTIONAL_NOISE_MARKERS = (
    "vente privée",
    "vente tres privee",
    "très privée",
    "tres privee",
    "figaro vin",
    "souleiado",
    "mister k",
    "collection",
    "promo",
    "promotion",
    "offre",
    "réduction",
    "reduction",
    "soldes",
    "newsletter",
    "désinscription",
    "desinscription",
    "unsubscribe",
    "découvrez",
    "decouvrez",
    "profitez",
    "sélection",
    "selection",
    "%",
)
SECURITY_MARKERS = (
    "alerte de sécurité",
    "alerte securite",
    "security alert",
    "compte google",
    "google account",
    "connexion suspecte",
)
DELIVERY_MARKERS = ("livraison", "colis", "commande")


@dataclass(frozen=True)
class EmailActionGroup:
    id: str
    title: str
    suggested_task: str
    section: str
    message_ids: tuple[str, ...]
    senders: tuple[str, ...]
    subjects: tuple[str, ...]
    reason: str
    deadline: str | None = None
    manual_review: bool = False
    confidence: float = 0.0

def triage_email(
    message: EmailMessage,
    *,
    client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
) -> EmailTriageDecision:
    text = _message_text(message)
    if client is not None and (allow_sensitive_llm or not is_sensitive_text(text)):
        try:
            return classify_email_with_llm(message, client, allow_sensitive_llm=allow_sensitive_llm)
        except LocalLLMError:
            pass
    return _triage_email_with_rules(message)


def triage_emails(
    messages: list[EmailMessage],
    *,
    client: JsonChatClient | None = None,
    allow_sensitive_llm: bool = False,
) -> list[EmailTriageDecision]:
    if client is None:
        return [_triage_email_with_rules(message) for message in messages]
    return classify_emails_with_llm(messages, client, allow_sensitive_llm=allow_sensitive_llm)


def classify_emails_with_llm(
    messages: list[EmailMessage],
    client: JsonChatClient,
    *,
    allow_sensitive_llm: bool = False,
) -> list[EmailTriageDecision]:
    candidates: list[EmailMessage] = []
    decisions_by_id: dict[str, EmailTriageDecision] = {}
    for message in messages:
        if not allow_sensitive_llm and is_sensitive_text(_message_text(message)):
            decisions_by_id[message.id] = _sensitive_manual_decision(message, source="rules", confidence=0.9)
        else:
            candidates.append(message)

    if candidates:
        try:
            raw = _chat_email_batch(candidates, client, allow_sensitive_llm=allow_sensitive_llm)
            raw_decisions = _raw_decisions(raw, expected_count=len(candidates))
            for message in candidates:
                item = next(
                    (
                        decision
                        for decision in raw_decisions
                        if isinstance(decision, dict) and str(decision.get("message_id") or "") == message.id
                    ),
                    None,
                )
                if item is None:
                    decisions_by_id[message.id] = _triage_email_with_rules(message)
                    continue
                try:
                    decisions_by_id[message.id] = validate_email_decision(
                        item,
                        message,
                        allow_sensitive_llm=allow_sensitive_llm,
                    )
                except LocalLLMError:
                    decisions_by_id[message.id] = _triage_email_with_rules(message)
        except LocalLLMError:
            for message in candidates:
                decisions_by_id[message.id] = _triage_email_with_rules(message)

    return [decisions_by_id.get(message.id) or _triage_email_with_rules(message) for message in messages]


def classify_email_with_llm(
    message: EmailMessage,
    client: JsonChatClient,
    *,
    allow_sensitive_llm: bool = False,
) -> EmailTriageDecision:
    system_prompt = (
        "Tu es l'agent IA local Gmail d'une application TDAH personnelle. "
        "Le modèle tourne sur le serveur local de l'utilisateur. "
        "Ta mission est de lire un mail reçu et de décider s'il est du bruit, une information utile, une action, ou une revue manuelle. "
        "Raisonne sémantiquement: ne te limite pas à des mots-clés. "
        "Si une action est nécessaire, propose une tâche Todoist courte, concrète et actionnable. "
        "Si le mail demande surtout une réponse, propose une tâche de réponse, mais ne rédige pas et n'envoie jamais le mail. "
        "Si le mail concerne un rendez-vous ou une date, propose une revue Agenda, sans écrire dans Google Agenda. "
        "Ne propose jamais d'envoyer, supprimer, archiver, transférer ou marquer comme lu un mail. "
        "Ne propose jamais d'écriture Google Agenda. "
        "Réponds uniquement en JSON valide, sans markdown."
    )
    payload = {
        "schema": {
            "message_id": "string",
            "summary": "string",
            "category": "admin|calendar|delivery|family|finance|health|newsletter|personal|startup|unknown|work",
            "importance": "low|medium|high",
            "requires_action": True,
            "action_type": "none|todoist_task|reply_needed|manual_review|calendar_review|waiting|read_only_info",
            "signal": "action|useful_info|noise|manual_review",
            "suggested_task": "string|null",
            "deadline": "YYYY-MM-DD|null",
            "confidence": 0.0,
            "sensitive": False,
            "manual_review": False,
            "reason": "string",
        },
        "today": date.today().isoformat(),
        "sensitive_content_allowed": allow_sensitive_llm,
        "mail": _email_payload(message),
        "rules": [
            "signal=noise pour pub, newsletter, promo, alerte automatique sans conséquence, notification sociale ou information déjà connue sans action.",
            "signal=useful_info pour information à connaître sans action immédiate.",
            "signal=action seulement si l'utilisateur doit faire quelque chose.",
            "requires_action=true seulement si l'utilisateur doit faire quelque chose.",
            "suggested_task doit être une tâche Todoist autonome si requires_action=true.",
            "deadline doit être null sauf si le mail contient une contrainte temporelle claire ou une échéance à proposer.",
            "manual_review=true si la décision est incertaine, sensible, financière, médicale, ou juridiquement engageante.",
            "Les newsletters et notifications purement informatives ne demandent généralement aucune action.",
            "Aucune action Gmail automatique n'est autorisée.",
        ],
    }
    raw = client.chat_json(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        max_tokens=850,
        temperature=0.15,
        top_p=0.8,
    )
    return validate_email_decision(raw, message, allow_sensitive_llm=allow_sensitive_llm)


def _chat_email_batch(
    messages: list[EmailMessage],
    client: JsonChatClient,
    *,
    allow_sensitive_llm: bool,
) -> dict[str, Any]:
    system_prompt = (
        "Tu es l'agent IA local Gmail d'une application TDAH personnelle. "
        "Le modèle tourne sur le serveur local de l'utilisateur. "
        "Ta mission est de lire un paquet de mails comme une seule boîte de réception et de distinguer bruit, information utile, action, et revue manuelle. "
        "Commence par filtrer mentalement publicités, newsletters, promos, alertes automatiques inutiles et notifications sans conséquence. "
        "Ne remonte comme information utile que ce qui change le planning, une échéance, une attente, une décision, un dossier, la famille, la santé ou les finances. "
        "Erreurs à éviter: Figaro Vin, Souleiado, Mister K, vente privée, collection, promotion ou newsletter commerciale = noise, même si le texte contient livraison, client, facture ou startup. "
        "Livraison simple = useful_info; action seulement s'il faut aller chercher, répondre, choisir un créneau, résoudre un problème ou regrouper plusieurs livraisons à vérifier. "
        "Alertes sécurité Google ou compte familial = action ou manual_review, regroupe les doublons. "
        "Raisonne sémantiquement: ne te limite pas à des mots-clés. "
        "Si une action est nécessaire, propose une tâche Todoist courte, concrète et actionnable. "
        "Si le mail demande une réponse, propose une tâche de réponse, mais ne rédige pas et n'envoie jamais le mail. "
        "Si le mail concerne un rendez-vous ou une date, propose une revue Agenda, sans écrire dans Google Agenda. "
        "Ne propose jamais d'envoyer, supprimer, archiver, transférer ou marquer comme lu un mail. "
        "Ne propose jamais d'écriture Google Agenda. "
        "Réponds uniquement en JSON valide, sans markdown."
    )
    payload = {
        "schema": {
            "decisions": [
                {
                    "message_id": "string",
                    "summary": "string",
                    "category": "admin|calendar|delivery|family|finance|health|newsletter|personal|startup|unknown|work",
                    "importance": "low|medium|high",
                    "requires_action": True,
                    "action_type": "none|todoist_task|reply_needed|manual_review|calendar_review|waiting|read_only_info",
                    "signal": "action|useful_info|noise|manual_review",
                    "suggested_task": "string|null",
                    "deadline": "YYYY-MM-DD|null",
                    "confidence": 0.0,
                    "sensitive": False,
                    "manual_review": False,
                    "reason": "string",
                }
            ]
        },
        "today": date.today().isoformat(),
        "sensitive_content_allowed": allow_sensitive_llm,
        "mail_digest": _email_digest(messages),
        "mails": [_email_payload(message) for message in messages],
        "rules": [
            "Lis mail_digest comme un ensemble avant de décider mail par mail.",
            "Retourne exactement une décision par mail reçu.",
            "signal=noise pour pub, newsletter, promo, offre commerciale, vente privée, collection, alerte automatique sans conséquence, notification sociale ou information déjà connue sans action.",
            "signal=useful_info pour information à connaître sans action immédiate: échéance à surveiller, confirmation, livraison simple, attente, changement de planning ou élément de contexte important.",
            "Ne classe pas une publicité en delivery/startup/action seulement parce qu'elle contient livraison, client, facture, produit ou collection.",
            "signal=action seulement si l'utilisateur doit faire quelque chose.",
            "requires_action=true seulement si l'utilisateur doit faire quelque chose.",
            "suggested_task doit être une tâche Todoist autonome si requires_action=true.",
            "deadline doit être null sauf si le mail contient une contrainte temporelle claire ou une échéance à proposer.",
            "manual_review=true si la décision est incertaine, sensible, financière, médicale, ou juridiquement engageante.",
            "Les newsletters et notifications purement informatives ne demandent généralement aucune action.",
            "Aucune action Gmail automatique n'est autorisée.",
        ],
    }
    return client.chat_json(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        max_tokens=min(2600, 500 + 420 * len(messages)),
        temperature=0.15,
        top_p=0.8,
    )


def _raw_decisions(raw: dict[str, Any], *, expected_count: int) -> list[Any]:
    decisions = raw.get("decisions")
    if isinstance(decisions, list):
        return decisions
    if expected_count == 1:
        return [raw]
    raise LocalLLMError("Réponse Gmail LLM sans liste decisions.")


def validate_email_decision(
    raw: dict[str, Any],
    message: EmailMessage,
    *,
    allow_sensitive_llm: bool = False,
) -> EmailTriageDecision:
    message_id = str(raw.get("message_id") or message.id)
    if message_id != message.id:
        raise LocalLLMError("Décision Gmail LLM pour un autre message.")

    confidence = _bounded_float(raw.get("confidence"), default=0.0)
    sensitive = bool(raw.get("sensitive", False)) or is_sensitive_text(_message_text(message))
    if sensitive and not allow_sensitive_llm:
        return _sensitive_manual_decision(message, source="llm", confidence=max(confidence, 0.9))

    category = _choice(raw.get("category"), ALLOWED_CATEGORIES, default="unknown")
    importance = _choice(raw.get("importance"), ALLOWED_IMPORTANCE, default="low")
    action_type = _choice(raw.get("action_type"), ALLOWED_ACTION_TYPES, default="none")
    raw_signal = str(raw.get("signal") or "").strip().casefold()
    signal = raw_signal if raw_signal in ALLOWED_SIGNALS else ""
    requires_action = bool(raw.get("requires_action", False))
    manual_review = bool(raw.get("manual_review", False))

    if action_type in {"todoist_task", "reply_needed", "calendar_review"}:
        requires_action = True
    if signal == "action":
        requires_action = True
    if action_type == "manual_review" or signal == "manual_review":
        manual_review = True
    if signal == "noise":
        requires_action = False
    if category in {"finance", "health"} and requires_action:
        manual_review = True
    if confidence < 0.55:
        requires_action = False
        manual_review = True
        action_type = "manual_review"
    if sensitive:
        manual_review = True

    suggested_task = _short_text(raw.get("suggested_task"), limit=180)
    if requires_action and not suggested_task:
        suggested_task = _suggest_task(category, message)
    if not requires_action:
        suggested_task = None
        if action_type not in {"manual_review", "waiting", "read_only_info"}:
            action_type = "none"

    if requires_action and importance == "low":
        importance = "medium"

    signal = _normalized_signal(
        signal,
        requires_action=requires_action,
        manual_review=manual_review,
        importance=importance,
        action_type=action_type,
    )
    if signal == "noise":
        importance = "low"

    return EmailTriageDecision(
        message_id=message.id,
        category=category,
        importance=importance,
        requires_action=requires_action,
        suggested_task=suggested_task,
        deadline=_deadline(raw.get("deadline") or raw.get("due_date")),
        sensitive=sensitive,
        manual_review=manual_review,
        summary=_short_text(raw.get("summary"), fallback=_short_summary(message), limit=160),
        confidence=confidence,
        reason=_short_text(raw.get("reason"), fallback="Décision proposée par l'agent Gmail local.", limit=280),
        source="llm",
        action_type=action_type,
        signal=signal,
    )


def _triage_email_with_rules(message: EmailMessage) -> EmailTriageDecision:
    text = _message_text(message).casefold()
    if is_sensitive_text(text):
        return _sensitive_manual_decision(message, source="rules", confidence=0.9)
    if _is_promotional_noise(text):
        return EmailTriageDecision(
            message_id=message.id,
            category="newsletter",
            importance="low",
            requires_action=False,
            summary=_short_summary(message),
            confidence=0.8,
            reason="Publicité, newsletter ou offre commerciale filtrée.",
            source="rules",
            action_type="none",
            signal="noise",
        )
    if _is_security_alert(text):
        return EmailTriageDecision(
            message_id=message.id,
            category="security",
            importance="high",
            requires_action=True,
            suggested_task=_security_task(message),
            manual_review=False,
            summary=_short_summary(message),
            confidence=0.75,
            reason="Alerte sécurité potentiellement actionnable.",
            source="rules",
            action_type="todoist_task",
            signal="action",
        )
    if _is_delivery_info(text):
        return EmailTriageDecision(
            message_id=message.id,
            category="delivery",
            importance="medium",
            requires_action=False,
            summary=_short_summary(message),
            confidence=0.7,
            reason="Information de livraison utile, à regrouper plutôt qu'à transformer seule en tâche.",
            source="rules",
            action_type="read_only_info",
            signal="useful_info",
        )

    for category, keywords, importance in CATEGORY_RULES:
        if any(keyword in text for keyword in keywords):
            requires_action = category not in {"newsletter", "delivery"}
            task = _suggest_task(category, message) if requires_action else None
            manual_review = category in {"finance", "health"}
            return EmailTriageDecision(
                message_id=message.id,
                category=category,
                importance=importance,
                requires_action=requires_action,
                suggested_task=task,
                manual_review=manual_review,
                summary=_short_summary(message),
                confidence=0.65,
                reason="Règle de secours prudente: catégorie déduite par indices simples.",
                source="rules",
                action_type="todoist_task" if requires_action else "read_only_info",
                signal="manual_review" if manual_review else ("action" if requires_action else "useful_info"),
            )

    return EmailTriageDecision(
        message_id=message.id,
        category="unknown",
        importance="low",
        requires_action=False,
        summary=_short_summary(message),
        confidence=0.45,
        reason="Aucune action claire détectée par les règles de secours.",
        source="rules",
        action_type="none",
        signal="noise",
    )

def build_email_action_groups(
    messages: list[EmailMessage], decisions: list[EmailTriageDecision]
) -> list[EmailActionGroup]:
    messages_by_id = {message.id: message for message in messages}
    decisions_by_id = {decision.message_id: decision for decision in decisions}
    groups: list[EmailActionGroup] = []
    used: set[str] = set()

    security = [decision for decision in decisions if _is_security_decision(decision, messages_by_id)]
    if security:
        groups.append(_group_from_decisions(
            "security",
            "Sécurité Google ou compte familial",
            "vérifier les alertes sécurité du compte familial",
            "now",
            security,
            messages_by_id,
            "Alertes similaires regroupées pour éviter les doublons.",
            manual_review=True,
        ))
        used.update(decision.message_id for decision in security)

    finance = [
        decision
        for decision in decisions
        if decision.message_id not in used and decision.category == "finance" and decision.suggested_task
    ]
    if finance:
        title = "Factures, impôts ou abonnements" if len(finance) > 1 else _summary_for_decision(finance[0], messages_by_id)
        task = "vérifier les mails finance reçus" if len(finance) > 1 else finance[0].suggested_task or "vérifier le mail finance reçu"
        groups.append(_group_from_decisions(
            "finance",
            title,
            task,
            "now",
            finance,
            messages_by_id,
            "Sujet financier: vérifier l'expéditeur avant tout clic.",
            manual_review=True,
        ))
        used.update(decision.message_id for decision in finance)

    delivery = [
        decision
        for decision in decisions
        if decision.message_id not in used and decision.category == "delivery" and decision.signal in {"useful_info", "action"}
    ]
    if len(delivery) >= 2:
        groups.append(_group_from_decisions(
            "delivery",
            "Livraisons à vérifier",
            "vérifier les livraisons en cours",
            "simple",
            delivery,
            messages_by_id,
            "Plusieurs notifications de livraison regroupées en une seule action simple.",
        ))
        used.update(decision.message_id for decision in delivery)

    task_buckets: dict[str, list[EmailTriageDecision]] = {}
    for decision in decisions:
        if decision.message_id in used:
            continue
        if decision.signal not in {"action", "manual_review"} or not decision.suggested_task:
            continue
        key = _task_key(decision.suggested_task)
        task_buckets.setdefault(key, []).append(decision)
    for key, items in task_buckets.items():
        first = items[0]
        title = _summary_for_decision(first, messages_by_id) if len(items) == 1 else _group_title(first, len(items))
        groups.append(_group_from_decisions(
            f"task-{len(groups) + 1}",
            title,
            first.suggested_task or "traiter les mails sélectionnés",
            "now" if first.importance == "high" or first.manual_review else "simple",
            items,
            messages_by_id,
            first.reason or "Action proposée par l'agent local.",
            deadline=first.deadline,
            manual_review=first.manual_review,
        ))

    return groups[:8]


def _group_from_decisions(
    group_id: str,
    title: str,
    suggested_task: str,
    section: str,
    decisions: list[EmailTriageDecision],
    messages_by_id: dict[str, EmailMessage],
    reason: str,
    *,
    deadline: str | None = None,
    manual_review: bool = False,
) -> EmailActionGroup:
    subjects = tuple(_summary_for_decision(decision, messages_by_id) for decision in decisions)
    senders = _unique_senders(messages_by_id.get(decision.message_id) for decision in decisions)
    return EmailActionGroup(
        id=group_id,
        title=title,
        suggested_task=suggested_task,
        section=section,
        message_ids=tuple(decision.message_id for decision in decisions),
        senders=senders,
        subjects=subjects,
        reason=reason,
        deadline=deadline,
        manual_review=manual_review or any(decision.manual_review for decision in decisions),
        confidence=max((decision.confidence for decision in decisions), default=0.0),
    )


def _unique_senders(messages) -> tuple[str, ...]:
    senders: list[str] = []
    seen: set[str] = set()
    for message in messages:
        if message is None:
            continue
        sender = _sender_label(message.sender)
        key = sender.casefold()
        if sender and key not in seen:
            seen.add(key)
            senders.append(sender)
    return tuple(senders[:4])


def _sender_label(value: str) -> str:
    name, address = parseaddr(value or "")
    if name and address:
        return f"{name} <{address}>"
    return name or address or "expéditeur inconnu"


def _summary_for_decision(decision: EmailTriageDecision, messages_by_id: dict[str, EmailMessage]) -> str:
    message = messages_by_id.get(decision.message_id)
    if message and message.subject.strip():
        return message.subject.strip()[:120]
    return decision.summary


def _group_title(decision: EmailTriageDecision, count: int) -> str:
    if decision.category == "delivery":
        return f"Livraisons — {count} mails utiles"
    if decision.category == "finance":
        return f"Finance — {count} mails à vérifier"
    if decision.category == "security":
        return f"Sécurité — {count} alertes similaires"
    return f"{decision.category.title()} — {count} mails similaires"


def _task_key(value: str) -> str:
    normalized = " ".join(value.casefold().split())
    for prefix in ("traiter mail famille:", "vérifier mail finance:", "vérifier livraison:", "préparer réponse startup:"):
        if normalized.startswith(prefix):
            return prefix
    return normalized[:80]


def _is_security_decision(decision: EmailTriageDecision, messages_by_id: dict[str, EmailMessage]) -> bool:
    message = messages_by_id.get(decision.message_id)
    text = _message_text(message).casefold() if message else decision.summary.casefold()
    return decision.category == "security" or _is_security_alert(text)


def _is_promotional_noise(text: str) -> bool:
    return any(marker in text for marker in PROMOTIONAL_NOISE_MARKERS)


def _is_security_alert(text: str) -> bool:
    return any(marker in text for marker in SECURITY_MARKERS)


def _is_delivery_info(text: str) -> bool:
    return any(marker in text for marker in DELIVERY_MARKERS)


def _security_task(message: EmailMessage) -> str:
    text = _message_text(message).casefold()
    if "famille" in text or "family" in text:
        return "vérifier le compte Google familial"
    return "vérifier l'alerte de sécurité Google"


def _sensitive_manual_decision(
    message: EmailMessage,
    *,
    source: str,
    confidence: float,
) -> EmailTriageDecision:
    return EmailTriageDecision(
        message_id=message.id,
        category="sensitive",
        importance="high",
        requires_action=False,
        sensitive=True,
        manual_review=True,
        summary="Mail sensible à revoir manuellement.",
        confidence=confidence,
        reason="Contenu sensible: validation utilisateur requise avant traitement agentique.",
        source=source,
        action_type="manual_review",
        signal="manual_review",
    )


def _normalized_signal(
    signal: str,
    *,
    requires_action: bool,
    manual_review: bool,
    importance: str,
    action_type: str,
) -> str:
    if manual_review:
        return "manual_review"
    if requires_action:
        return "action"
    if signal == "useful_info":
        return "useful_info"
    if action_type in {"waiting", "read_only_info"} and importance in {"medium", "high"}:
        return "useful_info"
    return "noise"


def _email_payload(message: EmailMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "subject": message.subject,
        "sender": message.sender,
        "snippet": message.snippet,
        "account": message.account,
        "received_at": message.received_at.isoformat() if message.received_at else None,
    }


def _email_digest(messages: list[EmailMessage]) -> str:
    blocks: list[str] = []
    for index, message in enumerate(messages, start=1):
        received = message.received_at.isoformat() if message.received_at else "date inconnue"
        blocks.append(
            "\n".join(
                [
                    f"MAIL {index} id={message.id}",
                    f"De: {message.sender or 'inconnu'}",
                    f"Reçu: {received}",
                    f"Objet: {message.subject or 'sans objet'}",
                    f"Extrait: {message.snippet or 'aucun extrait'}",
                ]
            )
        )
    return "\n\n---\n\n".join(blocks)


def _message_text(message: EmailMessage) -> str:
    return f"{message.subject} {message.sender} {message.snippet}"


def _suggest_task(category: str, message: EmailMessage) -> str:
    subject = message.subject.strip()
    if category == "family":
        return f"traiter mail famille: {subject}"
    if category == "finance":
        return f"vérifier mail finance: {subject}"
    if category == "startup":
        return f"préparer réponse startup: {subject}"
    if category == "health":
        return f"revoir mail santé: {subject}"
    if category == "delivery":
        return f"vérifier livraison: {subject}"
    if category == "calendar":
        return f"vérifier créneau agenda: {subject}"
    return f"traiter mail: {subject}"


def _short_summary(message: EmailMessage) -> str:
    subject = message.subject.strip()
    return subject[:100] if subject else "Mail sans objet"


def _bounded_float(value: Any, *, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(1.0, number))


def _choice(value: Any, allowed: set[str], *, default: str) -> str:
    candidate = str(value or default).strip().casefold()
    return candidate if candidate in allowed else default


def _short_text(value: Any, *, fallback: str = "", limit: int) -> str:
    text = str(value or fallback).strip()
    return text[:limit]


def _deadline(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return parsed.isoformat()
