from __future__ import annotations

from typing import Any
import httpx


class OllamaError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url: str, timeout: float = 180):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()
            return payload.get("models", [])
        except (httpx.HTTPError, ValueError) as exc:
            raise OllamaError(f"تعذّر الاتصال بخدمة Ollama: {exc}") from exc

    async def chat(self, model: str, messages: list[dict[str, Any]], json_mode: bool = False) -> str:
        payload = {"model": model, "messages": messages, "stream": False}
        if json_mode:
            payload["format"] = "json"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
            answer = data.get("message", {}).get("content", "")
            if not isinstance(answer, str) or not answer.strip():
                raise OllamaError("عاد النموذج بإجابة فارغة.")
            return answer.strip()
        except httpx.TimeoutException as exc:
            raise OllamaError("انتهت مهلة النموذج. جرّب نموذجاً أخف أو ارفع مهلة التشغيل.") from exc
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500]
            raise OllamaError(f"رفض Ollama الطلب ({exc.response.status_code}): {detail}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise OllamaError(f"تعذّر تنفيذ المحادثة: {exc}") from exc
