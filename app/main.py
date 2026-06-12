from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any
from base64 import b64decode
from binascii import Error as BinasciiError
from email.utils import parseaddr
from html import escape
from pathlib import Path
from secrets import compare_digest
from urllib.parse import parse_qs, quote
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.clients.calendar import CalendarClient, CalendarError
from app.clients.gmail import GmailClient, GmailError
from app.clients.local_llm import LocalLLMClient, LocalLLMError
from app.clients.todoist import TodoistClient, TodoistError
from app.commands.common import load_calendar_events, parse_tasks
from app.config import Settings
from app.models.calendar import CalendarSource
from app.models.task import Task
from app.services.agenda import build_day_agenda
from app.services.app_config import (
    GOOGLE_CLIENT_SECRET_JSON,
    configured_label,
    display_value,
    read_env_values,
    save_config_form,
)
from app.services.approvals import ApprovalPolicy
from app.services.brief import build_daily_brief
from app.services.clarification import ClarificationQuestion, build_clarification_question
from app.services.capture import capture_to_todoist
from app.services.daily_brief_agent import (
    DailyBriefFinal,
    DailyBriefProposal,
    build_final_daily_brief,
    final_from_json,
    planning_load_budget,
    proposal_from_json,
    propose_daily_priorities,
)
from app.services.email_triage import EmailActionGroup, build_email_action_groups, triage_emails
from app.services.next_action import build_next_action, choose_next_task
from app.services.recovery import build_recovery_plan
from app.services.scheduling import propose_day_plan
from app.services.synthesis import build_task_synthesis
from app.services.shutdown import build_shutdown_plan
from app.services.todoist_triage import apply_todoist_plans, build_todoist_plans
from app.services.triage import classify_task, triage_tasks
from app.services.triage_sessions import (
    TRIAGED_LABEL,
    build_apply_plans_from_session,
    create_triage_session,
    load_latest_triage_session,
    load_triage_session,
    task_with_triage_payload,
    triage_session_payload,
    update_triage_session_item,
)
from app.storage.db import AuditStore, DailyBriefSession, PlanningBuffer, TaskClarification

app = FastAPI(title="ADHD Agent", version="0.1.0")

UI_DIR = Path(__file__).resolve().parent / "static" / "ui"
UI_ASSETS_DIR = UI_DIR / "assets"
if UI_ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=UI_ASSETS_DIR), name="ui-assets")


def _unauthorized() -> Response:
    return Response(
        "Authentification requise.",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="ADHD Agent"'},
        media_type="text/plain",
    )


@app.middleware("http")
async def require_basic_auth(request: Request, call_next):
    settings = Settings.from_env()
    if not settings.app_auth_password:
        return await call_next(request)

    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() != "basic" or not credentials:
        return _unauthorized()
    try:
        decoded = b64decode(credentials).decode("utf-8")
    except (BinasciiError, UnicodeDecodeError):
        return _unauthorized()
    username, separator, password = decoded.partition(":")
    if not separator:
        return _unauthorized()
    if not compare_digest(username, settings.app_auth_username):
        return _unauthorized()
    if not compare_digest(password, settings.app_auth_password):
        return _unauthorized()
    return await call_next(request)


def _load_todoist_tasks(*, inbox_only: bool = False) -> tuple[list[Task], str | None]:
    settings = Settings.from_env()
    if settings.todoist_fixture_path:
        try:
            items = json.loads(settings.todoist_fixture_path.read_text(encoding="utf-8"))
            tasks = parse_tasks(items)
            return _inbox_tasks(tasks) if inbox_only else tasks, None
        except (OSError, ValueError, KeyError) as exc:
            return [], f"Fixture Todoist invalide: {exc}"
    if not settings.enable_todoist:
        return [], None
    try:
        project_id = settings.todoist_inbox_project_id if inbox_only else None
        tasks = TodoistClient(settings.todoist_api_token).list_tasks(project_id)
        return _inbox_tasks(tasks) if inbox_only else tasks, None
    except TodoistError as exc:
        return [], str(exc)


def _inbox_tasks(tasks: list[Task]) -> list[Task]:
    return [task for task in tasks if task.project.casefold() == "inbox"]


def _load_calendar_events() -> tuple[list, str | None]:
    settings = Settings.from_env()
    if settings.calendar_fixture_path:
        try:
            return load_calendar_events(settings.calendar_fixture_path), None
        except (OSError, ValueError, KeyError) as exc:
            return [], f"Fixture Agenda invalide: {exc}"
    try:
        selected_ids = AuditStore(settings.database_path).get_selected_calendar_ids()
        return CalendarClient(settings).list_events_read_only(selected_ids or None), None
    except CalendarError as exc:
        return [], str(exc)


def _load_gmail_messages() -> tuple[list, str | None]:
    settings = Settings.from_env()
    if settings.gmail_fixture_path:
        try:
            from app.commands.common import load_email_messages

            return load_email_messages(settings.gmail_fixture_path), None
        except (OSError, ValueError, KeyError) as exc:
            return [], f"Fixture Gmail invalide: {exc}"
    try:
        return GmailClient(settings).scan_read_only(), None
    except GmailError as exc:
        return [], str(exc)


def _local_llm_client():
    settings = Settings.from_env()
    if not settings.enable_local_llm:
        return None
    return LocalLLMClient(
        base_url=settings.local_llm_base_url,
        model=settings.local_llm_model,
        timeout_seconds=settings.local_llm_timeout_seconds,
    )


@app.get("/health")
def health() -> dict[str, bool | str]:
    settings = Settings.from_env()
    return {"ok": True, "dry_run": settings.dry_run, "service": "adhd-agent"}


def _page(title: str, body: str, *, active: str = "home") -> str:
    return f"""
    <!doctype html>
    <html lang="fr">
      <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
        <title>{escape(title)}</title>
        <style>
          :root {{
            color-scheme: light;
            --bg: #f4f1ea;
            --ink: #1f2526;
            --muted: #66706d;
            --line: #d8d1c3;
            --paper: #fffdf8;
            --teal: #0f766e;
            --amber: #b45309;
            --rose: #b42318;
            --blue: #2563eb;
          }}
          * {{ box-sizing: border-box; }}
          body {{ margin: 0; background: var(--bg); color: var(--ink); font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
          main {{ width: min(100%, 520px); margin: 0 auto; min-height: 100vh; padding: 16px 14px 92px; }}
          .topbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 6px 2px 14px; }}
          .brand {{ display: grid; gap: 2px; }}
          .brand strong {{ font-size: 22px; line-height: 1.05; }}
          .brand span {{ color: var(--muted); font-size: 13px; }}
          .mode {{ border: 1px solid var(--line); border-radius: 8px; padding: 7px 10px; background: var(--paper); color: var(--muted); font-size: 12px; white-space: nowrap; }}
          .mode.live {{ color: var(--rose); border-color: #efb4ad; background: #fff5f2; }}
          h1 {{ font-size: 24px; line-height: 1.1; margin: 0 0 12px; letter-spacing: 0; }}
          h2 {{ font-size: 15px; margin: 0 0 10px; letter-spacing: 0; }}
          p {{ margin: 0; }}
          .stack {{ display: grid; gap: 12px; }}
          .panel {{ background: var(--paper); border: 1px solid var(--line); border-radius: 8px; padding: 14px; }}
          .panel.flush {{ padding: 0; overflow: hidden; }}
          .grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
          .chiprow {{ display: flex; flex-wrap: wrap; gap: 6px; }}
          .chip {{ display: inline-flex; align-items: center; min-height: 28px; padding: 5px 8px; border-radius: 999px; border: 1px solid var(--line); background: #faf7ef; color: var(--muted); font-size: 12px; }}
          .option {{ color: var(--ink); background: white; }}
          .chip.ok {{ color: var(--teal); border-color: #9fd6cd; background: #effbf7; }}
          .chip.warn {{ color: var(--amber); border-color: #e6c28a; background: #fff8e8; }}
          .chip.danger {{ color: var(--rose); border-color: #efb4ad; background: #fff5f2; }}
          form {{ display: grid; gap: 10px; margin: 0; }}
          label {{ display: grid; gap: 6px; color: var(--muted); font-size: 12px; }}
          input, textarea, select {{ width: 100%; min-height: 44px; border: 1px solid var(--line); border-radius: 8px; background: white; color: var(--ink); font: inherit; padding: 10px 11px; }}
          textarea {{ min-height: 104px; resize: vertical; }}
          .check {{ display: flex; align-items: center; gap: 9px; min-height: 36px; color: var(--ink); }}
          .check input {{ width: 20px; min-height: 20px; accent-color: var(--teal); }}
          .actions {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
          .inline-actions {{ display: grid; gap: 8px; margin-top: 10px; }}
          button, .button {{ min-height: 46px; border: 1px solid #24302f; border-radius: 8px; background: #24302f; color: white; font: inherit; font-weight: 650; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; padding: 10px 12px; text-align: center; }}
          button.small, .button.small {{ min-height: 38px; font-size: 13px; }}
          button.secondary, .button.secondary {{ background: white; color: var(--ink); border-color: var(--line); }}
          button.warn, .button.warn {{ background: var(--rose); border-color: var(--rose); }}
          .list {{ display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }}
          .item {{ padding: 10px 0; border-top: 1px solid var(--line); }}
          .item:first-child {{ border-top: 0; padding-top: 0; }}
          .item strong {{ display: block; font-size: 14px; line-height: 1.25; }}
          .item span {{ display: block; color: var(--muted); font-size: 12px; margin-top: 3px; }}
          details.triage-card {{ border-top: 1px solid var(--line); padding: 10px 0; }}
          details.triage-card:first-child {{ border-top: 0; padding-top: 0; }}
          details.triage-card summary {{ cursor: pointer; list-style: none; display: grid; gap: 3px; }}
          details.triage-card summary::-webkit-details-marker {{ display: none; }}
          details.triage-card summary strong {{ font-size: 14px; line-height: 1.25; }}
          details.triage-card summary span {{ color: var(--muted); font-size: 12px; }}
          .qa {{ display: grid; gap: 10px; margin-top: 12px; }}
          .qa-block {{ border-left: 3px solid var(--teal); background: #f8fbf8; padding: 9px 10px; border-radius: 6px; }}
          .qa-block.agent {{ border-left-color: var(--blue); background: #f6f8ff; }}
          .qa-block h3 {{ margin: 0 0 6px; font-size: 13px; }}
          .qa-block p {{ color: var(--ink); font-size: 13px; line-height: 1.35; }}
          .kv {{ display: grid; gap: 5px; margin-top: 2px; }}
          .kv div {{ display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 8px; color: var(--muted); font-size: 12px; }}
          .kv strong {{ color: var(--ink); font-weight: 650; overflow-wrap: anywhere; }}
          pre {{ white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; background: var(--paper); border: 1px solid var(--line); border-radius: 8px; padding: 14px; font: 14px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
          .nav {{ position: fixed; left: 0; right: 0; bottom: 0; padding: 9px 10px calc(9px + env(safe-area-inset-bottom)); background: rgba(244, 241, 234, 0.96); border-top: 1px solid var(--line); }}
          .nav-inner {{ width: min(100%, 520px); margin: 0 auto; display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; }}
          .nav a {{ min-height: 44px; border-radius: 8px; display: flex; align-items: center; justify-content: center; color: var(--muted); text-decoration: none; font-size: 12px; border: 1px solid transparent; }}
          .nav a.active {{ color: var(--ink); background: var(--paper); border-color: var(--line); }}
          .muted {{ color: var(--muted); font-size: 13px; }}
          .split {{ display: grid; gap: 8px; }}
          @media (min-width: 560px) {{ main {{ padding-top: 24px; }} .split {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
        </style>
      </head>
      <body>
        <main>{body}</main>
        {_bottom_nav(active)}
      </body>
    </html>
    """


def _topbar(settings: Settings) -> str:
    label = "Dry-run" if settings.dry_run else "Réel Todoist"
    css = "mode" if settings.dry_run else "mode live"
    return f"""
      <div class="topbar">
        <div class="brand"><strong>Dopamine</strong><span>agent local</span></div>
        <a class="{css}" href="/config">{escape(label)}</a>
      </div>
    """


def _bottom_nav(active: str) -> str:
    items = [
        ("home", "/", "Accueil"),
        ("next", "/next", "Next"),
        ("brief", "/brief", "Brief"),
        ("synthese", "/synthese", "Synthèse"),
        ("triage", "/triage", "Triage"),
        ("config", "/config", "Config"),
    ]
    links = "".join(
        f'<a class="{ "active" if key == active else "" }" href="{href}">{label}</a>'
        for key, href, label in items
    )
    return f'<nav class="nav"><div class="nav-inner">{links}</div></nav>'


def _chip(label: str, state: str, tone: str = "") -> str:
    css = f"chip {tone}".strip()
    return f'<span class="{css}">{escape(label)}: {escape(state)}</span>'


def _status_chips(settings: Settings) -> str:
    google_token_ready = settings.google_token_path.exists()
    chips = [
        _chip("Todoist", "token" if settings.todoist_api_token else "absent", "ok" if settings.todoist_api_token else "warn"),
        _chip("Gmail", _service_state(settings.enable_gmail, google_token_ready), "ok" if settings.enable_gmail and google_token_ready else "warn"),
        _chip("Agenda", _service_state(settings.enable_google_calendar, google_token_ready), "ok" if settings.enable_google_calendar and google_token_ready else "warn"),
        _chip("LLM", "actif" if settings.enable_local_llm else "off", "ok" if settings.enable_local_llm else ""),
        _chip("Sensible", "LLM" if settings.allow_sensitive_llm else "manuel", "ok" if settings.allow_sensitive_llm else "warn"),
    ]
    return '<div class="chiprow">' + "".join(chips) + "</div>"


def _service_state(enabled: bool, ready: bool) -> str:
    if not enabled:
        return "off"
    return "connecté" if ready else "à connecter"


def _parse_form(raw_body: bytes) -> dict[str, str]:
    parsed = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


@app.get("/app")
def react_app() -> Response:
    index_path = UI_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    settings = Settings.from_env()
    return HTMLResponse(
        _page(
            "Application",
            _command_body(
                settings,
                "Application React",
                "Frontend non construit. Lance `cd frontend && npm install && npm run build`.",
            ),
            active="triage",
        )
    )


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    settings = Settings.from_env()
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    brief = build_daily_brief(tasks, events)
    next_task = choose_next_task(tasks)
    next_action = build_next_action(next_task).action if next_task else "ouvrir Todoist Inbox pendant 5 minutes"
    body = f"""
        {_topbar(settings)}
        <div class="stack">
          <section class="panel">{_status_chips(settings)}</section>
          {_capture_panel(settings)}
          {_daily_priorities_panel()}
          <section class="panel">
            <h2>Maintenant</h2>
            <ul class="list">
              <li class="item"><strong>{escape(next_action)}</strong><span>première action visible</span></li>
              <li class="item"><strong>{escape(brief.avoid or "Ne pas ouvrir de nouveau chantier")}</strong><span>limite du jour</span></li>
            </ul>
          </section>
          <section class="panel">
            <h2>Priorités</h2>
            {_task_list(brief.top_priorities or ("Aucune priorité claire",), "top")}
          </section>
          <div class="split">
            <a class="button secondary" href="/synthese">Synthèse</a>
            <a class="button secondary" href="/agenda">Agenda</a>
            <a class="button secondary" href="/plan">Planning</a>
            <a class="button secondary" href="/gmail">Gmail</a>
            <a class="button secondary" href="/reprise">Reprise</a>
            <a class="button secondary" href="/low-energy">Énergie basse</a>
          </div>
          {_error_panel("Todoist", task_error)}
          {_error_panel("Agenda", calendar_error)}
        </div>
    """
    return _page("Dopamine", body, active="home")


def _capture_panel(settings: Settings) -> str:
    real_disabled = "" if not settings.dry_run and settings.approval_level >= 1 else "disabled"
    real_hint = "" if not real_disabled else '<p class="muted">Active le mode réel dans Config pour écrire Todoist.</p>'
    return f"""
      <section class="panel">
        <h2>Capture</h2>
        <form method="post" action="/capture">
          <textarea name="content" autocomplete="off" placeholder="Une pensée, une tâche, un rappel"></textarea>
          <label class="check"><input type="checkbox" name="confirm_write"> écriture Todoist validée</label>
          <div class="actions">
            <button class="secondary" name="mode" value="dry_run" type="submit">Prévisualiser</button>
            <button class="warn" name="mode" value="apply" type="submit" {real_disabled}>Ajouter</button>
          </div>
          {real_hint}
        </form>
      </section>
    """


def _daily_priorities_panel() -> str:
    return """
      <section class="panel">
        <h2>Priorités du jour</h2>
        <form method="post" action="/brief/agent/start">
          <textarea name="priorities" autocomplete="off" placeholder="Ex: faire les courses\ntraiter dossier assurance"></textarea>
          <button type="submit">Préparer avec l'agent</button>
        </form>
      </section>
    """


def _task_list(items: tuple[str, ...] | list[str], label: str) -> str:
    rows = []
    for index, item in enumerate(items, start=1):
        rows.append(f'<li class="item"><strong>{escape(str(item))}</strong><span>{label} {index}</span></li>')
    return '<ul class="list">' + "".join(rows) + '</ul>'


def _error_panel(title: str, error: str | None) -> str:
    if not error:
        return ""
    return f'<section class="panel"><h2>{escape(title)}</h2><p class="muted">{escape(error)}</p></section>'


@app.post("/capture", response_class=HTMLResponse)
async def capture(request: Request) -> str:
    settings = Settings.from_env()
    form = _parse_form(await request.body())
    content = form.get("content", "")
    wants_apply = form.get("mode") == "apply"
    confirmed = form.get("confirm_write") == "on"
    effective_dry_run = settings.dry_run or not wants_apply or not confirmed
    llm_client = _local_llm_client()
    try:
        proposal = capture_to_todoist(
            content,
            client=TodoistClient(settings.todoist_api_token),
            policy=ApprovalPolicy(dry_run=effective_dry_run, approval_level=settings.approval_level),
            inbox_project_id=settings.todoist_inbox_project_id,
            llm_client=llm_client,
            allow_sensitive_llm=settings.allow_sensitive_llm,
        )
        error = None
    except TodoistError as exc:
        proposal = capture_to_todoist(
            content,
            client=TodoistClient(None),
            policy=ApprovalPolicy(dry_run=True, approval_level=0),
            llm_client=llm_client,
            allow_sensitive_llm=settings.allow_sensitive_llm,
        )
        error = f"Todoist indisponible: {exc}"
    AuditStore(settings.database_path).record(
        source="capture_api",
        action="capture_todoist_inbox",
        dry_run=effective_dry_run,
        confidence=proposal.triage.confidence,
        user_approval="mobile-confirm" if wants_apply and confirmed else None,
        payload={
            "content": proposal.content,
            "project": proposal.triage.project,
            "labels": list(proposal.triage.labels),
            "sensitive": proposal.triage.sensitive,
            "created_task_id": proposal.created_task_id,
            "llm_model": settings.local_llm_model if llm_client is not None else None,
        },
    )
    body = f"""
        {_topbar(settings)}
        <div class="stack">
          <section class="panel"><h1>Capture</h1><pre>{escape(proposal.render())}</pre></section>
          {_error_panel("Erreur", error)}
          <div class="actions"><a class="button secondary" href="/">Accueil</a><a class="button" href="/next">Next</a></div>
        </div>
    """
    return _page("Capture", body, active="home")


@app.get("/brief", response_class=HTMLResponse)
def brief(response: Response, priorities: str = "") -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    user_priorities = _priority_lines(priorities)
    text = build_daily_brief(tasks, events, user_priorities=user_priorities).render()
    if error:
        response.status_code = 503
        text = f"Todoist indisponible: {error}"
    body = _brief_body(settings, text, calendar_error, priorities)
    return _page("Brief", body, active="brief")


@app.post("/brief/agent/start", response_class=HTMLResponse)
async def brief_agent_start(request: Request, response: Response) -> str:
    settings = Settings.from_env()
    form = _parse_form(await request.body())
    user_request = form.get("priorities", "").strip()
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        response.status_code = 503
        return _page(
            "Brief",
            _command_body(settings, "Brief", f"Todoist indisponible: {task_error}", calendar_error),
            active="brief",
        )
    proposal = propose_daily_priorities(
        tasks,
        events,
        user_request=user_request,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    session_id = uuid4().hex
    store = AuditStore(settings.database_path)
    store.save_daily_brief_session(
        session_id=session_id,
        user_request=user_request,
        adjustment="",
        proposal=proposal.to_json(),
    )
    _save_planning_buffer_from_proposal(
        store,
        session_id=session_id,
        proposal=proposal,
        user_request=user_request,
        adjustment="",
        stage="proposal",
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="propose_daily_priorities",
        dry_run=True,
        confidence=None,
        payload={
            "session_id": session_id,
            "priority_count": len(proposal.priorities),
            "agenda_block_count": len(proposal.agenda),
            "source": proposal.source,
            "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
        },
    )
    session = store.get_daily_brief_session(session_id)
    assert session is not None
    body = _brief_agent_body(settings, session, proposal, warning=calendar_error)
    return _page("Brief agent", body, active="brief")


@app.get("/brief/agent/{session_id}", response_class=HTMLResponse)
def brief_agent_session(response: Response, session_id: str) -> str:
    settings = Settings.from_env()
    session = AuditStore(settings.database_path).get_daily_brief_session(session_id)
    if session is None:
        response.status_code = 404
        return _page(
            "Brief agent",
            _command_body(settings, "Brief", "Session de brief introuvable."),
            active="brief",
        )
    proposal = proposal_from_json(session.proposal_json)
    final = final_from_json(session.final_json) if session.final_json else None
    body = _brief_agent_body(settings, session, proposal, final=final)
    return _page("Brief agent", body, active="brief")


@app.post("/brief/agent/{session_id}/adjust", response_class=HTMLResponse)
async def brief_agent_adjust(request: Request, response: Response, session_id: str) -> str:
    settings = Settings.from_env()
    store = AuditStore(settings.database_path)
    session = store.get_daily_brief_session(session_id)
    if session is None:
        response.status_code = 404
        return _page(
            "Brief agent",
            _command_body(settings, "Brief", "Session de brief introuvable."),
            active="brief",
        )
    form = _parse_form(await request.body())
    adjustment = form.get("adjustment", "").strip()
    if not adjustment:
        proposal = proposal_from_json(session.proposal_json)
        return _page(
            "Brief agent",
            _brief_agent_body(settings, session, proposal, message="Ajoute une consigne d'ajustement."),
            active="brief",
        )
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        response.status_code = 503
        return _page(
            "Brief agent",
            _command_body(settings, "Brief", f"Todoist indisponible: {task_error}", calendar_error),
            active="brief",
        )
    previous = proposal_from_json(session.proposal_json)
    proposal = propose_daily_priorities(
        tasks,
        events,
        user_request=session.user_request,
        previous_proposal=previous,
        adjustment=adjustment,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    store.save_daily_brief_session(
        session_id=session.id,
        user_request=session.user_request,
        adjustment=adjustment,
        proposal=proposal.to_json(),
    )
    _save_planning_buffer_from_proposal(
        store,
        session_id=session.id,
        proposal=proposal,
        user_request=session.user_request,
        adjustment=adjustment,
        stage="adjusted_proposal",
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="adjust_daily_priorities",
        dry_run=True,
        confidence=None,
        user_approval="mobile-adjustment",
        payload={
            "session_id": session.id,
            "priority_count": len(proposal.priorities),
            "agenda_block_count": len(proposal.agenda),
            "source": proposal.source,
            "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
        },
    )
    updated = store.get_daily_brief_session(session.id)
    assert updated is not None
    body = _brief_agent_body(settings, updated, proposal, message="Proposition ajustée.", warning=calendar_error)
    return _page("Brief agent", body, active="brief")


@app.post("/brief/agent/{session_id}/finalize", response_class=HTMLResponse)
async def brief_agent_finalize(response: Response, session_id: str) -> str:
    settings = Settings.from_env()
    store = AuditStore(settings.database_path)
    session = store.get_daily_brief_session(session_id)
    if session is None:
        response.status_code = 404
        return _page(
            "Brief agent",
            _command_body(settings, "Brief", "Session de brief introuvable."),
            active="brief",
        )
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        response.status_code = 503
        return _page(
            "Brief agent",
            _command_body(settings, "Brief", f"Todoist indisponible: {task_error}", calendar_error),
            active="brief",
        )
    proposal = proposal_from_json(session.proposal_json)
    final = build_final_daily_brief(
        tasks,
        events,
        proposal,
        user_request=session.user_request,
        adjustment=session.adjustment,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    store.save_daily_brief_session(
        session_id=session.id,
        user_request=session.user_request,
        adjustment=session.adjustment,
        proposal=proposal.to_json(),
        final=final.to_json(),
    )
    _save_planning_buffer_from_final(
        store,
        session_id=session.id,
        final=final,
        user_request=session.user_request,
        adjustment=session.adjustment,
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="finalize_daily_brief",
        dry_run=True,
        confidence=None,
        user_approval="mobile-confirm",
        payload={
            "session_id": session.id,
            "agenda_block_count": len(final.agenda),
            "source": final.source,
            "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
        },
    )
    updated = store.get_daily_brief_session(session.id)
    assert updated is not None
    body = _brief_agent_body(settings, updated, proposal, final=final, message="Brief validé.", warning=calendar_error)
    return _page("Brief agent", body, active="brief")


def _save_planning_buffer_from_proposal(
    store: AuditStore,
    *,
    session_id: str,
    proposal: DailyBriefProposal,
    user_request: str,
    adjustment: str,
    stage: str,
    events: list,
) -> None:
    day = date.today()
    load_budget = planning_load_budget(
        build_day_agenda(events, day=day), user_request=user_request, adjustment=adjustment
    )
    store.save_planning_buffer(
        day=day.isoformat(),
        kind="daily",
        plan={
            "stage": stage,
            "session_id": session_id,
            "user_request": user_request,
            "adjustment": adjustment,
            "agenda": [block.__dict__ for block in proposal.agenda],
            "load_budget": load_budget.to_json(),
            "planned_minutes": _planned_minutes(proposal.agenda),
            "avoid": proposal.avoid,
            "source": proposal.source,
        },
    )


def _save_planning_buffer_from_final(
    store: AuditStore,
    *,
    session_id: str,
    final: DailyBriefFinal,
    user_request: str,
    adjustment: str,
    events: list,
) -> None:
    day = date.today()
    load_budget = planning_load_budget(
        build_day_agenda(events, day=day), user_request=user_request, adjustment=adjustment
    )
    store.save_planning_buffer(
        day=day.isoformat(),
        kind="daily",
        plan={
            "stage": "final",
            "session_id": session_id,
            "user_request": user_request,
            "adjustment": adjustment,
            "agenda": [block.__dict__ for block in final.agenda],
            "load_budget": load_budget.to_json(),
            "planned_minutes": _planned_minutes(final.agenda),
            "avoid": final.avoid,
            "first_action": final.first_action,
            "brief": final.brief,
            "source": final.source,
        },
    )


def _planned_minutes(blocks) -> int:
    total = 0
    for block in blocks:
        total += int(getattr(block, "duration_minutes", 0) or 0)
    return total


def _planning_buffer_text(buffer: PlanningBuffer) -> str:
    plan = buffer.plan_json
    lines = ["Planning agent en buffer", ""]
    stage = str(plan.get("stage") or "proposal")
    lines.append(f"Source: {stage} · {buffer.updated_at}")
    user_request = str(plan.get("user_request") or "").strip()
    if user_request:
        lines.extend(["", "Demande utilisateur:", f"- {user_request}"])
    load_budget = plan.get("load_budget") if isinstance(plan.get("load_budget"), dict) else {}
    planned_minutes = int(plan.get("planned_minutes") or 0)
    if load_budget:
        free_minutes = int(load_budget.get("free_minutes") or 0)
        target = int(load_budget.get("target_planned_minutes") or 0)
        maximum = int(load_budget.get("max_planned_minutes") or 0)
        mode = str(load_budget.get("capacity_mode") or "normal")
        rate = round((planned_minutes / free_minutes) * 100) if free_minutes else 0
        lines.extend(["", "Charge:", f"- mode {mode}: {planned_minutes} min planifiées / {free_minutes} min libres ({rate}%)", f"- cible {target} min, plafond {maximum} min"])
    agenda = plan.get("agenda") if isinstance(plan.get("agenda"), list) else []
    lines.extend(["", "Blocs proposés:"])
    if not agenda:
        lines.append("- Aucun bloc horaire proposé par l'agent.")
    for item in agenda:
        if not isinstance(item, dict):
            continue
        period = str(item.get("period") or "à placer")
        title = str(item.get("title") or "Bloc")
        duration = item.get("duration_minutes") or 0
        reason = str(item.get("reason") or "Bloc proposé par l'agent.")
        lines.append(f"- {period} · {title} ({duration} min): {reason}")
    first_action = str(plan.get("first_action") or "").strip()
    if first_action:
        lines.extend(["", "Première action:", f"- {first_action}"])
    avoid = str(plan.get("avoid") or "").strip()
    if avoid:
        lines.extend(["", "À garder:", f"- {avoid}"])
    lines.append("\nDry-run: aucun événement Google Agenda créé.")
    return "\n".join(lines)


def _brief_agent_body(
    settings: Settings,
    session: DailyBriefSession,
    proposal: DailyBriefProposal,
    *,
    final: DailyBriefFinal | None = None,
    message: str | None = None,
    warning: str | None = None,
) -> str:
    status = "" if message is None else f'<section class="panel"><p>{escape(message)}</p></section>'
    request_panel = ""
    if session.user_request:
        request_panel = f"""
          <section class="panel">
            <h2>Demande du jour</h2>
            <p>{escape(session.user_request)}</p>
          </section>
        """
    adjustment_panel = ""
    if session.adjustment:
        adjustment_panel = f"""
          <section class="panel">
            <h2>Dernier ajustement</h2>
            <p>{escape(session.adjustment)}</p>
          </section>
        """
    final_panel = ""
    if final is not None:
        final_panel = f"""
          <section class="panel">
            <h2>Brief et agenda</h2>
            <pre>{escape(final.render())}</pre>
          </section>
        """
    return f"""
      {_topbar(settings)}
      <div class="stack">
        {status}
        <section class="panel">
          <h1>Brief agent</h1>
          <div class="chiprow">
            {_chip("LLM", "agent" if settings.enable_local_llm else "fallback", "ok" if settings.enable_local_llm else "warn")}
            {_chip("Sensible", "autorisé" if settings.allow_sensitive_llm else "manuel", "ok" if settings.allow_sensitive_llm else "warn")}
            {_chip("Agenda", "proposé", "ok")}
          </div>
        </section>
        {request_panel}
        {adjustment_panel}
        <section class="panel">
          <h2>Proposition</h2>
          <pre>{escape(proposal.render())}</pre>
        </section>
        <section class="panel">
          <h2>Ajuster</h2>
          <form method="post" action="/brief/agent/{escape(session.id)}/adjust">
            <textarea name="adjustment" autocomplete="off" placeholder="Ex: allège la matinée, mets les courses en premier, ajoute 30 min sur le dossier assurance"></textarea>
            <button type="submit">Envoyer à l'agent</button>
          </form>
        </section>
        <section class="panel">
          <h2>Valider</h2>
          <form method="post" action="/brief/agent/{escape(session.id)}/finalize">
            <button type="submit">Générer brief et agenda</button>
          </form>
        </section>
        {final_panel}
        {_error_panel("Info", warning)}
      </div>
    """


@app.get("/next", response_class=HTMLResponse)
def next_action(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    if error:
        response.status_code = 503
        text = f"Todoist indisponible: {error}"
    else:
        task = choose_next_task(tasks)
        if task is None:
            text = "\n".join(
                [
                    "Next action: ouvrir Todoist Inbox pendant 5 minutes",
                    "Duration: 5 min",
                    "Why this: point de reprise minimal.",
                    "Stop condition: s'arrêter après avoir choisi une tâche.",
                ]
            )
        else:
            text = build_next_action(task).render()
    return _page("Next", _command_body(settings, "Next", text), active="next")


@app.get("/reprise", response_class=HTMLResponse)
def reprise(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    text = f"Todoist indisponible: {error}" if error else build_recovery_plan(tasks).render()
    if error:
        response.status_code = 503
    return _page("Reprise", _command_body(settings, "Reprise", text), active="home")


@app.get("/low-energy", response_class=HTMLResponse)
def low_energy(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    if error:
        response.status_code = 503
        text = f"Todoist indisponible: {error}"
    else:
        brief_model = build_daily_brief(tasks)
        obligation = brief_model.top_priorities[0] if brief_model.top_priorities else "aucune obligation claire"
        micro = brief_model.small_actions[0] if brief_model.small_actions else brief_model.first_action
        text = "\n".join(
            [
                "Low energy plan",
                "",
                "One obligation:",
                f"- {obligation}",
                "",
                "One family action:",
                f"- {brief_model.family or 'un geste maison de 5 minutes'}",
                "",
                "One micro-action:",
                f"- {micro}",
                "",
                "Ignore today:",
                "- le reste de la liste",
            ]
        )
    return _page("Low energy", _command_body(settings, "Énergie basse", text), active="home")


@app.get("/shutdown", response_class=HTMLResponse)
def shutdown(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    text = f"Todoist indisponible: {error}" if error else build_shutdown_plan(tasks).render()
    if error:
        response.status_code = 503
    return _page("Shutdown", _command_body(settings, "Shutdown", text), active="home")


@app.get("/agenda", response_class=HTMLResponse)
def agenda(response: Response, day: str = "") -> str:
    settings = Settings.from_env()
    events, error = _load_calendar_events()
    target_day = _parse_day(day)
    if error:
        response.status_code = 503
        text = f"Agenda indisponible: {error}"
    else:
        text = build_day_agenda(events, day=target_day).render()
    body = _agenda_body(settings, text, error)
    return _page("Agenda", body, active="brief")


def _agenda_body(settings: Settings, text: str, warning: str | None = None) -> str:
    selected = AuditStore(settings.database_path).get_selected_calendar_ids()
    state = f"{len(selected)} agenda(s) sélectionné(s)" if selected else "Agenda principal par défaut"
    return f"""
      {_topbar(settings)}
      <div class="stack">
        <section class="panel">
          <h1>Agenda</h1>
          <div class="chiprow">{_chip("Sources", state, "ok" if selected else "warn")}</div>
          <div class="inline-actions"><a class="button secondary" href="/agenda/config">Choisir les agendas</a></div>
        </section>
        <section class="panel"><pre>{escape(text)}</pre></section>
        {_error_panel("Info", warning)}
      </div>
    """


@app.get("/agenda/config", response_class=HTMLResponse)
def agenda_config(response: Response) -> str:
    settings = Settings.from_env()
    calendars: list[CalendarSource] = []
    error = None
    if settings.calendar_fixture_path:
        error = "Fixture Agenda active: la sélection Google est ignorée pendant ce test."
    else:
        try:
            calendars = CalendarClient(settings).list_calendars_read_only()
        except CalendarError as exc:
            response.status_code = 503
            error = str(exc)
    body = _agenda_config_body(settings, calendars, error=error)
    return _page("Agendas", body, active="brief")


@app.post("/agenda/config", response_class=HTMLResponse)
async def agenda_config_save(request: Request) -> str:
    settings = Settings.from_env()
    form = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    calendar_ids = [item for item in form.get("calendar_id", []) if item]
    summaries = form.get("summary", [])
    selected_ids = set(form.get("selected", []))
    selections = [
        (calendar_id, summaries[index] if index < len(summaries) and summaries[index] else calendar_id, calendar_id in selected_ids)
        for index, calendar_id in enumerate(calendar_ids)
    ]
    AuditStore(settings.database_path).save_calendar_selections(selections)
    selected_count = sum(1 for _calendar_id, _summary, selected in selections if selected)
    body = _agenda_config_body(
        settings,
        [],
        message=f"Sélection enregistrée: {selected_count} agenda(s).",
        error="Retourne à la page Agenda pour vérifier les créneaux.",
    )
    return _page("Agendas", body, active="brief")


def _agenda_config_body(
    settings: Settings,
    calendars: list[CalendarSource],
    *,
    message: str | None = None,
    error: str | None = None,
) -> str:
    store = AuditStore(settings.database_path)
    stored = {selection.calendar_id: selection.selected for selection in store.list_calendar_selections()}
    has_saved = bool(stored)
    rows = []
    for calendar in calendars:
        checked = stored.get(calendar.id, calendar.primary or calendar.id == "primary") if not has_saved else stored.get(calendar.id, False)
        color = calendar.background_color or "#d8d1c3"
        rows.append(
            f"""
            <li class="item">
              <input type="hidden" name="calendar_id" value="{escape(calendar.id)}">
              <input type="hidden" name="summary" value="{escape(calendar.summary)}">
              <label class="check"><input type="checkbox" name="selected" value="{escape(calendar.id)}" {'checked' if checked else ''}> <span class="chip option" style="border-color:{escape(color)}">{escape(calendar.summary)}</span></label>
              <span>{escape('principal' if calendar.primary else calendar.access_role or 'accessible')}</span>
            </li>
            """
        )
    if not rows:
        rows.append('<li class="item"><strong>Aucun agenda listé</strong><span>Vérifie OAuth Calendar ou active Google Agenda.</span></li>')
    status = "" if not message else f'<section class="panel"><p>{escape(message)}</p></section>'
    return f"""
      {_topbar(settings)}
      <div class="stack">
        {status}
        <section class="panel">
          <h1>Agendas</h1>
          <p class="muted">Coche les agendas à utiliser pour le brief, le planning et les fenêtres libres.</p>
        </section>
        <form method="post" action="/agenda/config" class="stack">
          <section class="panel"><ul class="list">{''.join(rows)}</ul></section>
          <button type="submit">Enregistrer les agendas</button>
        </form>
        <div class="actions"><a class="button secondary" href="/agenda">Voir Agenda</a><a class="button secondary" href="/config">Config</a></div>
        {_error_panel("Info", error)}
      </div>
    """


@app.get("/plan", response_class=HTMLResponse)
def plan(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if error:
        response.status_code = 503
        text = f"Todoist indisponible: {error}"
    else:
        buffer = AuditStore(settings.database_path).get_planning_buffer(day=date.today().isoformat())
        if buffer is not None:
            text = _planning_buffer_text(buffer)
        else:
            text = propose_day_plan(tasks, events).render() + "\n\nDry-run: aucun événement Google Agenda créé."
    body = _command_body(settings, "Planning", text, calendar_error)
    return _page("Planning", body, active="brief")


@app.get("/synthese", response_class=HTMLResponse)
def synthese(response: Response) -> str:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    warning = None
    if error:
        response.status_code = 503
        text = f"Todoist indisponible: {error}"
    else:
        try:
            text = build_task_synthesis(
                tasks,
                client=_local_llm_client(),
                allow_sensitive_llm=settings.allow_sensitive_llm,
            )
            AuditStore(settings.database_path).record(
                source="synthesis_api",
                action="global_task_synthesis",
                dry_run=True,
                confidence=None,
                payload={
                    "task_count": sum(1 for task in tasks if not task.completed),
                    "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
                    "allow_sensitive_llm": settings.allow_sensitive_llm,
                },
            )
        except LocalLLMError as exc:
            response.status_code = 503
            text = str(exc)
            warning = "La synthèse globale n'a pas été générée."
    body = _command_body(settings, "Synthèse", text, warning)
    return _page("Synthèse", body, active="synthese")


def _parse_day(value: str) -> date:
    if not value:
        return date.today()
    try:
        return date.fromisoformat(value)
    except ValueError:
        return date.today()


def _priority_lines(value: str) -> tuple[str, ...]:
    return tuple(line.strip() for line in value.replace(";", "\n").splitlines() if line.strip())


def _brief_body(settings: Settings, text: str, warning: str | None, priorities: str) -> str:
    return f"""
      {_topbar(settings)}
      <div class="stack">
        {_daily_priorities_panel_with_value(priorities)}
        <section class="panel"><h1>Brief</h1><pre>{escape(text)}</pre></section>
        {_error_panel("Info", warning)}
      </div>
    """


def _daily_priorities_panel_with_value(priorities: str) -> str:
    return f"""
      <section class="panel">
        <h2>Priorités du jour</h2>
        <form method="post" action="/brief/agent/start">
          <textarea name="priorities" autocomplete="off" placeholder="Ex: faire les courses\ntraiter dossier assurance">{escape(priorities)}</textarea>
          <button type="submit">Préparer avec l'agent</button>
        </form>
      </section>
    """


def _command_body(settings: Settings, title: str, text: str, warning: str | None = None) -> str:
    return f"""
      {_topbar(settings)}
      <div class="stack">
        <section class="panel"><h1>{escape(title)}</h1><pre>{escape(text)}</pre></section>
        {_error_panel("Info", warning)}
      </div>
    """


@app.get("/gmail", response_class=HTMLResponse)
def gmail(response: Response) -> str:
    settings = Settings.from_env()
    messages, error = _load_gmail_messages()
    if error:
        response.status_code = 503
    decisions = triage_emails(
        messages,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    groups = build_email_action_groups(messages, decisions)
    _audit_gmail_decisions(settings, decisions)
    body = _gmail_agent_body(settings, messages, decisions, groups, warning=error)
    return _page("Gmail", body, active="brief")


@app.post("/gmail/tasks", response_class=HTMLResponse)
async def gmail_create_tasks(request: Request, response: Response) -> str:
    settings = Settings.from_env()
    parsed = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    selected = [" ".join(value.strip().split()) for value in parsed.get("task", []) if value.strip()]
    confirm_write = "confirm_write" in parsed
    store = AuditStore(settings.database_path)
    created: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    can_write = (
        bool(selected)
        and not settings.dry_run
        and settings.approval_level >= 1
        and confirm_write
        and not settings.todoist_fixture_path
    )
    if can_write:
        client = TodoistClient(settings.todoist_api_token)
        for task in selected:
            inserted = store.remember_dedupe_key(
                key=f"gmail-ui-task:{task.casefold()}",
                source="gmail_agent_ui",
                payload={"task": task},
            )
            if not inserted:
                skipped.append(task)
                continue
            try:
                task_id = client.create_task(task, project_id=settings.todoist_inbox_project_id)
                created.append(f"{task} ({task_id})")
            except TodoistError as exc:
                errors.append(f"{task}: {exc}")
    status_lines = ["Validation Gmail -> Todoist", ""]
    if not selected:
        status_lines.append("Aucune tâche sélectionnée.")
    elif can_write:
        status_lines.append(f"Créées dans Todoist: {len(created)}")
        status_lines.extend(f"- {item}" for item in created[:8])
        if skipped:
            status_lines.extend(["", "Déjà vues:"])
            status_lines.extend(f"- {item}" for item in skipped[:5])
        if errors:
            response.status_code = 503
            status_lines.extend(["", "Erreurs:"])
            status_lines.extend(f"- {item}" for item in errors[:5])
    else:
        status_lines.append(f"Prévisualisation: {len(selected)} tâche(s) sélectionnée(s).")
        status_lines.extend(f"- {item}" for item in selected[:8])
        status_lines.extend(["", "Dry-run ou validation manquante: aucune tâche Todoist créée."])
    status_lines.append("\nGmail reste en lecture seule.")
    return _page("Gmail", _command_body(settings, "Gmail", "\n".join(status_lines)), active="brief")


def _audit_gmail_decisions(settings: Settings, decisions) -> None:
    audit = AuditStore(settings.database_path)
    for decision in decisions:
        audit.record(
            source="gmail_agent_api",
            action="triage_email",
            dry_run=True,
            confidence=decision.confidence or None,
            payload={
                "message_id": decision.message_id,
                "category": decision.category,
                "importance": decision.importance,
                "requires_action": decision.requires_action,
                "suggested_task": decision.suggested_task,
                "deadline": decision.deadline,
                "sensitive": decision.sensitive,
                "manual_review": decision.manual_review,
                "source": decision.source,
                "action_type": decision.action_type,
                "signal": decision.signal,
                "reason": decision.reason,
            },
        )


def _gmail_agent_body(settings: Settings, messages, decisions, groups: list[EmailActionGroup], *, warning: str | None = None) -> str:
    now_all = [group for group in groups if group.section == "now"]
    simple_all = [group for group in groups if group.section != "now"]
    now_groups = now_all[:2]
    simple_groups = simple_all[:3]
    hidden_actions = max(0, len(groups) - len(now_groups) - len(simple_groups))
    useful = [decision for decision in decisions if decision.signal == "useful_info"][:3]
    noise = [decision for decision in decisions if decision.signal == "noise"]
    mistakes = _gmail_avoided_errors(messages, decisions)
    can_create = not settings.dry_run and settings.approval_level >= 1 and not settings.todoist_fixture_path
    confirm = "" if not can_create else '<label class="check"><input type="checkbox" name="confirm_write"> création Todoist validée</label>'
    hint = "Coche uniquement ce que tu veux garder." if can_create else "Prévisualisation: aucune tâche ne sera créée sans validation réelle."
    generated_at = datetime.now().strftime("%d/%m, %H:%M")
    action_form = f"""
      <form method="post" action="/gmail/tasks">
        <section class="panel">
          <h2>À décider</h2>
          {_gmail_group_list(now_groups, checked=True)}
        </section>
        <section class="panel">
          <h2>Peut attendre</h2>
          {_gmail_group_list(simple_groups, checked=False)}
          {_gmail_hidden_actions_note(hidden_actions)}
        </section>
        <section class="panel compact-action">
          <p class="muted">{escape(hint)}</p>
          {confirm}
          <button type="submit">Créer les tâches cochées</button>
        </section>
      </form>
    """
    return f"""
      {_topbar(settings)}
      <div class="stack">
        <section class="panel">
          <h1>Mail</h1>
          <p class="muted">{escape(generated_at)} · {len(messages)} mails lus · {len(noise)} ignorés</p>
        </section>
        {action_form}
        {_gmail_useful_section(useful, messages)}
        {_gmail_noise_section(noise, messages)}
        {_gmail_mistake_section(mistakes)}
        {_error_panel("Info", warning)}
      </div>
    """


def _gmail_group_list(groups: list[EmailActionGroup], *, checked: bool) -> str:
    if not groups:
        return '<p class="muted">Rien à traiter ici.</p>'
    return '<ul class="list">' + ''.join(_gmail_group_item(group, checked=checked) for group in groups) + '</ul>'


def _gmail_group_item(group: EmailActionGroup, *, checked: bool) -> str:
    checked_attr = "checked" if checked else ""
    senders = ", ".join(group.senders[:2]) if group.senders else "expéditeur inconnu"
    more_senders = f" +{len(group.senders) - 2}" if len(group.senders) > 2 else ""
    count = f"{len(group.message_ids)} mail(s)"
    deadline = f" · échéance {escape(group.deadline)}" if group.deadline else ""
    review = " · à vérifier" if group.manual_review else ""
    subjects = "".join(f"<li>{escape(subject)}</li>" for subject in group.subjects[:4])
    return f"""
      <li class="item gmail-card">
        <label class="check gmail-check"><input type="checkbox" name="task" value="{escape(group.suggested_task)}" {checked_attr}> <strong>{escape(group.title)}</strong></label>
        <span>{escape(count)} · De: {escape(senders)}{escape(more_senders)}</span>
        <p>→ {escape(group.suggested_task)}{deadline}{escape(review)}</p>
        <details class="mini-details"><summary>Voir les mails</summary><ul>{subjects}</ul><p>{escape(group.reason)}</p></details>
      </li>
    """


def _gmail_hidden_actions_note(count: int) -> str:
    if count <= 0:
        return ""
    return f'<p class="muted">{count} autre(s) proposition(s) gardée(s) en arrière-plan pour éviter la surcharge.</p>'


def _gmail_useful_section(decisions, messages) -> str:
    messages_by_id = {message.id: message for message in messages}
    if not decisions:
        return ""
    rows = []
    for decision in decisions:
        message = messages_by_id.get(decision.message_id)
        sender = _sender_text(message.sender if message else "")
        subject = message.subject if message else decision.summary
        rows.append(f'<li class="item"><strong>{escape(subject)}</strong><span>De: {escape(sender)}</span></li>')
    return '<section class="panel"><h2>À savoir</h2><ul class="list">' + ''.join(rows) + '</ul></section>'


def _gmail_noise_section(decisions, messages) -> str:
    messages_by_id = {message.id: message for message in messages}
    examples = []
    for decision in decisions[:2]:
        message = messages_by_id.get(decision.message_id)
        examples.append((message.subject if message else decision.summary).strip())
    example_text = ""
    if examples:
        example_text = '<p class="muted">Exemples ignorés: ' + escape(", ".join(examples)) + '</p>'
    return f'<section class="panel"><h2>Ignoré</h2><p>{len(decisions)} mail(s) filtré(s): pubs, newsletters, notifications faibles.</p>{example_text}</section>'


def _gmail_mistake_section(items: list[str]) -> str:
    if not items:
        return ""
    rows = ''.join(f'<li class="item"><strong>{escape(item)}</strong></li>' for item in items[:3])
    return '<section class="panel"><h2>Erreurs évitées</h2><ul class="list">' + rows + '</ul></section>'


def _gmail_avoided_errors(messages, decisions) -> list[str]:
    messages_by_id = {message.id: message for message in messages}
    items: list[str] = []
    for decision in decisions:
        if decision.signal != "noise":
            continue
        message = messages_by_id.get(decision.message_id)
        subject = (message.subject if message else decision.summary).strip()
        text = f"{subject} {(message.snippet if message else '')}".casefold()
        if any(marker in text for marker in ("figaro vin", "vente privée", "vente tres privee")):
            items.append(f"{subject}: pub, pas livraison.")
        elif any(marker in text for marker in ("souleiado", "mister k", "collection")):
            items.append(f"{subject}: pub, pas startup.")
        elif "security alert" in text or "alerte" in text:
            items.append(f"{subject}: alerte faible ou doublon, pas une nouvelle tâche isolée.")
    return items


def _sender_text(value: str) -> str:
    name, address = parseaddr(value or "")
    if name and address:
        return f"{name} <{address}>"
    return name or address or "expéditeur inconnu"


@app.get("/triage", response_class=HTMLResponse)
def triage(response: Response) -> str:
    settings = Settings.from_env()
    view, error, metadata_error = _load_or_create_triage_session(settings, force=False)
    if error:
        response.status_code = 503
        return _page("Triage", _command_body(settings, "Triage", error), active="triage")
    if view is None:
        return _page("Triage", _command_body(settings, "Triage", "Aucune session disponible."), active="triage")
    return _page("Triage", _triage_body(settings, view, metadata_error=metadata_error), active="triage")


@app.post("/triage/refresh", response_class=HTMLResponse)
def triage_refresh(response: Response) -> str:
    settings = Settings.from_env()
    view, error, metadata_error = _load_or_create_triage_session(settings, force=True)
    if error:
        response.status_code = 503
        return _page("Triage", _command_body(settings, "Triage", error), active="triage")
    if view is None:
        return _page("Triage", _command_body(settings, "Triage", "Aucune session créée."), active="triage")
    return _page("Triage", _triage_body(settings, view, metadata_error=metadata_error), active="triage")


def _load_or_create_triage_session(settings: Settings, *, force: bool):
    store = AuditStore(settings.database_path)
    if not force:
        latest = load_latest_triage_session(store)
        if latest is not None:
            return latest, None, None

    tasks, error = _load_todoist_tasks(inbox_only=True)
    if error:
        return None, f"Todoist indisponible: {error}", None
    plans, metadata_error = _build_todoist_plans_for_ui(
        settings, tasks, create_missing_labels=False
    )
    view = create_triage_session(store, tasks=tasks, plans=plans)
    store.record(
        source="todoist_triage_api",
        action="create_triage_session",
        dry_run=True,
        confidence=1.0,
        payload={"session_id": view.session.id, "item_count": len(view.items), "force": force},
    )
    return view, None, metadata_error


def _triage_body(settings: Settings, view, *, metadata_error: str | None = None) -> str:
    clarifications = _task_clarifications(settings, [item.task for item in view.items])
    rows = [
        _triage_row(
            item.task,
            item.final_plan,
            clarifications.get(item.task.id),
            allow_sensitive_llm=settings.allow_sensitive_llm,
            item_status=item.status,
        )
        for item in view.items[:30]
    ]
    if not rows:
        rows.append('<li class="item"><strong>Aucune tâche à trier</strong><span>inbox vide ou Todoist désactivé</span></li>')
    apply_disabled = "" if not settings.dry_run and settings.approval_level >= 1 and not settings.todoist_fixture_path else "disabled"
    body = f"""
      {_topbar(settings)}
      <div class="stack">
        <section class="panel">
          <h1>Triage Todoist</h1>
          <div class="chiprow">
            {_chip("Session", view.session.updated_at[:16], "ok")}
            {_chip("Items", str(view.session.item_count), "ok")}
            {_chip("Application", "possible" if not apply_disabled else "bloquée", "ok" if not apply_disabled else "warn")}
          </div>
          <form method="post" action="/triage/refresh" class="inline-actions">
            <button class="secondary" type="submit">Analyser maintenant</button>
            <a class="button secondary" href="/app">Nouvelle UX</a>
          </form>
        </section>
        <section class="panel"><ul class="list">{''.join(rows)}</ul></section>
        <section class="panel">
          <h2>Appliquer</h2>
          <form method="post" action="/triage/apply">
            <label class="check"><input type="checkbox" name="confirm_write"> validation écriture Todoist</label>
            <label class="check"><input type="checkbox" name="create_missing_labels"> créer les labels manquants</label>
            <button class="warn" type="submit" {apply_disabled}>Appliquer les plans prêts</button>
          </form>
        </section>
        {_error_panel("Todoist", metadata_error)}
      </div>
    """
    return body


def _triage_row(
    task: Task | None,
    plan,
    clarification: TaskClarification | None = None,
    *,
    allow_sensitive_llm: bool = False,
    item_status: str | None = None,
) -> str:
    state = _triage_status_label(item_status) if item_status else ("prêt" if plan.ready else "revue")
    title = _task_title(task, sensitive=plan.sensitive)
    labels = " ".join(plan.labels) or "aucun label"
    due_text = plan.proposed_due.isoformat() if plan.proposed_due else "aucune"
    answer = (
        f"Ranger dans {plan.project}, appliquer {labels}, priorité {plan.priority}, "
        f"échéance proposée {due_text}. Statut: {state}. Raison: {plan.reason}"
    )
    clarification_note = ""
    if clarification is not None:
        clarification_note = "<span>Précision enregistrée utilisée par l'agent</span>"
    clarify_link = _clarify_link(plan) if _plan_needs_clarification(plan) else ""
    return f"""
      <details class="triage-card">
        <summary>
          <strong>{escape(title)}</strong>
          <span>Réponse agent: {escape(plan.project)} · {escape(labels)} · conf {plan.confidence:.2f}</span>
          <span>Toucher pour voir la question, les données Todoist et la décision</span>
          {clarification_note}
        </summary>
        <div class="qa">
          <div class="qa-block">
            <h3>Question</h3>
            <p>Où ranger cette tâche Todoist, quels labels appliquer, et est-ce assez sûr pour l'écriture?</p>
            {clarify_link}
          </div>
          <div class="qa-block agent">
            <h3>Réponse agent</h3>
            <p>{escape(answer)}</p>
            {_kv_rows(_agent_values(plan, state, clarification))}
          </div>
          <div class="qa-block">
            <h3>Valeurs reçues de Todoist</h3>
            {_kv_rows(_todoist_values(task, sensitive=plan.sensitive, allow_sensitive_llm=allow_sensitive_llm))}
          </div>
        </div>
      </details>
    """


def _task_title(task: Task | None, *, sensitive: bool) -> str:
    if task is None:
        return "Tâche Todoist introuvable"
    suffix = " · sensible" if sensitive else ""
    return (task.content or "Tâche sans titre") + suffix


def _todoist_values(
    task: Task | None, *, sensitive: bool, allow_sensitive_llm: bool = False
) -> list[tuple[str, str]]:
    if task is None:
        return [("id", "inconnu"), ("contenu", "non disponible")]
    content = task.content
    return [
        ("id", task.id),
        ("contenu", content or "vide"),
        (
            "garde-fou",
            "sensible autorisé par config"
            if sensitive and allow_sensitive_llm
            else "revue manuelle, pas de LLM, pas d’écriture"
            if sensitive
            else "standard",
        ),
        ("projet", task.project or "Inbox"),
        ("labels", " ".join(task.labels) or "aucun"),
        ("priorité", str(task.priority)),
        ("échéance", task.due.isoformat() if task.due else "aucune"),
        ("reports", str(task.postponed_count)),
    ]


def _agent_values(
    plan, state: str, clarification: TaskClarification | None = None
) -> list[tuple[str, str]]:
    values = [
        ("projet", plan.project),
        ("labels", " ".join(plan.labels) or "aucun"),
        ("priorité", str(plan.priority)),
        ("statut", state),
        ("confiance", f"{plan.confidence:.2f}"),
        ("sensible", "oui" if plan.sensitive else "non"),
        ("échéance", plan.proposed_due.isoformat() if plan.proposed_due else "aucune"),
        ("échéance pourquoi", plan.proposed_due_reason or "non proposée"),
    ]
    if clarification is not None:
        values.append(("précision", _short_display(clarification.answer)))
    values.append(("raison", plan.reason or "non précisée"))
    return values


def _triage_status_label(status: str | None) -> str:
    return {
        "ready": "prêt",
        "review": "à revoir",
        "validated": "validé",
        "ignored": "ignoré",
        "applied": "appliqué",
    }.get(status or "", "revue")


def _plan_needs_clarification(plan) -> bool:
    labels = set(plan.labels)
    return (
        "a_valider" in labels
        or "@a_valider" in labels
        or plan.confidence < 0.75
        or not plan.ready
    )


def _clarify_link(plan) -> str:
    task_id = quote(str(plan.task_id), safe="")
    return (
        '<div class="inline-actions">'
        f'<a class="button secondary small" href="/triage/clarify/{task_id}">Préciser la tâche</a>'
        '</div>'
    )


def _short_display(value: str, *, limit: int = 140) -> str:
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _kv_rows(values: list[tuple[str, str]]) -> str:
    rows = "".join(
        f'<div><span>{escape(label)}</span><strong>{escape(value)}</strong></div>'
        for label, value in values
    )
    return f'<div class="kv">{rows}</div>'


@app.get("/triage/clarify/{task_id}", response_class=HTMLResponse)
def triage_clarify(response: Response, task_id: str) -> str:
    settings = Settings.from_env()
    task, error = _load_inbox_task(task_id)
    if error:
        response.status_code = 503
        return _page(
            "Préciser",
            _command_body(settings, "Préciser", f"Todoist indisponible: {error}"),
            active="triage",
        )
    if task is None:
        response.status_code = 404
        return _page(
            "Préciser",
            _command_body(settings, "Préciser", "Tâche Todoist introuvable."),
            active="triage",
        )
    store = AuditStore(settings.database_path)
    stored = store.get_task_clarification(task.id)
    llm_client = _local_llm_client()
    decision = classify_task(
        task,
        llm_client=llm_client,
        extra_context=stored.answer if stored is not None else None,
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    question = build_clarification_question(
        task, decision, llm_client, allow_sensitive_llm=settings.allow_sensitive_llm
    )
    body = _clarification_body(settings, task, decision, question, stored=stored)
    return _page("Préciser", body, active="triage")


@app.post("/triage/clarify/{task_id}", response_class=HTMLResponse)
async def triage_clarify_save(request: Request, response: Response, task_id: str) -> str:
    settings = Settings.from_env()
    form = _parse_form(await request.body())
    answer = form.get("answer", "").strip()
    task, error = _load_inbox_task(task_id)
    if error:
        response.status_code = 503
        return _page(
            "Préciser",
            _command_body(settings, "Préciser", f"Todoist indisponible: {error}"),
            active="triage",
        )
    if task is None:
        response.status_code = 404
        return _page(
            "Préciser",
            _command_body(settings, "Préciser", "Tâche Todoist introuvable."),
            active="triage",
        )

    store = AuditStore(settings.database_path)
    llm_client = _local_llm_client()
    base_decision = classify_task(
        task, llm_client=llm_client, allow_sensitive_llm=settings.allow_sensitive_llm
    )
    question_text = form.get("question", "").strip()
    question = ClarificationQuestion(
        task_id=task.id,
        question=question_text or "Cette tâche correspond plutôt à quel domaine?",
        options=(),
        reason="Réponse utilisateur.",
    )
    message = "Précision enregistrée."
    revised_decision = None
    if not answer:
        message = "Ajoute une précision courte."
        stored = store.get_task_clarification(task.id)
    else:
        store.save_task_clarification(task_id=task.id, question=question.question, answer=answer)
        revised_decision = classify_task(
            task,
            llm_client=llm_client,
            extra_context=answer,
            allow_sensitive_llm=settings.allow_sensitive_llm,
        )
        stored = store.get_task_clarification(task.id)
        AuditStore(settings.database_path).record(
            source="triage_clarification_api",
            action="clarify_task",
            dry_run=True,
            confidence=revised_decision.confidence,
            user_approval="mobile-clarification",
            payload={
                "task_id": task.id,
                "project": revised_decision.project,
                "labels": list(revised_decision.labels),
                "question": question.question,
                "llm_model": settings.local_llm_model if llm_client is not None else None,
            },
        )
    body = _clarification_body(
        settings,
        task,
        base_decision,
        question,
        stored=stored,
        answer=answer,
        revised_decision=revised_decision,
        message=message,
    )
    return _page("Préciser", body, active="triage")


def _load_inbox_task(task_id: str) -> tuple[Task | None, str | None]:
    tasks, error = _load_todoist_tasks(inbox_only=True)
    if error:
        return None, error
    for task in tasks:
        if task.id == task_id:
            return task, None
    return None, None


def _clarification_body(
    settings: Settings,
    task: Task,
    decision,
    question: ClarificationQuestion,
    *,
    stored: TaskClarification | None = None,
    answer: str = "",
    revised_decision=None,
    message: str | None = None,
) -> str:
    options = ""
    if question.options:
        options = '<div class="chiprow">' + "".join(
            f'<span class="chip option">{escape(option)}</span>' for option in question.options
        ) + "</div>"
    status = "" if message is None else f'<section class="panel"><p>{escape(message)}</p></section>'
    answer_value = answer or (stored.answer if stored is not None else "")
    stored_panel = ""
    if stored is not None and revised_decision is None:
        stored_panel = f"""
          <section class="panel">
            <h2>Précision enregistrée</h2>
            {_kv_rows([("question", stored.question), ("réponse", stored.answer)])}
          </section>
        """
    revised_panel = ""
    if revised_decision is not None:
        revised_panel = f"""
          <section class="panel">
            <h2>Nouvelle réponse agent</h2>
            {_kv_rows(_decision_values(revised_decision))}
            <div class="inline-actions"><a class="button" href="/triage">Retour au triage</a></div>
          </section>
        """
    return f"""
      {_topbar(settings)}
      <div class="stack">
        {status}
        <section class="panel">
          <h1>Préciser la tâche</h1>
          {_kv_rows(_todoist_values(task, sensitive=decision.sensitive, allow_sensitive_llm=settings.allow_sensitive_llm))}
        </section>
        <section class="panel">
          <h2>Classement actuel</h2>
          {_kv_rows(_decision_values(decision))}
        </section>
        <section class="panel">
          <h2>Question agent</h2>
          <p>{escape(question.question)}</p>
          {options}
        </section>
        <section class="panel">
          <form method="post" action="/triage/clarify/{quote(task.id, safe='')}">
            <input type="hidden" name="question" value="{escape(question.question)}">
            <textarea name="answer" autocomplete="off" placeholder="Ex: plutôt une facture, une course, une idée, une démarche santé">{escape(answer_value)}</textarea>
            <button type="submit">Réévaluer</button>
          </form>
        </section>
        {stored_panel}
        {revised_panel}
        <div class="actions"><a class="button secondary" href="/triage">Triage</a><a class="button secondary" href="/">Accueil</a></div>
      </div>
    """


def _decision_values(decision) -> list[tuple[str, str]]:
    return [
        ("projet", decision.project),
        ("labels", " ".join(decision.labels) or "aucun"),
        ("priorité", str(decision.priority)),
        ("confiance", f"{decision.confidence:.2f}"),
        ("sensible", "oui" if decision.sensitive else "non"),
        ("échéance", decision.proposed_due.isoformat() if decision.proposed_due else "aucune"),
        ("échéance pourquoi", decision.proposed_due_reason or "non proposée"),
        ("raison", decision.reason or "non précisée"),
    ]


@app.post("/triage/apply", response_class=HTMLResponse)
async def triage_apply(request: Request) -> str:
    settings = Settings.from_env()
    form = _parse_form(await request.body())
    confirmed = form.get("confirm_write") == "on"
    create_missing = form.get("create_missing_labels") == "on"
    store = AuditStore(settings.database_path)
    view = load_latest_triage_session(store)
    if view is None:
        text = "Application bloquée: aucune session de triage. Lance d'abord l'analyse."
    elif settings.todoist_fixture_path:
        text = "Application bloquée: impossible d'appliquer depuis une fixture."
    elif not confirmed:
        text = "Application bloquée: coche la validation Todoist."
    else:
        projects_by_name, existing_labels, metadata_error = _todoist_metadata(settings)
        if metadata_error:
            text = f"Todoist indisponible: {metadata_error}"
        else:
            plans = build_apply_plans_from_session(
                view,
                projects_by_name=projects_by_name,
                existing_labels=existing_labels,
                create_missing_labels=create_missing,
                include_ready=True,
            )
            try:
                applied = apply_todoist_plans(
                    TodoistClient(settings.todoist_api_token),
                    plans,
                    policy=ApprovalPolicy(dry_run=settings.dry_run, approval_level=settings.approval_level),
                    create_missing_labels=create_missing,
                )
                applied_ids = [plan.task_id for plan in plans if plan.ready]
                store.mark_triage_items_applied(session_id=view.session.id, task_ids=applied_ids)
                store.record(
                    source="todoist_triage_api",
                    action="apply_task_triage",
                    dry_run=False,
                    confidence=1.0,
                    user_approval="mobile-confirm",
                    payload={
                        "session_id": view.session.id,
                        "applied": applied,
                        "create_missing_labels": create_missing,
                    },
                )
                text = f"Appliqué: {applied} tâche(s)."
            except (ValueError, TodoistError) as exc:
                text = str(exc)
    return _page("Triage", _command_body(settings, "Triage", text), active="triage")


def _todoist_metadata(settings: Settings) -> tuple[dict[str, str], set[str], str | None]:
    projects_by_name: dict[str, str] = {}
    existing_labels: set[str] = set()
    if settings.todoist_api_token and not settings.todoist_fixture_path:
        client = TodoistClient(settings.todoist_api_token)
        try:
            projects_by_name = {project.name: project.id for project in client.list_projects()}
            existing_labels = client.list_labels()
        except TodoistError as exc:
            return {}, set(), str(exc)
    return projects_by_name, existing_labels, None


def _task_clarifications(settings: Settings, tasks: list[Task]) -> dict[str, TaskClarification]:
    return AuditStore(settings.database_path).list_task_clarifications([task.id for task in tasks])


def _build_todoist_plans_for_ui(settings: Settings, tasks: list[Task], *, create_missing_labels: bool):
    clarifications = _task_clarifications(settings, tasks)
    extra_contexts = {task_id: item.answer for task_id, item in clarifications.items()}
    decisions = triage_tasks(
        tasks,
        llm_client=_local_llm_client(),
        extra_contexts=extra_contexts,
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    projects_by_name: dict[str, str] = {}
    existing_labels: set[str] = set()
    metadata_error = None
    if settings.todoist_api_token and not settings.todoist_fixture_path:
        client = TodoistClient(settings.todoist_api_token)
        try:
            projects_by_name = {project.name: project.id for project in client.list_projects()}
            existing_labels = client.list_labels()
        except TodoistError as exc:
            metadata_error = str(exc)
    plans = build_todoist_plans(
        decisions,
        projects_by_name=projects_by_name,
        existing_labels=existing_labels,
        create_missing_labels=create_missing_labels,
    )
    return plans, metadata_error


@app.get("/api/triage/sessions/current")
def api_current_triage_session() -> dict[str, Any]:
    settings = Settings.from_env()
    view = load_latest_triage_session(AuditStore(settings.database_path))
    return {"session": None if view is None else triage_session_payload(view)}


@app.get("/api/triage/sessions/{session_id}")
def api_get_triage_session(session_id: str) -> dict[str, Any]:
    settings = Settings.from_env()
    try:
        view = load_triage_session(AuditStore(settings.database_path), session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session de triage introuvable.") from exc
    return {"session": triage_session_payload(view)}


@app.post("/api/triage/sessions")
def api_create_triage_session(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    force = bool(payload.get("force", False))
    view, error, metadata_error = _load_or_create_triage_session(settings, force=force)
    if error:
        raise HTTPException(status_code=503, detail=error)
    if view is None:
        raise HTTPException(status_code=500, detail="Session de triage non créée.")
    return {"session": triage_session_payload(view), "metadata_error": metadata_error}


@app.post("/api/triage/sync")
def api_sync_triage() -> dict[str, Any]:
    settings = Settings.from_env()
    view, error, metadata_error = _load_or_create_triage_session(settings, force=True)
    if error:
        raise HTTPException(status_code=503, detail=error)
    if view is None:
        raise HTTPException(status_code=500, detail="Synchronisation Todoist non créée.")
    return {
        "session": triage_session_payload(view),
        "metadata_error": metadata_error,
        "message": f"Todoist synchronisé: {len(view.items)} tâche(s) d'inbox analysée(s).",
    }


@app.patch("/api/triage/sessions/{session_id}/items/{task_id}")
def api_update_triage_item(
    session_id: str,
    task_id: str,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    store = AuditStore(settings.database_path)
    item = update_triage_session_item(
        store,
        session_id=session_id,
        task_id=task_id,
        patch=payload,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Item de triage introuvable.")
    store.record(
        source="todoist_triage_api",
        action="update_triage_item",
        dry_run=True,
        confidence=item.final_plan.confidence,
        user_approval="mobile-correction",
        payload={
            "session_id": session_id,
            "task_id": task_id,
            "status": item.status,
            "project": item.final_plan.project,
            "labels": list(item.final_plan.labels),
            "priority": item.final_plan.priority,
            "proposed_due": item.final_plan.proposed_due.isoformat() if item.final_plan.proposed_due else None,
        },
    )
    return {"item": _api_item_payload(item)}


@app.post("/api/triage/sessions/{session_id}/apply")
def api_apply_triage_session(
    session_id: str,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    confirmed = bool(payload.get("confirmed", False))
    create_missing = bool(payload.get("create_missing_labels", False))
    task_ids = payload.get("task_ids")
    selected_task_ids = [str(item) for item in task_ids] if isinstance(task_ids, list) else None
    if settings.todoist_fixture_path:
        raise HTTPException(status_code=400, detail="Application bloquée depuis une fixture.")
    if not confirmed:
        raise HTTPException(status_code=400, detail="Validation écriture Todoist requise.")
    store = AuditStore(settings.database_path)
    try:
        view = load_triage_session(store, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session de triage introuvable.") from exc
    projects_by_name, existing_labels, metadata_error = _todoist_metadata(settings)
    if metadata_error:
        raise HTTPException(status_code=503, detail=metadata_error)
    plans = build_apply_plans_from_session(
        view,
        projects_by_name=projects_by_name,
        existing_labels=existing_labels,
        create_missing_labels=create_missing,
        task_ids=selected_task_ids,
        include_ready=False,
    )
    if not plans:
        raise HTTPException(status_code=400, detail="Aucune tâche sélectionnée pour application Todoist.")
    blocked = [_apply_blocker_payload(plan) for plan in plans if not plan.ready]
    ready_plans = [plan for plan in plans if plan.ready]
    if not ready_plans:
        return {
            "applied": 0,
            "task_ids": [],
            "blocked": blocked,
            "message": "Aucune écriture Todoist effectuée: corrige les projets ou autorise la création des labels manquants.",
        }
    try:
        applied = apply_todoist_plans(
            TodoistClient(settings.todoist_api_token),
            ready_plans,
            policy=ApprovalPolicy(dry_run=settings.dry_run, approval_level=settings.approval_level),
            create_missing_labels=create_missing,
        )
    except (ValueError, TodoistError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    applied_ids = [plan.task_id for plan in ready_plans]
    store.mark_triage_items_applied(session_id=session_id, task_ids=applied_ids)
    store.record(
        source="todoist_triage_api",
        action="apply_task_triage",
        dry_run=False,
        confidence=1.0,
        user_approval="mobile-confirm",
        payload={
            "session_id": session_id,
            "applied": applied,
            "task_ids": applied_ids,
            "blocked": blocked,
            "create_missing_labels": create_missing,
        },
    )
    return {
        "applied": applied,
        "task_ids": applied_ids,
        "blocked": blocked,
        "message": f"{applied} tâche(s) appliquée(s) dans Todoist.",
    }


def _apply_blocker_payload(plan) -> dict[str, Any]:
    blockers: list[str] = []
    if plan.project != "Inbox" and not plan.project_id:
        blockers.append(f"Projet Todoist introuvable: {plan.project}")
    if plan.missing_labels:
        blockers.append("Labels manquants: " + ", ".join(plan.missing_labels))
    if not blockers:
        blockers.append("Plan non prêt pour écriture Todoist.")
    return {
        "task_id": plan.task_id,
        "project": plan.project,
        "labels": list(plan.labels),
        "missing_labels": list(plan.missing_labels),
        "reason": " ".join(blockers),
    }


@app.get("/api/tasks")
def api_tasks(scope: str = "all", triage_status: str | None = None) -> dict[str, Any]:
    settings = Settings.from_env()
    inbox_only = scope == "inbox"
    tasks, error = _load_todoist_tasks(inbox_only=inbox_only)
    if error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {error}")
    view = load_latest_triage_session(AuditStore(settings.database_path))
    item_by_task_id = {item.task.id: item for item in view.items} if view is not None else {}
    rows = []
    for task in tasks:
        item = item_by_task_id.get(task.id)
        triaged_by_label = _task_has_label(task, TRIAGED_LABEL)
        if scope == "triaged" and item is None and not triaged_by_label:
            continue
        if triage_status and (item is None or item.status != triage_status):
            if not (triage_status == "applied" and triaged_by_label):
                continue
        payload = task_with_triage_payload(task, item)
        if item is None and triaged_by_label:
            payload["triage"] = _todoist_label_triage_payload(task)
        rows.append(payload)
    return {
        "scope": scope,
        "session_id": view.session.id if view is not None else None,
        "tasks": rows,
    }


def _task_has_label(task: Task, label: str) -> bool:
    wanted = label.strip().lstrip("@").casefold()
    return any(str(item).strip().lstrip("@").casefold() == wanted for item in task.labels)


def _todoist_label_triage_payload(task: Task) -> dict[str, Any]:
    return {
        "status": "applied",
        "project": task.project,
        "labels": list(task.labels),
        "priority": task.priority,
        "proposed_due": task.due.isoformat() if task.due else None,
        "confidence": None,
        "updated_at": None,
        "source": "todoist_label",
    }


@app.get("/api/brief")
def api_brief(priorities: str = "") -> dict[str, Any]:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {error}")
    user_priorities = _priority_lines(priorities)
    brief_model = build_daily_brief(tasks, events, user_priorities=user_priorities)
    return {
        "text": brief_model.render(),
        "brief": {
            "top_priorities": list(brief_model.top_priorities),
            "small_actions": list(brief_model.small_actions),
            "family": brief_model.family,
            "avoid": brief_model.avoid,
            "first_action": brief_model.first_action,
            "agenda": list(brief_model.agenda),
            "overdue": list(brief_model.overdue),
            "due_today": list(brief_model.due_today),
            "context": list(brief_model.context),
            "focus": list(brief_model.focus),
            "schedule_pressure": brief_model.schedule_pressure,
            "user_priorities": list(brief_model.user_priorities),
        },
        "warning": calendar_error,
    }


@app.post("/api/brief/agent/start")
def api_brief_agent_start(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    user_request = str(payload.get("priorities") or "").strip()
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {task_error}")
    proposal = propose_daily_priorities(
        tasks,
        events,
        user_request=user_request,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    session_id = uuid4().hex
    store = AuditStore(settings.database_path)
    store.save_daily_brief_session(
        session_id=session_id,
        user_request=user_request,
        adjustment="",
        proposal=proposal.to_json(),
    )
    _save_planning_buffer_from_proposal(
        store,
        session_id=session_id,
        proposal=proposal,
        user_request=user_request,
        adjustment="",
        stage="proposal",
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="propose_daily_priorities",
        dry_run=True,
        confidence=None,
        payload={
            "session_id": session_id,
            "priority_count": len(proposal.priorities),
            "agenda_block_count": len(proposal.agenda),
            "source": proposal.source,
            "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
        },
    )
    return {
        "session_id": session_id,
        "user_request": user_request,
        "proposal": proposal.to_json(),
        "text": proposal.render(),
        "warning": calendar_error,
    }


@app.post("/api/brief/agent/{session_id}/adjust")
def api_brief_agent_adjust(
    session_id: str,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    adjustment = str(payload.get("adjustment") or "").strip()
    if not adjustment:
        raise HTTPException(status_code=400, detail="Ajoute une consigne d'ajustement.")
    store = AuditStore(settings.database_path)
    session = store.get_daily_brief_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session de brief introuvable.")
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {task_error}")
    previous = proposal_from_json(session.proposal_json)
    proposal = propose_daily_priorities(
        tasks,
        events,
        user_request=session.user_request,
        previous_proposal=previous,
        adjustment=adjustment,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    store.save_daily_brief_session(
        session_id=session.id,
        user_request=session.user_request,
        adjustment=adjustment,
        proposal=proposal.to_json(),
    )
    _save_planning_buffer_from_proposal(
        store,
        session_id=session.id,
        proposal=proposal,
        user_request=session.user_request,
        adjustment=adjustment,
        stage="adjusted_proposal",
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="adjust_daily_priorities",
        dry_run=True,
        confidence=None,
        user_approval="mobile-adjustment",
        payload={"session_id": session.id, "source": proposal.source},
    )
    return {
        "session_id": session.id,
        "adjustment": adjustment,
        "proposal": proposal.to_json(),
        "text": proposal.render(),
        "warning": calendar_error,
    }


@app.post("/api/brief/agent/{session_id}/finalize")
def api_brief_agent_finalize(session_id: str) -> dict[str, Any]:
    settings = Settings.from_env()
    store = AuditStore(settings.database_path)
    session = store.get_daily_brief_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session de brief introuvable.")
    tasks, task_error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if task_error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {task_error}")
    proposal = proposal_from_json(session.proposal_json)
    final = build_final_daily_brief(
        tasks,
        events,
        proposal,
        user_request=session.user_request,
        adjustment=session.adjustment,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    store.save_daily_brief_session(
        session_id=session.id,
        user_request=session.user_request,
        adjustment=session.adjustment,
        proposal=proposal.to_json(),
        final=final.to_json(),
    )
    _save_planning_buffer_from_final(
        store,
        session_id=session.id,
        final=final,
        user_request=session.user_request,
        adjustment=session.adjustment,
        events=events,
    )
    store.record(
        source="daily_brief_agent_api",
        action="finalize_daily_brief",
        dry_run=True,
        confidence=None,
        user_approval="mobile-confirm",
        payload={"session_id": session.id, "source": final.source},
    )
    return {
        "session_id": session.id,
        "final": final.to_json(),
        "text": final.render(),
        "warning": calendar_error,
    }


@app.get("/api/agenda")
def api_agenda(day: str = "") -> dict[str, Any]:
    settings = Settings.from_env()
    events, error = _load_calendar_events()
    if error:
        raise HTTPException(status_code=503, detail=f"Agenda indisponible: {error}")
    target_day = _parse_day(day)
    agenda_model = build_day_agenda(events, day=target_day)
    selected = AuditStore(settings.database_path).get_selected_calendar_ids()
    return {
        "day": agenda_model.day.isoformat(),
        "selected_calendar_count": len(selected),
        "source_label": f"{len(selected)} agenda(s) sélectionné(s)" if selected else "Agenda principal par défaut",
        "text": agenda_model.render(),
        "slots": [_agenda_slot_payload(slot) for slot in agenda_model.slots],
        "free_windows": [_agenda_window_payload(window) for window in agenda_model.free_windows],
        "buffer_minutes": agenda_model.buffer_minutes,
    }


@app.get("/api/plan")
def api_plan(day: str = "") -> dict[str, Any]:
    settings = Settings.from_env()
    target_day = _parse_day(day)
    store = AuditStore(settings.database_path)
    buffer = store.get_planning_buffer(day=target_day.isoformat())
    if buffer is not None:
        return {"source": "buffer", "text": _planning_buffer_text(buffer), "plan": buffer.plan_json}
    tasks, error = _load_todoist_tasks()
    events, calendar_error = _load_calendar_events()
    if error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {error}")
    plan = propose_day_plan(tasks, events)
    return {"source": "fallback", "text": plan.render(), "plan": {}, "warning": calendar_error}


@app.post("/api/synthese")
def api_synthese() -> dict[str, Any]:
    settings = Settings.from_env()
    tasks, error = _load_todoist_tasks()
    if error:
        raise HTTPException(status_code=503, detail=f"Todoist indisponible: {error}")
    try:
        text = build_task_synthesis(
            tasks,
            client=_local_llm_client(),
            allow_sensitive_llm=settings.allow_sensitive_llm,
        )
    except LocalLLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    AuditStore(settings.database_path).record(
        source="synthesis_api",
        action="global_task_synthesis",
        dry_run=True,
        confidence=None,
        payload={
            "task_count": sum(1 for task in tasks if not task.completed),
            "llm_model": settings.local_llm_model if settings.enable_local_llm else None,
            "allow_sensitive_llm": settings.allow_sensitive_llm,
        },
    )
    return {"text": text}


@app.get("/api/gmail")
def api_gmail() -> dict[str, Any]:
    settings = Settings.from_env()
    messages, error = _load_gmail_messages()
    decisions = triage_emails(
        messages,
        client=_local_llm_client(),
        allow_sensitive_llm=settings.allow_sensitive_llm,
    )
    groups = build_email_action_groups(messages, decisions)
    _audit_gmail_decisions(settings, decisions)
    useful = [decision for decision in decisions if decision.signal == "useful_info"][:3]
    noise = [decision for decision in decisions if decision.signal == "noise"]
    messages_by_id = {message.id: message for message in messages}
    return {
        "read_count": len(messages),
        "noise_count": len(noise),
        "warning": error,
        "groups": [_email_group_payload(group) for group in groups],
        "useful": [_email_decision_payload(decision, messages_by_id) for decision in useful],
        "noise_examples": [_email_decision_payload(decision, messages_by_id) for decision in noise[:3]],
        "can_create_tasks": not settings.dry_run and settings.approval_level >= 1 and not settings.todoist_fixture_path,
    }


@app.post("/api/gmail/tasks")
def api_gmail_tasks(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    settings = Settings.from_env()
    payload = payload or {}
    selected = [" ".join(str(value).strip().split()) for value in payload.get("tasks", []) if str(value).strip()]
    confirmed = bool(payload.get("confirmed", False))
    store = AuditStore(settings.database_path)
    created: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    can_write = (
        bool(selected)
        and not settings.dry_run
        and settings.approval_level >= 1
        and confirmed
        and not settings.todoist_fixture_path
    )
    if not selected:
        return {"created": [], "skipped": [], "errors": [], "message": "Aucune tâche sélectionnée."}
    if not can_write:
        return {
            "created": [],
            "skipped": [],
            "errors": [],
            "preview": selected,
            "message": "Dry-run ou validation manquante: aucune tâche Todoist créée.",
        }
    client = TodoistClient(settings.todoist_api_token)
    for task in selected:
        inserted = store.remember_dedupe_key(
            key=f"gmail-ui-task:{task.casefold()}",
            source="gmail_agent_ui",
            payload={"task": task},
        )
        if not inserted:
            skipped.append(task)
            continue
        try:
            task_id = client.create_task(task, project_id=settings.todoist_inbox_project_id)
            created.append(f"{task} ({task_id})")
        except TodoistError as exc:
            errors.append(f"{task}: {exc}")
    return {"created": created, "skipped": skipped, "errors": errors, "message": f"Créées dans Todoist: {len(created)}"}


@app.get("/api/config/status")
def api_config_status() -> dict[str, Any]:
    settings = Settings.from_env()
    google_ready = settings.google_token_path.exists()
    return {
        "dry_run": settings.dry_run,
        "approval_level": settings.approval_level,
        "todoist": "token" if settings.todoist_api_token else "absent",
        "gmail": _service_state(settings.enable_gmail, google_ready),
        "agenda": _service_state(settings.enable_google_calendar, google_ready),
        "local_llm": settings.enable_local_llm,
        "allow_sensitive_llm": settings.allow_sensitive_llm,
        "basic_auth": bool(settings.app_auth_password),
        "links": {
            "config": "/config",
            "agenda_config": "/agenda/config",
            "legacy_home": "/",
        },
    }


def _agenda_slot_payload(slot) -> dict[str, Any]:
    return {
        "id": slot.id,
        "title": slot.title,
        "calendar": slot.calendar,
        "start": slot.start.isoformat(),
        "end": slot.end.isoformat(),
        "period": f"{slot.start:%H:%M}-{slot.end:%H:%M}",
        "duration_minutes": slot.duration_minutes,
    }


def _agenda_window_payload(window) -> dict[str, Any]:
    return {
        "start": window.start.isoformat(),
        "end": window.end.isoformat(),
        "period": f"{window.start:%H:%M}-{window.end:%H:%M}",
        "duration_minutes": window.duration_minutes,
    }


def _email_group_payload(group: EmailActionGroup) -> dict[str, Any]:
    return {
        "id": group.id,
        "title": group.title,
        "suggested_task": group.suggested_task,
        "section": group.section,
        "message_ids": list(group.message_ids),
        "senders": list(group.senders),
        "subjects": list(group.subjects),
        "reason": group.reason,
        "deadline": group.deadline,
        "manual_review": group.manual_review,
        "confidence": group.confidence,
    }


def _email_decision_payload(decision, messages_by_id: dict[str, Any]) -> dict[str, Any]:
    message = messages_by_id.get(decision.message_id)
    return {
        "message_id": decision.message_id,
        "subject": message.subject if message else decision.summary,
        "sender": _sender_text(message.sender if message else ""),
        "summary": decision.summary,
        "category": decision.category,
        "importance": decision.importance,
        "signal": decision.signal,
        "reason": decision.reason,
    }


def _api_item_payload(item) -> dict[str, Any]:
    return {
        "task": task_with_triage_payload(item.task),
        "status": item.status,
        "agent": {
            "project": item.agent_plan.project,
            "labels": list(item.agent_plan.labels),
            "priority": item.agent_plan.priority,
            "confidence": item.agent_plan.confidence,
            "sensitive": item.agent_plan.sensitive,
            "ready": item.agent_plan.ready,
            "reason": item.agent_plan.reason,
            "proposed_due": item.agent_plan.proposed_due.isoformat() if item.agent_plan.proposed_due else None,
            "proposed_due_reason": item.agent_plan.proposed_due_reason,
        },
        "final": {
            "project": item.final_plan.project,
            "labels": list(item.final_plan.labels),
            "priority": item.final_plan.priority,
            "confidence": item.final_plan.confidence,
            "sensitive": item.final_plan.sensitive,
            "ready": item.final_plan.ready,
            "reason": item.final_plan.reason,
            "proposed_due": item.final_plan.proposed_due.isoformat() if item.final_plan.proposed_due else None,
            "proposed_due_reason": item.final_plan.proposed_due_reason,
        },
        "updated_at": item.updated_at,
    }


@app.get("/config", response_class=HTMLResponse)
def config_page() -> str:
    settings = Settings.from_env()
    return _page("Configuration", _config_body(settings), active="config")


@app.post("/config", response_class=HTMLResponse)
async def config_save(request: Request) -> str:
    settings = Settings.from_env()
    form = _parse_form(await request.body())
    message = "Configuration enregistrée."
    try:
        result = save_config_form(form)
        if result.google_client_secret_saved:
            message = "Configuration enregistrée. Credentials Google sauvegardés."
        elif result.changed:
            message = f"Configuration enregistrée: {len(result.changed)} champ(s)."
    except ValueError as exc:
        message = str(exc)
    settings = Settings.from_env()
    return _page("Configuration", _config_body(settings, message=message), active="config")


def _config_body(settings: Settings, *, message: str | None = None) -> str:
    values = read_env_values()
    def value_for(key: str) -> str:
        if key in values:
            return values[key]
        return str(getattr(settings, _settings_attr(key), "") or "")

    status = "" if not message else f'<section class="panel"><p>{escape(message)}</p></section>'
    return f"""
      {_topbar(settings)}
      <div class="stack">
        {status}
        <section class="panel"><h1>Configuration</h1>{_status_chips(settings)}</section>
        <form method="post" action="/config" class="stack">
          <section class="panel">
            <h2>Mode</h2>
            {_checkbox("DRY_RUN", "Dry-run", settings.dry_run)}
            {_select_approval(settings.approval_level)}
          </section>
          <section class="panel">
            <h2>Todoist</h2>
            {_input("TODOIST_API_TOKEN", "Token API", value_for("TODOIST_API_TOKEN"), secret=True)}
            {_input("TODOIST_INBOX_PROJECT_ID", "Inbox project", value_for("TODOIST_INBOX_PROJECT_ID"))}
            {_checkbox("ENABLE_TODOIST", "Todoist actif", settings.enable_todoist)}
          </section>
          <section class="panel">
            <h2>Google</h2>
            {_checkbox("ENABLE_GMAIL", "Gmail read-only", settings.enable_gmail)}
            {_checkbox("ENABLE_GOOGLE_CALENDAR", "Agenda read-only", settings.enable_google_calendar)}
            {_input("GOOGLE_OAUTH_CLIENT_SECRET_PATH", "Credentials path", value_for("GOOGLE_OAUTH_CLIENT_SECRET_PATH"))}
            <label>Coller credentials JSON<textarea name="{GOOGLE_CLIENT_SECRET_JSON}" placeholder="{{...}}"></textarea></label>
            {_input("GOOGLE_TOKEN_PATH", "Token path", value_for("GOOGLE_TOKEN_PATH"))}
            {_input("GOOGLE_OAUTH_PORT", "OAuth port", value_for("GOOGLE_OAUTH_PORT"), input_type="number")}
            {_input("GMAIL_QUERY", "Gmail query", value_for("GMAIL_QUERY"))}
            {_input("GMAIL_MAX_RESULTS", "Gmail max", value_for("GMAIL_MAX_RESULTS"), input_type="number")}
            {_input("CALENDAR_DAYS_AHEAD", "Agenda jours", value_for("CALENDAR_DAYS_AHEAD"), input_type="number")}
            <div class="inline-actions"><a class="button secondary" href="/agenda/config">Choisir les agendas</a></div>
          </section>
          <section class="panel">
            <h2>LLM local</h2>
            {_checkbox("ENABLE_LOCAL_LLM", "Qwen local actif", settings.enable_local_llm)}
            {_checkbox("ALLOW_SENSITIVE_LLM", "Autoriser contenu sensible", settings.allow_sensitive_llm)}
            {_input("LOCAL_LLM_BASE_URL", "Base URL", value_for("LOCAL_LLM_BASE_URL"))}
            {_input("LOCAL_LLM_MODEL", "Modèle", value_for("LOCAL_LLM_MODEL"))}
            {_input("LOCAL_LLM_TIMEOUT_SECONDS", "Timeout", value_for("LOCAL_LLM_TIMEOUT_SECONDS"), input_type="number")}
          </section>
          <section class="panel">
            <h2>Accès mobile</h2>
            {_input("APP_BASIC_AUTH_USERNAME", "Utilisateur", value_for("APP_BASIC_AUTH_USERNAME"))}
            {_input("APP_BASIC_AUTH_PASSWORD", "Mot de passe", value_for("APP_BASIC_AUTH_PASSWORD"), secret=True)}
          </section>
          <section class="panel">
            <h2>Fixtures</h2>
            {_input("TODOIST_FIXTURE_PATH", "Todoist fixture", value_for("TODOIST_FIXTURE_PATH"))}
            {_input("CALENDAR_FIXTURE_PATH", "Agenda fixture", value_for("CALENDAR_FIXTURE_PATH"))}
            {_input("GMAIL_FIXTURE_PATH", "Gmail fixture", value_for("GMAIL_FIXTURE_PATH"))}
          </section>
          <button type="submit">Enregistrer</button>
        </form>
      </div>
    """


def _input(name: str, label: str, value: str, *, secret: bool = False, input_type: str = "text") -> str:
    safe_value = "" if secret else value
    configured = configured_label(value) if secret else ""
    placeholder = display_value(name, value) if secret else ""
    note = f'<span class="muted">{escape(configured)}</span>' if secret else ""
    return f'<label>{escape(label)}<input type="{input_type}" name="{name}" value="{escape(safe_value)}" placeholder="{escape(placeholder)}">{note}</label>'


def _checkbox(name: str, label: str, checked: bool) -> str:
    state = "checked" if checked else ""
    return f'<label class="check"><input type="hidden" name="{name}" value="off"><input type="checkbox" name="{name}" value="on" {state}> {escape(label)}</label>'


def _select_approval(level: int) -> str:
    return """
      <label>Approval level
        <select name="APPROVAL_LEVEL">
          <option value="0" {zero}>0 - lecture</option>
          <option value="1" {one}>1 - Todoist validé</option>
        </select>
      </label>
    """.format(zero="selected" if level <= 0 else "", one="selected" if level >= 1 else "")


def _settings_attr(key: str) -> str:
    aliases = {
        "APP_BASIC_AUTH_USERNAME": "app_auth_username",
        "APP_BASIC_AUTH_PASSWORD": "app_auth_password",
    }
    return aliases.get(key, key.lower())
