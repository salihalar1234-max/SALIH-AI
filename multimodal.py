from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import PurePath
from typing import Any, Iterable

from fastapi import UploadFile

MAX_FILES = 5
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARS = 60_000

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".py", ".js", ".html", ".css", ".xml", ".yml", ".yaml"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx"}
ALLOWED_EXTENSIONS = TEXT_EXTENSIONS | IMAGE_EXTENSIONS | DOCUMENT_EXTENSIONS
VISION_MODEL_HINTS = ("llava", "qwen2-vl", "qwen2.5vl", "qwen3-vl", "minicpm-v", "moondream", "gemma3", "gemma4", "granite3.2-vision", "vision", "llama3.2-vision", "phi3.5-vision")


class AttachmentError(ValueError):
    pass


def _safe_filename(name: str | None) -> str:
    raw = (name or "attachment").replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in "._- ()")[:100].strip(" .")
    return cleaned or "attachment"


def is_vision_model(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in VISION_MODEL_HINTS)


def choose_vision_model(requested: str | None, models: list[dict[str, Any]]) -> str:
    names = [str(item.get("name", "")).strip() for item in models if item.get("name")]
    if requested and requested != "auto":
        if requested not in names:
            raise AttachmentError("النموذج المحدد غير موجود ضمن النماذج المثبتة")
        if not is_vision_model(requested):
            raise AttachmentError("النموذج المحدد لا يظهر كأنه يدعم الصور. اختر نموذج رؤية مثل LLaVA أو Qwen-VL أو Gemma 3.")
        return requested
    for name in names:
        if is_vision_model(name):
            return name
    raise AttachmentError("لم نعثر على نموذج محلي يدعم الصور. ثبّت نموذج رؤية متوافقاً مثل LLaVA أو Qwen-VL أو Gemma 3.")


def _extract_text(filename: str, content: bytes) -> tuple[str, str]:
    ext = PurePath(filename).suffix.lower()
    if ext in TEXT_EXTENSIONS:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise AttachmentError(f"الملف {filename} ليس نصاً UTF-8 صالحاً") from exc
        if ext == ".json":
            try:
                parsed = json.loads(text)
                text = json.dumps(parsed, ensure_ascii=False, indent=2)
            except json.JSONDecodeError as exc:
                raise AttachmentError(f"ملف JSON غير صالح: {filename}") from exc
        return text, "text"
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise AttachmentError("قراءة PDF تحتاج تثبيت pypdf: pip install pypdf") from exc
        try:
            reader = PdfReader(io.BytesIO(content))
            if reader.is_encrypted:
                raise AttachmentError(f"ملف PDF محمي بكلمة مرور: {filename}")
            pages = []
            for index, page in enumerate(reader.pages[:100], start=1):
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    pages.append(f"[صفحة {index}]\n{page_text}")
            if not pages:
                raise AttachmentError(f"لم أستطع استخراج نص من {filename}. قد يكون ممسوحاً ضوئياً ويحتاج OCR.")
            return "\n\n".join(pages), "pdf"
        except AttachmentError:
            raise
        except Exception as exc:
            raise AttachmentError(f"تعذّرت قراءة PDF: {filename}") from exc
    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                expanded_size = sum(member.file_size for member in members)
                if len(members) > 2000 or expanded_size > 25 * 1024 * 1024:
                    raise AttachmentError(f"ملف DOCX يتجاوز حدود فك الضغط الآمن: {filename}")
                if "word/document.xml" not in archive.namelist():
                    raise AttachmentError(f"ملف DOCX غير صالح: {filename}")
            from docx import Document
            document = Document(io.BytesIO(content))
            parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            if not parts:
                raise AttachmentError(f"لم يتم العثور على نص داخل {filename}")
            return "\n".join(parts), "docx"
        except AttachmentError:
            raise
        except Exception as exc:
            raise AttachmentError(f"تعذّرت قراءة DOCX: {filename}") from exc
    raise AttachmentError(f"نوع الملف غير مدعوم: {filename}")


def _verify_image(filename: str, content: bytes) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if ext in {".jpg", ".jpeg"} and content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if ext == ".webp" and len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    raise AttachmentError(f"محتوى الصورة لا يطابق امتداد الملف: {filename}")


async def prepare_uploads(files: Iterable[UploadFile]) -> dict[str, Any]:
    uploaded = list(files)
    if not uploaded:
        return {"images": [], "documents": [], "metadata": [], "total_bytes": 0}
    if len(uploaded) > MAX_FILES:
        raise AttachmentError(f"الحد الأقصى {MAX_FILES} ملفات في الرسالة الواحدة")

    images: list[str] = []
    documents: list[dict[str, str]] = []
    metadata: list[dict[str, Any]] = []
    total_bytes = 0
    extracted_chars = 0

    for upload in uploaded:
        filename = _safe_filename(upload.filename)
        ext = PurePath(filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise AttachmentError(f"نوع الملف غير مسموح: {filename}")
        content = await upload.read(MAX_FILE_BYTES + 1)
        if not content:
            raise AttachmentError(f"الملف فارغ: {filename}")
        if len(content) > MAX_FILE_BYTES:
            raise AttachmentError(f"حجم الملف يتجاوز 8 ميغابايت: {filename}")
        total_bytes += len(content)
        if total_bytes > MAX_TOTAL_BYTES:
            raise AttachmentError("إجمالي المرفقات يتجاوز 20 ميغابايت")

        if ext in IMAGE_EXTENSIONS:
            mime_type = _verify_image(filename, content)
            images.append(base64.b64encode(content).decode("ascii"))
            metadata.append({"name": filename, "kind": "image", "mime_type": mime_type, "size": len(content)})
        else:
            text, kind = _extract_text(filename, content)
            remaining = MAX_EXTRACTED_CHARS - extracted_chars
            if remaining <= 0:
                raise AttachmentError("تجاوزت النصوص المستخرجة الحد الأقصى 60 ألف حرف")
            text = text[:remaining]
            extracted_chars += len(text)
            documents.append({"name": filename, "kind": kind, "text": text})
            metadata.append({"name": filename, "kind": kind, "size": len(content), "extracted_chars": len(text)})

    return {"images": images, "documents": documents, "metadata": metadata, "total_bytes": total_bytes}
