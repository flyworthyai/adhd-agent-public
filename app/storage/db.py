from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  timestamp TEXT NOT NULL,
  source TEXT NOT NULL,
  action TEXT NOT NULL,
  dry_run INTEGER NOT NULL,
  confidence REAL,
  user_approval TEXT,
  payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dedupe_keys (
  key TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  created_at TEXT NOT NULL,
  payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_clarifications (
  task_id TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  answer TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_brief_sessions (
  id TEXT PRIMARY KEY,
  user_request TEXT NOT NULL,
  adjustment TEXT NOT NULL,
  proposal_json TEXT NOT NULL,
  final_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS planning_buffer (
  day TEXT NOT NULL,
  kind TEXT NOT NULL,
  plan_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (day, kind)
);

CREATE TABLE IF NOT EXISTS calendar_selection (
  calendar_id TEXT PRIMARY KEY,
  summary TEXT NOT NULL,
  selected INTEGER NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_sessions (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  inbox_hash TEXT NOT NULL,
  item_count INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_items (
  session_id TEXT NOT NULL,
  task_id TEXT NOT NULL,
  status TEXT NOT NULL,
  task_json TEXT NOT NULL,
  agent_json TEXT NOT NULL,
  final_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (session_id, task_id),
  FOREIGN KEY (session_id) REFERENCES triage_sessions(id)
);
"""


@dataclass(frozen=True)
class TaskClarification:
    task_id: str
    question: str
    answer: str
    updated_at: str


@dataclass(frozen=True)
class DailyBriefSession:
    id: str
    user_request: str
    adjustment: str
    proposal_json: dict[str, Any]
    final_json: dict[str, Any] | None
    created_at: str
    updated_at: str




@dataclass(frozen=True)
class CalendarSelection:
    calendar_id: str
    summary: str
    selected: bool
    updated_at: str


@dataclass(frozen=True)
class TriageSessionRecord:
    id: str
    status: str
    inbox_hash: str
    item_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TriageItemRecord:
    session_id: str
    task_id: str
    status: str
    task_json: dict[str, Any]
    agent_json: dict[str, Any]
    final_json: dict[str, Any]
    updated_at: str


@dataclass(frozen=True)
class PlanningBuffer:
    day: str
    kind: str
    plan_json: dict[str, Any]
    updated_at: str


class AuditStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database_path)

    def record(
        self,
        *,
        source: str,
        action: str,
        dry_run: bool,
        confidence: float | None,
        user_approval: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO audit_events
                (timestamp, source, action, dry_run, confidence, user_approval, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(UTC).isoformat(),
                    source,
                    action,
                    int(dry_run),
                    confidence,
                    user_approval,
                    json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                ),
            )

    def has_dedupe_key(self, key: str) -> bool:
        with self._connect() as connection:
            row = connection.execute("SELECT 1 FROM dedupe_keys WHERE key = ?", (key,)).fetchone()
        return row is not None

    def remember_dedupe_key(
        self, *, key: str, source: str, payload: dict[str, Any] | None = None
    ) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO dedupe_keys (key, source, created_at, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    key,
                    source,
                    datetime.now(UTC).isoformat(),
                    json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                ),
            )
        return cursor.rowcount > 0

    def save_task_clarification(self, *, task_id: str, question: str, answer: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO task_clarifications (task_id, question, answer, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                  question = excluded.question,
                  answer = excluded.answer,
                  updated_at = excluded.updated_at
                """,
                (task_id, question, answer, now),
            )

    def get_task_clarification(self, task_id: str) -> TaskClarification | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT task_id, question, answer, updated_at
                FROM task_clarifications
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        return TaskClarification(task_id=row[0], question=row[1], answer=row[2], updated_at=row[3])

    def list_task_clarifications(self, task_ids: list[str]) -> dict[str, TaskClarification]:
        if not task_ids:
            return {}
        placeholders = ",".join("?" for _ in task_ids)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT task_id, question, answer, updated_at
                FROM task_clarifications
                WHERE task_id IN ({placeholders})
                """,
                tuple(task_ids),
            ).fetchall()
        return {
            row[0]: TaskClarification(task_id=row[0], question=row[1], answer=row[2], updated_at=row[3])
            for row in rows
        }

    def save_triage_session(
        self,
        *,
        session_id: str,
        status: str,
        inbox_hash: str,
        item_count: int,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT created_at FROM triage_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            created_at = row[0] if row is not None else now
            connection.execute(
                """
                INSERT INTO triage_sessions (id, status, inbox_hash, item_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  status = excluded.status,
                  inbox_hash = excluded.inbox_hash,
                  item_count = excluded.item_count,
                  updated_at = excluded.updated_at
                """,
                (session_id, status, inbox_hash, item_count, created_at, now),
            )

    def get_triage_session(self, session_id: str) -> TriageSessionRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, status, inbox_hash, item_count, created_at, updated_at
                FROM triage_sessions
                WHERE id = ?
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return TriageSessionRecord(
            id=row[0],
            status=row[1],
            inbox_hash=row[2],
            item_count=int(row[3]),
            created_at=row[4],
            updated_at=row[5],
        )

    def get_latest_triage_session(self) -> TriageSessionRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, status, inbox_hash, item_count, created_at, updated_at
                FROM triage_sessions
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        return TriageSessionRecord(
            id=row[0],
            status=row[1],
            inbox_hash=row[2],
            item_count=int(row[3]),
            created_at=row[4],
            updated_at=row[5],
        )

    def save_triage_items(
        self,
        *,
        session_id: str,
        items: list[tuple[str, str, dict[str, Any], dict[str, Any], dict[str, Any]]],
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            for task_id, status, task_json, agent_json, final_json in items:
                connection.execute(
                    """
                    INSERT INTO triage_items
                    (session_id, task_id, status, task_json, agent_json, final_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, task_id) DO UPDATE SET
                      status = excluded.status,
                      task_json = excluded.task_json,
                      agent_json = excluded.agent_json,
                      final_json = excluded.final_json,
                      updated_at = excluded.updated_at
                    """,
                    (
                        session_id,
                        task_id,
                        status,
                        json.dumps(task_json, ensure_ascii=False, sort_keys=True),
                        json.dumps(agent_json, ensure_ascii=False, sort_keys=True),
                        json.dumps(final_json, ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )

    def list_triage_items(self, session_id: str) -> list[TriageItemRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT session_id, task_id, status, task_json, agent_json, final_json, updated_at
                FROM triage_items
                WHERE session_id = ?
                ORDER BY updated_at DESC, task_id
                """,
                (session_id,),
            ).fetchall()
        return [
            TriageItemRecord(
                session_id=row[0],
                task_id=row[1],
                status=row[2],
                task_json=json.loads(row[3]),
                agent_json=json.loads(row[4]),
                final_json=json.loads(row[5]),
                updated_at=row[6],
            )
            for row in rows
        ]

    def update_triage_item(
        self,
        *,
        session_id: str,
        task_id: str,
        status: str | None = None,
        final_json: dict[str, Any] | None = None,
    ) -> bool:
        current = None
        with self._connect() as connection:
            current = connection.execute(
                """
                SELECT status, final_json
                FROM triage_items
                WHERE session_id = ? AND task_id = ?
                """,
                (session_id, task_id),
            ).fetchone()
            if current is None:
                return False
            next_status = status if status is not None else current[0]
            next_final = final_json if final_json is not None else json.loads(current[1])
            connection.execute(
                """
                UPDATE triage_items
                SET status = ?, final_json = ?, updated_at = ?
                WHERE session_id = ? AND task_id = ?
                """,
                (
                    next_status,
                    json.dumps(next_final, ensure_ascii=False, sort_keys=True),
                    datetime.now(UTC).isoformat(),
                    session_id,
                    task_id,
                ),
            )
        return True

    def mark_triage_items_applied(self, *, session_id: str, task_ids: list[str]) -> None:
        if not task_ids:
            return
        placeholders = ",".join("?" for _ in task_ids)
        with self._connect() as connection:
            connection.execute(
                f"""
                UPDATE triage_items
                SET status = 'applied', updated_at = ?
                WHERE session_id = ? AND task_id IN ({placeholders})
                """,
                (datetime.now(UTC).isoformat(), session_id, *task_ids),
            )

    def save_daily_brief_session(
        self,
        *,
        session_id: str,
        user_request: str,
        adjustment: str,
        proposal: dict[str, Any],
        final: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT created_at FROM daily_brief_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            created_at = row[0] if row is not None else now
            connection.execute(
                """
                INSERT INTO daily_brief_sessions
                (id, user_request, adjustment, proposal_json, final_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  user_request = excluded.user_request,
                  adjustment = excluded.adjustment,
                  proposal_json = excluded.proposal_json,
                  final_json = excluded.final_json,
                  updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    user_request,
                    adjustment,
                    json.dumps(proposal, ensure_ascii=False, sort_keys=True),
                    json.dumps(final, ensure_ascii=False, sort_keys=True) if final is not None else None,
                    created_at,
                    now,
                ),
            )

    def get_daily_brief_session(self, session_id: str) -> DailyBriefSession | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, user_request, adjustment, proposal_json, final_json, created_at, updated_at
                FROM daily_brief_sessions
                WHERE id = ?
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        final_json = json.loads(row[4]) if row[4] else None
        return DailyBriefSession(
            id=row[0],
            user_request=row[1],
            adjustment=row[2],
            proposal_json=json.loads(row[3]),
            final_json=final_json,
            created_at=row[5],
            updated_at=row[6],
        )


    def save_planning_buffer(self, *, day: str, kind: str, plan: dict[str, Any]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO planning_buffer (day, kind, plan_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(day, kind) DO UPDATE SET
                  plan_json = excluded.plan_json,
                  updated_at = excluded.updated_at
                """,
                (
                    day,
                    kind,
                    json.dumps(plan, ensure_ascii=False, sort_keys=True),
                    now,
                ),
            )

    def get_planning_buffer(self, *, day: str, kind: str = "daily") -> PlanningBuffer | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT day, kind, plan_json, updated_at
                FROM planning_buffer
                WHERE day = ? AND kind = ?
                """,
                (day, kind),
            ).fetchone()
        if row is None:
            return None
        return PlanningBuffer(
            day=row[0],
            kind=row[1],
            plan_json=json.loads(row[2]),
            updated_at=row[3],
        )

    def save_calendar_selections(self, selections: list[tuple[str, str, bool]]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            for calendar_id, summary, selected in selections:
                connection.execute(
                    """
                    INSERT INTO calendar_selection (calendar_id, summary, selected, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(calendar_id) DO UPDATE SET
                      summary = excluded.summary,
                      selected = excluded.selected,
                      updated_at = excluded.updated_at
                    """,
                    (calendar_id, summary, int(selected), now),
                )

    def list_calendar_selections(self) -> list[CalendarSelection]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT calendar_id, summary, selected, updated_at
                FROM calendar_selection
                ORDER BY selected DESC, summary COLLATE NOCASE
                """
            ).fetchall()
        return [
            CalendarSelection(
                calendar_id=row[0],
                summary=row[1],
                selected=bool(row[2]),
                updated_at=row[3],
            )
            for row in rows
        ]

    def get_selected_calendar_ids(self) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT calendar_id
                FROM calendar_selection
                WHERE selected = 1
                ORDER BY summary COLLATE NOCASE
                """
            ).fetchall()
        return [row[0] for row in rows]

