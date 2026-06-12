from __future__ import annotations

from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

from app.clients.google_oauth import GoogleOAuthError, build_oauth_client, google_get_json
from app.config import Settings
from app.models.email import EmailMessage

GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


class GmailError(RuntimeError):
    pass


class GmailClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()

    def scan_read_only(self) -> list[EmailMessage]:
        if not self.settings.enable_gmail:
            return []
        try:
            oauth = build_oauth_client(self.settings)
            access_token = oauth.access_token()
            listing = google_get_json(
                access_token,
                GMAIL_MESSAGES_URL,
                {"maxResults": str(self.settings.gmail_max_results), "q": self.settings.gmail_query},
            )
            messages: list[EmailMessage] = []
            for item in listing.get("messages", []):
                message_id = item.get("id")
                if message_id:
                    messages.append(_fetch_message(access_token, str(message_id)))
            return messages
        except GoogleOAuthError as exc:
            raise GmailError(str(exc)) from exc

    def send(self, *_args: object, **_kwargs: object) -> None:
        raise ValueError("Envoi Gmail interdit au MVP.")

    def archive(self, *_args: object, **_kwargs: object) -> None:
        raise ValueError("Archivage Gmail interdit au MVP.")

    def delete(self, *_args: object, **_kwargs: object) -> None:
        raise ValueError("Suppression Gmail interdite au MVP.")

    def mark_read(self, *_args: object, **_kwargs: object) -> None:
        raise ValueError("Marquage comme lu Gmail interdit au MVP.")


def _fetch_message(access_token: str, message_id: str) -> EmailMessage:
    payload = google_get_json(
        access_token,
        f"{GMAIL_MESSAGES_URL}/{message_id}",
        {
            "format": "metadata",
            "metadataHeaders": ["Subject", "From", "Date"],
        },
    )
    return parse_gmail_message(payload)


def parse_gmail_message(item: dict[str, Any]) -> EmailMessage:
    headers = {
        str(header.get("name", "")).casefold(): str(header.get("value", ""))
        for header in item.get("payload", {}).get("headers", [])
    }
    return EmailMessage(
        id=str(item.get("id", "")),
        subject=headers.get("subject", ""),
        sender=headers.get("from", ""),
        snippet=str(item.get("snippet", "")),
        account="gmail",
        received_at=_parse_email_date(headers.get("date")),
    )


def _parse_email_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
