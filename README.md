
# Local ADHD Assistant (MVP)

A local-first personal assistant designed to reduce daily cognitive load, built with the assumption that perfect discipline is not a prerequisite for productivity.

## Design Philosophy

* **Single Inbox:** Todoist remains the source of truth.
* **Concise Briefs:** Minimize overhead.
* **Actionable:** `/next` outputs exactly one task.
* **Recovery:** `/reprise` facilitates restarting after periods of inactivity.
* **Safety First:** `DRY-RUN` enabled by default. Gmail and Google Calendar are read-only in this MVP. No automatic destructive actions.

## Status

**Included Features:**

* **Todoist:** Real API integration with `dry-run` reporting. Applying changes requires `--apply --yes` and `APPROVAL_LEVEL >= 1`.
* **Agentic Briefs:** Automated daily prioritization, adjustment dialogue, and calendar integration.
* **LLM Integration:** Local synthesis of active tasks.
* **Commands:** `/next`, `/reprise`, `/low_energy`, `/shutdown`.
* **Connectors:** Read-only Gmail (with deduplication) and Google Calendar integration.
* **Persistence:** SQLite audit log for all agent decisions.
* **Web Interface:** FastAPI backend with React/Vite mobile frontend (triage management, task clarification).

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env

```

*Configure `TODOIST_API_TOKEN` in `.env` before running.*

## Configuration

The `.env` file handles feature flags and environment settings.

**Local Demo (No external auth):**
Set these paths to point to your JSON fixtures:

```env
TODOIST_FIXTURE_PATH=tests/fixtures/todoist_inbox.json
CALENDAR_FIXTURE_PATH=tests/fixtures/calendar_events.json
GMAIL_FIXTURE_PATH=tests/fixtures/gmail_messages.json

```

**Real Usage:**
Set `DRY_RUN=false` and `APPROVAL_LEVEL=1` to enable write operations, though commands will still require explicit confirmation flags (`--apply --yes`).

**Local LLM:**

```env
ENABLE_LOCAL_LLM=true
LOCAL_LLM_BASE_URL=http://127.0.0.1:8002/v1
LOCAL_LLM_MODEL=Qwen/Qwen3.6-35B-A3B

```

## Usage

### Commands

The CLI provides granular control:

* `adhd-capture "task name"`: Capture to inbox.
* `adhd-triage`: Process inbox via LLM/rules.
* `adhd-brief`: Generate daily plan.
* `adhd-google-auth`: Run once to initialize OAuth tokens.

### Web Interface

Launch the server:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

```

Access the dashboard at `http://127.0.0.1:8000/app` for a persistent triage session.

### Mobile Access

Recommended usage involves `scripts/run_tailscale_docker.sh` for secure remote access. Authentication is enforced via `APP_BASIC_AUTH_USERNAME`/`PASSWORD`.

## Testing

Run the test suite to verify integration logic:

```bash
python -m pytest

```

## Known Limitations

* **Read-Only Connectors:** Gmail and Google Calendar integrations are strictly read-only.
* **LLM Dependency:** Todoist triage is LLM-first when `ENABLE_LOCAL_LLM=true`. Logic rules serve as a fallback.
* **Privacy:** Sensitive content is excluded from LLM processing by default. Set `ALLOW_SENSITIVE_LLM=true` only if local environment privacy is verified.