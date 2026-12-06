from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes


MAGIC = b"SAIBAK01"
FORMAT_VERSION = 1
SALT_BYTES = 16
NONCE_BYTES = 12
KEY_BYTES = 32
PBKDF2_ITERATIONS = 450_000
MAX_BACKUP_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_WORKSPACE_FILES = 4_000
MAX_SINGLE_FILE_BYTES = 64 * 1024 * 1024
REQUIRED_TABLES = {"conversations", "messages", "projects", "memories", "agent_runs"}


class BackupError(ValueError):
    """Raised for malformed, unsupported, or unauthentic backup files."""


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not isinstance(passphrase, str) or len(passphrase) < 10 or len(passphrase) > 256:
        raise BackupError("كلمة مرور النسخة الاحتياطية يجب أن تكون بين 10 و256 حرفاً")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=salt, iterations=PBKDF2_ITERATIONS)
    return kdf.derive(passphrase.encode("utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _assert_backup_paths(database_path: Path, workspace_path: Path) -> None:
    database_resolved = Path(database_path).resolve()
    workspace_resolved = Path(workspace_path).resolve()
    if database_resolved == workspace_resolved or database_resolved.is_relative_to(workspace_resolved):
        raise BackupError("يجب وضع قاعدة البيانات خارج مجلد مساحة العمل لتجنب تكرارها داخل النسخة")


def _safe_archive_path(name: str) -> str:
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise BackupError("يحتوي ملف النسخة على مسار غير آمن")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BackupError("يحتوي ملف النسخة على مسار غير آمن")
    if path.parts and ":" in path.parts[0]:
        raise BackupError("يحتوي ملف النسخة على مسار غير آمن")
    normalized = path.as_posix()
    if normalized != name:
        raise BackupError("مسار النسخة غير موحّد")
    return normalized


def _workspace_files(root: Path) -> list[tuple[str, Path, int]]:
    root.mkdir(parents=True, exist_ok=True)
    items: list[tuple[str, Path, int]] = []
    total = 0
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        # Never traverse symlinked directories or include symlinked files.
        dirnames[:] = [name for name in dirnames if not (current_path / name).is_symlink()]
        for filename in filenames:
            path = current_path / filename
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            _safe_archive_path(f"workspace/{relative}")
            size = path.stat().st_size
            if size > MAX_SINGLE_FILE_BYTES:
                raise BackupError(f"ملف مساحة العمل أكبر من الحد المسموح: {relative}")
            total += size
            if total > MAX_UNCOMPRESSED_BYTES:
                raise BackupError("حجم مساحة العمل يتجاوز حد النسخ الاحتياطي")
            items.append((relative, path, size))
            if len(items) > MAX_WORKSPACE_FILES:
                raise BackupError("عدد ملفات مساحة العمل يتجاوز الحد المسموح")
    return sorted(items, key=lambda item: item[0])


def create_encrypted_backup(database_path: Path, workspace_path: Path, passphrase: str, app_version: str) -> bytes:
    """Create a consistent SQLite snapshot plus workspace files, encrypted with AES-256-GCM."""
    database_path = Path(database_path)
    workspace_path = Path(workspace_path)
    _assert_backup_paths(database_path, workspace_path)
    if not database_path.is_file():
        raise BackupError("قاعدة البيانات غير موجودة")

    workspace_items = _workspace_files(workspace_path)
    with tempfile.TemporaryDirectory(prefix="salih-backup-") as temporary:
        temp_root = Path(temporary)
        snapshot_db = temp_root / "database.sqlite3"
        source = sqlite3.connect(str(database_path), timeout=20)
        target = sqlite3.connect(str(snapshot_db), timeout=20)
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
            source.close()

        db_bytes = snapshot_db.read_bytes()
        manifest: dict[str, Any] = {
            "format": "SALIH-AI-ENCRYPTED-BACKUP",
            "format_version": FORMAT_VERSION,
            "app_version": str(app_version),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": {"database.sqlite3": {"size": len(db_bytes), "sha256": _sha256(db_bytes)}},
        }
        payload = BytesIO()
        with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("database.sqlite3", db_bytes)
            total = len(db_bytes)
            for relative, source_path, size in workspace_items:
                if size:
                    content = source_path.read_bytes()
                else:
                    content = b""
                archive_name = f"workspace/{relative}"
                archive.writestr(archive_name, content)
                manifest["files"][archive_name] = {"size": len(content), "sha256": _sha256(content)}
                total += len(content)
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise BackupError("الحجم الإجمالي للبيانات يتجاوز حد النسخ الاحتياطي")
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

        raw_payload = payload.getvalue()
        if len(raw_payload) > MAX_BACKUP_BYTES:
            raise BackupError("حجم النسخة المضغوطة يتجاوز الحد المسموح 128 ميغابايت")
        import secrets
        salt = secrets.token_bytes(SALT_BYTES)
        nonce = secrets.token_bytes(NONCE_BYTES)
        key = _derive_key(passphrase, salt)
        encrypted = AESGCM(key).encrypt(nonce, raw_payload, MAGIC)
        result = MAGIC + salt + nonce + encrypted
        if len(result) > MAX_BACKUP_BYTES:
            raise BackupError("حجم ملف النسخة النهائي يتجاوز الحد المسموح")
        return result


def _read_and_validate_archive(payload: bytes, passphrase: str) -> tuple[bytes, dict[str, bytes], dict[str, Any]]:
    minimum = len(MAGIC) + SALT_BYTES + NONCE_BYTES + 16
    if len(payload) < minimum or len(payload) > MAX_BACKUP_BYTES:
        raise BackupError("حجم ملف النسخة الاحتياطية غير صالح")
    if not payload.startswith(MAGIC):
        raise BackupError("هذا الملف ليس نسخة SALIH AI مدعومة")
    offset = len(MAGIC)
    salt = payload[offset:offset + SALT_BYTES]
    offset += SALT_BYTES
    nonce = payload[offset:offset + NONCE_BYTES]
    ciphertext = payload[offset + NONCE_BYTES:]
    key = _derive_key(passphrase, salt)
    try:
        decrypted = AESGCM(key).decrypt(nonce, ciphertext, MAGIC)
    except InvalidTag as exc:
        raise BackupError("كلمة المرور غير صحيحة أو ملف النسخة تالف") from exc

    try:
        archive = zipfile.ZipFile(BytesIO(decrypted), "r")
    except zipfile.BadZipFile as exc:
        raise BackupError("محتوى النسخة الاحتياطية غير صالح") from exc

    with archive:
        infos = archive.infolist()
        names: set[str] = set()
        total = 0
        for info in infos:
            name = _safe_archive_path(info.filename)
            if name in names:
                raise BackupError("ملف النسخة يحتوي أسماء مكررة")
            names.add(name)
            if info.is_dir():
                raise BackupError("لا يُسمح بمدخلات مجلدات داخل النسخة")
            # Reject Unix symlink and other non-regular entries.
            mode = (info.external_attr >> 16) & 0xFFFF
            file_type = mode & 0o170000
            if file_type not in (0, 0o100000):
                raise BackupError("ملف النسخة يحتوي نوع ملف غير مسموح")
            if info.file_size > MAX_SINGLE_FILE_BYTES and name != "database.sqlite3":
                raise BackupError(f"ملف كبير جداً داخل النسخة: {name}")
            total += info.file_size
            if total > MAX_UNCOMPRESSED_BYTES:
                raise BackupError("الحجم المفكوك للنسخة يتجاوز الحد المسموح")
        if "database.sqlite3" not in names or "manifest.json" not in names:
            raise BackupError("النسخة ناقصة: قاعدة البيانات أو manifest مفقود")
        allowed = {"database.sqlite3", "manifest.json"}
        allowed.update(name for name in names if name.startswith("workspace/"))
        if names != allowed:
            raise BackupError("النسخة تحتوي ملفات غير معروفة")
        try:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BackupError("ملف manifest داخل النسخة غير صالح") from exc
        if manifest.get("format") != "SALIH-AI-ENCRYPTED-BACKUP" or manifest.get("format_version") != FORMAT_VERSION:
            raise BackupError("إصدار تنسيق النسخة الاحتياطية غير مدعوم")
        expected_files = manifest.get("files")
        if not isinstance(expected_files, dict) or set(expected_files) != names - {"manifest.json"}:
            raise BackupError("قائمة ملفات النسخة لا تطابق محتوياتها")
        files: dict[str, bytes] = {}
        for name in names - {"manifest.json"}:
            content = archive.read(name)
            expected = expected_files.get(name) or {}
            if expected.get("size") != len(content) or expected.get("sha256") != _sha256(content):
                raise BackupError(f"فشل التحقق من سلامة الملف: {name}")
            files[name] = content
    database_bytes = files.pop("database.sqlite3")
    return database_bytes, files, manifest


def _validate_database_bytes(content: bytes, destination: Path) -> None:
    destination.write_bytes(content)
    con = sqlite3.connect(str(destination), timeout=20)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise BackupError("قاعدة البيانات في النسخة غير سليمة")
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED_TABLES.issubset(tables):
            raise BackupError("قاعدة البيانات لا تبدو قاعدة SALIH AI متوافقة")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    # A clean rollback-journal file is easier to replace atomically.
    destination.with_name(destination.name + "-wal").unlink(missing_ok=True)
    destination.with_name(destination.name + "-shm").unlink(missing_ok=True)


def restore_encrypted_backup(
    payload: bytes,
    passphrase: str,
    database_path: Path,
    workspace_path: Path,
) -> dict[str, Any]:
    """Validate fully, stage files, then replace database and workspace with rollback on failure."""
    database_path = Path(database_path)
    workspace_path = Path(workspace_path)
    _assert_backup_paths(database_path, workspace_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    workspace_path.parent.mkdir(parents=True, exist_ok=True)
    db_bytes, workspace_files, manifest = _read_and_validate_archive(payload, passphrase)

    token = uuid.uuid4().hex
    staged_db = database_path.parent / f".{database_path.name}.stage-{token}"
    staged_workspace = workspace_path.parent / f".{workspace_path.name}.stage-{token}"
    old_db = database_path.parent / f".{database_path.name}.old-{token}"
    old_workspace = workspace_path.parent / f".{workspace_path.name}.old-{token}"
    had_db = database_path.exists()
    had_workspace = workspace_path.exists()
    db_moved = False
    workspace_moved = False
    new_db_installed = False
    new_workspace_installed = False

    try:
        _validate_database_bytes(db_bytes, staged_db)
        staged_workspace.mkdir(parents=True, exist_ok=False)
        for archive_name, content in workspace_files.items():
            relative = archive_name[len("workspace/"):]
            safe_relative = _safe_archive_path(relative)
            target = staged_workspace.joinpath(*PurePosixPath(safe_relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

        # Checkpoint existing WAL data before swapping the database file.
        if had_db:
            current = sqlite3.connect(str(database_path), timeout=20)
            try:
                current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                current.close()
            wal_path = database_path.with_name(database_path.name + "-wal")
            shm_path = database_path.with_name(database_path.name + "-shm")
            wal_path.unlink(missing_ok=True)
            shm_path.unlink(missing_ok=True)
            os.replace(database_path, old_db)
            db_moved = True
        if had_workspace:
            os.replace(workspace_path, old_workspace)
            workspace_moved = True

        os.replace(staged_db, database_path)
        new_db_installed = True
        os.replace(staged_workspace, workspace_path)
        new_workspace_installed = True

    except Exception as exc:
        # Best-effort rollback leaves the pre-restore state in place.
        if new_workspace_installed and workspace_path.exists():
            shutil.rmtree(workspace_path, ignore_errors=True)
        if workspace_moved and old_workspace.exists():
            os.replace(old_workspace, workspace_path)
        if new_db_installed and database_path.exists():
            database_path.unlink(missing_ok=True)
        if db_moved and old_db.exists():
            os.replace(old_db, database_path)
        raise BackupError(f"تعذّر استعادة النسخة؛ تمت محاولة إعادة الحالة السابقة: {exc}") from exc
    finally:
        if staged_db.exists():
            staged_db.unlink(missing_ok=True)
        if staged_workspace.exists():
            shutil.rmtree(staged_workspace, ignore_errors=True)

    if old_db.exists():
        old_db.unlink(missing_ok=True)
    if old_workspace.exists():
        shutil.rmtree(old_workspace, ignore_errors=True)
    return {
        "restored": True,
        "created_at": manifest.get("created_at"),
        "app_version": manifest.get("app_version"),
        "workspace_files": len(workspace_files),
        "database_bytes": len(db_bytes),
        "warning": "تم استبدال قاعدة البيانات ومساحة المشاريع الحالية بمحتويات النسخة الاحتياطية. أعد تحميل الصفحة للتأكد من ظهور البيانات المستعادة.",
    }
