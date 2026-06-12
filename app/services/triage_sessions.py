from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import uuid4

from app.models.task import Task, TriageDecision
from app.services.todoist_triage import TodoistMutationPlan, build_todoist_plans, normalize_label
from app.storage.db import AuditStore, TriageItemRecord, TriageSessionRecord

TRIAGE_ITEM_STATUSES = {"ready", "review", "validated", "ignored", "applied"}
TRIAGED_LABEL = "trié"


@dataclass(frozen=True)
class TriageSessionItem:
    task: Task
    agent_plan: TodoistMutationPlan
    final_plan: TodoistMutationPlan
    status: str
    updated_at: str


@dataclass(frozen=True)
class TriageSessionView:
    session: TriageSessionRecord
    items: tuple[TriageSessionItem, ...]


def inbox_hash(tasks: list[Task]) -> str:
    payload = [_task_payload(task) for task in sorted(tasks, key=lambda item: item.id)]
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_triage_session(
    store: AuditStore,
    *,
    tasks: list[Task],
    plans: list[TodoistMutationPlan],
    session_id: str | None = None,
) -> TriageSessionView:
    session_id = session_id or uuid4().hex
    plan_by_task_id = {plan.task_id: plan for plan in plans}
    items: list[tuple[str, str, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for task in tasks:
        plan = plan_by_task_id.get(task.id)
        if plan is None:
            continue
        status = "ready" if plan.ready else "review"
        plan_payload = _plan_payload(plan)
        items.append((task.id, status, _task_payload(task), plan_payload, plan_payload))

    store.save_triage_session(
        session_id=session_id,
        status="open",
        inbox_hash=inbox_hash(tasks),
        item_count=len(items),
    )
    store.save_triage_items(session_id=session_id, items=items)
    session = store.get_triage_session(session_id)
    if session is None:
        raise RuntimeError("Session de triage introuvable après création.")
    return load_triage_session(store, session.id)


def load_latest_triage_session(store: AuditStore) -> TriageSessionView | None:
    session = store.get_latest_triage_session()
    if session is None:
        return None
    return load_triage_session(store, session.id)


def load_triage_session(store: AuditStore, session_id: str) -> TriageSessionView:
    session = store.get_triage_session(session_id)
    if session is None:
        raise KeyError(session_id)
    records = store.list_triage_items(session_id)
    items = tuple(_item_from_record(record) for record in records)
    return TriageSessionView(session=session, items=items)


def update_triage_session_item(
    store: AuditStore,
    *,
    session_id: str,
    task_id: str,
    patch: dict[str, Any],
) -> TriageSessionItem | None:
    view = load_triage_session(store, session_id)
    current = next((item for item in view.items if item.task.id == task_id), None)
    if current is None:
        return None
    final_payload = _plan_payload(current.final_plan)
    if "project" in patch:
        project = str(patch["project"]).strip()
        if project:
            final_payload["project"] = project
            final_payload["project_id"] = None
    if "labels" in patch:
        labels = patch["labels"]
        if isinstance(labels, str):
            labels = [part.strip() for part in labels.replace(",", " ").split()]
        if isinstance(labels, list):
            final_payload["labels"] = [normalize_label(str(label)) for label in labels if str(label).strip()]
    if "priority" in patch:
        try:
            final_payload["priority"] = max(1, min(4, int(patch["priority"])))
        except (TypeError, ValueError):
            pass
    if "proposed_due" in patch:
        due = str(patch["proposed_due"] or "").strip()
        final_payload["proposed_due"] = due or None
        if due and not final_payload.get("proposed_due_reason"):
            final_payload["proposed_due_reason"] = "Échéance corrigée par l'utilisateur."
    if "proposed_due_reason" in patch:
        final_payload["proposed_due_reason"] = str(patch["proposed_due_reason"] or "").strip()
    if "reason" in patch:
        final_payload["reason"] = str(patch["reason"] or "").strip()
    else:
        reason = str(final_payload.get("reason") or "").strip()
        if "project" in patch or "labels" in patch or "priority" in patch or "proposed_due" in patch:
            final_payload["reason"] = (reason + " Correction utilisateur prise en compte.").strip()

    status = patch.get("status")
    next_status = str(status) if status is not None else current.status
    if next_status not in TRIAGE_ITEM_STATUSES:
        next_status = current.status
    updated = store.update_triage_item(
        session_id=session_id,
        task_id=task_id,
        status=next_status,
        final_json=final_payload,
    )
    if not updated:
        return None
    refreshed = load_triage_session(store, session_id)
    return next((item for item in refreshed.items if item.task.id == task_id), None)


def build_apply_plans_from_session(
    view: TriageSessionView,
    *,
    projects_by_name: dict[str, str],
    existing_labels: set[str],
    create_missing_labels: bool,
    task_ids: list[str] | None = None,
    include_ready: bool = False,
) -> list[TodoistMutationPlan]:
    wanted_ids = set(task_ids or [])
    decisions: list[TriageDecision] = []
    for item in view.items:
        if wanted_ids and item.task.id not in wanted_ids:
            continue
        if not wanted_ids:
            allowed = {"validated"}
            if include_ready:
                allowed.add("ready")
            if item.status not in allowed:
                continue
        plan = item.final_plan
        decisions.append(
            TriageDecision(
                task_id=item.task.id,
                content=item.task.content,
                project=plan.project,
                labels=_labels_with_triaged(plan.labels),
                priority=plan.priority,
                confidence=plan.confidence,
                sensitive=plan.sensitive,
                reason=plan.reason,
                proposed_due=plan.proposed_due,
                proposed_due_reason=plan.proposed_due_reason,
            )
        )
    return build_todoist_plans(
        decisions,
        projects_by_name=projects_by_name,
        existing_labels=existing_labels,
        create_missing_labels=create_missing_labels,
    )


def _labels_with_triaged(labels: tuple[str, ...]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for label in (*labels, TRIAGED_LABEL):
        clean = normalize_label(label)
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            normalized.append(clean)
    return tuple(normalized)


def triage_session_payload(view: TriageSessionView) -> dict[str, Any]:
    return {
        "id": view.session.id,
        "status": view.session.status,
        "inbox_hash": view.session.inbox_hash,
        "item_count": view.session.item_count,
        "created_at": view.session.created_at,
        "updated_at": view.session.updated_at,
        "items": [_session_item_payload(item) for item in view.items],
    }


def task_with_triage_payload(task: Task, item: TriageSessionItem | None = None) -> dict[str, Any]:
    payload = _task_payload(task)
    payload["triage"] = None if item is None else {
        "status": item.status,
        "project": item.final_plan.project,
        "labels": list(item.final_plan.labels),
        "priority": item.final_plan.priority,
        "proposed_due": item.final_plan.proposed_due.isoformat() if item.final_plan.proposed_due else None,
        "confidence": item.final_plan.confidence,
        "updated_at": item.updated_at,
    }
    return payload


def _session_item_payload(item: TriageSessionItem) -> dict[str, Any]:
    return {
        "task": _task_payload(item.task),
        "status": item.status,
        "agent": _plan_payload(item.agent_plan),
        "final": _plan_payload(item.final_plan),
        "updated_at": item.updated_at,
    }


def _item_from_record(record: TriageItemRecord) -> TriageSessionItem:
    return TriageSessionItem(
        task=_task_from_payload(record.task_json),
        agent_plan=_plan_from_payload(record.agent_json),
        final_plan=_plan_from_payload(record.final_json),
        status=record.status,
        updated_at=record.updated_at,
    )


def _task_payload(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "content": task.content,
        "project": task.project,
        "labels": list(task.labels),
        "priority": task.priority,
        "due": task.due.isoformat() if task.due else None,
        "postponed_count": task.postponed_count,
        "completed": task.completed,
    }


def _task_from_payload(payload: dict[str, Any]) -> Task:
    due = _date_or_none(payload.get("due"))
    return Task(
        id=str(payload.get("id", "")),
        content=str(payload.get("content", "")),
        project=str(payload.get("project") or "Inbox"),
        labels=tuple(str(label) for label in payload.get("labels", []) if str(label).strip()),
        priority=int(payload.get("priority") or 1),
        due=due,
        postponed_count=int(payload.get("postponed_count") or 0),
        completed=bool(payload.get("completed", False)),
    )


def _plan_payload(plan: TodoistMutationPlan) -> dict[str, Any]:
    return {
        "task_id": plan.task_id,
        "project": plan.project,
        "project_id": plan.project_id,
        "labels": list(plan.labels),
        "missing_labels": list(plan.missing_labels),
        "priority": plan.priority,
        "confidence": plan.confidence,
        "sensitive": plan.sensitive,
        "ready": plan.ready,
        "reason": plan.reason,
        "proposed_due": plan.proposed_due.isoformat() if plan.proposed_due else None,
        "proposed_due_reason": plan.proposed_due_reason,
    }


def _plan_from_payload(payload: dict[str, Any]) -> TodoistMutationPlan:
    return TodoistMutationPlan(
        task_id=str(payload.get("task_id", "")),
        project=str(payload.get("project") or "Inbox"),
        project_id=str(payload["project_id"]) if payload.get("project_id") else None,
        labels=tuple(str(label) for label in payload.get("labels", []) if str(label).strip()),
        missing_labels=tuple(str(label) for label in payload.get("missing_labels", []) if str(label).strip()),
        priority=max(1, min(4, int(payload.get("priority") or 1))),
        confidence=float(payload.get("confidence") or 0.0),
        sensitive=bool(payload.get("sensitive", False)),
        ready=bool(payload.get("ready", False)),
        reason=str(payload.get("reason") or ""),
        proposed_due=_date_or_none(payload.get("proposed_due")),
        proposed_due_reason=str(payload.get("proposed_due_reason") or ""),
    )


def _date_or_none(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None
