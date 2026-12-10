"""Signed values for opening desktops, with the standard library only (HMAC-SHA256).

- Access token: a JWT (HS256) the platform gets from POST /sessions/{id}/access-token and puts in
  the link it gives the user. Short-lived and single use.
- Desktop cookie: what the browser keeps after opening that link. Its value starts with the
  session id, which is what the proxy uses to pick the session's container.
"""
import base64
import hashlib
import hmac
import json
import time


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sig(key: bytes, msg: str) -> str:
    return _b64(hmac.new(key, msg.encode(), hashlib.sha256).digest())


def make_jwt(key: bytes, claims: dict) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    return f"{head}.{body}.{_sig(key, head + '.' + body)}"


def read_jwt(key: bytes, token: str, now: float | None = None) -> dict | None:
    """Claims if the signature is right and `exp` has not passed, else None."""
    try:
        head, body, sig = token.split(".")
        if not hmac.compare_digest(sig, _sig(key, head + "." + body)):
            return None
        if json.loads(_unb64(head)).get("alg") != "HS256":
            return None
        claims = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if claims.get("exp", 0) <= (time.time() if now is None else now):
        return None
    return claims


def make_cookie(key: bytes, session_id: str, exp: int) -> str:
    msg = f"{session_id}.{exp}"
    return f"{msg}.{_sig(key, 'cookie:' + msg)}"


def read_cookie(key: bytes, value: str, now: float | None = None) -> str | None:
    """Session id if the cookie is genuine and not expired, else None."""
    try:
        session_id, exp, sig = value.split(".")
        exp_i = int(exp)
    except ValueError:
        return None
    if not hmac.compare_digest(sig, _sig(key, f"cookie:{session_id}.{exp}")):
        return None
    if exp_i <= (time.time() if now is None else now):
        return None
    return session_id
