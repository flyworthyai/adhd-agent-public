from app.storage.db import AuditStore


def test_audit_store_records_event(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.record(
        source="test",
        action="propose",
        dry_run=True,
        confidence=0.5,
        payload={"id": "1"},
    )

    assert (tmp_path / "agent.db").exists()



def test_task_clarifications_round_trip(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.save_task_clarification(
        task_id="6",
        question="Cette tâche correspond plutôt à quel domaine?",
        answer="course à faire au supermarché",
    )

    clarification = store.get_task_clarification("6")

    assert clarification is not None
    assert clarification.answer == "course à faire au supermarché"
    assert store.list_task_clarifications(["6", "missing"])["6"].question.startswith("Cette tâche")


def test_daily_brief_session_round_trip(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.save_daily_brief_session(
        session_id="brief-1",
        user_request="faire les courses",
        adjustment="matin",
        proposal={"priorities": [{"title": "Courses"}], "agenda": []},
        final={"brief": "Brief final", "agenda": []},
    )

    session = store.get_daily_brief_session("brief-1")

    assert session is not None
    assert session.user_request == "faire les courses"
    assert session.adjustment == "matin"
    assert session.proposal_json["priorities"][0]["title"] == "Courses"
    assert session.final_json is not None
    assert session.final_json["brief"] == "Brief final"


def test_planning_buffer_round_trip(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.save_planning_buffer(
        day="2026-06-06",
        kind="daily",
        plan={
            "stage": "proposal",
            "agenda": [{"period": "09:00-09:30", "title": "Admin"}],
        },
    )

    buffer = store.get_planning_buffer(day="2026-06-06")

    assert buffer is not None
    assert buffer.kind == "daily"
    assert buffer.plan_json["agenda"][0]["title"] == "Admin"


def test_calendar_selection_round_trip(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.save_calendar_selections(
        [
            ("primary", "Personnel", True),
            ("family@example.com", "Famille", False),
        ]
    )

    selections = store.list_calendar_selections()

    assert store.get_selected_calendar_ids() == ["primary"]
    assert {selection.calendar_id: selection.selected for selection in selections} == {
        "primary": True,
        "family@example.com": False,
    }



def test_triage_session_storage_round_trip(tmp_path) -> None:
    store = AuditStore(tmp_path / "agent.db")

    store.save_triage_session(
        session_id="triage-1",
        status="open",
        inbox_hash="abc",
        item_count=1,
    )
    store.save_triage_items(
        session_id="triage-1",
        items=[
            (
                "task-1",
                "ready",
                {"id": "task-1", "content": "payer assurance", "labels": []},
                {"task_id": "task-1", "project": "Admin", "labels": ["action"]},
                {"task_id": "task-1", "project": "Admin", "labels": ["action"]},
            )
        ],
    )

    latest = store.get_latest_triage_session()
    items = store.list_triage_items("triage-1")

    assert latest is not None
    assert latest.id == "triage-1"
    assert items[0].status == "ready"
    assert items[0].final_json["project"] == "Admin"

    updated = store.update_triage_item(
        session_id="triage-1",
        task_id="task-1",
        status="validated",
        final_json={"task_id": "task-1", "project": "Famille", "labels": ["appel"]},
    )

    assert updated is True
    assert store.list_triage_items("triage-1")[0].status == "validated"

    store.mark_triage_items_applied(session_id="triage-1", task_ids=["task-1"])

    assert store.list_triage_items("triage-1")[0].status == "applied"
