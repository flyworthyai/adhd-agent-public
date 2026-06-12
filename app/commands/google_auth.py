from __future__ import annotations

from app.clients.google_oauth import GoogleOAuthError, build_oauth_client
from app.config import Settings


def main() -> None:
    settings = Settings.from_env()
    try:
        token = build_oauth_client(settings).run_installed_app_flow()
    except GoogleOAuthError as exc:
        print(f"Auth Google impossible: {exc}")
        return
    scopes = ", ".join(token.get("scopes", []))
    print("Auth Google OK")
    print(f"Token: {settings.google_token_path}")
    print(f"Scopes: {scopes}")


if __name__ == "__main__":
    main()
