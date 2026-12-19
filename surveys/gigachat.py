"""Minimal GigaChat API client (OAuth + chat completions)."""

from __future__ import annotations

import json
import ssl
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from django.conf import settings


class GigaChatError(RuntimeError):
    """Raised when GigaChat OAuth or chat fails."""


@dataclass
class _CachedToken:
    access_token: str
    expires_at: float


_token_cache: _CachedToken | None = None


def gigachat_configured() -> bool:
    return bool(getattr(settings, "GIGACHAT_ENABLED", False) and getattr(settings, "GIGACHAT_CREDENTIALS", ""))


def _ssl_context() -> ssl.SSLContext | None:
    if getattr(settings, "GIGACHAT_VERIFY_SSL", True):
        return None
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    body: bytes | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        open_kwargs: dict[str, Any] = {"timeout": timeout}
        ctx = _ssl_context()
        if ctx is not None:
            open_kwargs["context"] = ctx
        with urllib.request.urlopen(req, **open_kwargs) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise GigaChatError(f"HTTP {exc.code} from GigaChat: {detail[:500]}") from exc
    except urllib.error.URLError as exc:
        raise GigaChatError(f"Network error calling GigaChat: {exc.reason}") from exc
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GigaChatError(f"Invalid JSON from GigaChat: {raw[:200]}") from exc
    if not isinstance(data, dict):
        raise GigaChatError("Unexpected GigaChat response shape")
    return data


def get_access_token(*, force_refresh: bool = False) -> str:
    global _token_cache
    now = time.time()
    if (
        not force_refresh
        and _token_cache
        and _token_cache.expires_at > now + 60
    ):
        return _token_cache.access_token

    credentials = getattr(settings, "GIGACHAT_CREDENTIALS", "") or ""
    if not credentials:
        raise GigaChatError("GIGACHAT_CREDENTIALS is not set")

    scope = getattr(settings, "GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
    oauth_url = getattr(settings, "GIGACHAT_OAUTH_URL")
    body = urllib.parse.urlencode({"scope": scope}).encode("utf-8")
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {credentials}",
    }
    data = _request_json("POST", oauth_url, headers=headers, body=body, timeout=20.0)
    token = data.get("access_token")
    if not token:
        raise GigaChatError(f"OAuth response missing access_token: {data}")
    # Tokens typically last ~30 minutes; fall back to 25 min if expires_at missing.
    expires_at_ms = data.get("expires_at")
    if isinstance(expires_at_ms, (int, float)) and expires_at_ms > 1_000_000_000_000:
        expires_at = float(expires_at_ms) / 1000.0
    elif isinstance(expires_at_ms, (int, float)) and expires_at_ms > 1_000_000_000:
        expires_at = float(expires_at_ms)
    else:
        expires_at = now + 25 * 60
    _token_cache = _CachedToken(access_token=str(token), expires_at=expires_at)
    return _token_cache.access_token


def chat_completion(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = 0.3,
    max_tokens: int = 450,
) -> str:
    if not gigachat_configured():
        raise GigaChatError("GigaChat is disabled or not configured")

    api_base = getattr(settings, "GIGACHAT_API_BASE", "https://api.giga.chat/v1").rstrip("/")
    url = f"{api_base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model or getattr(settings, "GIGACHAT_MODEL", "GigaChat"),
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature

    token = get_access_token()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    try:
        data = _request_json(
            "POST",
            url,
            headers=headers,
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=45.0,
        )
    except GigaChatError as exc:
        # One retry after forced token refresh (expired token race).
        if "401" not in str(exc):
            raise
        token = get_access_token(force_refresh=True)
        headers["Authorization"] = f"Bearer {token}"
        data = _request_json(
            "POST",
            url,
            headers=headers,
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=45.0,
        )

    choices = data.get("choices") or []
    if not choices:
        raise GigaChatError(f"No choices in chat response: {data}")
    message = (choices[0] or {}).get("message") or {}
    content = (message.get("content") or "").strip()
    if not content:
        raise GigaChatError("Empty assistant content from GigaChat")
    return content
