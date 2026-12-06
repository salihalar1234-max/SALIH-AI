from __future__ import annotations

import ast
from collections import Counter
import json
import posixpath
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

MAX_VALIDATION_FILES = 250
MAX_VALIDATION_FILE_CHARS = 500_000
MAX_VALIDATION_TOTAL_CHARS = 5_000_000
CHECKABLE_SUFFIXES = {".py", ".json", ".xml", ".svg", ".html", ".htm", ".js", ".mjs", ".cjs", ".css"}
JS_SUFFIXES = {".js", ".mjs", ".cjs"}


class _HtmlAssets(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.references: list[str] = []
        self.inline_scripts = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        element_id = values.get("id")
        if element_id:
            self.ids.append(element_id)
        for key in ("src", "href", "poster"):
            value = values.get(key)
            if value:
                self.references.append(value.strip())
        if tag.lower() == "script" and not values.get("src"):
            self.inline_scripts += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def _check_css(content: str) -> str | None:
    """A conservative delimiter/string/comment scan; it is not a full CSS parser."""
    pairs = {"}": "{", ")": "(", "]": "["}
    stack: list[tuple[str, int]] = []
    quote: str | None = None
    escaped = False
    comment = False
    i = 0
    while i < len(content):
        char = content[i]
        nxt = content[i + 1] if i + 1 < len(content) else ""
        if comment:
            if char == "*" and nxt == "/":
                comment = False
                i += 2
                continue
            i += 1
            continue
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            i += 1
            continue
        if char == "/" and nxt == "*":
            comment = True
            i += 2
            continue
        if char in {"'", '"'}:
            quote = char
        elif char in "{([":
            stack.append((char, i))
        elif char in "})]":
            if not stack or stack[-1][0] != pairs[char]:
                return f"قوس إغلاق غير متطابق قرب الموضع {i}"
            stack.pop()
        i += 1
    if comment:
        return "تعليق CSS غير مغلق"
    if quote:
        return "نص CSS غير مغلق"
    if stack:
        return f"قوس {stack[-1][0]} غير مغلق"
    return None


def _node_check(content: str, suffix: str) -> tuple[str, str]:
    node = shutil.which("node")
    if not node:
        return "warning", "لم يُعثر على Node.js؛ تم تجاوز فحص الصياغة المتقدم لهذا الملف"
    try:
        with tempfile.TemporaryDirectory(prefix="salih-ai-js-check-") as folder:
            candidate = Path(folder) / ("source" + suffix)
            candidate.write_text(content, encoding="utf-8")
            result = subprocess.run(
                [node, "--check", str(candidate)],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return "warning", "انتهت مهلة فحص JavaScript؛ لم يتم تشغيل الملف"
    except OSError:
        return "warning", "تعذّر تشغيل مدقق صياغة JavaScript؛ لم يتم تشغيل الملف"
    if result.returncode == 0:
        return "ok", "صياغة JavaScript سليمة (فحص parser فقط؛ لم يُنفّذ الملف)"
    detail = (result.stderr or result.stdout or "صياغة JavaScript غير صالحة").strip().splitlines()
    return "error", detail[-1][:300] if detail else "صياغة JavaScript غير صالحة"


def _resolve_local_reference(html_path: str, raw_url: str) -> str | None:
    if not raw_url or raw_url.startswith("#"):
        return None
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return "!invalid-url!"
    if parsed.scheme.lower() in {"http", "https", "mailto", "tel", "data", "blob"} or parsed.netloc:
        return None
    if parsed.scheme:
        if parsed.scheme.lower() == "javascript":
            return "!unsafe-scheme!"
        if parsed.scheme.lower() == "file":
            return "!blocked-scheme!"
        return "!unsupported-scheme!"
    path = unquote(parsed.path).replace("\\", "/")
    if not path:
        return None
    if path.startswith("/"):
        candidate = posixpath.normpath(path.lstrip("/"))
    else:
        candidate = posixpath.normpath(posixpath.join(posixpath.dirname(html_path), path))
    if candidate in {".", ".."} or candidate.startswith("../") or candidate.startswith("/"):
        return "!path-escape!"
    return PurePosixPath(candidate).as_posix()


def validate_project_snapshot(files: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate a bounded text snapshot without executing project code."""
    checks: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    available_paths = {str(item.get("path", "")) for item in files if isinstance(item, dict)}
    checkable: list[tuple[str, str, str]] = []
    total_chars = 0
    truncated = False

    for item in files[:MAX_VALIDATION_FILES]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", ""))
        content = item.get("content")
        if not path or not isinstance(content, str):
            warnings.append({"path": path or "(غير معروف)", "detail": "تم تجاوز الملف بسبب الحجم أو الترميز أو حدود الفحص"})
            truncated = True
            continue
        suffix = Path(path).suffix.lower()
        if suffix not in CHECKABLE_SUFFIXES:
            continue
        if len(content) > MAX_VALIDATION_FILE_CHARS:
            warnings.append({"path": path, "detail": "تم تجاوز الملف لأنه أكبر من حد الفحص"})
            continue
        total_chars += len(content)
        if total_chars > MAX_VALIDATION_TOTAL_CHARS:
            warnings.append({"path": path, "detail": "تم إيقاف الفحص عند بلوغ حد الحجم الإجمالي"})
            truncated = True
            break
        checkable.append((path, suffix, content))

    if len(files) > MAX_VALIDATION_FILES:
        warnings.append({"path": "(المشروع)", "detail": f"تم فحص أول {MAX_VALIDATION_FILES} ملفاً فقط"})
        truncated = True

    html_results: list[tuple[str, _HtmlAssets]] = []
    for path, suffix, content in checkable:
        status, detail = "ok", ""
        try:
            if suffix == ".py":
                ast.parse(content, filename=path)
                detail = "صياغة Python سليمة (تحليل ساكن؛ لم يُنفّذ الملف)"
            elif suffix == ".json":
                json.loads(content)
                detail = "ملف JSON صالح"
            elif suffix in {".xml", ".svg"}:
                upper = content.upper()
                if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
                    raise ValueError("تعريفات DTD وكيانات XML غير مسموحة في الفحص")
                ET.fromstring(content)
                detail = "بنية XML سليمة"
            elif suffix in JS_SUFFIXES:
                status, detail = _node_check(content, suffix)
            elif suffix == ".css":
                issue = _check_css(content)
                if issue:
                    status, detail = "error", issue
                else:
                    detail = "الأقواس والتعليقات والنصوص متوازنة (فحص أولي وليس مدقق CSS كاملاً)"
            elif suffix in {".html", ".htm"}:
                parser = _HtmlAssets()
                parser.feed(content)
                parser.close()
                duplicate_ids = sorted(value for value, count in Counter(parser.ids).items() if count > 1)
                if duplicate_ids:
                    status, detail = "error", "معرّفات HTML مكررة: " + ", ".join(duplicate_ids[:8])
                else:
                    detail = f"تم تحليل HTML؛ {len(parser.references)} مرجعاً محلياً/خارجياً"
                html_results.append((path, parser))
        except (SyntaxError, ValueError, json.JSONDecodeError, ET.ParseError) as exc:
            status, detail = "error", str(exc).splitlines()[0][:300]
        except Exception:
            status, detail = "warning", "تعذّر إكمال هذا الفحص؛ راجع الملف يدوياً"

        record = {"path": path, "status": status, "detail": detail}
        checks.append(record)
        if status == "error":
            errors.append({"path": path, "detail": detail})
        elif status == "warning":
            warnings.append({"path": path, "detail": detail})

    for html_path, parser in html_results:
        for raw_url in parser.references:
            target = _resolve_local_reference(html_path, raw_url)
            if target is None:
                continue
            if target == "!unsafe-scheme!":
                errors.append({"path": html_path, "detail": f"رابط JavaScript غير آمن: {raw_url[:120]}"})
            elif target == "!blocked-scheme!":
                errors.append({"path": html_path, "detail": f"مخطط رابط محظور: {raw_url[:120]}"})
            elif target == "!path-escape!":
                errors.append({"path": html_path, "detail": f"مرجع يتجاوز مجلد المشروع: {raw_url[:120]}"})
            elif target == "!unsupported-scheme!":
                errors.append({"path": html_path, "detail": f"مخطط رابط غير مدعوم: {raw_url[:120]}"})
            elif target == "!invalid-url!":
                warnings.append({"path": html_path, "detail": f"تعذر تحليل المرجع: {raw_url[:120]}"})
            elif target not in available_paths:
                errors.append({"path": html_path, "detail": f"الملف المشار إليه غير موجود: {target}"})

    errors = _dedupe_issues(errors)
    warnings = _dedupe_issues(warnings)
    return {
        "ok": not errors,
        "status": "error" if errors else ("warning" if warnings else "ok"),
        "file_count": len(files),
        "checked_count": len(checks),
        "truncated": truncated,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "notice": "فحوصات ساكنة فقط؛ لم يتم تشغيل أو تنفيذ أي كود من المشروع.",
    }


def _dedupe_issues(items: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    result = []
    for item in items:
        key = (item["path"], item["detail"])
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result
