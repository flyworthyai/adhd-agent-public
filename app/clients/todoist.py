from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.models.task import Task


TODOIST_BASE_URL = "https://api.todoist.com/api/v1"


class TodoistError(RuntimeError):
    pass


@dataclass(frozen=True)
class TodoistProject:
    id: str
    name: str
    is_inbox: bool = False


class TodoistClient:
    def __init__(self, api_token: str | None) -> None:
        self.api_token = api_token

    def list_tasks(self, project_id: str | None = None) -> list[Task]:
        if not self.api_token:
            return []

        project_items = self.list_projects()
        projects = {project.id: project.name for project in project_items}
        resolved_project_id = self._resolve_project_id(project_id, project_items)
        query = {"project_id": resolved_project_id} if resolved_project_id else None
        payload = self._request_paginated("/tasks", query=query)
        return [self._parse_task(item, projects) for item in payload]

    def _resolve_project_id(
        self, project_id_or_name: str | None, project_items: list[TodoistProject]
    ) -> str | None:
        if not project_id_or_name:
            return None
        value = project_id_or_name.strip()
        project_ids = {project.id for project in project_items}
        if value in project_ids:
            return value
        for project in project_items:
            if value.casefold() == project.name.casefold():
                return project.id
            if value.casefold() == "inbox" and project.is_inbox:
                return project.id
        inbox_project = next((project for project in project_items if project.is_inbox), None)
        if inbox_project:
            return inbox_project.id
        raise TodoistError("TODOIST_INBOX_PROJECT_ID introuvable dans les projets Todoist.")

    def list_projects(self) -> list[TodoistProject]:
        if not self.api_token:
            return []
        payload = self._request_paginated("/projects")
        return [
            TodoistProject(
                id=str(item["id"]),
                name=str(item["name"]),
                is_inbox=bool(item.get("inbox_project", False) or item.get("is_inbox_project", False)),
            )
            for item in payload
        ]

    def list_labels(self) -> set[str]:
        if not self.api_token:
            return set()
        payload = self._request_paginated("/labels")
        return {str(item["name"]) for item in payload}

    def create_label(self, name: str) -> None:
        self._request("POST", "/labels", payload={"name": name})

    def create_task(self, content: str, *, project_id: str | None = None) -> str:
        payload: dict[str, Any] = {"content": content}
        if project_id:
            payload["project_id"] = project_id
        response = self._request("POST", "/tasks", payload=payload)
        if not isinstance(response, dict) or "id" not in response:
            raise TodoistError("Todoist n'a pas retourné l'identifiant de tâche créée.")
        return str(response["id"])

    def update_task(
        self,
        task_id: str,
        *,
        project_id: str | None = None,
        labels: list[str] | None = None,
        priority: int | None = None,
        due_date: date | None = None,
    ) -> None:
        if project_id:
            self._request("POST", f"/tasks/{task_id}/move", payload={"project_id": project_id})

        payload: dict[str, Any] = {}
        if labels is not None:
            payload["labels"] = labels
        if priority is not None:
            payload["priority"] = _to_todoist_priority(priority)
        if due_date is not None:
            payload["due_date"] = due_date.isoformat()
        if payload:
            self._request("POST", f"/tasks/{task_id}", payload=payload)

    def _request_paginated(
        self,
        path: str,
        *,
        query: dict[str, str | None] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page_query = dict(query or {})
            page_query["limit"] = "200"
            if cursor:
                page_query["cursor"] = cursor
            payload = self._request("GET", path, query=page_query)
            if isinstance(payload, list):
                return payload
            if not isinstance(payload, dict):
                return results
            page_results = payload.get("results", [])
            if isinstance(page_results, list):
                results.extend(page_results)
            cursor = payload.get("next_cursor")
            if not cursor:
                return results

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        query: dict[str, str | None] | None = None,
    ) -> Any:
        if not self.api_token:
            raise TodoistError("Token Todoist absent.")
        url = f"{TODOIST_BASE_URL}{path}"
        if query:
            clean_query = {key: value for key, value in query.items() if value is not None}
            if clean_query:
                url = f"{url}?{urllib.parse.urlencode(clean_query)}"
        body = None
        headers = {"Authorization": f"Bearer {self.api_token}"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise TodoistError(f"Todoist a répondu HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise TodoistError("Todoist indisponible ou réseau bloqué.") from exc
        if not raw:
            return None
        return json.loads(raw)

    def _parse_task(self, item: dict[str, Any], projects: dict[str, str]) -> Task:
        due_value = item.get("due", {}).get("date") if item.get("due") else None
        parsed_due = _parse_todoist_due_date(due_value)
        project_id = str(item.get("project_id", ""))
        return Task(
            id=str(item["id"]),
            content=str(item["content"]),
            project=projects.get(project_id, "Inbox"),
            labels=tuple(f"@{label}" for label in item.get("labels", [])),
            priority=_from_todoist_priority(int(item.get("priority", 1))),
            due=parsed_due,
            postponed_count=int(item.get("postponed_count", 0)),
            completed=bool(item.get("checked", False)),
        )


def _parse_todoist_due_date(value: str | None) -> date | None:
    if not value:
        return None
    raw = value.strip()
    try:
        if "T" not in raw:
            return date.fromisoformat(raw)
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _from_todoist_priority(priority: int) -> int:
    return max(1, min(4, priority))


def _to_todoist_priority(priority: int) -> int:
    return max(1, min(4, priority))
