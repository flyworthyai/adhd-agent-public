from base64 import b64encode
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.calendar import CalendarSource
from app.storage.db import AuditStore


@pytest.fixture(autouse=True)
def disable_api_auth(monkeypatch) -> None:
    monkeypatch.setenv("APP_BASIC_AUTH_PASSWORD", "")
    monkeypatch.setenv("ENABLE_LOCAL_LLM", "false")
    monkeypatch.setenv("ALLOW_SENSITIVE_LLM", "false")


def test_health_endpoint() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_home_page_exposes_core_actions() -> None:
    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert "Brief" in response.text
    assert "Next" in response.text
    assert "Reprise" in response.text


def test_brief_endpoint_can_run_from_fixture(monkeypatch) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/brief")

    assert response.status_code == 200
    assert "payer assurance maison" in response.text
    assert "First action" in response.text


def test_plan_endpoint_can_run_from_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("CALENDAR_FIXTURE_PATH", str(Path("tests/fixtures/calendar_events.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/plan")

    assert response.status_code == 200
    assert "Planning proposé" in response.text
    assert "Dry-run: aucun événement Google Agenda créé." in response.text


def test_api_requires_basic_auth_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("APP_BASIC_AUTH_USERNAME", "mobile")
    monkeypatch.setenv("APP_BASIC_AUTH_PASSWORD", "secret-password")

    response = TestClient(app).get("/")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Basic realm="ADHD Agent"'


def test_api_accepts_basic_auth_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("APP_BASIC_AUTH_USERNAME", "mobile")
    monkeypatch.setenv("APP_BASIC_AUTH_PASSWORD", "secret-password")
    credentials = b64encode(b"mobile:secret-password").decode("ascii")

    response = TestClient(app).get("/", headers={"Authorization": f"Basic {credentials}"})

    assert response.status_code == 200
    assert "Brief" in response.text


def test_capture_endpoint_returns_actionable_result(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))

    response = TestClient(app).post("/capture", data={"content": "payer assurance maison"})

    assert response.status_code == 200
    assert "Capture" in response.text
    assert "Todoist Inbox" in response.text
    assert "Dry-run: rien ajouté à Todoist." in response.text


def test_capture_endpoint_escapes_content(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))

    response = TestClient(app).post("/capture", data={"content": "<b>acheter lait</b>"})

    assert response.status_code == 200
    assert "<b>acheter lait</b>" not in response.text
    assert "&lt;b&gt;acheter lait&lt;/b&gt;" in response.text



def test_config_page_masks_secret_values(monkeypatch) -> None:
    monkeypatch.setenv("TODOIST_API_TOKEN", "todoist-secret-token")
    monkeypatch.setenv("APP_BASIC_AUTH_PASSWORD", "")

    response = TestClient(app).get("/config")

    assert response.status_code == 200
    assert "Configuration" in response.text
    assert "todoist-secret-token" not in response.text
    assert "********" in response.text


def test_capture_endpoint_can_write_when_real_mode_confirmed(monkeypatch, tmp_path) -> None:
    class FakeTodoistClient:
        def __init__(self, token: str | None) -> None:
            self.token = token

        def create_task(self, content: str, *, project_id: str | None = None) -> str:
            assert self.token == "todoist-token"
            assert content == "acheter lait"
            assert project_id == "inbox-1"
            return "created-1"

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_API_TOKEN", "todoist-token")
    monkeypatch.setenv("TODOIST_INBOX_PROJECT_ID", "inbox-1")
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("APPROVAL_LEVEL", "1")
    monkeypatch.setattr("app.main.TodoistClient", FakeTodoistClient)

    response = TestClient(app).post(
        "/capture",
        data={"content": "acheter lait", "mode": "apply", "confirm_write": "on"},
    )

    assert response.status_code == 200
    assert "Ajouté à Todoist Inbox." in response.text
    assert "created-1" in response.text



def test_triage_endpoint_shows_question_answer_details(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/triage")

    assert response.status_code == 200
    assert "Question" in response.text
    assert "Réponse agent" in response.text
    assert "Valeurs reçues de Todoist" in response.text
    assert "payer assurance maison" in response.text



def test_triage_endpoint_only_shows_inbox_tasks(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/triage")

    assert response.status_code == 200
    assert "payer assurance maison" in response.text
    assert "ranger sac crèche" not in response.text
    assert "échéance" in response.text



def test_triage_shows_sensitive_content_with_guardrail(monkeypatch, tmp_path) -> None:
    fixture = tmp_path / "tasks.json"
    fixture.write_text(
        '[{"id":"s1","content":"préparer réunion marine nationale","project":"Inbox","priority":1}]',
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(fixture))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/triage")

    assert response.status_code == 200
    assert "préparer réunion marine nationale" in response.text
    assert "pas de LLM" in response.text


def test_triage_get_reuses_cached_session_until_refresh(monkeypatch, tmp_path) -> None:
    first = tmp_path / "first.json"
    first.write_text(
        '[{"id":"a","content":"première tâche","project":"Inbox","priority":1}]',
        encoding="utf-8",
    )
    second = tmp_path / "second.json"
    second.write_text(
        '[{"id":"b","content":"seconde tâche","project":"Inbox","priority":1}]',
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(first))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    client = TestClient(app)

    initial = client.get("/triage")
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(second))
    cached = client.get("/triage")
    refreshed = client.post("/triage/refresh")

    assert initial.status_code == 200
    assert "première tâche" in initial.text
    assert "première tâche" in cached.text
    assert "seconde tâche" not in cached.text
    assert "seconde tâche" in refreshed.text


def test_triage_api_updates_item_and_tasks_list(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    client = TestClient(app)

    created = client.post("/api/triage/sessions", json={"force": True})
    session_id = created.json()["session"]["id"]
    patched = client.patch(
        f"/api/triage/sessions/{session_id}/items/6",
        json={"project": "Administratif", "labels": "action admin", "status": "validated"},
    )
    tasks = client.get("/api/tasks", params={"scope": "triaged"})

    assert created.status_code == 200
    assert patched.status_code == 200
    assert patched.json()["item"]["final"]["project"] == "Administratif"
    assert patched.json()["item"]["status"] == "validated"
    task_by_id = {task["id"]: task for task in tasks.json()["tasks"]}
    assert task_by_id["6"]["triage"]["project"] == "Administratif"



def test_tasks_triaged_scope_includes_todoist_label(monkeypatch, tmp_path) -> None:
    fixture = tmp_path / "tasks.json"
    fixture.write_text(
        '[{"id":"done-1","content":"tâche déjà triée","project":"Administratif","labels":["@trié","@action"],"priority":2}]',
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(fixture))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/api/tasks", params={"scope": "triaged"})

    assert response.status_code == 200
    tasks = response.json()["tasks"]
    assert [task["id"] for task in tasks] == ["done-1"]
    assert tasks[0]["triage"]["status"] == "applied"
    assert tasks[0]["triage"]["source"] == "todoist_label"


def test_brief_accepts_user_priorities_query(monkeypatch) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/brief", params={"priorities": "faire les courses"})

    assert response.status_code == 200
    assert "Tes priorités déclarées" in response.text


def test_triage_endpoint_links_validation_tasks_to_clarification(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/triage")

    assert response.status_code == 200
    assert "Préciser la tâche" in response.text
    assert "/triage/clarify/6" in response.text


def test_triage_clarification_page_asks_question(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/triage/clarify/6")

    assert response.status_code == 200
    assert "Préciser la tâche" in response.text
    assert "Question agent" in response.text
    assert "Cette tâche correspond plutôt à quel domaine" in response.text


def test_triage_clarification_answer_is_saved_and_reused(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    client = TestClient(app)

    response = client.post(
        "/triage/clarify/6",
        data={
            "question": "Cette tâche correspond plutôt à quel domaine?",
            "answer": "c'est une course à faire au supermarché",
        },
    )

    assert response.status_code == 200
    assert "Précision enregistrée." in response.text
    assert "Nouvelle réponse agent" in response.text
    assert "Liste de courses" in response.text

    triage_response = client.get("/triage")

    assert triage_response.status_code == 200
    assert "Précision enregistrée utilisée par l'agent" in triage_response.text
    assert "course à faire au supermarché" in triage_response.text


def test_brief_agent_start_adjust_and_finalize(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("CALENDAR_FIXTURE_PATH", str(Path("tests/fixtures/calendar_events.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    client = TestClient(app)

    start = client.post("/brief/agent/start", data={"priorities": "faire les courses"})

    assert start.status_code == 200
    assert "Brief agent" in start.text
    assert "Proposition" in start.text
    assert "Ajuster" in start.text
    assert "Générer brief et agenda" in start.text
    match = re.search(r'/brief/agent/([a-f0-9]+)/adjust', start.text)
    assert match is not None
    session_id = match.group(1)

    adjusted = client.post(
        f"/brief/agent/{session_id}/adjust",
        data={"adjustment": "mets les courses en premier et garde la matinée légère"},
    )

    assert adjusted.status_code == 200
    assert "Proposition ajustée." in adjusted.text
    assert "Dernier ajustement" in adjusted.text

    final = client.post(f"/brief/agent/{session_id}/finalize")

    assert final.status_code == 200
    assert "Brief validé." in final.text
    assert "Brief et agenda" in final.text
    assert "Dry-run: aucun événement Google Agenda créé." in final.text


def test_brief_page_uses_agent_form(monkeypatch) -> None:
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/brief")

    assert response.status_code == 200
    assert 'action="/brief/agent/start"' in response.text
    assert "Préparer avec l'agent" in response.text


def test_gmail_page_uses_local_agent_for_actions(monkeypatch, tmp_path) -> None:
    class FakeLLMClient:
        def chat_json(self, **kwargs):
            return {
                "message_id": "mail-1",
                "summary": "Autorisation crèche à signer.",
                "category": "family",
                "importance": "high",
                "requires_action": True,
                "action_type": "todoist_task",
                "suggested_task": "signer l'autorisation de sortie crèche",
                "deadline": "2026-06-11",
                "confidence": 0.9,
                "sensitive": False,
                "manual_review": False,
                "reason": "Le mail demande une signature.",
            }

    fixture = tmp_path / "gmail.json"
    fixture.write_text(
        '[{"id":"mail-1","subject":"Crèche: autorisation à signer","sender":"creche@example.org","snippet":"Merci de signer."}]',
        encoding="utf-8",
    )
    monkeypatch.setenv("GMAIL_FIXTURE_PATH", str(fixture))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("ENABLE_LOCAL_LLM", "true")
    monkeypatch.setattr("app.main._local_llm_client", lambda: FakeLLMClient())

    response = TestClient(app).get("/gmail")

    assert response.status_code == 200
    assert "Mail" in response.text
    assert "À décider" in response.text
    assert "Créer les tâches cochées" in response.text
    assert "creche@example.org" in response.text
    assert "signer l&#x27;autorisation de sortie crèche" in response.text
    assert "mails lus" in response.text


def test_gmail_task_validation_is_dry_run_by_default(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))

    response = TestClient(app).post(
        "/gmail/tasks",
        data={"task": "vérifier les livraisons en cours"},
    )

    assert response.status_code == 200
    assert "Prévisualisation" in response.text
    assert "vérifier les livraisons en cours" in response.text
    assert "Gmail reste en lecture seule" in response.text


def test_synthese_page_uses_llm_for_all_tasks(monkeypatch, tmp_path) -> None:
    class FakeTextClient:
        def __init__(self) -> None:
            self.messages = []

        def chat_text(self, *, messages, max_tokens=1200, temperature=0.2, top_p=0.85):
            self.messages = messages
            return "Point de situation global généré par le LLM."

    fake = FakeTextClient()
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("ALLOW_SENSITIVE_LLM", "true")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    monkeypatch.setattr("app.main._local_llm_client", lambda: fake)

    response = TestClient(app).get("/synthese")

    assert response.status_code == 200
    assert "Synthèse" in response.text
    assert "Point de situation global généré par le LLM." in response.text
    prompt = fake.messages[-1]["content"]
    assert "payer assurance maison" in prompt
    assert "ranger sac crèche" in prompt
    assert "préparer réunion marine nationale" in prompt


def test_synthese_page_refuses_incomplete_sensitive_summary(monkeypatch, tmp_path) -> None:
    fixture = tmp_path / "tasks.json"
    fixture.write_text(
        '[{"id":"s1","content":"préparer réunion marine nationale","project":"Inbox","priority":1}]',
        encoding="utf-8",
    )
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(fixture))
    monkeypatch.setenv("ALLOW_SENSITIVE_LLM", "false")
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/synthese")

    assert response.status_code == 503
    assert "Autoriser contenu sensible" in response.text



def test_react_api_brief_agenda_and_config(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("CALENDAR_FIXTURE_PATH", str(Path("tests/fixtures/calendar_events.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    client = TestClient(app)

    brief = client.get("/api/brief", params={"priorities": "faire les courses"})
    agenda = client.get("/api/agenda", params={"day": "2026-06-04"})
    config = client.get("/api/config/status")

    assert brief.status_code == 200
    assert "faire les courses" in brief.json()["text"]
    assert agenda.status_code == 200
    assert "slots" in agenda.json()
    assert config.status_code == 200
    assert "dry_run" in config.json()


def test_react_api_gmail_scan_from_fixture(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("GMAIL_FIXTURE_PATH", str(Path("tests/fixtures/gmail_messages.json")))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)

    response = TestClient(app).get("/api/gmail")

    assert response.status_code == 200
    assert "groups" in response.json()
    assert "noise_count" in response.json()


def test_agenda_page_shows_selected_day_events(monkeypatch) -> None:
    monkeypatch.setenv("CALENDAR_FIXTURE_PATH", str(Path("tests/fixtures/calendar_events.json")))

    response = TestClient(app).get("/agenda", params={"day": "2026-06-04"})

    assert response.status_code == 200
    assert "Agenda du 2026-06-04" in response.text
    assert "08:00-08:30 · Crèche" in response.text
    assert "10:00-11:00 · Réunion" in response.text
    assert "Fenêtres libres" in response.text
    assert "08:40-09:50 · libre" in response.text


def test_agenda_config_lists_and_saves_calendars(monkeypatch, tmp_path) -> None:
    class FakeCalendarClient:
        def __init__(self, settings):
            self.settings = settings

        def list_calendars_read_only(self):
            return [
                CalendarSource(id="primary", summary="Personnel", primary=True, selected=True, access_role="owner"),
                CalendarSource(id="family@example.com", summary="Famille", access_role="reader"),
            ]

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.setenv("ENABLE_GOOGLE_CALENDAR", "true")
    monkeypatch.setattr("app.main.CalendarClient", FakeCalendarClient)
    client = TestClient(app)

    page = client.get("/agenda/config")

    assert page.status_code == 200
    assert "Personnel" in page.text
    assert "Famille" in page.text
    assert "Choisir" not in page.text

    saved = client.post(
        "/agenda/config",
        data={
            "calendar_id": ["primary", "family@example.com"],
            "summary": ["Personnel", "Famille"],
            "selected": ["family@example.com"],
        },
    )

    assert saved.status_code == 200
    assert "Sélection enregistrée: 1 agenda" in saved.text
    assert AuditStore(tmp_path / "agent.db").get_selected_calendar_ids() == ["family@example.com"]


def test_plan_page_shows_latest_agent_planning_buffer(monkeypatch, tmp_path) -> None:
    class FakeLLMClient:
        def chat_json(self, **kwargs):
            return {
                "priorities": [
                    {
                        "task_id": "1",
                        "title": "Payer assurance",
                        "why": "Échéance proche.",
                        "action": "Ouvrir le dossier assurance.",
                    }
                ],
                "agenda": [
                    {
                        "period": "09:00-09:30",
                        "title": "Assurance",
                        "duration_minutes": 30,
                        "reason": "Fenêtre libre.",
                    }
                ],
                "rationale": ["Planning agent."],
                "question": "OK?",
                "avoid": "Conserver les buffers.",
            }

    monkeypatch.setenv("TODOIST_FIXTURE_PATH", str(Path("tests/fixtures/todoist_inbox.json")))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "agent.db"))
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    monkeypatch.setattr("app.main._local_llm_client", lambda: FakeLLMClient())

    client = TestClient(app)
    start = client.post("/brief/agent/start", data={"priorities": "journée chargée, traiter assurance"})
    plan = client.get("/plan")

    assert start.status_code == 200
    assert plan.status_code == 200
    assert "Planning agent en buffer" in plan.text
    assert "Charge:" in plan.text
    assert "mode charged" in plan.text
    assert "09:00-09:30 · Assurance" in plan.text
    assert "journée chargée" in plan.text
