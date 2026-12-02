"""Per-day model usage history behind the admin charts.

``data/usage-history.json`` keeps one entry per day:
  gemini    — Gemini API requests (mirrors the daily budget ledger)
  qwenCards — card suggestions attached by the local Qwen3-VL step
  qwenPages — booklet pages read by the local Qwen3-VL step

The file lives next to the Gemini ledger, so tests that point
``GEMINI_USAGE_LEDGER`` at a temp dir never touch the real history.
``USAGE_HISTORY_FILE`` overrides the path explicitly.

Every recorder swallows its own errors: usage accounting must never break a
scraper run. Days older than KEEP_DAYS are pruned on each write.
"""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

KEEP_DAYS = 45
LOCK_TIMEOUT_SECONDS = 120
STALE_LOCK_SECONDS = 300
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def history_path() -> Path:
    override = os.environ.get("USAGE_HISTORY_FILE")
    if override:
        return Path(override)
    ledger = Path(os.environ.get("GEMINI_USAGE_LEDGER", "data/gemini-usage.json"))
    return ledger.with_name("usage-history.json")


def today_utc() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _valid_day(day: object) -> bool:
    if not isinstance(day, str) or not _DATE_RE.match(day):
        return False
    try:
        date.fromisoformat(day)
    except ValueError:
        return False
    return True


def _load() -> dict:
    try:
        payload = json.loads(history_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    days = payload.get("days") if isinstance(payload, dict) else None
    return {"days": days if isinstance(days, dict) else {}}


def _save(payload: dict) -> None:
    cutoff = (date.fromisoformat(today_utc()) - timedelta(days=KEEP_DAYS)).isoformat()
    days = {day: entry for day, entry in sorted(payload["days"].items())
            if _valid_day(day) and day >= cutoff}
    path = history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"updatedAt": today_utc(), "days": days}, indent=2) + "\n",
                    encoding="utf-8")


@contextmanager
def _history_lock():
    """Serialise history updates between parallel scraper lanes."""
    lock = history_path().with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS:
                    lock.unlink(missing_ok=True)  # a crashed run left it behind
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"Usage history lock {lock} is held too long")
            time.sleep(0.2)
    try:
        yield
    finally:
        os.close(handle)
        lock.unlink(missing_ok=True)


def _entry(days: dict, day: str) -> dict:
    entry = days.get(day)
    if not isinstance(entry, dict):
        entry = {}
    entry = {key: max(0, int(entry.get(key, 0) or 0))
             for key in ("gemini", "qwenCards", "qwenPages")}
    days[day] = entry
    return entry


def record_gemini(day: str, requests: int) -> None:
    """Mirror the daily ledger's absolute request count for ``day``."""
    if not _valid_day(day):
        return
    try:
        with _history_lock():
            payload = _load()
            _entry(payload["days"], day)["gemini"] = max(0, int(requests))
            _save(payload)
    except (OSError, TypeError, ValueError, TimeoutError) as exc:
        print(f"Warning: cannot update usage history: {exc}")


def record_qwen(day: str | None = None, cards: int = 0, pages: int = 0) -> None:
    """Add local Qwen runs (card suggestions, booklet pages) to ``day``."""
    day = day or today_utc()
    cards, pages = max(0, int(cards or 0)), max(0, int(pages or 0))
    if not _valid_day(day) or (cards == 0 and pages == 0):
        return
    try:
        with _history_lock():
            payload = _load()
            entry = _entry(payload["days"], day)
            entry["qwenCards"] += cards
            entry["qwenPages"] += pages
            _save(payload)
    except (OSError, TypeError, ValueError, TimeoutError) as exc:
        print(f"Warning: cannot update usage history: {exc}")