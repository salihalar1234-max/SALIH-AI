from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

PBKDF2_ITERATIONS = 310_000
SESSION_SECONDS = 12 * 60 * 60


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    if not isinstance(password, str) or len(password) < 12 or len(password) > 256:
        raise ValueError("كلمة المرور يجب أن تكون بين 12 و256 حرفاً")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return base64.urlsafe_b64encode(salt).decode(), base64.urlsafe_b64encode(digest).decode()


def verify_password(password: str, salt_b64: str, digest_b64: str) -> bool:
    try:
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(digest_b64.encode())
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def issue_session(secret: str, now: int | None = None) -> str:
    issued = int(time.time() if now is None else now)
    payload = _b64(json.dumps({"iat": issued, "exp": issued + SESSION_SECONDS, "nonce": secrets.token_urlsafe(12)}, separators=(",", ":")).encode())
    signature = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def verify_session(token: str | None, secret: str, now: int | None = None) -> bool:
    if not token or len(token) > 2048 or "." not in token:
        return False
    try:
        payload, signature = token.split(".", 1)
        expected = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return False
        raw = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(raw.encode()))
        current = int(time.time() if now is None else now)
        return isinstance(data.get("exp"), int) and isinstance(data.get("iat"), int) and data["iat"] <= current + 60 and current < data["exp"] and data["exp"] - data["iat"] == SESSION_SECONDS
    except (ValueError, TypeError, json.JSONDecodeError):
        return False
