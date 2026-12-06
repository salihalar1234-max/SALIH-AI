from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit
from typing import Any

import httpx


class ResearchError(RuntimeError):
    """Raised when no configured free search source can complete a search."""


_CACHE: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 300
_MAX_CACHE_ENTRIES = 80


def _plain_text(value: Any, limit: int = 900) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _safe_result_url(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
            return None
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
            return None
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                return None
        except ValueError:
            pass
        return value.strip()
    except ValueError:
        return None


def normalize_results(raw_results: list[dict[str, Any]], limit: int = 6) -> list[dict[str, str]]:
    """Reduce third-party results to a small, safe, predictable response shape."""
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        url = _safe_result_url(raw.get("href") or raw.get("url") or raw.get("link"))
        title = _plain_text(raw.get("title") or raw.get("name"), 220)
        snippet = _plain_text(raw.get("body") or raw.get("snippet") or raw.get("content") or raw.get("description"), 900)
        if not url or not title or url in seen:
            continue
        seen.add(url)
        host = urlsplit(url).hostname or ""
        domain = host[4:] if host.startswith("www.") else host
        date_value = _plain_text(raw.get("date") or raw.get("published"), 60)
        normalized.append({
            "title": title,
            "url": url,
            "snippet": snippet,
            "domain": domain,
            "date": date_value,
        })
        if len(normalized) >= max(1, min(int(limit), 8)):
            break
    return normalized


def _ddgs_search(query: str, limit: int) -> list[dict[str, Any]]:
    """Use the optional DDGS metasearch adapter (no API key; providers may rate-limit)."""
    from ddgs import DDGS  # optional dependency; imported only when research is used

    client = DDGS(timeout=12)
    return list(client.text(query, max_results=limit))


def _wikipedia_fallback(query: str, limit: int) -> list[dict[str, Any]]:
    """A narrower keyless fallback using Wikimedia's public API."""
    language = "ar" if re.search(r"[\u0600-\u06FF]", query) else "en"
    endpoint = f"https://{language}.wikipedia.org/w/api.php"
    headers = {"User-Agent": "SALIH-AI/0.2 (personal research assistant; contact: local-user)"}
    try:
        with httpx.Client(timeout=10, follow_redirects=False, headers=headers) as client:
            response = client.get(endpoint, params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": limit,
                "srprop": "snippet|timestamp",
                "format": "json",
                "formatversion": 2,
            })
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ResearchError(f"تعذّر الوصول إلى البحث المجاني: {exc}") from exc

    rows = payload.get("query", {}).get("search", [])
    results = []
    for row in rows:
        title = _plain_text(row.get("title"), 220)
        if not title:
            continue
        slug = quote(title.replace(" ", "_"), safe="()_,-")
        results.append({
            "title": title,
            "href": f"https://{language}.wikipedia.org/wiki/{slug}",
            "body": _plain_text(row.get("snippet"), 900),
            "date": _plain_text(row.get("timestamp"), 60),
        })
    return results


def _search_sync(query: str, limit: int) -> dict[str, Any]:
    provider = "DDGS metasearch"
    warnings: list[str] = []
    try:
        raw = _ddgs_search(query, limit)
        results = normalize_results(raw, limit)
        if results:
            return {
                "query": query,
                "provider": provider,
                "searched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "results": results,
                "notice": "نتائج البحث من محركات عامة؛ قد تختلف التغطية والتوافر حسب المحرك والمنطقة.",
            }
        warnings.append("لم يُرجع محرك البحث نتائج.")
    except ImportError:
        warnings.append("حزمة ddgs غير مثبتة.")
    except Exception as exc:  # third-party providers change availability and response shape
        warnings.append(f"تعذّر محرك البحث العام: {type(exc).__name__}.")

    try:
        fallback = normalize_results(_wikipedia_fallback(query, limit), limit)
    except ResearchError as exc:
        fallback = []
        warnings.append(str(exc))
    if fallback:
        return {
            "query": query,
            "provider": "Wikimedia fallback",
            "searched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "results": fallback,
            "notice": "تعذّر محرك البحث العام؛ هذه نتائج موسوعية من ويكيبيديا فقط وليست بحثاً شاملاً للويب.",
        }

    detail = " ".join(warnings) or "لا تتوفر نتائج بحث حالياً."
    raise ResearchError(detail)


async def search_web(query: str, max_results: int = 6) -> dict[str, Any]:
    cleaned = re.sub(r"\s+", " ", query).strip()
    if len(cleaned) < 2:
        raise ResearchError("اكتب كلمتين أو حرفين على الأقل للبحث.")
    if len(cleaned) > 400:
        raise ResearchError("عبارة البحث طويلة جداً؛ الحد الأقصى 400 حرف.")
    limit = max(1, min(int(max_results), 8))
    key = (cleaned.casefold(), limit)
    now = time.monotonic()
    cached = _CACHE.get(key)
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        data = dict(cached[1])
        data["cached"] = True
        return data

    data = await asyncio.to_thread(_search_sync, cleaned, limit)
    data["cached"] = False
    if len(_CACHE) >= _MAX_CACHE_ENTRIES:
        oldest_key = min(_CACHE, key=lambda item: _CACHE[item][0])
        _CACHE.pop(oldest_key, None)
    _CACHE[key] = (now, dict(data))
    return data
