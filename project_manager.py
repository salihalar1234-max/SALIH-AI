from __future__ import annotations

import ast
import base64
import difflib
import hashlib
import json
import os
import re
import stat
import uuid
import tempfile
import zipfile
import threading
from functools import wraps
from pathlib import Path, PurePosixPath
from io import BytesIO
from datetime import datetime, timezone
from typing import Iterable

from .config import settings
from .tenancy import get_current_account_id
from .game_studio import GODOT_2D_FILES, GODOT_3D_FILES, validate_game_workspace
from .project_validation import (
    validate_project_snapshot, MAX_VALIDATION_FILES, MAX_VALIDATION_FILE_CHARS, MAX_VALIDATION_TOTAL_CHARS,
)


_PROJECT_WRITE_LOCK = threading.RLock()


def _serialized_project_write(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _PROJECT_WRITE_LOCK:
            return function(*args, **kwargs)
    return wrapped


GAME_FILES = {
    "index.html": """<!doctype html>
<html lang=\"ar\" dir=\"rtl\">
<head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>لعبتي الأولى</title><link rel=\"stylesheet\" href=\"style.css\"></head>
<body><main class=\"shell\"><header><h1>لعبتي الأولى</h1><p>اجمع النجوم وتجنب العوائق</p></header><canvas id=\"game\" width=\"800\" height=\"450\" aria-label=\"مساحة اللعب\"></canvas><div class=\"controls\"><button id=\"left\" aria-label=\"يسار\">◀</button><button id=\"jump\">اقفز</button><button id=\"right\" aria-label=\"يمين\">▶</button><button id=\"restart\">إعادة اللعب</button></div><p id=\"status\">النقاط: 0</p></main><script src=\"game.js\"></script></body></html>
""",
    "style.css": """*{box-sizing:border-box}body{margin:0;min-height:100vh;background:#0c1020;color:#edf2ff;font-family:system-ui,sans-serif;display:grid;place-items:center;padding:18px}.shell{width:min(960px,100%);text-align:center}header p{color:#aeb8d2}canvas{width:100%;height:auto;background:linear-gradient(#17264a,#10182e);border:1px solid #45547c;border-radius:16px;touch-action:none}.controls{display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin:16px}.controls button{padding:12px 20px;border:0;border-radius:12px;background:#6e69f5;color:white;font-weight:700;font-size:16px}#status{font-weight:700}
""",
    "game.js": """const canvas=document.getElementById('game');const ctx=canvas.getContext('2d');const statusEl=document.getElementById('status');
const player={x:90,y:350,w:34,h:42,vx:0,vy:0,onGround:true};let keys={};let stars=[];let score=0;let over=false;let frame=0;
function reset(){player.x=90;player.y=350;player.vx=0;player.vy=0;score=0;over=false;frame=0;stars=[];for(let i=0;i<8;i++)stars.push({x:240+i*78,y:300-(i%3)*55,r:10,taken:false});}
function press(k,v){keys[k]=v;}window.addEventListener('keydown',e=>{keys[e.key.toLowerCase()]=true;if(['ArrowLeft','ArrowRight',' '].includes(e.key))e.preventDefault();});window.addEventListener('keyup',e=>keys[e.key.toLowerCase()]=false);
document.getElementById('left').onpointerdown=()=>press('left',true);document.getElementById('left').onpointerup=()=>press('left',false);document.getElementById('right').onpointerdown=()=>press('right',true);document.getElementById('right').onpointerup=()=>press('right',false);document.getElementById('jump').onclick=()=>{if(player.onGround&&!over){player.vy=-13;player.onGround=false;}};document.getElementById('restart').onclick=reset;
function draw(){ctx.clearRect(0,0,canvas.width,canvas.height);ctx.fillStyle='#31446d';ctx.fillRect(0,400,800,50);ctx.fillStyle='#f3bd52';for(const s of stars){if(!s.taken){ctx.beginPath();ctx.arc(s.x,s.y,s.r,0,Math.PI*2);ctx.fill();}}ctx.fillStyle=over?'#f07878':'#80e0c1';ctx.fillRect(player.x,player.y,player.w,player.h);ctx.fillStyle='#fff';ctx.fillRect(player.x+8,player.y+10,5,5);ctx.fillRect(player.x+22,player.y+10,5,5);}
function update(){if(!over){player.vx=(keys.arrowleft||keys.a||keys.left?-4:0)+(keys.arrowright||keys.d||keys.right?4:0);if((keys[' ']||keys.w||keys.arrowup)&&player.onGround){player.vy=-13;player.onGround=false;}player.x=Math.max(0,Math.min(766,player.x+player.vx));player.vy+=0.6;player.y+=player.vy;if(player.y+player.h>=400){player.y=400-player.h;player.vy=0;player.onGround=true;}for(const s of stars){if(!s.taken&&Math.hypot(player.x+player.w/2-s.x,player.y+player.h/2-s.y)<25){s.taken=true;score+=10;}}if(stars.every(s=>s.taken))over=true;frame++;}statusEl.textContent=over?`أحسنت! مجموع النقاط: ${score}`:`النقاط: ${score} — الأسهم أو A/D للحركة، Space للقفز`;draw();requestAnimationFrame(update);}reset();update();
""",
    "README.md": """# لعبتي الأولى\n\nلعبة متصفح بسيطة تعمل دون مكتبات خارجية. افتح `index.html` في متصفح حديث.\n\n- الحركة: الأسهم أو A/D\n- القفز: Space أو W أو زر اقفز\n- الهدف: اجمع كل النجوم\n""",
}

PYTHON_FILES = {
    "main.py": """def main() -> None:\n    print('مشروعي الأول مع SALIH AI')\n\n\nif __name__ == '__main__':\n    main()\n""",
    "README.md": """# مشروع Python\n\nشغّل المشروع بالأمر: `python main.py`\n""",
}


def active_workspace_path() -> Path:
    account_id = get_current_account_id()
    if account_id:
        path = settings.user_data_path / account_id / "workspaces"
        path.mkdir(parents=True, exist_ok=True)
        return path
    return settings.workspace_path


def project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", project_id):
        raise ValueError("معرّف المشروع غير صالح")
    return active_workspace_path() / project_id


def create_project_files(project_id: str, template: str) -> list[str]:
    base = project_dir(project_id)
    base.mkdir(parents=True, exist_ok=False)
    templates = {"web-game": GAME_FILES, "python": PYTHON_FILES, "godot-2d": GODOT_2D_FILES, "godot-3d": GODOT_3D_FILES}
    if template not in templates:
        raise ValueError("قالب المشروع غير مدعوم")
    files = templates[template]
    for relative, content in files.items():
        target = safe_target(base, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return sorted(files.keys())


def safe_target(base: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative.strip() or "\\" in relative or "\x00" in relative:
        raise ValueError("مسار الملف غير مسموح")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or any(part in {"..", ".", ""} for part in rel.parts):
        raise ValueError("مسار الملف غير مسموح")
    root = base.resolve()
    if base.is_symlink():
        raise ValueError("مجلد المشروع لا يمكن أن يكون رابطاً رمزياً")
    current = base
    for part in rel.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError("المسار يمر عبر رابط رمزي غير مسموح")
    target = base.joinpath(*rel.parts)
    if target.is_symlink():
        raise ValueError("لا يمكن استخدام رابط رمزي كملف مشروع")
    resolved = target.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("مسار الملف خارج مجلد المشروع")
    return target


def _static_validate_generated_file(relative: str, content: str) -> str:
    suffix = Path(relative).suffix.lower()
    if suffix == ".py":
        try:
            ast.parse(content, filename=relative)
        except SyntaxError as exc:
            raise ValueError(f"فشل فحص صياغة Python في {relative}، السطر {exc.lineno}: {exc.msg}") from exc
        return "تم تحليل صياغة Python بنجاح"
    if suffix == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"ملف JSON غير صالح {relative}: {exc.msg}") from exc
        return "ملف JSON صالح"
    return "تم فحص المسار والحجم؛ لم يُشغّل الملف"



def _agent_history_dir(base: Path, project_id: str) -> Path:
    """Store undo records beside, never inside, the exported project."""
    root = base.parent / ".salih_ai_history"
    if root.is_symlink():
        raise ValueError("مجلد سجل التعديلات غير آمن")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = root / project_id
    if folder.is_symlink():
        raise ValueError("مسار سجل المشروع غير آمن")
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def _write_undo_record(path: Path, record: dict) -> None:
    fd, name = tempfile.mkstemp(prefix=".undo-", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        Path(name).unlink(missing_ok=True)
        raise


def _agent_diff(relative: str, old: str, new: str, existed: bool) -> dict:
    diff = "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f"before/{relative}" if existed else "/dev/null",
        tofile=f"after/{relative}", n=2,
    ))
    lines = diff.splitlines()
    return {
        "path": relative,
        "action": "updated" if existed else "created",
        "added_lines": sum(1 for x in lines if x.startswith("+") and not x.startswith("+++")),
        "removed_lines": sum(1 for x in lines if x.startswith("-") and not x.startswith("---")),
        "diff_preview": diff[:4000],
        "diff_truncated": len(diff) > 4000,
    }


@_serialized_project_write
def rollback_generated_files(project_id: str, transaction_id: str) -> dict:
    """Undo an agent batch only if no output file changed since that batch."""
    if not isinstance(transaction_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", transaction_id):
        raise ValueError("معرّف التراجع غير صالح")
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    folder = _agent_history_dir(base, project_id)
    record_path = folder / f"{transaction_id}.json"
    if record_path.is_symlink() or not record_path.is_file():
        raise FileNotFoundError("سجل التراجع غير موجود أو انتهت صلاحيته")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("تعذر قراءة سجل التراجع") from exc
    if (not isinstance(record, dict) or record.get("format") != "SALIH-AI-AGENT-UNDO-v1"
            or record.get("project_id") != project_id or record.get("transaction_id") != transaction_id
            or not isinstance(record.get("files"), list) or not 1 <= len(record["files"]) <= 15):
        raise ValueError("سجل التراجع غير صالح")

    actions, current_state, seen = [], {}, set()
    for item in record["files"]:
        if not isinstance(item, dict):
            raise ValueError("سجل التراجع يحتوي عنصراً غير صالح")
        relative = item.get("path")
        target = safe_target(base, relative)
        if relative in seen:
            raise ValueError("سجل التراجع يحتوي مساراً مكرراً")
        seen.add(relative)
        if target.exists() and (target.is_dir() or target.is_symlink()):
            raise ValueError(f"لا يمكن التراجع عن مسار تغير نوعه: {relative}")
        current = target.read_bytes() if target.exists() else None
        current_state[target] = current
        if current is None or hashlib.sha256(current).hexdigest() != item.get("new_sha256"):
            raise ValueError(f"توقف التراجع لأن الملف تغير بعد تنفيذ الوكيل: {relative}")
        existed = item.get("existed")
        if not isinstance(existed, bool):
            raise ValueError("بيانات سجل التراجع غير صالحة")
        old = base64.b64decode(item.get("old_content_b64", ""), validate=True) if existed else b""
        if existed and hashlib.sha256(old).hexdigest() != item.get("old_sha256"):
            raise ValueError(f"فشل التحقق من سلامة النسخة السابقة: {relative}")
        mode = item.get("old_mode", 0o600)
        if not isinstance(mode, int) or mode < 0 or mode > 0o777:
            raise ValueError("صلاحيات النسخة السابقة غير صالحة")
        actions.append((relative, target, existed, old, mode))

    restored = []
    try:
        with tempfile.TemporaryDirectory(prefix="salih-agent-undo-", dir=base.parent) as tmp:
            stage = Path(tmp)
            for i, (_, target, existed, old, mode) in enumerate(actions):
                if existed:
                    staged = stage / f"{i}.tmp"
                    staged.write_bytes(old)
                    staged.chmod(mode)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if safe_target(base, target.relative_to(base).as_posix()) != target:
                        raise ValueError("تغير مسار الملف أثناء التراجع")
                    os.replace(staged, target)
                else:
                    target.unlink(missing_ok=True)
                restored.append(target)
    except Exception:
        for target in reversed(restored):
            current = current_state[target]
            if current is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(current)
        raise
    record_path.unlink(missing_ok=True)
    return {"project_id": project_id, "transaction_id": transaction_id,
            "restored_files": [x[0] for x in actions], "rolled_back": True}

@_serialized_project_write
def apply_generated_files(project_id: str, files: list[dict[str, str]], overwrite_existing: bool = False) -> dict:
    """Atomically stage a bounded set of text files; never executes generated code."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not files or len(files) > 15:
        raise ValueError("عدد الملفات خارج الحدود المسموحة")

    normalized: list[tuple[str, str, Path, str]] = []
    seen: set[str] = set()
    total = 0
    for item in files:
        relative = item.get("path")
        content = item.get("content")
        if not isinstance(relative, str) or not isinstance(content, str):
            raise ValueError("بيانات أحد الملفات غير صالحة")
        target = safe_target(base, relative)
        canonical = PurePosixPath(relative).as_posix()
        if canonical in seen:
            raise ValueError(f"مسار مكرر: {canonical}")
        seen.add(canonical)
        if len(content) > 120_000:
            raise ValueError(f"الملف أكبر من الحد المسموح: {canonical}")
        total += len(content)
        check = _static_validate_generated_file(canonical, content)
        normalized.append((canonical, content, target, check))
    if total > 600_000:
        raise ValueError("إجمالي حجم الملفات أكبر من الحد المسموح")

    conflicts = [relative for relative, _, target, _ in normalized if target.exists()]
    if conflicts and not overwrite_existing:
        raise FileExistsError("توجد ملفات بهذا الاسم. فعّل خيار استبدال الملفات بعد مراجعة الخطة: " + ", ".join(conflicts))
    for _, _, target, _ in normalized:
        if target.exists() and (target.is_dir() or target.is_symlink()):
            raise ValueError(f"لا يمكن استبدال مسار غير ملف: {target.name}")

    originals: dict[Path, bytes] = {target: target.read_bytes() for _, _, target, _ in normalized if target.exists()}
    transaction_id = str(uuid.uuid4())
    history_dir = _agent_history_dir(base, project_id)
    history_path = history_dir / f"{transaction_id}.json"
    record_files, changes = [], []
    for relative, content, target, _ in normalized:
        existed = target in originals
        old_bytes = originals.get(target, b"")
        try:
            old_text = old_bytes.decode("utf-8") if existed else ""
        except UnicodeDecodeError as exc:
            raise ValueError(f"لا يمكن استبدال ملف غير نصي بأمان: {relative}") from exc
        record_files.append({
            "path": relative, "existed": existed,
            "old_content_b64": base64.b64encode(old_bytes).decode("ascii") if existed else "",
            "old_sha256": hashlib.sha256(old_bytes).hexdigest() if existed else None,
            "old_mode": stat.S_IMODE(target.stat().st_mode) if existed else 0o600,
            "new_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        })
        changes.append(_agent_diff(relative, old_text, content, existed))
    _write_undo_record(history_path, {
        "format": "SALIH-AI-AGENT-UNDO-v1", "project_id": project_id,
        "transaction_id": transaction_id, "created_at": datetime.now(timezone.utc).isoformat(),
        "files": record_files,
    })
    committed: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="salih-agent-stage-", dir=base.parent) as staging_dir:
        stage = Path(staging_dir)
        staged: list[tuple[Path, Path]] = []
        for index, (relative, content, target, _) in enumerate(normalized):
            staged_file = stage / f"{index}.tmp"
            staged_file.write_text(content, encoding="utf-8", newline="")
            staged.append((staged_file, target))
        try:
            for staged_file, target in staged:
                target.parent.mkdir(parents=True, exist_ok=True)
                # Re-check after creating parents to guard against symlink changes.
                checked = safe_target(base, target.relative_to(base).as_posix())
                if checked != target:
                    raise ValueError("تغير مسار الملف أثناء الحفظ")
                os.replace(staged_file, target)
                committed.append(target)
        except Exception:
            for target in reversed(committed):
                if target in originals:
                    target.write_bytes(originals[target])
                else:
                    target.unlink(missing_ok=True)
            history_path.unlink(missing_ok=True)
            raise

    records = sorted(history_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
    for stale in records[10:]:
        stale.unlink(missing_ok=True)

    return {
        "files": [relative for relative, _, _, _ in normalized],
        "static_checks": [
            {"path": relative, "result": check}
            for relative, _, _, check in normalized
        ],
        "changes": changes,
        "transaction_id": transaction_id,
        "rollback_available": True,
        "executed": False,
    }


def validate_game_project(project_id: str, template: str) -> dict:
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    return validate_game_workspace(base, template)


def validate_project(project_id: str) -> dict:
    """Run bounded static checks over the current project snapshot; never execute it."""
    base = project_dir(project_id).resolve()
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    project_files = list_project_files(project_id)
    snapshot: list[dict[str, object]] = []
    total_bytes = 0
    for index, item in enumerate(project_files):
        relative = item["path"]
        if index >= MAX_VALIDATION_FILES:
            snapshot.append({"path": relative, "content": None})
            continue
        target = safe_target(base, relative)
        size = target.stat().st_size
        if size > MAX_VALIDATION_FILE_CHARS or total_bytes + size > MAX_VALIDATION_TOTAL_CHARS:
            snapshot.append({"path": relative, "content": None})
            continue
        try:
            content = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            snapshot.append({"path": relative, "content": None})
            continue
        total_bytes += len(content.encode("utf-8"))
        snapshot.append({"path": relative, "content": content})
    return validate_project_snapshot(snapshot)


def agent_project_context(template: str) -> str:
    if template == "godot-2d":
        return (
            "\n\nسياق محرك المشروع: هذا مشروع Godot 4 ثنائي الأبعاد. "
            "استخدم GDScript ومشاهد .tscn بصيغة format=3 ومسارات res:// صحيحة. "
            "استخدم CharacterBody2D للحركة، وحدث project.godot والمشهد الرئيسي عند الحاجة. "
            "لا تفترض وجود أصول فنية أو إضافات خارجية غير موجودة؛ استخدم أشكالاً بدائية عند الحاجة. "
            "أنشئ ملفات متوافقة مع القالب الموجود، ولا تدّع تشغيل المشروع أو تصديره."
        )
    if template == "godot-3d":
        return (
            "\n\nسياق محرك المشروع: هذا مشروع Godot 4 ثلاثي الأبعاد. "
            "استخدم GDScript ومشاهد .tscn بصيغة format=3 ومسارات res:// صحيحة. "
            "استخدم CharacterBody3D للحركة وMeshInstance3D وCollisionShape3D للمجسمات والتصادم. "
            "لا تفترض وجود أصول فنية أو إضافات خارجية غير موجودة؛ استخدم مجسمات بدائية. "
            "أنشئ ملفات متوافقة مع القالب الموجود، ولا تدّع تشغيل المشروع أو تصديره."
        )
    if template == "web-game":
        return (
            "\n\nسياق محرك المشروع: لعبة متصفح HTML5 ثنائية الأبعاد. "
            "حافظ على التوافق مع Canvas وJavaScript وCSS، ودعم اللمس ولوحة المفاتيح، "
            "ولا تضف اعتماديات خارجية إلا إذا طلب المستخدم ذلك صراحة."
        )
    return ""


def list_project_files(project_id: str) -> list[dict[str, str]]:
    base = project_dir(project_id).resolve()
    if not base.exists():
        raise FileNotFoundError("المشروع غير موجود")
    items = []
    for path in base.rglob("*"):
        if path.is_file() and not path.is_symlink():
            items.append({"path": path.relative_to(base).as_posix(), "size": str(path.stat().st_size)})
    return sorted(items, key=lambda item: item["path"])


def list_project_folders(project_id: str) -> list[str]:
    """List project directories without following symlinks."""
    base = project_dir(project_id).resolve()
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    folders = []
    for path in base.rglob("*"):
        if path.is_symlink():
            continue
        if path.is_dir():
            folders.append(path.relative_to(base).as_posix())
    return sorted(folders)


@_serialized_project_write
def create_project_folder(project_id: str, relative: str) -> None:
    """Create a project folder (including missing parents) without following symlinks."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not isinstance(relative, str) or len(relative) > 240:
        raise ValueError("مسار المجلد طويل أو غير صالح")
    target = safe_target(base, relative)
    if target.exists() or target.is_symlink():
        raise FileExistsError("يوجد ملف أو مجلد بهذا المسار بالفعل")
    target.mkdir(parents=True, exist_ok=False)


@_serialized_project_write
def delete_project_folder(project_id: str, relative: str) -> None:
    """Delete an empty project folder only; never recursively remove user data."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    target = safe_target(base, relative)
    if target.is_symlink() or not target.exists() or not target.is_dir():
        raise FileNotFoundError("المجلد غير موجود")
    try:
        target.rmdir()
    except OSError as exc:
        raise ValueError("لا يمكن حذف مجلد يحتوي على ملفات أو مجلدات؛ أفرغه أولاً") from exc


def read_project_file(project_id: str, relative: str) -> str:
    base = project_dir(project_id)
    target = safe_target(base, relative)
    if target.is_symlink() or not target.is_file():
        raise FileNotFoundError("الملف غير موجود")
    return target.read_text(encoding="utf-8")


@_serialized_project_write
def write_project_file(project_id: str, relative: str, content: str) -> None:
    base = project_dir(project_id)
    if not base.exists():
        raise FileNotFoundError("المشروع غير موجود")
    target = safe_target(base, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.is_symlink():
        raise ValueError("لا يمكن الكتابة عبر رابط رمزي")
    target.write_text(content, encoding="utf-8")


@_serialized_project_write
def create_project_file(project_id: str, relative: str, content: str = "") -> None:
    """Create a new UTF-8 project file without overwriting existing content."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not isinstance(content, str) or len(content.encode("utf-8")) > 1_000_000:
        raise ValueError("محتوى الملف يتجاوز الحد المسموح وهو 1 MB")
    if not isinstance(relative, str) or len(relative) > 240:
        raise ValueError("مسار الملف طويل أو غير صالح")
    target = safe_target(base, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="utf-8", newline="") as stream:
            stream.write(content)
    except FileExistsError as exc:
        raise ValueError("يوجد ملف بهذا الاسم بالفعل؛ لن نستبدل محتواه") from exc


@_serialized_project_write
def delete_project_file(project_id: str, relative: str) -> None:
    """Delete one regular project file; never follow symlinks or remove directories."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    target = safe_target(base, relative)
    if target.is_symlink() or not target.exists() or not target.is_file():
        raise FileNotFoundError("الملف غير موجود")
    target.unlink()


@_serialized_project_write
def rename_project_file(project_id: str, source_relative: str, destination_relative: str) -> None:
    """Move/rename one regular file inside a project without overwriting a target."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if (not isinstance(source_relative, str) or not isinstance(destination_relative, str)
            or len(source_relative) > 240 or len(destination_relative) > 240):
        raise ValueError("مسار الملف طويل أو غير صالح")
    source = safe_target(base, source_relative)
    destination = safe_target(base, destination_relative)
    if source == destination:
        raise ValueError("المسار الجديد مطابق للمسار الحالي")
    if source.is_symlink() or not source.exists() or not source.is_file():
        raise FileNotFoundError("الملف الأصلي غير موجود")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("يوجد ملف أو مجلد بالمسار الجديد؛ لن نستبدله")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(source, destination)
    except FileExistsError as exc:
        raise FileExistsError("يوجد ملف بالمسار الجديد؛ لن نستبدله") from exc


def export_project(project_id: str) -> BytesIO:
    base = project_dir(project_id).resolve()
    if not base.exists():
        raise FileNotFoundError("المشروع غير موجود")
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in base.rglob("*"):
            if path.is_file() and not path.is_symlink():
                archive.write(path, path.relative_to(base).as_posix())
    buffer.seek(0)
    return buffer


def preview_agent_repairs(project_id: str, files: list[dict[str, str]]) -> dict:
    """Preview bounded replacements and validate the resulting snapshot without writing."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not files or len(files) > 5:
        raise ValueError("عدد ملفات الإصلاح خارج الحدود المسموحة")
    replacements: dict[str, str] = {}
    changes = []
    expected_hashes = {}
    for item in files:
        relative, content = item.get("path"), item.get("content")
        target = safe_target(base, relative)
        if relative in replacements:
            raise ValueError(f"مسار إصلاح مكرر: {relative}")
        if not target.exists() or not target.is_file() or target.is_symlink():
            raise ValueError(f"ملف الإصلاح لم يعد موجوداً كملف عادي: {relative}")
        if not isinstance(content, str) or len(content) > 120_000:
            raise ValueError(f"محتوى الإصلاح غير صالح: {relative}")
        old_bytes = target.read_bytes()
        try:
            old_text = old_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"لا يمكن إصلاح ملف غير نصي: {relative}") from exc
        _static_validate_generated_file(relative, content)
        replacements[relative] = content
        expected_hashes[relative] = hashlib.sha256(old_bytes).hexdigest()
        changes.append(_agent_diff(relative, old_text, content, True))

    project_files = list_project_files(project_id)
    snapshot = []
    for entry in project_files:
        relative = entry["path"]
        target = safe_target(base, relative)
        if relative in replacements:
            content = replacements[relative]
        else:
            try:
                content = target.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                content = None
        snapshot.append({"path": relative, "content": content})
    validation = validate_project_snapshot(snapshot)
    return {
        "changes": changes,
        "expected_hashes": expected_hashes,
        "validation": validation,
        "can_apply": bool(validation.get("ok")) and not validation.get("truncated"),
        "notice": "معاينة فقط؛ لم يتم حفظ أي ملف. يلزم اعتمادك الصريح لتطبيق الإصلاح.",
    }


@_serialized_project_write
def apply_agent_repairs(project_id: str, files: list[dict[str, str]], expected_hashes: dict[str, str]) -> dict:
    """Apply approved repairs only when every original file still matches its preview hash."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not files or len(files) > 5 or not isinstance(expected_hashes, dict):
        raise ValueError("بيانات اعتماد الإصلاح غير صالحة")
    paths = {item.get("path") for item in files}
    if paths != set(expected_hashes):
        raise ValueError("بصمات الملفات لا تطابق قائمة الإصلاح")
    for relative, expected in expected_hashes.items():
        target = safe_target(base, relative)
        if not target.exists() or not target.is_file() or target.is_symlink():
            raise ValueError(f"تغير الملف منذ المعاينة: {relative}")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("بصمة الملف غير صالحة")
        current_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if current_hash != expected:
            raise ValueError(f"توقف التطبيق لأن الملف تغير بعد المعاينة: {relative}")
    preview = preview_agent_repairs(project_id, files)
    if not preview["can_apply"]:
        raise ValueError("لا يمكن اعتماد الإصلاح لأن الفحص الساكن ما زال يجد أخطاء أو تجاوز حدود الفحص")
    return apply_generated_files(project_id, files, overwrite_existing=True)


def preview_agent_tests(project_id: str, files: list[dict[str, str]]) -> dict:
    """Preview new unittest files and hash source files to detect changes before approval."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not files or len(files) > 5:
        raise ValueError("عدد ملفات الاختبار خارج الحدود المسموحة")
    changes, seen, total = [], set(), 0
    for item in files:
        relative, content = item.get("path"), item.get("content")
        target = safe_target(base, relative)
        if not relative.startswith("tests/test_") or not relative.endswith(".py"):
            raise ValueError("يجب حفظ الاختبارات الجديدة داخل tests/ وباسم test_*.py")
        if relative in seen:
            raise ValueError("مسار اختبار مكرر")
        seen.add(relative)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"ملف الاختبار موجود مسبقاً: {relative}")
        if not isinstance(content, str) or len(content) > 120_000:
            raise ValueError(f"محتوى الاختبار غير صالح: {relative}")
        _static_validate_generated_file(relative, content)
        total += len(content)
        if total > 300_000:
            raise ValueError("حجم ملفات الاختبار أكبر من الحد المسموح")
        changes.append(_agent_diff(relative, "", content, False))
    source_hashes = {}
    for item in list_project_files(project_id):
        relative = item["path"]
        if relative.endswith(".py") and not relative.startswith("tests/"):
            target = safe_target(base, relative)
            source_hashes[relative] = hashlib.sha256(target.read_bytes()).hexdigest()
    snapshot = []
    for item in list_project_files(project_id):
        target = safe_target(base, item["path"])
        try:
            content = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            content = None
        snapshot.append({"path": item["path"], "content": content})
    snapshot.extend({"path": item["path"], "content": item["content"]} for item in files)
    validation = validate_project_snapshot(snapshot)
    return {"changes": changes, "source_hashes": source_hashes, "validation": validation,
            "can_apply": not validation.get("truncated") and not validation.get("errors"),
            "notice": "معاينة فقط؛ لم يتم حفظ أو تشغيل الاختبارات. يلزم اعتمادك الصريح.",
            "test_count": len(files)}


@_serialized_project_write
def apply_agent_tests(project_id: str, files: list[dict[str, str]], source_hashes: dict[str, str]) -> dict:
    """Apply new test files only if source files are unchanged and targets remain absent."""
    base = project_dir(project_id)
    if not base.exists() or not base.is_dir():
        raise FileNotFoundError("المشروع غير موجود")
    if not isinstance(source_hashes, dict) or len(source_hashes) > 250:
        raise ValueError("بصمات ملفات المصدر غير صالحة")
    current_source_paths = {
        item["path"] for item in list_project_files(project_id)
        if item["path"].endswith(".py") and not item["path"].startswith("tests/")
    }
    if set(source_hashes) != current_source_paths:
        raise ValueError("تغيرت قائمة ملفات Python منذ المعاينة؛ أنشئ معاينة جديدة")
    for relative, expected in source_hashes.items():
        if not relative.endswith(".py") or relative.startswith("tests/"):
            raise ValueError("مسار مصدر غير صالح")
        target = safe_target(base, relative)
        if not target.is_file() or target.is_symlink() or not re.fullmatch(r"[0-9a-f]{64}", str(expected)):
            raise ValueError(f"تغير ملف المصدر منذ المعاينة: {relative}")
        if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise ValueError(f"توقف الاعتماد لأن ملف المصدر تغير بعد المعاينة: {relative}")
    for item in files:
        relative = item.get("path")
        target = safe_target(base, relative)
        if not relative.startswith("tests/test_") or not relative.endswith(".py") or target.exists() or target.is_symlink():
            raise FileExistsError(f"ملف الاختبار تغير أو أصبح موجوداً منذ المعاينة: {relative}")
        _static_validate_generated_file(relative, item.get("content", ""))
    return apply_generated_files(project_id, files, overwrite_existing=False)
