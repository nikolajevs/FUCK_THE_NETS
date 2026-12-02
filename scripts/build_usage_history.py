"""Rebuild data/usage-history.json from the repository's own traces.

Sources:
  * every committed version of data/gemini-usage.json (git log) — the ledger
    carries its own UTC date, so the highest request count seen for a date is
    that day's Gemini usage;
  * data/vision-cache/*.json — Qwen page answers carry the date they were
    read ("at", Riga time), giving the local Qwen page history within the
    cache retention window.

Existing counters are kept (max per field), so the script is safe to re-run.
Card suggestions have no timestamps in the feeds; they are counted from the
day the recording hooks ship. Run from the repo root:

    python scripts/build_usage_history.py
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

try:
    from scripts import usage_history
except ModuleNotFoundError:
    import usage_history

ROOT = Path(__file__).resolve().parent.parent
LEDGER_PATH = "data/gemini-usage.json"


def _git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def gemini_days() -> dict[str, int]:
    days: dict[str, int] = {}

    def absorb(blob: str | None) -> None:
        try:
            ledger = json.loads(blob or "")
        except (json.JSONDecodeError, TypeError):
            return
        day, requests = ledger.get("date"), ledger.get("requests")
        if usage_history._valid_day(day) and isinstance(requests, int) and requests >= 0:
            days[day] = max(days.get(day, 0), requests)

    absorb((ROOT / LEDGER_PATH).read_text(encoding="utf-8") if (ROOT / LEDGER_PATH).is_file() else None)
    for sha in (_git("log", "--format=%H", "--", LEDGER_PATH) or "").split():
        absorb(_git("show", f"{sha}:{LEDGER_PATH}"))
    return days


def qwen_page_days() -> dict[str, int]:
    days: dict[str, int] = {}
    for path in sorted((ROOT / "data" / "vision-cache").glob("*.json")):
        try:
            pages = json.loads(path.read_text(encoding="utf-8")).get("pages") or {}
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
        for entry in pages.values():
            if not isinstance(entry, dict) or "qwen" not in str(entry.get("model", "")).casefold():
                continue
            day = entry.get("at")
            if usage_history._valid_day(day):
                days[day] = days.get(day, 0) + 1
    return days


def main() -> None:
    payload = usage_history._load()
    days = payload["days"]
    for day, requests in gemini_days().items():
        entry = usage_history._entry(days, day)
        entry["gemini"] = max(entry["gemini"], requests)
    for day, pages in qwen_page_days().items():
        entry = usage_history._entry(days, day)
        entry["qwenPages"] = max(entry["qwenPages"], pages)
    usage_history._save(payload)
    print(f"Wrote {usage_history.history_path()} with {len(days)} day(s)")


if __name__ == "__main__":
    main()