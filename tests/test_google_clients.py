from datetime import datetime

import pytest

from app.clients.calendar import parse_calendar_event, parse_calendar_source
from app.clients.gmail import GmailClient, GmailError, parse_gmail_message
from app.clients.google_oauth import GoogleOAuthError, _code_challenge, _code_verifier
from app.config import Settings


def test_pkce_challenge_is_urlsafe() -> None:
    verifier = _code_verifier()
    challenge = _code_challenge(verifier)

    assert len(verifier) >= 43
    assert "=" not in challenge
    assert "+" not in challenge
    assert "/" not in challenge


def test_parse_gmail_message_metadata() -> None:
    message = parse_gmail_message(
        {
            "id": "m1",
            "snippet": "Rappel facture",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Facture"},
                    {"name": "From", "value": "admin@example.com"},
                    {"name": "Date", "value": "Thu, 04 Jun 2026 10:30:00 +0200"},
                ]
            },
        }
    )

    assert message.id == "m1"
    assert message.subject == "Facture"
    assert message.sender == "admin@example.com"
    assert message.snippet == "Rappel facture"
    assert message.received_at == datetime(2026, 6, 4, 10, 30)


def test_parse_calendar_event_date_time() -> None:
    event = parse_calendar_event(
        {
            "id": "e1",
            "summary": "Crèche",
            "start": {"dateTime": "2026-06-04T08:00:00+02:00"},
            "end": {"dateTime": "2026-06-04T08:30:00+02:00"},
            "creator": {"email": "me@example.com"},
        }
    )

    assert event.id == "e1"
    assert event.title == "Crèche"
    assert event.start == datetime(2026, 6, 4, 8, 0)
    assert event.end == datetime(2026, 6, 4, 8, 30)


def test_parse_calendar_event_all_day() -> None:
    event = parse_calendar_event(
        {"id": "e2", "summary": "Congé", "start": {"date": "2026-06-04"}, "end": {"date": "2026-06-05"}}
    )

    assert event.start == datetime(2026, 6, 4, 0, 0)
    assert event.end == datetime(2026, 6, 5, 0, 0)


def test_gmail_client_returns_empty_when_disabled() -> None:
    settings = Settings(enable_gmail=False)

    assert GmailClient(settings).scan_read_only() == []


def test_gmail_client_reports_missing_oauth_when_enabled() -> None:
    settings = Settings(enable_gmail=True, google_oauth_client_secret_path=None)

    with pytest.raises(GmailError):
        GmailClient(settings).scan_read_only()



def test_google_oauth_wait_for_code_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.clients.google_oauth as google_oauth

    class IdleServer:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.timeout = None

        def __enter__(self) -> "IdleServer":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def handle_request(self) -> None:
            return None

    ticks = iter([0.0, 301.0])
    monkeypatch.setattr(google_oauth.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(google_oauth, "HTTPServer", IdleServer)

    with pytest.raises(GoogleOAuthError, match="expiré"):
        google_oauth._wait_for_code(port=8765, expected_state="state", auth_url="https://example.test")


def test_parse_calendar_source() -> None:
    source = parse_calendar_source(
        {
            "id": "family@example.com",
            "summary": "Famille",
            "primary": False,
            "selected": True,
            "accessRole": "reader",
            "backgroundColor": "#2952a3",
        }
    )

    assert source.id == "family@example.com"
    assert source.summary == "Famille"
    assert source.selected is True
    assert source.access_role == "reader"


def test_parse_calendar_event_uses_selected_calendar_name() -> None:
    event = parse_calendar_event(
        {
            "id": "evt-1",
            "summary": "Dentiste",
            "start": {"dateTime": "2026-06-07T10:00:00+02:00"},
            "end": {"dateTime": "2026-06-07T10:30:00+02:00"},
        },
        calendar_id="family@example.com",
        calendar_name="Famille",
    )

    assert event.id == "family@example.com:evt-1"
    assert event.calendar == "Famille"
