import json
from pathlib import Path

from app.commands.common import load_email_messages
from app.models.email import EmailMessage
from app.services.email_triage import build_email_action_groups, triage_emails
from app.storage.db import AuditStore


def test_gmail_scan_proposes_actions_but_prevents_duplicates(tmp_path) -> None:
    messages = load_email_messages(Path("tests/fixtures/gmail_messages.json"))
    decisions = triage_emails(messages)
    store = AuditStore(tmp_path / "agent.db")

    first_pass = [
        decision.suggested_task
        for decision in decisions
        if decision.requires_action
        and decision.suggested_task
        and store.remember_dedupe_key(key=decision.dedupe_key, source="test")
    ]
    second_pass = [
        decision.suggested_task
        for decision in decisions
        if decision.requires_action
        and decision.suggested_task
        and store.remember_dedupe_key(key=decision.dedupe_key, source="test")
    ]

    assert len(first_pass) == 2
    assert second_pass == []


def test_sensitive_email_goes_to_manual_review() -> None:
    messages = load_email_messages(Path("tests/fixtures/gmail_messages.json"))
    decisions = triage_emails(messages)
    sensitive = next(decision for decision in decisions if decision.message_id == "m4")

    assert sensitive.sensitive is True
    assert sensitive.manual_review is True
    assert sensitive.requires_action is False


class FakeLLMClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages = []

    def chat_json(self, **kwargs):
        self.calls += 1
        self.messages.append(kwargs.get("messages", []))
        return self.responses.pop(0)


def test_gmail_agent_proposes_contextual_action() -> None:
    client = FakeLLMClient(
        [
            {
                "message_id": "mail-1",
                "summary": "Autorisation crèche à signer avant jeudi.",
                "category": "family",
                "importance": "high",
                "requires_action": True,
                "action_type": "todoist_task",
                "suggested_task": "signer l'autorisation de sortie crèche",
                "deadline": "2026-06-11",
                "confidence": 0.92,
                "sensitive": False,
                "manual_review": False,
                "reason": "Le mail demande une signature avec échéance explicite.",
            }
        ]
    )

    decisions = triage_emails(
        [
            EmailMessage(
                id="mail-1",
                subject="Crèche: autorisation à signer avant jeudi",
                sender="creche@example.org",
                snippet="Merci de signer l'autorisation de sortie.",
            )
        ],
        client=client,
    )

    decision = decisions[0]
    assert client.calls == 1
    assert decision.source == "llm"
    assert decision.requires_action is True
    assert decision.suggested_task == "signer l'autorisation de sortie crèche"
    assert decision.deadline == "2026-06-11"
    assert decision.reason.startswith("Le mail demande")
    payload = json.loads(client.messages[0][1]["content"])
    assert payload["mails"][0]["subject"] == "Crèche: autorisation à signer avant jeudi"


def test_gmail_agent_does_not_send_sensitive_mail_to_llm_without_validation() -> None:
    client = FakeLLMClient([])

    decisions = triage_emails(
        [
            EmailMessage(
                id="sensitive",
                subject="Dossier confidentiel marine nationale",
                sender="blocked@example.org",
                snippet="Ne pas traiter automatiquement.",
            )
        ],
        client=client,
        allow_sensitive_llm=False,
    )

    assert client.calls == 0
    assert decisions[0].source == "rules"
    assert decisions[0].sensitive is True
    assert decisions[0].manual_review is True


def test_gmail_agent_can_process_sensitive_mail_when_allowed() -> None:
    client = FakeLLMClient(
        [
            {
                "message_id": "sensitive",
                "summary": "Dossier sensible à traiter avec validation.",
                "category": "work",
                "importance": "high",
                "requires_action": True,
                "action_type": "manual_review",
                "suggested_task": "revoir le dossier sensible et décider de la suite",
                "deadline": None,
                "confidence": 0.86,
                "sensitive": True,
                "manual_review": True,
                "reason": "Le contenu est sensible mais l'autorisation LLM locale est active.",
            }
        ]
    )

    decisions = triage_emails(
        [
            EmailMessage(
                id="sensitive",
                subject="Dossier confidentiel marine nationale",
                sender="blocked@example.org",
                snippet="Prévoir une action.",
            )
        ],
        client=client,
        allow_sensitive_llm=True,
    )

    assert client.calls == 1
    assert decisions[0].source == "llm"
    assert decisions[0].requires_action is True
    assert decisions[0].manual_review is True
    assert decisions[0].suggested_task == "revoir le dossier sensible et décider de la suite"



def test_gmail_agent_batches_multiple_messages_in_one_call() -> None:
    client = FakeLLMClient(
        [
            {
                "decisions": [
                    {
                        "message_id": "m1",
                        "summary": "Mail actionnable.",
                        "category": "admin",
                        "importance": "medium",
                        "requires_action": True,
                        "action_type": "todoist_task",
                        "suggested_task": "traiter le formulaire reçu",
                        "deadline": None,
                        "confidence": 0.8,
                        "sensitive": False,
                        "manual_review": False,
                        "reason": "Le mail demande de compléter un formulaire.",
                    },
                    {
                        "message_id": "m2",
                        "summary": "Newsletter sans action.",
                        "category": "newsletter",
                        "importance": "low",
                        "requires_action": False,
                        "action_type": "read_only_info",
                        "suggested_task": None,
                        "deadline": None,
                        "confidence": 0.9,
                        "sensitive": False,
                        "manual_review": False,
                        "reason": "Information seulement.",
                    },
                ]
            }
        ]
    )

    decisions = triage_emails(
        [
            EmailMessage(id="m1", subject="Formulaire à compléter", snippet="Merci de compléter."),
            EmailMessage(id="m2", subject="Newsletter", snippet="Nouveautés du mois."),
        ],
        client=client,
    )

    assert client.calls == 1
    assert [decision.source for decision in decisions] == ["llm", "llm"]
    assert decisions[0].suggested_task == "traiter le formulaire reçu"
    assert decisions[1].requires_action is False
    payload = json.loads(client.messages[0][1]["content"])
    assert len(payload["mails"]) == 2



def test_gmail_agent_discriminates_action_useful_info_and_noise_from_digest() -> None:
    client = FakeLLMClient(
        [
            {
                "decisions": [
                    {
                        "message_id": "action",
                        "summary": "Facture assurance à vérifier.",
                        "category": "finance",
                        "importance": "high",
                        "requires_action": True,
                        "action_type": "todoist_task",
                        "signal": "action",
                        "suggested_task": "vérifier la facture assurance reçue",
                        "deadline": "2026-06-12",
                        "confidence": 0.88,
                        "sensitive": False,
                        "manual_review": True,
                        "reason": "Échéance financière à valider.",
                    },
                    {
                        "message_id": "info",
                        "summary": "Colis livré aujourd'hui.",
                        "category": "delivery",
                        "importance": "medium",
                        "requires_action": False,
                        "action_type": "read_only_info",
                        "signal": "useful_info",
                        "suggested_task": None,
                        "deadline": None,
                        "confidence": 0.82,
                        "sensitive": False,
                        "manual_review": False,
                        "reason": "Information utile mais aucune action requise.",
                    },
                    {
                        "message_id": "noise",
                        "summary": "Promo du mois.",
                        "category": "newsletter",
                        "importance": "low",
                        "requires_action": False,
                        "action_type": "none",
                        "signal": "noise",
                        "suggested_task": None,
                        "deadline": None,
                        "confidence": 0.95,
                        "sensitive": False,
                        "manual_review": False,
                        "reason": "Publicité sans conséquence.",
                    },
                ]
            }
        ]
    )

    decisions = triage_emails(
        [
            EmailMessage(id="action", subject="Assurance: facture à régler", snippet="Échéance vendredi."),
            EmailMessage(id="info", subject="Votre colis a été livré", snippet="Déposé en boîte aux lettres."),
            EmailMessage(id="noise", subject="-30% cette semaine", snippet="Offre promotionnelle."),
        ],
        client=client,
    )

    assert client.calls == 1
    assert [decision.signal for decision in decisions] == ["manual_review", "useful_info", "noise"]
    assert decisions[0].suggested_task == "vérifier la facture assurance reçue"
    assert decisions[1].requires_action is False
    assert decisions[2].importance == "low"
    payload = json.loads(client.messages[0][1]["content"])
    assert "MAIL 1 id=action" in payload["mail_digest"]
    assert "MAIL 3 id=noise" in payload["mail_digest"]
    assert "signal=noise" in " ".join(payload["rules"])



def test_gmail_rules_filter_commercial_false_positive_as_noise() -> None:
    decisions = triage_emails(
        [
            EmailMessage(
                id="promo",
                subject="Découvrez la Vente Très Privée estivale du Figaro Vin consacrée à la Provence",
                sender="newsletter@lefigaro.fr",
                snippet="Livraison offerte sur une sélection de bouteilles.",
            )
        ]
    )

    assert decisions[0].signal == "noise"
    assert decisions[0].requires_action is False
    assert decisions[0].suggested_task is None


def test_gmail_groups_delivery_messages_into_one_todoist_proposal() -> None:
    messages = [
        EmailMessage(id="d1", subject="Votre colis a été livré", sender="Shop <suivi@example.com>"),
        EmailMessage(id="d2", subject="Votre colis est en cours de livraison", sender="transport@example.com"),
        EmailMessage(id="d3", subject="Nous avons un colis pour vous", sender="pickup@example.com"),
    ]
    decisions = triage_emails(messages)

    groups = build_email_action_groups(messages, decisions)

    assert len(groups) == 1
    assert groups[0].suggested_task == "vérifier les livraisons en cours"
    assert groups[0].section == "simple"
    assert len(groups[0].message_ids) == 3
    assert "Shop <suivi@example.com>" in groups[0].senders
