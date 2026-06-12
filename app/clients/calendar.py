from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import quote

from app.clients.google_oauth import GoogleOAuthError, build_oauth_client, google_get_json
from app.config import Settings
from app.models.calendar import CalendarEvent, CalendarSource

CALENDAR_LIST_URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"


class CalendarError(RuntimeError):
    pass


class CalendarClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()

    def list_calendars_read_only(self) -> list[CalendarSource]:
        if not self.settings.enable_google_calendar:
            return []
        try:
            oauth = build_oauth_client(self.settings)
            access_token = oauth.access_token()
            payload = google_get_json(
                access_token,
                CALENDAR_LIST_URL,
                {"minAccessRole": "reader", "showHidden": "true"},
            )
        except GoogleOAuthError as exc:
            raise CalendarError(str(exc)) from exc
        return [parse_calendar_source(item) for item in payload.get("items", [])]

    def list_events_read_only(self, calendar_ids: list[str] | None = None) -> list[CalendarEvent]:
        if not self.settings.enable_google_calendar:
            return []
        ids = [calendar_id for calendar_id in (calendar_ids or ["primary"]) if calendar_id]
        if not ids:
            ids = ["primary"]
        try:
            oauth = build_oauth_client(self.settings)
            access_token = oauth.access_token()
            now = datetime.now(UTC)
            events: list[CalendarEvent] = []
            calendars_by_id = {calendar.id: calendar for calendar in self.list_calendars_read_only()}
            for calendar_id in ids:
                calendar = calendars_by_id.get(calendar_id)
                calendar_name = calendar.summary if calendar else ("Google Calendar" if calendar_id == "primary" else calendar_id)
                payload = google_get_json(
                    access_token,
                    CALENDAR_EVENTS_URL.format(calendar_id=quote(calendar_id, safe="")),
                    {
                        "timeMin": now.isoformat().replace("+00:00", "Z"),
                        "timeMax": (now + timedelta(days=self.settings.calendar_days_ahead))
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "singleEvents": "true",
                        "orderBy": "startTime",
                        "maxResults": "50",
                    },
                )
                events.extend(
                    parse_calendar_event(item, calendar_id=calendar_id, calendar_name=calendar_name)
                    for item in payload.get("items", [])
                )
            return sorted(events, key=lambda event: event.start)
        except GoogleOAuthError as exc:
            raise CalendarError(str(exc)) from exc

    def create_event(self, *, explicitly_approved: bool) -> None:
        if not explicitly_approved:
            raise ValueError("Création Agenda bloquée sans validation explicite.")


def parse_calendar_source(item: dict[str, Any]) -> CalendarSource:
    return CalendarSource(
        id=str(item.get("id", "")),
        summary=str(item.get("summaryOverride") or item.get("summary") or "Agenda sans nom"),
        primary=bool(item.get("primary", False)),
        selected=bool(item.get("selected", False)),
        access_role=str(item.get("accessRole", "")),
        background_color=str(item.get("backgroundColor", "")),
    )


def parse_calendar_event(
    item: dict[str, Any], *, calendar_id: str = "primary", calendar_name: str | None = None
) -> CalendarEvent:
    start = _parse_google_datetime(item.get("start", {}))
    end = _parse_google_datetime(item.get("end", {}))
    name = calendar_name or str(item.get("organizer", {}).get("displayName") or item.get("creator", {}).get("email") or "Google Calendar")
    raw_id = str(item.get("id", ""))
    event_id = raw_id if calendar_id == "primary" else f"{calendar_id}:{raw_id}"
    return CalendarEvent(
        id=event_id,
        title=str(item.get("summary", "Sans titre")),
        start=start,
        end=end,
        calendar=name,
    )


def _parse_google_datetime(value: dict[str, Any]) -> datetime:
    if value.get("dateTime"):
        raw = str(value["dateTime"]).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(raw)
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    if value.get("date"):
        parsed_date = date.fromisoformat(str(value["date"]))
        return datetime.combine(parsed_date, time.min)
    return datetime.now()
