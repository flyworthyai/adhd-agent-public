from __future__ import annotations

from datetime import date

import pytest

from app.clients.local_llm import LocalLLMError
from app.models.task import Task
from app.services.synthesis import build_task_synthesis


class FakeTextClient:
    def __init__(self, text: str = "Synthèse LLM") -> None:
        self.text = text
        self.messages: list[dict[str, str]] = []

    def chat_text(self, *, messages, max_tokens=1200, temperature=0.2, top_p=0.85):
        self.messages = messages
        return self.text


def test_task_synthesis_requires_llm_client() -> None:
    with pytest.raises(LocalLLMError, match="LLM local"):
        build_task_synthesis([Task(id="1", content="payer assurance")], client=None)


def test_task_synthesis_is_llm_only_and_includes_all_active_tasks() -> None:
    client = FakeTextClient("Point global généré par le modèle.")

    text = build_task_synthesis(
        [
            Task(id="1", content="payer assurance", project="Finances", due=date(2026, 6, 8)),
            Task(id="2", content="ranger sac crèche", project="Famille"),
            Task(id="done", content="déjà terminé", completed=True),
        ],
        client=client,
        today=date(2026, 6, 6),
    )

    prompt = client.messages[-1]["content"]
    assert text == "Point global généré par le modèle."
    assert "payer assurance" in prompt
    assert "ranger sac crèche" in prompt
    assert "déjà terminé" not in prompt
    assert "chaque identifiant Todoist" in prompt


def test_task_synthesis_blocks_sensitive_tasks_without_validation() -> None:
    client = FakeTextClient()

    with pytest.raises(LocalLLMError, match="Autoriser contenu sensible"):
        build_task_synthesis(
            [Task(id="s", content="préparer réunion marine nationale")],
            client=client,
            allow_sensitive_llm=False,
        )

    assert client.messages == []


def test_task_synthesis_can_include_sensitive_tasks_when_allowed() -> None:
    client = FakeTextClient()

    build_task_synthesis(
        [Task(id="s", content="préparer réunion marine nationale")],
        client=client,
        allow_sensitive_llm=True,
    )

    assert "marine nationale" in client.messages[-1]["content"]
