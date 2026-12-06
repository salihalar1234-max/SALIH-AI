from __future__ import annotations

import re
from typing import Any

MAX_OUTPUT_CHARS = 12_000


def summarize_test_output(output: str) -> dict[str, Any]:
    """Extract conservative, deterministic test-run facts from pasted pytest/unittest output.

    This function never executes the supplied text. It only recognizes common summary
    patterns and keeps a small number of failure excerpts for later explanation.
    """
    if not isinstance(output, str):
        raise ValueError("يجب إرسال نتيجة الاختبار كنص.")
    text = output.strip()
    if not text:
        raise ValueError("نتيجة الاختبار فارغة.")
    if len(text) > MAX_OUTPUT_CHARS:
        raise ValueError(f"نتيجة الاختبار أطول من الحد المسموح ({MAX_OUTPUT_CHARS} حرف).")

    summaries: list[dict[str, Any]] = []
    # pytest summary can be surrounded by separator characters. Inspect each line
    # and only accept lines containing recognized result counters.
    for line in text.splitlines():
        pairs = re.findall(r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b", line, re.I)
        if pairs:
            counts = {key.lower(): int(value) for value, key in pairs}
            summaries.append({"framework": "pytest", "counts": counts})

    # unittest: Ran 14 tests in 0.03s / OK / FAILED (failures=1, errors=2)
    ran = re.search(r"(?im)^Ran\s+(\d+)\s+tests?\s+in\s+([^\n]+)", text)
    failed = re.search(r"(?im)^FAILED\s*\(([^)]*)\)", text)
    if ran:
        counts = {"total": int(ran.group(1))}
        if failed:
            counts.update({key: int(value) for key, value in re.findall(r"(failures|errors|skipped)=(\d+)", failed.group(1))})
        elif re.search(r"(?im)^OK\s*$", text):
            counts["passed"] = counts["total"]
        summaries.append({"framework": "unittest", "counts": counts, "duration": ran.group(2).strip()})

    failures: list[str] = []
    # pytest short failure lines, unittest failure/error headings, and traceback exception lines.
    patterns = [
        r"(?m)^FAILED\s+[^\n]+",
        r"(?m)^ERROR:\s*[^\n]+",
        r"(?m)^FAIL:\s*[^\n]+",
        r"(?m)^ERROR:\s*[^\n]+",
        r"(?m)^AssertionError:.*$",
        r"(?m)^[A-Za-z_][\w.]*Error:.*$",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            line = match.group(0).strip()
            if line and line not in failures:
                failures.append(line[:500])
            if len(failures) >= 12:
                break
        if len(failures) >= 12:
            break

    if not summaries:
        status = "unrecognized"
    else:
        has_failures = any(any(k in item["counts"] and item["counts"][k] > 0 for k in ("failed", "failures", "errors")) for item in summaries)
        status = "failed" if has_failures or failures else "passed"

    return {
        "status": status,
        "summaries": summaries,
        "failure_lines": failures,
        "output_chars": len(text),
        "truncated_for_model": False,
        "notice": "تم تحليل النص فقط؛ لم يتم تشغيل الاختبارات أو تنفيذ أي أمر.",
    }
