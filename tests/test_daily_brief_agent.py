import json
from datetime import date, datetime

from app.models.calendar import CalendarEvent
from app.models.task import Task
from app.services.daily_brief_agent import (
    build_final_daily_brief,
    propose_daily_priorities,
)


class FakeLLMClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages = []

    def chat_json(self, **kwargs):
        self.calls += 1
        self.messages.append(kwargs.get("messages", []))
        return self.responses.pop(0)


def test_daily_brief_agent_proposes_priorities_with_reasons() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [
                    {
                        "task_id": "courses",
                        "title": "Faire les courses",
                        "why": "Demande explicite de l'utilisateur et besoin logistique.",
                        "action": "Préparer la liste puis partir au supermarché.",
                    }
                ],
                "agenda": [
                    {
                        "period": "09:00-09:45",
                        "title": "Courses",
                        "duration_minutes": 45,
                        "reason": "Priorité déclarée.",
                    }
                ],
                "rationale": ["La demande utilisateur prime sur les tâches moins urgentes."],
                "question": "Veux-tu placer les courses le matin ou l'après-midi?",
                "avoid": "Ne pas ajouter un gros dossier avant les courses.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="courses", content="faire les courses", project="Liste de courses")],
        [],
        user_request="je dois absolument faire les courses",
        client=client,
        today=date(2026, 6, 5),
    )

    assert client.calls == 1
    assert proposal.source == "llm"
    assert proposal.priorities[0].task_id == "courses"
    assert proposal.priorities[0].why.startswith("Demande explicite")
    assert proposal.agenda[0].period == "09:00-09:45"
    assert proposal.agenda[0].duration_minutes == 45
    user_payload = json.loads(client.messages[0][1]["content"])
    assert user_payload["schema"]["agenda"][0]["period"] == "HH:MM-HH:MM"
    assert user_payload["day_agenda"]["free_windows"][0]["start"] == "07:00"


def test_daily_brief_agent_builds_final_brief() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [
                    {
                        "task_id": "admin",
                        "title": "Traiter dossier assurance",
                        "why": "Échéance proche.",
                        "action": "Ouvrir le dossier et envoyer la pièce manquante.",
                    }
                ],
                "agenda": [
                    {"period": "10:00-10:30", "title": "Assurance", "duration_minutes": 30, "reason": "Bloc court."}
                ],
                "rationale": ["Sécuriser l'échéance."],
                "question": "OK?",
                "avoid": "Ne pas disperser la matinée.",
            },
            {
                "brief": "Aujourd'hui: sécuriser le dossier assurance, puis garder de la marge.",
                "agenda": [
                    {"period": "10:00-10:30", "title": "Assurance", "duration_minutes": 30, "reason": "Priorité validée."}
                ],
                "first_action": "Ouvrir le dossier assurance.",
                "avoid": "Ne pas traiter toute la pile admin.",
                "notes": ["Aucune écriture Agenda."],
            },
        ]
    )
    tasks = [Task(id="admin", content="traiter dossier assurance", project="Administratif")]
    proposal = propose_daily_priorities(tasks, [], user_request="traiter assurance", client=client)

    final = build_final_daily_brief(tasks, [], proposal, user_request="traiter assurance", client=client)

    assert client.calls == 2
    assert final.source == "llm"
    assert "sécuriser le dossier" in final.brief
    assert final.agenda[0].title == "Assurance"


def test_daily_brief_agent_fallback_uses_existing_context() -> None:
    proposal = propose_daily_priorities(
        [
            Task(id="1", content="payer assurance", project="Finances", due=date(2026, 6, 4), priority=3),
            Task(id="2", content="faire les courses", project="Liste de courses"),
        ],
        [
            CalendarEvent(
                id="event",
                title="RDV",
                start=datetime(2026, 6, 5, 9, 0),
                end=datetime(2026, 6, 5, 10, 0),
            )
        ],
        user_request="faire les courses",
        client=None,
        today=date(2026, 6, 5),
    )

    assert proposal.source == "fallback"
    assert len(proposal.priorities) <= 3
    assert proposal.rationale


def test_daily_brief_agent_includes_sensitive_tasks_when_allowed() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [
                    {
                        "task_id": "s",
                        "title": "Préparer réunion sensible",
                        "why": "Validation utilisateur active.",
                        "action": "Préparer les points essentiels.",
                    }
                ],
                "agenda": [],
                "rationale": ["Contenu sensible autorisé par config."],
                "question": "OK?",
                "avoid": "Ne pas diffuser le détail.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="s", content="préparer réunion marine nationale", priority=4)],
        [],
        user_request="traiter la réunion",
        client=client,
        allow_sensitive_llm=True,
        today=date(2026, 6, 6),
    )

    user_prompt = client.messages[0][1]["content"]
    assert "marine nationale" in user_prompt
    assert proposal.priorities[0].task_id == "s"


def test_daily_brief_agent_excludes_sensitive_tasks_by_default() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [],
                "agenda": [],
                "rationale": ["Aucune tâche sensible transmise."],
                "question": "OK?",
                "avoid": "Garder la marge.",
            }
        ]
    )

    propose_daily_priorities(
        [Task(id="s", content="préparer réunion marine nationale", priority=4)],
        [],
        user_request="traiter la réunion",
        client=client,
        today=date(2026, 6, 6),
    )

    user_prompt = client.messages[0][1]["content"]
    assert "marine nationale" not in user_prompt


def test_daily_brief_agent_rejects_blocks_outside_free_windows() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [
                    {
                        "task_id": "admin",
                        "title": "Traiter dossier assurance",
                        "why": "Demande du jour.",
                        "action": "Ouvrir le dossier.",
                    }
                ],
                "agenda": [
                    {
                        "period": "10:15-10:45",
                        "title": "Bloc dans réunion",
                        "duration_minutes": 30,
                        "reason": "Devrait être rejeté.",
                    },
                    {
                        "period": "11:20-11:45",
                        "title": "Bloc assurance",
                        "duration_minutes": 25,
                        "reason": "Fenêtre libre après buffer.",
                    },
                ],
                "rationale": ["Utiliser une vraie fenêtre libre."],
                "question": "OK?",
                "avoid": "Ne pas remplir la journée.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="admin", content="traiter dossier assurance", project="Administratif")],
        [
            CalendarEvent(
                id="meeting",
                title="Réunion",
                start=datetime(2026, 6, 5, 10, 0),
                end=datetime(2026, 6, 5, 11, 0),
            )
        ],
        user_request="traiter assurance",
        client=client,
        today=date(2026, 6, 5),
    )

    prompt_payload = json.loads(client.messages[0][1]["content"])
    assert {window["start"] for window in prompt_payload["day_agenda"]["free_windows"]} >= {"07:00", "11:10"}
    assert [block.title for block in proposal.agenda] == ["Bloc assurance"]
    assert proposal.agenda[0].period == "11:20-11:45"


def test_daily_brief_agent_passes_charged_capacity_mode() -> None:
    client = FakeLLMClient(
        [
            {
                "priorities": [],
                "agenda": [
                    {
                        "period": "09:00-10:00",
                        "title": "Bloc dense",
                        "duration_minutes": 60,
                        "reason": "Utilisateur en capacité.",
                    }
                ],
                "rationale": ["Journée chargée demandée."],
                "question": "OK?",
                "avoid": "Conserver les buffers.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="1", content="traiter dossier", project="Administratif")],
        [],
        user_request="Aujourd'hui ma journée peut être chargée, je me sens capable de gérer.",
        client=client,
        today=date(2026, 6, 6),
    )

    payload = json.loads(client.messages[0][1]["content"])
    assert payload["capacity_mode"] == "charged"
    assert payload["planning_load_budget"]["capacity_mode"] == "charged"
    assert payload["planning_load_budget"]["target_load_ratio"] == 0.78
    assert proposal.agenda[0].title == "Bloc dense"


def test_daily_brief_agent_accepts_dense_day_more_than_three_blocks() -> None:
    agenda = [
        {
            "period": f"{hour:02d}:{minute:02d}-{hour:02d}:{minute + 20:02d}",
            "title": f"Bloc {index}",
            "duration_minutes": 20,
            "reason": "Remplissage proportionnel à une bonne forme.",
        }
        for index, (hour, minute) in enumerate(
            [(7, 0), (7, 30), (8, 0), (8, 30), (9, 0), (9, 30), (10, 0), (10, 30)],
            start=1,
        )
    ]
    client = FakeLLMClient(
        [
            {
                "priorities": [],
                "agenda": agenda,
                "rationale": ["La journée est dense car l'utilisateur se sent en forme."],
                "question": "OK?",
                "avoid": "Conserver les buffers.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="1", content="traiter dossier", project="Administratif")],
        [],
        user_request="Je suis en très bonne forme, fais-moi une journée chargée.",
        client=client,
        today=date(2026, 6, 6),
    )

    assert len(proposal.agenda) == 8
    assert proposal.agenda[-1].title == "Bloc 8"



def test_daily_brief_agent_caps_blocks_at_load_budget_ceiling() -> None:
    agenda = [
        {
            "period": f"{start:02d}:00-{start + 2:02d}:00",
            "title": f"Gros bloc {index}",
            "duration_minutes": 120,
            "reason": "Bloc volontairement long.",
        }
        for index, start in enumerate([7, 9, 11, 13, 15, 17, 19], start=1)
    ]
    client = FakeLLMClient(
        [
            {
                "priorities": [],
                "agenda": agenda,
                "rationale": ["Réponse trop chargée."],
                "question": "OK?",
                "avoid": "Conserver les buffers.",
            }
        ]
    )

    proposal = propose_daily_priorities(
        [Task(id="1", content="traiter dossier", project="Administratif")],
        [],
        user_request="journée normale",
        client=client,
        today=date(2026, 6, 6),
    )

    assert len(proposal.agenda) == 5
    assert sum(block.duration_minutes for block in proposal.agenda) == 600
