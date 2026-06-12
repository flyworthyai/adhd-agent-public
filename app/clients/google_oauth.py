from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
)


class GoogleOAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class GoogleOAuthConfig:
    client_secret_path: Path
    token_path: Path
    port: int = 8765
    scopes: tuple[str, ...] = GOOGLE_SCOPES


class GoogleOAuthClient:
    def __init__(self, config: GoogleOAuthConfig) -> None:
        self.config = config
        self.client_info = _load_client_info(config.client_secret_path)

    def authorization_url(self, *, redirect_uri: str, state: str, code_challenge: str) -> str:
        query = {
            "client_id": self.client_info["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.config.scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return GOOGLE_AUTH_URI + "?" + urllib.parse.urlencode(query)

    def run_installed_app_flow(self) -> dict[str, Any]:
        state = secrets.token_urlsafe(24)
        verifier = _code_verifier()
        challenge = _code_challenge(verifier)
        redirect_uri = f"http://127.0.0.1:{self.config.port}/oauth2callback"
        auth_url = self.authorization_url(
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=challenge,
        )
        code = _wait_for_code(port=self.config.port, expected_state=state, auth_url=auth_url)
        token = self.exchange_code(code=code, redirect_uri=redirect_uri, code_verifier=verifier)
        self.save_token(token)
        return token

    def exchange_code(self, *, code: str, redirect_uri: str, code_verifier: str) -> dict[str, Any]:
        payload = {
            "client_id": self.client_info["client_id"],
            "client_secret": self.client_info.get("client_secret", ""),
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        return self._token_request(payload)

    def access_token(self) -> str:
        token = self.load_token()
        expires_at = float(token.get("expires_at", 0))
        if token.get("access_token") and expires_at > time.time() + 60:
            return str(token["access_token"])
        refresh_token = token.get("refresh_token")
        if not refresh_token:
            raise GoogleOAuthError("Token Google expiré sans refresh_token. Relance adhd-google-auth.")
        refreshed = self.refresh_token(str(refresh_token))
        if "refresh_token" not in refreshed:
            refreshed["refresh_token"] = refresh_token
        self.save_token(refreshed)
        return str(refreshed["access_token"])

    def refresh_token(self, refresh_token: str) -> dict[str, Any]:
        payload = {
            "client_id": self.client_info["client_id"],
            "client_secret": self.client_info.get("client_secret", ""),
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        return self._token_request(payload)

    def load_token(self) -> dict[str, Any]:
        if not self.config.token_path.exists():
            raise GoogleOAuthError("Token Google absent. Lance adhd-google-auth.")
        return json.loads(self.config.token_path.read_text(encoding="utf-8"))

    def save_token(self, token: dict[str, Any]) -> None:
        token = dict(token)
        if "expires_in" in token:
            token["expires_at"] = time.time() + float(token["expires_in"])
        token["scopes"] = list(self.config.scopes)
        self.config.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.token_path.write_text(json.dumps(token, indent=2, sort_keys=True), encoding="utf-8")
        self.config.token_path.chmod(0o600)

    def _token_request(self, payload: dict[str, str]) -> dict[str, Any]:
        body = urllib.parse.urlencode(payload).encode("utf-8")
        request = urllib.request.Request(
            self.client_info.get("token_uri", GOOGLE_TOKEN_URI),
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise GoogleOAuthError(f"OAuth Google HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise GoogleOAuthError(f"OAuth Google indisponible: {exc}") from exc
        if "access_token" not in data:
            raise GoogleOAuthError("Réponse OAuth Google sans access_token.")
        return data


def build_oauth_client(settings) -> GoogleOAuthClient:
    if not settings.google_oauth_client_secret_path:
        raise GoogleOAuthError("GOOGLE_OAUTH_CLIENT_SECRET_PATH absent.")
    return GoogleOAuthClient(
        GoogleOAuthConfig(
            client_secret_path=settings.google_oauth_client_secret_path,
            token_path=settings.google_token_path,
            port=settings.google_oauth_port,
        )
    )


def _load_client_info(path: Path) -> dict[str, str]:
    if not path.exists():
        raise GoogleOAuthError(f"Client secret Google introuvable: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    info = payload.get("installed") or payload.get("web")
    if not isinstance(info, dict):
        raise GoogleOAuthError("Fichier credentials Google invalide: clé installed/web absente.")
    client_id = info.get("client_id")
    if not client_id:
        raise GoogleOAuthError("Fichier credentials Google sans client_id.")
    return {
        "client_id": str(client_id),
        "client_secret": str(info.get("client_secret", "")),
        "token_uri": str(info.get("token_uri", GOOGLE_TOKEN_URI)),
    }


def _code_verifier() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(64)).decode("ascii").rstrip("=")


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _wait_for_code(*, port: int, expected_state: str, auth_url: str) -> str:
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            if params.get("state", [""])[0] != expected_state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Etat OAuth invalide.")
                return
            if "error" in params:
                result["error"] = params["error"][0]
            else:
                result["code"] = params.get("code", [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Google OAuth OK. Vous pouvez fermer cette page.")

    print("Ouvre cette URL sur le serveur pour autoriser Gmail/Calendar read-only:")
    print(auth_url)
    deadline = time.monotonic() + 300
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        while "code" not in result and "error" not in result:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            server.timeout = min(1.0, remaining)
            server.handle_request()
    if result.get("error"):
        raise GoogleOAuthError(f"OAuth Google refusé: {result['error']}")
    if not result.get("code"):
        raise GoogleOAuthError("OAuth Google expiré sans retour navigateur.")
    return result["code"]


def google_get_json(access_token: str, url: str, query: dict[str, Any] | None = None) -> dict[str, Any]:
    if query:
        url = url + "?" + urllib.parse.urlencode(query, doseq=True)
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise GoogleOAuthError(f"API Google HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise GoogleOAuthError(f"API Google indisponible: {exc}") from exc
