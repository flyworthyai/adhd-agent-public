from pathlib import Path

import pytest

from app.services.app_config import read_env_values, save_config_form, write_env_updates


def test_write_env_updates_preserves_unknown_lines(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("# local\nCUSTOM=value\nDRY_RUN=true\n", encoding="utf-8")

    changed = write_env_updates({"DRY_RUN": "false", "APPROVAL_LEVEL": "1"}, path=env_path)

    assert changed == ("DRY_RUN", "APPROVAL_LEVEL")
    assert "CUSTOM=value" in env_path.read_text(encoding="utf-8")
    assert read_env_values(env_path)["DRY_RUN"] == "false"
    assert read_env_values(env_path)["APPROVAL_LEVEL"] == "1"


def test_save_config_form_keeps_blank_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("TODOIST_API_TOKEN=secret-token\nDRY_RUN=true\n", encoding="utf-8")
    monkeypatch.setenv("TODOIST_API_TOKEN", "secret-token")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("APPROVAL_LEVEL", "0")

    save_config_form({"TODOIST_API_TOKEN": "", "DRY_RUN": "on", "APPROVAL_LEVEL": "0"}, path=env_path)

    assert read_env_values(env_path)["TODOIST_API_TOKEN"] == "secret-token"


def test_save_config_form_accepts_google_credentials_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("APPROVAL_LEVEL", "0")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET_PATH", "")
    payload = '{"installed":{"client_id":"client-1","client_secret":"secret"}}'

    result = save_config_form({"GOOGLE_CLIENT_SECRET_JSON": payload, "DRY_RUN": "on", "APPROVAL_LEVEL": "0"})

    assert result.google_client_secret_saved is True
    assert Path("data/google_client_secret.json").exists()
    assert read_env_values()["GOOGLE_OAUTH_CLIENT_SECRET_PATH"] == "data/google_client_secret.json"


def test_save_config_form_accepts_sensitive_llm_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("ENABLE_LOCAL_LLM=true\n", encoding="utf-8")
    monkeypatch.setenv("ENABLE_LOCAL_LLM", "false")
    monkeypatch.setenv("ALLOW_SENSITIVE_LLM", "false")

    result = save_config_form(
        {"ENABLE_LOCAL_LLM": "on", "ALLOW_SENSITIVE_LLM": "on"},
        path=env_path,
    )

    assert "ALLOW_SENSITIVE_LLM" in result.changed
    assert read_env_values(env_path)["ALLOW_SENSITIVE_LLM"] == "true"
