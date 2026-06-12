from app.models.task import Task, TriageDecision
from app.services.clarification import build_clarification_question


class FakeLLMClient:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def chat_json(self, **kwargs):
        self.calls += 1
        return self.response


def test_build_clarification_question_uses_local_llm() -> None:
    client = FakeLLMClient(
        {
            "task_id": "6",
            "question": "Cette tâche concerne plutôt quel domaine?",
            "options": ["courses", "admin", "famille"],
            "reason": "La tâche est trop vague pour choisir un projet.",
        }
    )

    question = build_clarification_question(
        Task(id="6", content="ancienne tâche trop vague"),
        TriageDecision(
            task_id="6",
            content="ancienne tâche trop vague",
            project="Inbox",
            labels=("@a_valider",),
            confidence=0.35,
            reason="Classification incertaine.",
        ),
        client,
    )

    assert client.calls == 1
    assert question.source == "llm"
    assert question.question == "Cette tâche concerne plutôt quel domaine?"
    assert question.options == ("courses", "admin", "famille")


def test_sensitive_clarification_does_not_call_llm() -> None:
    client = FakeLLMClient({})

    question = build_clarification_question(
        Task(id="s", content="préparer réunion marine nationale"),
        TriageDecision(
            task_id="s",
            content="préparer réunion marine nationale",
            project="Inbox",
            labels=("@sensible", "@a_valider"),
            sensitive=True,
            confidence=0.95,
            reason="Revue manuelle.",
        ),
        client,
    )

    assert client.calls == 0
    assert question.source == "fallback"
    assert "sans ajouter de détail sensible" in question.question


def test_sensitive_clarification_calls_llm_when_allowed() -> None:
    client = FakeLLMClient(
        {
            "task_id": "s",
            "question": "Quel est l'objectif de cette tâche sensible?",
            "options": ["préparer", "répondre", "attendre"],
            "reason": "Validation utilisateur active.",
        }
    )

    question = build_clarification_question(
        Task(id="s", content="préparer réunion marine nationale"),
        TriageDecision(
            task_id="s",
            content="préparer réunion marine nationale",
            project="Inbox",
            labels=("@sensible", "@a_valider"),
            sensitive=True,
            confidence=0.95,
            reason="Revue manuelle.",
        ),
        client,
        allow_sensitive_llm=True,
    )

    assert client.calls == 1
    assert question.source == "llm"
    assert question.question.startswith("Quel est l'objectif")
