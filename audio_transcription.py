from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import tempfile
from typing import Any


class AudioTranscriptionError(RuntimeError):
    pass


@lru_cache(maxsize=2)
def _load_model(model_size: str, device: str, compute_type: str):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise AudioTranscriptionError(
            "ميزة رفع الصوت تحتاج إضافة مجانية faster-whisper. ثبّت المتطلبات من requirements-audio.txt ثم أعد تشغيل SALIH AI."
        ) from exc
    try:
        return WhisperModel(model_size, device=device, compute_type=compute_type)
    except Exception as exc:
        raise AudioTranscriptionError(
            "تعذّر تحميل نموذج Whisper المحلي. تحقق من توفر النموذج والذاكرة؛ قد يحتاج تنزيله أول مرة."
        ) from exc


def transcribe_audio_bytes(
    content: bytes,
    suffix: str = ".webm",
    language: str | None = None,
    model_size: str = "tiny",
    device: str = "cpu",
    compute_type: str = "int8",
) -> dict[str, Any]:
    if not content:
        raise AudioTranscriptionError("ملف الصوت فارغ")
    if len(content) > 20 * 1024 * 1024:
        raise AudioTranscriptionError("حجم الصوت يتجاوز 20 ميغابايت")
    safe_suffix = suffix if suffix in {".webm", ".wav", ".mp3", ".m4a", ".mp4", ".ogg", ".flac"} else ".webm"
    model = _load_model(model_size, device, compute_type)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="salih_audio_", suffix=safe_suffix, delete=False) as handle:
            handle.write(content)
            temp_path = Path(handle.name)
        segments, info = model.transcribe(
            str(temp_path),
            language=language or None,
            vad_filter=True,
            beam_size=3,
        )
        text = " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()
        if not text:
            raise AudioTranscriptionError("لم يتم التعرف على كلام واضح في التسجيل")
        return {"text": text, "language": getattr(info, "language", None), "duration": getattr(info, "duration", None)}
    except AudioTranscriptionError:
        raise
    except Exception as exc:
        raise AudioTranscriptionError("فشل تحويل الصوت إلى نص. جرّب تسجيلاً أوضح أو صيغة صوت أخرى.") from exc
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
