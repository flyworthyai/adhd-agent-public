from datetime import date

import pytest

from app.clients.local_llm import LocalLLMError, parse_json_content
from app.models.task import Task
from app.services.llm_triage import validate_task_classification


def test_parse_json_content_accepts_think_blocks_and_fences() -> None:
    parsed = parse_json_content('<think>scratchpad</think>```json\n{"ok": true}\n```')

    assert parsed == {"ok": True}


def test_validate_task_classification_restricts_unknown_projects() -> None:
    decision = validate_task_classification(
        {
            "task_id": "1",
            "confidence": 0.95,
            "target_project": "Projet inventé",
            "labels": ["@action", "@label_invente"],
            "sensitive": False,
            "reason": "Classification trop créative.",
        },
        Task(id="1", content="faire un truc"),
    ).to_decision(Task(id="1", content="faire un truc"))

    assert decision.project == "Inbox"
    assert decision.labels == ("@a_valider",)
    assert decision.confidence == 0.5


def test_validate_task_classification_accepts_safe_project_aliases() -> None:
    decision = validate_task_classification(
        {
            "task_id": "1",
            "domain": "finance",
            "confidence": 0.9,
            "target_project": "Finance",
            "labels": ["@action"],
            "sensitive": False,
        },
        Task(id="1", content="payer assurance"),
    ).to_decision(Task(id="1", content="payer assurance"))

    assert decision.project == "Finances"
    assert decision.labels == ("@action",)
    assert decision.confidence == 0.9


def test_validate_task_classification_rejects_wrong_task_id() -> None:
    with pytest.raises(LocalLLMError):
        validate_task_classification({"task_id": "2"}, Task(id="1", content="faire un truc"))


def test_validate_task_classification_accepts_due_date_and_shopping_project() -> None:
    decision = validate_task_classification(
        {
            "task_id": "shop",
            "domain": "shopping",
            "confidence": 0.92,
            "target_project": "Liste de courses",
            "labels": ["courses", "faible_energie"],
            "priority": 2,
            "due_date": "2026-06-08",
            "due_date_reason": "Achat alimentaire concret à regrouper rapidement.",
            "sensitive": False,
            "reason": "Achat alimentaire simple.",
        },
        Task(id="shop", content="Acheter deux pots de skyr"),
    ).to_decision(Task(id="shop", content="Acheter deux pots de skyr"))

    assert decision.project == "Liste de courses"
    assert decision.labels == ("@courses", "@faible_energie")
    assert decision.priority == 2
    assert decision.proposed_due == date(2026, 6, 8)
    assert decision.proposed_due_reason == "Achat alimentaire concret à regrouper rapidement."
