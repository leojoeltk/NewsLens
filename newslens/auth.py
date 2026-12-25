from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from flask import g, request, session

from .config import AppConfig

LOCAL_USER_ID = "local-prototype"


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    email: str
    authenticated: bool
    access_token: str = ""
    mode: str = "local"  # "supabase" or "local"


class AuthError(ValueError):
    """User-facing authentication error."""


def _auth_request(
    config: AppConfig,
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    bearer_token: str | None = None,
) -> dict[str, Any]:
    if not config.supabase_enabled:
        raise AuthError("Supabase Auth is not configured.")
    url = f"{config.supabase_url}{path}"
    headers = {
        "apikey": config.supabase_anon_key,
        "Content-Type": "application/json",
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {}
        msg = (
            body.get("msg")
            or body.get("error_description")
            or body.get("error")
            or f"Authentication request failed ({err.code})."
        )
        raise AuthError(str(msg)) from err
    except Exception as err:
        raise AuthError("Unable to reach Supabase authentication service.") from err


def sign_up(config: AppConfig, email: str, password: str) -> dict[str, Any]:
    email = email.strip().lower()
    if not email or "@" not in email or len(password) < 6:
        raise AuthError("Enter a valid email address and a password of at least 6 characters.")
    data = _auth_request(
        config,
        "/auth/v1/signup",
        method="POST",
        payload={"email": email, "password": password},
    )
    return data


def sign_in(config: AppConfig, email: str, password: str) -> dict[str, Any]:
    email = email.strip().lower()
    if not email or not password:
        raise AuthError("Enter your email and password.")
    data = _auth_request(
        config,
        "/auth/v1/token?grant_type=password",
        method="POST",
        payload={"email": email, "password": password},
    )
    access_token = data.get("access_token", "")
    user = data.get("user") or {}
    if not access_token or not user.get("id"):
        raise AuthError("Sign-in succeeded without a session token. Confirm your email first if required.")
    session["sb_access_token"] = access_token
    session["sb_refresh_token"] = data.get("refresh_token", "")
    session["sb_email"] = user.get("email", email)
    return data


def sign_out(config: AppConfig) -> None:
    token = session.pop("sb_access_token", "")
    session.pop("sb_refresh_token", None)
    session.pop("sb_email", None)
    if config.supabase_enabled and token:
        try:
            _auth_request(config, "/auth/v1/logout", method="POST", bearer_token=token)
        except AuthError:
            pass


def verify_current_user(config: AppConfig) -> CurrentUser | None:
    """Verify the authenticated user on the backend. Returns None if Supabase is enabled and signed out."""
    cached = getattr(g, "_verified_user", None)
    if cached is not None:
        return cached

    if not config.supabase_enabled:
        user = CurrentUser(
            user_id=LOCAL_USER_ID,
            email="local-device@newslens.local",
            authenticated=True,
            mode="local",
        )
        g._verified_user = user
        return user

    token = session.get("sb_access_token", "")
    if not token:
        return None

    try:
        user_data = _auth_request(config, "/auth/v1/user", method="GET", bearer_token=token)
    except AuthError:
        refresh_token = session.get("sb_refresh_token", "")
        if not refresh_token:
            session.pop("sb_access_token", None)
            session.pop("sb_email", None)
            return None
        try:
            refreshed = _auth_request(
                config,
                "/auth/v1/token?grant_type=refresh_token",
                method="POST",
                payload={"refresh_token": refresh_token},
            )
            token = refreshed.get("access_token", "")
            user_data = refreshed.get("user") or _auth_request(
                config, "/auth/v1/user", method="GET", bearer_token=token
            )
            session["sb_access_token"] = token
            session["sb_refresh_token"] = refreshed.get("refresh_token", refresh_token)
        except AuthError:
            session.pop("sb_access_token", None)
            session.pop("sb_refresh_token", None)
            session.pop("sb_email", None)
            return None

    user_id = user_data.get("id")
    if not user_id:
        return None
    user = CurrentUser(
        user_id=str(user_id),
        email=str(user_data.get("email") or session.get("sb_email") or ""),
        authenticated=True,
        access_token=token,
        mode="supabase",
    )
    g._verified_user = user
    return user


def get_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf_token() -> bool:
    expected = session.get("csrf_token")
    if not expected:
        return False
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    if not supplied and request.is_json:
        body = request.get_json(silent=True) or {}
        supplied = str(body.get("csrf_token", ""))
    return secrets.compare_digest(str(expected), str(supplied))
