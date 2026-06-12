from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


ENV_PATH = Path(".env")
GOOGLE_CLIENT_SECRET_JSON = "GOOGLE_CLIENT_SECRET_JSON"
GOOGLE_CLIENT_SECRET_DEFAULT_PATH = Path("data/google_client_secret.json")

BOOL_KEYS = {
    "DRY_RUN",
    "ENABLE_TODOIST",
    "ENABLE_DAILY_BRIEF",
    "ENABLE_NEXT",
    "ENABLE_REPRISE",
    "ENABLE_GOOGLE_CALENDAR",
    "ENABLE_GMAIL",
    "ENABLE_LOCAL_LLM",
    "ALLOW_SENSITIVE_LLM",
}

SECRET_KEYS = {
    "TODOIST_API_TOKEN",
    "APP_BASIC_AUTH_PASSWORD",
}

TEXT_KEYS = {
    "DATABASE_PATH",
    "AUDIT_LOG_PATH",
    "TODOIST_API_TOKEN",
    "TODOIST_INBOX_PROJECT_ID",
    "TODOIST_FIXTURE_PATH",
    "CALENDAR_FIXTURE_PATH",
    "GMAIL_FIXTURE_PATH",
    "GOOGLE_OAUTH_CLIENT_SECRET_PATH",
    "GOOGLE_TOKEN_PATH",
    "GOOGLE_OAUTH_PORT",
    "GMAIL_QUERY",
    "GMAIL_MAX_RESULTS",
    "CALENDAR_DAYS_AHEAD",
    "LOCAL_LLM_BASE_URL",
    "LOCAL_LLM_MODEL",
    "LOCAL_LLM_TIMEOUT_SECONDS",
    "APP_BASIC_AUTH_USERNAME",
    "APP_BASIC_AUTH_PASSWORD",
    "APPROVAL_LEVEL",
}

CONFIG_KEYS = tuple(
    [
        "DRY_RUN",
        "APPROVAL_LEVEL",
        "TODOIST_API_TOKEN",
        "TODOIST_INBOX_PROJECT_ID",
        "GOOGLE_OAUTH_CLIENT_SECRET_PATH",
        "GOOGLE_TOKEN_PATH",
        "GOOGLE_OAUTH_PORT",
        "ENABLE_GMAIL",
        "GMAIL_QUERY",
        "GMAIL_MAX_RESULTS",
        "ENABLE_GOOGLE_CALENDAR",
        "CALENDAR_DAYS_AHEAD",
        "ENABLE_LOCAL_LLM",
        "ALLOW_SENSITIVE_LLM",
        "LOCAL_LLM_BASE_URL",
        "LOCAL_LLM_MODEL",
        "LOCAL_LLM_TIMEOUT_SECONDS",
        "APP_BASIC_AUTH_USERNAME",
        "APP_BASIC_AUTH_PASSWORD",
        "ENABLE_TODOIST",
        "ENABLE_DAILY_BRIEF",
        "ENABLE_NEXT",
        "ENABLE_REPRISE",
        "DATABASE_PATH",
        "AUDIT_LOG_PATH",
        "TODOIST_FIXTURE_PATH",
        "CALENDAR_FIXTURE_PATH",
        "GMAIL_FIXTURE_PATH",
    ]
)


@dataclass(frozen=True)
class ConfigUpdateResult:
    changed: tuple[str, ...]
    google_client_secret_saved: bool = False


def read_env_values(path: Path = ENV_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def display_value(key: str, value: str | None) -> str:
    if not value:
        return ""
    if key not in SECRET_KEYS:
        return value
    suffix = value[-4:] if len(value) >= 4 else "set"
    return f"********{suffix}"


def configured_label(value: str | None) -> str:
    return "configuré" if value else "absent"


def save_config_form(form: Mapping[str, str], path: Path = ENV_PATH) -> ConfigUpdateResult:
    updates: dict[str, str] = {}

    for key in BOOL_KEYS:
        if key in CONFIG_KEYS and key in form:
            updates[key] = "true" if form.get(key) == "on" else "false"

    for key in TEXT_KEYS:
        if key in BOOL_KEYS:
            continue
        raw_value = form.get(key)
        if raw_value is None:
            continue
        value = _clean_one_line(raw_value)
        if key in SECRET_KEYS and not value:
            continue
        if key == "APPROVAL_LEVEL":
            value = _approval_level(value)
        updates[key] = value

    google_json = form.get(GOOGLE_CLIENT_SECRET_JSON, "").strip()
    google_saved = False
    if google_json:
        _save_google_client_secret(google_json, GOOGLE_CLIENT_SECRET_DEFAULT_PATH)
        updates["GOOGLE_OAUTH_CLIENT_SECRET_PATH"] = str(GOOGLE_CLIENT_SECRET_DEFAULT_PATH)
        google_saved = True

    changed = write_env_updates(updates, path=path)
    for key in changed:
        os.environ[key] = updates[key]
    return ConfigUpdateResult(changed=changed, google_client_secret_saved=google_saved)


def write_env_updates(updates: Mapping[str, str], path: Path = ENV_PATH) -> tuple[str, ...]:
    allowed = set(CONFIG_KEYS)
    clean_updates = {key: _clean_one_line(value) for key, value in updates.items() if key in allowed}
    if not clean_updates:
        return ()

    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen: set[str] = set()
    output: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw_line:
            output.append(raw_line)
            continue
        key = raw_line.split("=", 1)[0].strip()
        if key in clean_updates:
            output.append(f"{key}={clean_updates[key]}")
            seen.add(key)
        else:
            output.append(raw_line)

    for key in CONFIG_KEYS:
        if key in clean_updates and key not in seen:
            output.append(f"{key}={clean_updates[key]}")

    path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return tuple(key for key in CONFIG_KEYS if key in clean_updates)


def _approval_level(value: str) -> str:
    try:
        level = int(value)
    except ValueError:
        level = 0
    return str(max(0, min(level, 1)))


def _clean_one_line(value: str) -> str:
    cleaned = value.strip().replace("\r", " ").replace("\n", " ")
    return " ".join(cleaned.split())

def _save_google_client_secret(raw_json: str, path: Path) -> None:
    try:
        payload = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("JSON Google invalide.") from exc
    info = payload.get("installed") or payload.get("web")
    if not isinstance(info, dict) or not info.get("client_id"):
        raise ValueError("Credentials Google invalides: client_id absent.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
