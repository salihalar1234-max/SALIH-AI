from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
import uuid
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import shutil

from .config import settings
from .tenancy import get_current_account_id


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @property
    def active_path(self) -> Path:
        account_id = get_current_account_id()
        if account_id:
            return settings.user_data_path / account_id / "salih_ai.db"
        return self.path

    def prepare_tenant(self, account_id: str, migrate_legacy: bool = False) -> Path:
        """Create an isolated SQLite profile; first account may inherit previous single-user data."""
        if not account_id or any(ch not in "0123456789abcdef-" for ch in account_id.lower()):
            raise ValueError("معرّف الحساب غير صالح")
        from .tenancy import set_current_account_id, reset_current_account_id
        context_token = set_current_account_id(None)
        try:
            target_dir = settings.user_data_path / account_id
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / "salih_ai.db"
            if not target.exists():
                if migrate_legacy and self.path.exists():
                    source = sqlite3.connect(self.path, timeout=20)
                    destination = sqlite3.connect(target, timeout=20)
                    try:
                        source.backup(destination)
                    finally:
                        destination.close()
                        source.close()
                else:
                    Database(target)
            # Apply additive schema updates to either a fresh or copied database.
            Database(target)
            tenant_workspace = target_dir / "workspaces"
            if not tenant_workspace.exists():
                if migrate_legacy and settings.workspace_path.exists():
                    shutil.copytree(settings.workspace_path, tenant_workspace, dirs_exist_ok=True,
                                    ignore=shutil.ignore_patterns("users"))
                else:
                    tenant_workspace.mkdir(parents=True, exist_ok=True)
            return target
        finally:
            reset_current_account_id(context_token)

    def connect(self) -> sqlite3.Connection:
        active_path = self.active_path
        active_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(active_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 20000")
        return con

    @contextmanager
    def connection(self):
        """Commit successful transactions and always close the SQLite handle."""
        con = self.connect()
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self) -> None:
        with self.connection() as con:
            con.execute("PRAGMA journal_mode = WAL")
            con.execute("PRAGMA synchronous = NORMAL")
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
                    content TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'general',
                    model TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                    ON messages(conversation_id, created_at);
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    template TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL CHECK(scope IN ('global','project')),
                    scope_id TEXT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(scope, scope_id, updated_at);
                CREATE TABLE IF NOT EXISTS agent_runs (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
                    manager_model TEXT NOT NULL,
                    selected_agents_json TEXT NOT NULL,
                    outputs_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS local_owner (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    session_secret TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_runs_created ON agent_runs(created_at DESC);
                """
            )
            message_columns = {row[1] for row in con.execute("PRAGMA table_info(messages)").fetchall()}
            if "sources_json" not in message_columns:
                con.execute("ALTER TABLE messages ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'")
            if "attachments_json" not in message_columns:
                con.execute("ALTER TABLE messages ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]'")

    def owner_exists(self) -> bool:
        with self.connection() as con:
            row = con.execute("SELECT 1 FROM local_owner WHERE id=1").fetchone()
        return row is not None

    def create_local_owner(self, password_salt: str, password_hash: str) -> None:
        with self.connection() as con:
            con.execute(
                "INSERT INTO local_owner(id,password_salt,password_hash,session_secret,created_at) VALUES(1,?,?,?,?)",
                (password_salt, password_hash, secrets.token_urlsafe(48), utc_now()),
            )

    def get_local_owner(self) -> dict[str, Any] | None:
        with self.connection() as con:
            row = con.execute("SELECT password_salt,password_hash,session_secret,created_at FROM local_owner WHERE id=1").fetchone()
        return dict(row) if row else None

    def update_local_owner_password(self, password_salt: str, password_hash: str) -> bool:
        with self.connection() as con:
            cursor = con.execute(
                "UPDATE local_owner SET password_salt=?,password_hash=?,session_secret=? WHERE id=1",
                (password_salt, password_hash, secrets.token_urlsafe(48)),
            )
        return cursor.rowcount == 1

    def create_conversation(self, title: str = "محادثة جديدة") -> dict[str, Any]:
        now = utc_now()
        item = {"id": str(uuid.uuid4()), "title": title[:80], "created_at": now, "updated_at": now}
        with self.connection() as con:
            con.execute(
                "INSERT INTO conversations(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                (item["id"], item["title"], now, now),
            )
        return item

    def list_conversations(self) -> list[dict[str, Any]]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT c.id,c.title,c.created_at,c.updated_at,"
                "(SELECT content FROM messages m WHERE m.conversation_id=c.id ORDER BY m.created_at DESC LIMIT 1) AS preview "
                "FROM conversations c ORDER BY c.updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.connection() as con:
            row = con.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        return dict(row) if row else None

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        mode: str,
        model: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if role not in {"user", "assistant"}:
            raise ValueError("Invalid message role")
        now = utc_now()
        safe_sources = sources or []
        safe_attachments = attachments or []
        item = {"id": str(uuid.uuid4()), "conversation_id": conversation_id, "role": role,
                "content": content, "mode": mode, "model": model, "sources": safe_sources,
                "attachments": safe_attachments, "created_at": now}
        with self.connection() as con:
            con.execute(
                "INSERT INTO messages(id,conversation_id,role,content,mode,model,created_at,sources_json,attachments_json) VALUES(?,?,?,?,?,?,?,?,?)",
                (item["id"], conversation_id, role, content, mode, model, now,
                 json.dumps(safe_sources, ensure_ascii=False), json.dumps(safe_attachments, ensure_ascii=False)),
            )
            con.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
            if role == "user":
                row = con.execute("SELECT title FROM conversations WHERE id=?", (conversation_id,)).fetchone()
                if row and row["title"] == "محادثة جديدة":
                    title = content.strip().replace("\n", " ")[:55] or "محادثة جديدة"
                    con.execute("UPDATE conversations SET title=? WHERE id=?", (title, conversation_id))
        return item

    def list_messages(self, conversation_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT id,conversation_id,role,content,mode,model,created_at,sources_json,attachments_json FROM messages "
                "WHERE conversation_id=? ORDER BY created_at ASC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["sources"] = json.loads(item.pop("sources_json") or "[]")
            except (TypeError, ValueError):
                item["sources"] = []
            try:
                item["attachments"] = json.loads(item.pop("attachments_json") or "[]")
            except (TypeError, ValueError):
                item["attachments"] = []
            result.append(item)
        return result

    def recent_messages_for_model(self, conversation_id: str, limit: int = 16) -> list[dict[str, str]]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT role,content FROM messages WHERE conversation_id=? ORDER BY created_at DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]

    def create_project(self, name: str, template: str) -> dict[str, Any]:
        item = {"id": str(uuid.uuid4()), "name": name[:80], "template": template, "created_at": utc_now()}
        with self.connection() as con:
            con.execute("INSERT INTO projects(id,name,template,created_at) VALUES(?,?,?,?)",
                        (item["id"], item["name"], item["template"], item["created_at"]))
        return item

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connection() as con:
            rows = con.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.connection() as con:
            row = con.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        return dict(row) if row else None


    def create_memory(
        self, title: str, content: str, scope: str = "global", scope_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        if scope not in {"global", "project"}:
            raise ValueError("Invalid memory scope")
        if scope == "project" and not scope_id:
            raise ValueError("Project memory requires scope_id")
        if scope == "global":
            scope_id = None
        now = utc_now()
        clean_title = str(title).strip()
        clean_content = str(content).strip()
        if not clean_title or not clean_content:
            raise ValueError("Memory title and content cannot be empty")
        item = {
            "id": str(uuid.uuid4()), "scope": scope, "scope_id": scope_id,
            "title": clean_title[:80], "content": clean_content[:2000],
            "tags": [str(tag).strip()[:32] for tag in (tags or []) if str(tag).strip()][:8],
            "created_at": now, "updated_at": now,
        }
        with self.connection() as con:
            con.execute(
                "INSERT INTO memories(id,scope,scope_id,title,content,tags_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (item["id"], item["scope"], item["scope_id"], item["title"], item["content"],
                 json.dumps(item["tags"], ensure_ascii=False), now, now),
            )
        return item

    def list_memories(self, scope: str | None = None, scope_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope:
            clauses.append("scope=?")
            params.append(scope)
        if scope_id is not None:
            clauses.append("scope_id=?")
            params.append(scope_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.connection() as con:
            rows = con.execute(
                "SELECT * FROM memories" + where + " ORDER BY updated_at DESC LIMIT ?",
                (*params, max(1, min(int(limit), 200))),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["tags"] = json.loads(item.pop("tags_json") or "[]")
            except (TypeError, ValueError):
                item["tags"] = []
            result.append(item)
        return result

    @staticmethod
    def _memory_terms(value: str) -> set[str]:
        import re
        stop_words = {
            "من", "في", "على", "الى", "إلى", "عن", "مع", "هذا", "هذه", "ذلك", "تلك",
            "كيف", "ما", "ماذا", "هل", "هو", "هي", "انا", "أنا", "نحن", "انت", "أنت",
            "the", "and", "for", "with", "from", "that", "this", "are", "you", "your",
            "what", "how", "can", "please", "into", "about", "use", "using",
        }
        terms = re.findall(r"[\w\u0600-\u06ff]{2,}", str(value or "").casefold())
        return {term for term in terms if term not in stop_words and not term.isdigit()}

    def memory_context(
        self, project_id: str | None = None, limit: int = 20, query: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return account-local memories, optionally ranked by lexical relevance to a task.

        This is deliberately lightweight (no embedding model or network call), so it remains
        usable with Ollama on lower-memory devices. Recency breaks ties; project memories get
        a small preference when a project is active.
        """
        with self.connection() as con:
            if project_id:
                rows = con.execute(
                    "SELECT * FROM memories WHERE scope='global' OR (scope='project' AND scope_id=?) "
                    "ORDER BY updated_at DESC LIMIT 200", (project_id,),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM memories WHERE scope='global' ORDER BY updated_at DESC LIMIT 200"
                ).fetchall()
        items = []
        query_terms = self._memory_terms(query or "")
        for row in rows:
            item = dict(row)
            try:
                item["tags"] = json.loads(item.pop("tags_json") or "[]")
            except (TypeError, ValueError):
                item["tags"] = []
            if query_terms:
                title_terms = self._memory_terms(item.get("title", ""))
                content_terms = self._memory_terms(item.get("content", ""))
                tag_terms = set().union(*(self._memory_terms(tag) for tag in item["tags"])) if item["tags"] else set()
                overlap_title = len(query_terms & title_terms)
                overlap_content = len(query_terms & content_terms)
                overlap_tags = len(query_terms & tag_terms)
                score = (overlap_title * 3) + overlap_tags * 2 + overlap_content
                # Keep useful recent context when no exact lexical match exists, but rank it below matches.
                item["relevance_score"] = score
                item["_rank"] = (score, item.get("scope") == "project", item.get("updated_at", ""))
            items.append(item)
        if query_terms:
            items.sort(key=lambda item: item.get("_rank", (0, False, "")), reverse=True)
            for item in items:
                item.pop("_rank", None)
        return items[:max(1, min(int(limit), 40))]

    def delete_memory(self, memory_id: str) -> bool:
        with self.connection() as con:
            cursor = con.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            return cursor.rowcount > 0

    def create_agent_run(
        self, task: str, project_id: str | None, manager_model: str, selected_agents: list[str],
        outputs: list[dict[str, Any]], summary: str, status: str,
    ) -> dict[str, Any]:
        item = {
            "id": str(uuid.uuid4()), "task": task, "project_id": project_id,
            "manager_model": manager_model, "selected_agents": selected_agents,
            "outputs": outputs, "summary": summary, "status": status, "created_at": utc_now(),
        }
        with self.connection() as con:
            con.execute(
                "INSERT INTO agent_runs(id,task,project_id,manager_model,selected_agents_json,outputs_json,summary,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (item["id"], task, project_id, manager_model,
                 json.dumps(selected_agents, ensure_ascii=False), json.dumps(outputs, ensure_ascii=False),
                 summary, status, item["created_at"]),
            )
        return item

    def list_agent_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT id,task,project_id,manager_model,selected_agents_json,status,created_at "
                "FROM agent_runs ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 100)),),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["selected_agents"] = json.loads(item.pop("selected_agents_json") or "[]")
            except (TypeError, ValueError):
                item["selected_agents"] = []
            items.append(item)
        return items

    def get_agent_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as con:
            row = con.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        for source, target in (("selected_agents_json", "selected_agents"), ("outputs_json", "outputs")):
            try:
                item[target] = json.loads(item.pop(source) or "[]")
            except (TypeError, ValueError):
                item[target] = []
        return item
