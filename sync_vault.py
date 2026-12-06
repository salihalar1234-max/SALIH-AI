from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .backup import MAGIC, MAX_BACKUP_BYTES


class SyncVaultError(ValueError):
    pass


class SyncConflict(SyncVaultError):
    def __init__(self, current_revision: int):
        self.current_revision = current_revision
        super().__init__(f"توجد نسخة أحدث على الخادم (revision {current_revision})؛ حدّث الحالة قبل الرفع")


class EncryptedSyncVault:
    """Stores only opaque, client-encrypted SALIH backup blobs with revision CAS."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("""
                CREATE TABLE IF NOT EXISTS sync_vault (
                    account_id TEXT PRIMARY KEY,
                    revision INTEGER NOT NULL CHECK(revision >= 1),
                    payload BLOB NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

    def connection(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=30000")
        return _Connection(con)

    @staticmethod
    def validate_payload(payload: bytes) -> None:
        minimum = len(MAGIC) + 16 + 12 + 16
        if not isinstance(payload, bytes) or len(payload) < minimum:
            raise SyncVaultError("ملف المزامنة مشفّر لكنه أقصر من الحد الأدنى أو غير صالح")
        if len(payload) > MAX_BACKUP_BYTES:
            raise SyncVaultError("حجم ملف المزامنة يتجاوز 128 ميغابايت")
        if not payload.startswith(MAGIC):
            raise SyncVaultError("الخزنة تقبل نسخ SALIH AI المشفّرة فقط (.sai)")

    def metadata(self, account_id: str) -> dict[str, Any]:
        with self.connection() as con:
            row = con.execute("SELECT revision,sha256,size_bytes,updated_at FROM sync_vault WHERE account_id=?", (account_id,)).fetchone()
        if row is None:
            return {"exists": False, "revision": 0, "sha256": None, "size_bytes": 0, "updated_at": None}
        return {"exists": True, "revision": row["revision"], "sha256": row["sha256"],
                "size_bytes": row["size_bytes"], "updated_at": row["updated_at"]}

    def put(self, account_id: str, payload: bytes, expected_revision: int) -> dict[str, Any]:
        self.validate_payload(payload)
        if not isinstance(expected_revision, int) or expected_revision < 0:
            raise SyncVaultError("رقم النسخة المتوقع غير صالح")
        digest = hashlib.sha256(payload).hexdigest()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT revision FROM sync_vault WHERE account_id=?", (account_id,)).fetchone()
            current = int(row["revision"]) if row else 0
            if current != expected_revision:
                raise SyncConflict(current)
            new_revision = current + 1
            con.execute(
                "INSERT INTO sync_vault(account_id,revision,payload,sha256,size_bytes,updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(account_id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload,"
                "sha256=excluded.sha256,size_bytes=excluded.size_bytes,updated_at=excluded.updated_at",
                (account_id, new_revision, sqlite3.Binary(payload), digest, len(payload), now),
            )
        return {"exists": True, "revision": new_revision, "sha256": digest,
                "size_bytes": len(payload), "updated_at": now}

    def get(self, account_id: str) -> tuple[bytes, dict[str, Any]] | None:
        with self.connection() as con:
            row = con.execute("SELECT revision,payload,sha256,size_bytes,updated_at FROM sync_vault WHERE account_id=?", (account_id,)).fetchone()
        if row is None:
            return None
        payload = bytes(row["payload"])
        if hashlib.sha256(payload).hexdigest() != row["sha256"]:
            raise SyncVaultError("فشل التحقق من سلامة ملف المزامنة المخزّن")
        self.validate_payload(payload)
        metadata = {"exists": True, "revision": row["revision"], "sha256": row["sha256"],
                    "size_bytes": row["size_bytes"], "updated_at": row["updated_at"]}
        return payload, metadata


class _Connection:
    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def __enter__(self):
        return self.con

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.con.commit()
            else:
                self.con.rollback()
        finally:
            self.con.close()
