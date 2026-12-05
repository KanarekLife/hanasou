"""Login with an OpenID Connect provider (Authentik in production).

Configured by env: OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_REDIRECT_URL and
SESSION_SECRET. ALLOWED_USERS (comma-separated usernames or emails) is an extra check in the
app; the provider should also only let the right people log in.

Without OIDC_ISSUER the app runs in local dev mode: everyone is the user "local".
"""

import os
import secrets

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

ISSUER = os.getenv("OIDC_ISSUER", "").rstrip("/")
ENABLED = bool(ISSUER)
LOCAL_USER = {"id": "local", "name": "local"}
PUBLIC_PATHS = ("/auth/", "/healthz")

router = APIRouter()
oauth = OAuth()
if ENABLED:
    oauth.register(
        "oidc",
        client_id=os.environ["OIDC_CLIENT_ID"],
        client_secret=os.environ["OIDC_CLIENT_SECRET"],
        server_metadata_url=f"{ISSUER}/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email"},
    )


def session_secret() -> str:
    secret = os.getenv("SESSION_SECRET")
    if secret:
        return secret
    if ENABLED:
        raise RuntimeError("SESSION_SECRET must be set when OIDC is enabled")
    return secrets.token_urlsafe(32)  # dev: sessions reset on restart


def _allowed(claims: dict) -> bool:
    allowed = {u.strip().lower() for u in os.getenv("ALLOWED_USERS", "").split(",") if u.strip()}
    if not allowed:
        return True
    names = {str(claims.get(k, "")).lower() for k in ("preferred_username", "email", "nickname")}
    return bool(allowed & names)


def current_user(scope_or_request) -> dict | None:
    """The logged-in user from the session ({id, name}), or None."""
    if not ENABLED:
        return LOCAL_USER
    session = scope_or_request.get("session") if isinstance(scope_or_request, dict) else scope_or_request.session
    return (session or {}).get("user")


@router.get("/auth/login")
async def login(request: Request):
    if not ENABLED:
        return RedirectResponse("/")
    return await oauth.oidc.authorize_redirect(request, os.environ["OIDC_REDIRECT_URL"])


@router.get("/auth/callback")
async def callback(request: Request):
    if not ENABLED:
        return RedirectResponse("/")
    try:
        token = await oauth.oidc.authorize_access_token(request)
    except OAuthError as e:
        logger.warning(f"login failed: {e}")
        return Response("Login failed. <a href='/auth/login'>Try again</a>", 400, media_type="text/html")
    claims = token.get("userinfo") or {}
    if not _allowed(claims):
        logger.warning(f"login refused for {claims.get('preferred_username')!r}")
        return Response("This account may not use the app.", 403)
    request.session["user"] = {
        "id": claims["sub"],
        "name": claims.get("name") or claims.get("preferred_username") or "",
    }
    return RedirectResponse("/")


@router.get("/auth/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/auth/logged-out" if ENABLED else "/")


@router.get("/auth/logged-out")
async def logged_out():
    return Response("Logged out. <a href='/auth/login'>Log in again</a>", media_type="text/html")


class RequireLogin(BaseHTTPMiddleware):
    """Everything except /auth/* and /healthz needs a session: page loads are sent to the
    login, API calls get a 401. (WebSockets are checked in their endpoint.)"""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not ENABLED or path.startswith(PUBLIC_PATHS) or current_user(request):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"error": "not logged in"}, 401)
        return RedirectResponse("/auth/login")


class WebSocketGuard:
    """BaseHTTPMiddleware doesn't see WebSockets; this refuses unauthenticated ones."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "websocket" and not current_user(scope):
            await send({"type": "websocket.close", "code": 4401})
            return
        await self.app(scope, receive, send)
