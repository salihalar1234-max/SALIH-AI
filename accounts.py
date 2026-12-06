from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .auth import hash_password, verify_password

SESSION_HOURS = 12
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,31}$")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_username(username: str) -> str:
    value = (username or "").strip()
    if not _USERNAME_RE.fullmatch(value):
        raise ValueError("اسم المستخدم يجب أن يكون 3-32 حرفاً ويحتوي أحرفاً إنجليزية أو أرقاماً أو _ . -")
    return value.lower()


class AccountStore:
    """Central account directory; personal SALIH AI data lives in separate SQLite files."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin','user')),
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_sessions (
                    token_hash TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_account_sessions_user ON account_sessions(account_id);
                """
            )

    def connection(self):
        con = sqlite3.connect(self.path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=20000")
        return _AccountConnection(con)

    def has_accounts(self) -> bool:
        with self.connection() as con:
            return con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() is not None

    def has_admin(self) -> bool:
        with self.connection() as con:
            return con.execute("SELECT 1 FROM accounts WHERE role='admin' AND active=1 LIMIT 1").fetchone() is not None

    def _create(self, username: str, display_name: str, password: str, role: str) -> dict[str, Any]:
        normalized = validate_username(username)
        name = (display_name or "").strip()
        if not 2 <= len(name) <= 60:
            raise ValueError("الاسم الظاهر يجب أن يكون بين حرفين و60 حرفاً")
        if role not in {"admin", "user"}:
            raise ValueError("صلاحية الحساب غير صالحة")
        salt, digest = hash_password(password)
        import uuid
        now = utc_now()
        item = {"id": str(uuid.uuid4()), "username": normalized, "display_name": name,
                "role": role, "active": True, "created_at": now, "updated_at": now}
        with self.connection() as con:
            con.execute(
                "INSERT INTO accounts(id,username,display_name,role,password_salt,password_hash,active,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,1,?,?)",
                (item["id"], normalized, name, role, salt, digest, now, now),
            )
        return item

    def create_first_admin(self, username: str, display_name: str, password: str) -> dict[str, Any]:
        normalized = validate_username(username)
        name = (display_name or "").strip()
        if not 2 <= len(name) <= 60:
            raise ValueError("الاسم الظاهر يجب أن يكون بين حرفين و60 حرفاً")
        salt, digest = hash_password(password)
        import uuid
        now = utc_now()
        account_id = str(uuid.uuid4())
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
                raise RuntimeError("تم إنشاء حسابات مسبقاً")
            con.execute(
                "INSERT INTO accounts(id,username,display_name,role,password_salt,password_hash,active,created_at,updated_at) "
                "VALUES(?,?,?,'admin',?,?,1,?,?)",
                (account_id, normalized, name, salt, digest, now, now),
            )
        return {"id": account_id, "username": normalized, "display_name": name,
                "role": "admin", "active": True, "created_at": now, "updated_at": now}

    def create_user(self, username: str, display_name: str, password: str) -> dict[str, Any]:
        return self._create(username, display_name, password, "user")

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        try:
            normalized = validate_username(username)
        except ValueError:
            # Perform a dummy password check to reduce username timing differences.
            verify_password(password or "", "c2FsdHNhbHRzYWx0c2FsdA==", "ZHVtbXk=")
            return None
        with self.connection() as con:
            row = con.execute("SELECT * FROM accounts WHERE username=?", (normalized,)).fetchone()
        if not row or not row["active"]:
            return None
        if not verify_password(password, row["password_salt"], row["password_hash"]):
            return None
        return self._public_account(dict(row))

    @staticmethod
    def _public_account(row: dict[str, Any]) -> dict[str, Any]:
        for key in ("password_salt", "password_hash"):
            row.pop(key, None)
        row["active"] = bool(row.get("active", True))
        return row

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        with self.connection() as con:
            row = con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return self._public_account(dict(row)) if row else None

    def list_accounts(self) -> list[dict[str, Any]]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT id,username,display_name,role,active,created_at,updated_at FROM accounts ORDER BY created_at ASC"
            ).fetchall()
        return [self._public_account(dict(row)) for row in rows]

    def issue_session(self, account_id: str) -> str:
        token = secrets.token_urlsafe(48)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        expires = now + timedelta(hours=SESSION_HOURS)
        with self.connection() as con:
            con.execute(
                "INSERT INTO account_sessions(token_hash,account_id,created_at,expires_at) VALUES(?,?,?,?)",
                (token_hash, account_id, now.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds")),
            )
        return token

    def session_account(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 512:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = utc_now()
        with self.connection() as con:
            row = con.execute(
                "SELECT a.* FROM account_sessions s JOIN accounts a ON a.id=s.account_id "
                "WHERE s.token_hash=? AND s.expires_at>? AND a.active=1",
                (token_hash, now),
            ).fetchone()
        return self._public_account(dict(row)) if row else None

    def revoke_session(self, token: str | None) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self.connection() as con:
            con.execute("DELETE FROM account_sessions WHERE token_hash=?", (token_hash,))

    def set_active(self, account_id: str, active: bool) -> bool:
        with self.connection() as con:
            row = con.execute("SELECT role,active FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                return False
            if row["role"] == "admin" and not active:
                admins = con.execute("SELECT COUNT(*) FROM accounts WHERE role='admin' AND active=1").fetchone()[0]
                if admins <= 1:
                    raise ValueError("لا يمكن تعطيل آخر حساب مدير")
            con.execute("UPDATE accounts SET active=?,updated_at=? WHERE id=?", (int(active), utc_now(), account_id))
            if not active:
                con.execute("DELETE FROM account_sessions WHERE account_id=?", (account_id,))
        return True

    def reset_password(self, account_id: str, password: str) -> bool:
        salt, digest = hash_password(password)
        with self.connection() as con:
            cur = con.execute(
                "UPDATE accounts SET password_salt=?,password_hash=?,updated_at=? WHERE id=?",
                (salt, digest, utc_now(), account_id),
            )
            if cur.rowcount:
                con.execute("DELETE FROM account_sessions WHERE account_id=?", (account_id,))
            return cur.rowcount == 1


class _AccountConnection:
    """Tiny context manager which commits or rolls back and closes the SQLite connection."""
    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def __enter__(self) -> sqlite3.Connection:
        return self.con

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self.con.commit()
            else:
                self.con.rollback()
        finally:
            self.con.close()
