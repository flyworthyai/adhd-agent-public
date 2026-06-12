from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    dry_run: bool = True
    approval_level: int = 0
    database_path: Path = Path("data/agent.db")
    audit_log_path: Path = Path("data/audit.log")
    todoist_api_token: str | None = None
    todoist_inbox_project_id: str | None = None
    todoist_fixture_path: Path | None = None
    calendar_fixture_path: Path | None = None
    gmail_fixture_path: Path | None = None
    enable_local_llm: bool = False
    allow_sensitive_llm: bool = False
    local_llm_base_url: str = "http://127.0.0.1:8002/v1"
    local_llm_model: str = "Qwen/Qwen3.6-35B-A3B"
    local_llm_timeout_seconds: float = 20.0
    app_auth_username: str = "dopamine"
    app_auth_password: str | None = None
    google_oauth_client_secret_path: Path | None = None
    google_token_path: Path = Path("data/google_token.json")
    google_oauth_port: int = 8765
    gmail_query: str = "newer_than:14d"
    gmail_max_results: int = 10
    calendar_days_ahead: int = 7
    enable_todoist: bool = True
    enable_daily_brief: bool = True
    enable_next: bool = True
    enable_reprise: bool = True
    enable_google_calendar: bool = False
    enable_gmail: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv()
        return cls(
            dry_run=_bool_env("DRY_RUN", True),
            approval_level=int(os.getenv("APPROVAL_LEVEL", "0")),
            database_path=Path(os.getenv("DATABASE_PATH", "data/agent.db")),
            audit_log_path=Path(os.getenv("AUDIT_LOG_PATH", "data/audit.log")),
            todoist_api_token=os.getenv("TODOIST_API_TOKEN") or None,
            todoist_inbox_project_id=os.getenv("TODOIST_INBOX_PROJECT_ID") or None,
            todoist_fixture_path=Path(path) if (path := os.getenv("TODOIST_FIXTURE_PATH")) else None,
            calendar_fixture_path=Path(path) if (path := os.getenv("CALENDAR_FIXTURE_PATH")) else None,
            gmail_fixture_path=Path(path) if (path := os.getenv("GMAIL_FIXTURE_PATH")) else None,
            enable_local_llm=_bool_env("ENABLE_LOCAL_LLM", False),
            allow_sensitive_llm=_bool_env("ALLOW_SENSITIVE_LLM", False),
            local_llm_base_url=os.getenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:8002/v1"),
            local_llm_model=os.getenv("LOCAL_LLM_MODEL", "Qwen/Qwen3.6-35B-A3B"),
            local_llm_timeout_seconds=float(os.getenv("LOCAL_LLM_TIMEOUT_SECONDS", "20")),
            app_auth_username=os.getenv("APP_BASIC_AUTH_USERNAME", "dopamine"),
            app_auth_password=os.getenv("APP_BASIC_AUTH_PASSWORD") or None,
            google_oauth_client_secret_path=Path(path)
            if (path := os.getenv("GOOGLE_OAUTH_CLIENT_SECRET_PATH"))
            else None,
            google_token_path=Path(os.getenv("GOOGLE_TOKEN_PATH", "data/google_token.json")),
            google_oauth_port=int(os.getenv("GOOGLE_OAUTH_PORT", "8765")),
            gmail_query=os.getenv("GMAIL_QUERY", "newer_than:14d"),
            gmail_max_results=int(os.getenv("GMAIL_MAX_RESULTS", "10")),
            calendar_days_ahead=int(os.getenv("CALENDAR_DAYS_AHEAD", "7")),
            enable_todoist=_bool_env("ENABLE_TODOIST", True),
            enable_daily_brief=_bool_env("ENABLE_DAILY_BRIEF", True),
            enable_next=_bool_env("ENABLE_NEXT", True),
            enable_reprise=_bool_env("ENABLE_REPRISE", True),
            enable_google_calendar=_bool_env("ENABLE_GOOGLE_CALENDAR", False),
            enable_gmail=_bool_env("ENABLE_GMAIL", False),
        )
