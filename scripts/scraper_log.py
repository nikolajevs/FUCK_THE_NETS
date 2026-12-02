"""Per-run scraper journal behind the site's log page (logs.html).

``run_scrapers.py`` already collects every scraper's output line by line;
after the feed-health check it calls ``record_run`` here, which appends one
entry per run to ``data/scraper-log.json``:

    {"updatedAt": ..., "runs": [
        {"at": ISO, "seconds": wall, "scope": [ids] | null,
         "stores": [{"id", "label", "ok", "seconds", "status", "notes",
                     "metrics", "lines", "dropped"}]}]}

The file is committed with the other data files and served by GitHub Pages.
To keep it small: at most RUNS_LIMIT runs, per store the first LINES_HEAD and
last LINES_TAIL output lines (failures print last), each line cut to
LINE_CHARS; while the serialised file exceeds MAX_FILE_BYTES the oldest runs
are dropped. Recording never raises into the runner — a broken journal must
not fail the data job.

Older runs without output lines are still visible on the page: it merges
this file with the per-store run history in data/health.json.
"""
from __future__ import annotations

import json
from pathlib import Path

try:
    from scripts.stores import ROOT, STORES
except ModuleNotFoundError:
    from stores import ROOT, STORES

LOG_FILE = ROOT / "data" / "scraper-log.json"
RUNS_LIMIT = 30
LINES_HEAD = 5
LINES_TAIL = 115
LINE_CHARS = 400
MAX_FILE_BYTES = 3_000_000


def _trim_lines(lines: list[str]) -> tuple[list[str], int]:
    lines = [str(line)[:LINE_CHARS] for line in lines]
    keep = LINES_HEAD + LINES_TAIL
    if len(lines) <= keep:
        return lines, 0
    dropped = len(lines) - keep
    return lines[:LINES_HEAD] + [f"… пропущено строк: {dropped} …"] + lines[-LINES_TAIL:], dropped


def build_entry(results, reports, now: str, seconds: float, stores=STORES) -> dict:
    """One run entry from the runner's Results and feed-health Reports."""
    by_label = {result.job.name: result for result in results}
    report_by_id = {report.store.id: report for report in reports}
    entry_stores = []
    for store in stores:
        result = by_label.get(store.label)
        report = report_by_id.get(store.id)
        lines, dropped = _trim_lines(result.lines if result else [])
        entry_stores.append({
            "id": store.id,
            "label": store.label,
            "ok": result.ok if result else True,
            "seconds": round(result.seconds, 1) if result else None,
            "status": report.status if report else "ok",
            "notes": list(report.notes) if report else [],
            "metrics": dict(report.metrics) if report and report.metrics else {},
            "lines": lines,
            "dropped": dropped,
        })
    scope = [store.id for store in stores]
    return {"at": now, "seconds": round(seconds, 1),
            "scope": scope if len(scope) < len(STORES) else None,
            "stores": entry_stores}


def record_run(results, reports, now: str, seconds: float, stores=STORES,
               path: Path = LOG_FILE) -> None:
    try:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        runs = payload.get("runs") if isinstance(payload, dict) else None
        runs = [run for run in (runs or []) if isinstance(run, dict) and run.get("at")]
        runs.append(build_entry(results, reports, now, seconds, stores))
        runs.sort(key=lambda run: str(run.get("at")))
        runs = runs[-RUNS_LIMIT:]
        text = ""
        while runs:
            text = json.dumps({"updatedAt": now, "runs": runs}, ensure_ascii=False, indent=1) + "\n"
            if len(text.encode("utf-8")) <= MAX_FILE_BYTES or len(runs) == 1:
                break
            runs = runs[1:]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        print(f"Warning: cannot write scraper log: {exc}")