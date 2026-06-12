from datetime import date

from app.clients.local_llm import LocalLLMError
from app.models.task import Task
from app.services.triage import classify_task, triage_tasks


def test_sensitive_task_is_flagged_and_left_for_review() -> None:
    decision = classify_task(Task(id="1", content="copier mail confidentiel marine nationale"))

    assert decision.project == "Inbox"
    assert decision.sensitive is True
    assert "@sensible" in decision.labels
    assert "@a_valider" in decision.labels


def test_rule_fallback_keeps_moderate_confidence_when_llm_missing() -> None:
    decision = classify_task(Task(id="2", content="payer assurance maison"))

    assert "@action" in decision.labels
    assert decision.confidence < 0.8
    assert decision.reason.startswith("Fallback règles:")


def test_uncertain_task_stays_in_inbox_for_validation() -> None:
    decision = classify_task(Task(id="3", content="penser au truc"))

    assert decision.project == "Inbox"
    assert decision.labels == ("@a_valider",)


def test_completed_tasks_are_not_triaged() -> None:
    decisions = triage_tasks(
        [
            Task(id="1", content="payer assurance maison"),
            Task(id="2", content="déjà fait", completed=True),
        ]
    )

    assert [decision.task_id for decision in decisions] == ["1"]



class FakeLLMClient:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response or {}
        self.error = error
        self.calls = 0

    def chat_json(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


def test_local_llm_can_classify_uncertain_task() -> None:
    client = FakeLLMClient(
        {
            "task_id": "3",
            "domain": "family",
            "type": "action",
            "confidence": 0.91,
            "labels": ["@action", "@next"],
            "target_project": "Famille",
            "sensitive": False,
            "reason": "Tâche familiale concrète.",
        }
    )

    decision = classify_task(Task(id="3", content="acheter couches"), llm_client=client)

    assert client.calls == 1
    assert decision.project == "Famille"
    assert decision.labels == ("@action", "@next")
    assert decision.confidence == 0.91


def test_local_llm_is_primary_for_triage() -> None:
    client = FakeLLMClient(
        {
            "task_id": "2",
            "domain": "finance",
            "type": "action",
            "confidence": 0.93,
            "labels": ["@action"],
            "target_project": "Finances",
            "priority": 3,
            "due_date": "2026-06-08",
            "due_date_reason": "Paiement à ne pas laisser traîner.",
            "sensitive": False,
            "reason": "L'assurance relève du suivi financier, même si elle concerne la maison.",
        }
    )

    decision = classify_task(Task(id="2", content="payer assurance maison"), llm_client=client)

    assert client.calls == 1
    assert decision.project == "Finances"
    assert decision.priority == 3
    assert decision.proposed_due == date(2026, 6, 8)
    assert decision.reason.startswith("L'assurance relève")


def test_sensitive_task_is_not_sent_to_local_llm() -> None:
    client = FakeLLMClient({"target_project": "Startup", "confidence": 1.0})

    decision = classify_task(
        Task(id="1", content="copier mail confidentiel marine nationale"), llm_client=client
    )

    assert client.calls == 0
    assert decision.project == "Inbox"
    assert decision.sensitive is True


def test_local_llm_failure_falls_back_to_rules() -> None:
    client = FakeLLMClient(error=LocalLLMError("boom"))

    decision = classify_task(Task(id="3", content="penser au truc"), llm_client=client)

    assert client.calls == 1
    assert decision.project == "Inbox"
    assert decision.labels == ("@a_valider",)


def test_triage_disables_local_llm_after_first_failure() -> None:
    client = FakeLLMClient(error=LocalLLMError("offline"))

    decisions = triage_tasks(
        [
            Task(id="1", content="penser au truc"),
            Task(id="2", content="acheter couches"),
        ],
        llm_client=client,
    )

    assert client.calls == 1
    assert [decision.project for decision in decisions] == ["Inbox", "Inbox"]



def test_triage_adds_urgency_and_low_energy_labels() -> None:
    task = Task(id="urgent", content="acheter lait", due=date(2020, 1, 1))

    decision = classify_task(task)

    assert "@urgent" in decision.labels
    assert "@faible_energie" in decision.labels
    assert decision.priority == 4



def test_triage_proposes_due_date_when_missing() -> None:
    decision = classify_task(Task(id="medical", content="Prendre rendez-vous chez le médecin"))

    assert decision.project == "Santé"
    assert decision.proposed_due is not None
    assert decision.proposed_due_reason



def test_shopping_task_gets_shopping_category() -> None:
    decision = classify_task(Task(id="shop", content="acheter lait pain légumes"))

    assert decision.project == "Liste de courses"
    assert "@courses" in decision.labels
    assert decision.proposed_due is not None



def test_skyr_purchase_goes_to_shopping_list() -> None:
    decision = classify_task(Task(id="skyr", content="Acheter deux pots de skyr"))

    assert decision.project == "Liste de courses"
    assert "@courses" in decision.labels
    assert "@faible_energie" in decision.labels
    assert decision.proposed_due is not None


def test_triage_uses_extra_context_for_uncertain_task() -> None:
    decisions = triage_tasks(
        [Task(id="vague", content="ancienne tâche trop vague")],
        extra_contexts={"vague": "c'est une course à faire au supermarché"},
    )

    assert decisions[0].project == "Liste de courses"
    assert "@courses" in decisions[0].labels


def test_sensitive_task_can_be_sent_to_local_llm_when_allowed() -> None:
    client = FakeLLMClient(
        {
            "task_id": "s",
            "domain": "admin",
            "confidence": 0.88,
            "labels": ["@action"],
            "target_project": "Administratif",
            "priority": 2,
            "sensitive": True,
            "reason": "Contenu sensible traité après validation utilisateur.",
        }
    )

    decision = classify_task(
        Task(id="s", content="préparer réunion marine nationale"),
        llm_client=client,
        allow_sensitive_llm=True,
    )

    assert client.calls == 1
    assert decision.project == "Administratif"
    assert decision.sensitive is True
    assert "@sensible" in decision.labels
    assert "@a_valider" not in decision.labels


def test_sensitive_task_returns_manual_review_if_allowed_but_llm_fails() -> None:
    client = FakeLLMClient(error=LocalLLMError("offline"))

    decision = classify_task(
        Task(id="s", content="préparer réunion marine nationale"),
        llm_client=client,
        allow_sensitive_llm=True,
    )

    assert client.calls == 1
    assert decision.project == "Inbox"
    assert decision.labels == ("@sensible", "@a_valider")
