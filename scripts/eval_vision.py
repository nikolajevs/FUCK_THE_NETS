#!/usr/bin/env python3
"""Measure how well the booklet vision engine reads real booklet pages.

Each golden page lives in ``tests/golden/<store>/<name>.json`` next to its
image ``<name>.jpg`` (the page rendered at 150 dpi) and holds:

- ``words``: the page's text layer (empty for image-only booklets), so the
  engine's text checks run exactly as in production;
- ``parser``: what the chain's current text parser published for the page,
  kept as it was found — the baseline vision has to beat;
- ``expected``: the priced offers actually printed on the page, checked
  against the image (``checked: "image"``) or still the parser's
  (``checked: "parser"``);
- ``answers``: the vision model's raw answer per ``PROMPT_VERSION``.

Commands:

- ``add``: capture one page from a PDF (URL or file) or a page image;
- ``read``: ask Gemini for golden pages that have no answer for the current
  ``PROMPT_VERSION`` yet (uses the shared daily budget, run it locally and
  commit the answers);
- ``score``: compare the engine's offers — and the parser's — with
  ``expected``. Offline and free, so the tests run it on every change, and
  ``--write-baseline`` records the scores the tests must not fall below.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

import requests

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    from scripts.booklet_vision import (
        PROMPT_VERSION, Page, gemini_client, offers_from_result, page_prompt, prompt_id,
    )
    from scripts.common import fold
    from scripts.stores import ROOT, by_id
except ModuleNotFoundError:
    from booklet_vision import (
        PROMPT_VERSION, Page, gemini_client, offers_from_result, page_prompt, prompt_id,
    )
    from common import fold
    from stores import ROOT, by_id

GOLDEN_DIR = ROOT / "tests" / "golden"
BASELINE = GOLDEN_DIR / "baseline.json"
DPI = 150
JPEG_QUALITY = 80
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
NAME_MATCH = 0.5
TOLERANCE = 0.02            # how far a score may fall below the baseline
METRICS = ("recall", "precision", "price")


def answer_key(store_id: str) -> str:
    """Answers are kept per exact prompt, so a changed hint re-reads its chain."""
    return prompt_id(by_id(store_id))


# --- capturing pages ------------------------------------------------------------------

def capture_pdf_page(content: bytes, page_number: int, dpi: int = DPI) -> tuple[bytes, list]:
    """The page as a JPEG plus its text-layer words (fractions of the page)."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed (pip install pymupdf)")
    document = fitz.open(stream=content, filetype="pdf")
    try:
        page = document[page_number - 1]
        width, height = page.rect.width or 1, page.rect.height or 1
        words = [[round(x0 / width, 4), round(y0 / height, 4), round(x1 / width, 4),
                  round(y1 / height, 4), text]
                 for x0, y0, x1, y1, text, *_ in page.get_text("words")]
        image = page.get_pixmap(dpi=dpi, alpha=False).tobytes("jpeg", jpg_quality=JPEG_QUALITY)
    finally:
        document.close()
    return image, words


def to_jpeg(image: bytes) -> bytes:
    from io import BytesIO

    from PIL import Image
    buffer = BytesIO()
    with Image.open(BytesIO(image)) as picture:
        picture.convert("RGB").save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return buffer.getvalue()


def _short(offer: dict) -> dict:
    return {
        "name": offer.get("name"),
        "price": offer.get("price"),
        "regularPrice": offer.get("regularPrice"),
        "packageSize": offer.get("packageSize"),
    }


def parser_offers(feed: Path, source: str, page_number: int) -> list[dict]:
    """The offers a chain's parser published for one page of one booklet."""
    payload = json.loads(Path(feed).read_text(encoding="utf-8"))
    keys = ("source", "sourcePage", "campaignId", "sourceId", "campaignSource")
    return [
        _short(offer) for offer in payload.get("offers", [])
        if offer.get("pdfPage") == page_number and source in {offer.get(k) for k in keys}
    ]


def add_page(store_id: str, name: str, meta: dict, page_number: int, image: bytes,
             words: list, parser: list[dict], source: str, directory: Path = GOLDEN_DIR) -> Path:
    folder = Path(directory) / store_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.jpg").write_bytes(image)
    record = {
        "store": store_id,
        "source": source,
        "page": page_number,
        "capturedAt": date.today().isoformat(),
        "meta": meta,
        "image": f"{name}.jpg",
        "words": words,
        "parser": parser,
        "expected": [{**offer, "checked": "parser"} for offer in parser],
        "answers": {},
    }
    path = folder / f"{name}.json"
    save_record(path, record)
    return path


def save_record(path: Path, record: dict) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, indent=1) + "\n")


# --- golden pages -----------------------------------------------------------------------

def golden_files(directory: Path = GOLDEN_DIR, store: str | None = None) -> list[Path]:
    pattern = f"{store}/*.json" if store else "*/*.json"
    return sorted(Path(directory).glob(pattern))


def load_page(path: Path) -> tuple[dict, Page]:
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    image = (Path(path).parent / record["image"]).read_bytes()
    page = Page(
        key=f"golden:{hashlib.sha256(image).hexdigest()}",
        number=int(record["page"]),
        meta=record.get("meta") or {},
        render=lambda image=image: image,
        mime="image/jpeg",
        words=[tuple(word) for word in record.get("words") or []],
    )
    return record, page


def read_pages(directory: Path = GOLDEN_DIR, store: str | None = None, refresh: bool = False) -> int:
    """Ask Gemini for golden pages without an answer for this PROMPT_VERSION."""
    todo: dict[str, list[Path]] = {}
    for path in golden_files(directory, store):
        record = json.loads(path.read_text(encoding="utf-8"))
        if refresh or answer_key(record["store"]) not in (record.get("answers") or {}):
            todo.setdefault(record["store"], []).append(path)
    answered = 0
    for store_id, paths in todo.items():
        chain = by_id(store_id)
        with gemini_client(chain, max_requests=len(paths)) as client:
            if client is None:
                print(f"{chain.label}: no Gemini client; {len(paths)} page(s) left unread")
                continue
            for path in paths:
                record, page = load_page(path)
                result = client.generate(page.render(), page_prompt(chain), mime_type=page.mime)
                if not (isinstance(result, dict) and isinstance(result.get("results"), list)):
                    print(f"  {path.name}: no answer")
                    continue
                record.setdefault("answers", {})[answer_key(store_id)] = {
                    "model": f"{client.model} (Gemini API)",
                    "at": date.today().isoformat(),
                    "result": result,
                }
                save_record(path, record)
                answered += 1
                print(f"  {path.name}: {len(result['results'])} cards")
    return answered


# --- scoring ---------------------------------------------------------------------------------

def _tokens(name: str | None) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", fold(name or "")) if len(t) >= 3 and not t.isdigit()}


def name_score(wanted: set[str], present: set[str]) -> float:
    if not wanted:
        return 0.0
    def hit(token: str) -> bool:
        return token in present or (len(token) >= 5 and any(
            len(other) >= 5 and (other.startswith(token[:5]) or token.startswith(other[:5]))
            for other in present))
    return sum(1 for token in wanted if hit(token)) / len(wanted)


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 0.005


def match_offers(found: list[dict], expected: list[dict]) -> list[tuple[int, int]]:
    """Pairs (expected index, found index), best name matches first."""
    candidates = []
    found_tokens = [_tokens(item.get("name")) for item in found]
    for i, item in enumerate(expected):
        wanted = _tokens(item.get("name"))
        for j, tokens in enumerate(found_tokens):
            score = max(name_score(wanted, tokens), name_score(tokens, wanted))
            same_price = _same(item.get("price"), found[j].get("price"))
            if score >= NAME_MATCH or (same_price and score >= NAME_MATCH / 2):
                candidates.append((score + (0.5 if same_price else 0.0), i, j))
    pairs, used_e, used_f = [], set(), set()
    for _, i, j in sorted(candidates, reverse=True):
        if i not in used_e and j not in used_f:
            pairs.append((i, j))
            used_e.add(i)
            used_f.add(j)
    return pairs


def score_offers(found: list[dict], expected: list[dict]) -> dict:
    pairs = match_offers(found, expected)
    return {
        "expected": len(expected),
        "found": len(found),
        "matched": len(pairs),
        "priceOk": sum(1 for i, j in pairs if _same(expected[i].get("price"), found[j].get("price"))),
        "regularOk": sum(1 for i, j in pairs
                         if _same(expected[i].get("regularPrice"), found[j].get("regularPrice"))),
        "withSize": sum(1 for item in found if item.get("packageSize")),
        "missed": [expected[i]["name"] for i in range(len(expected)) if i not in {p[0] for p in pairs}],
        "extra": [found[j]["name"] for j in range(len(found)) if j not in {p[1] for p in pairs}],
        "wrongPrice": [
            {"name": expected[i]["name"], "expected": expected[i].get("price"), "found": found[j].get("price")}
            for i, j in pairs if not _same(expected[i].get("price"), found[j].get("price"))
        ],
    }


def rates(counts: dict) -> dict:
    def ratio(a, b):
        return round(a / b, 3) if b else None
    return {
        "recall": ratio(counts["matched"], counts["expected"]),
        "precision": ratio(counts["matched"], counts["found"]),
        "price": ratio(counts["priceOk"], counts["matched"]),
        "regular": ratio(counts["regularOk"], counts["matched"]),
        "size": ratio(counts["withSize"], counts["found"]),
    }


SUMMED = ("expected", "found", "matched", "priceOk", "regularOk", "withSize")


def score_pages(directory: Path = GOLDEN_DIR, store: str | None = None) -> dict:
    """Per page and per store scores of the engine and of the parser."""
    report = {"promptVersion": PROMPT_VERSION, "pages": [], "stores": {}, "unanswered": []}
    for path in golden_files(directory, store):
        record, page = load_page(path)
        chain = by_id(record["store"])
        expected = record.get("expected") or []
        answer = (record.get("answers") or {}).get(answer_key(chain.id))
        entry = {"page": str(path.relative_to(directory)), "store": chain.id,
                 "parser": score_offers(record.get("parser") or [], expected)}
        if answer is None:
            report["unanswered"].append(entry["page"])
        else:
            offers, reviews = offers_from_result(answer["result"], page, chain, answer.get("model", ""))
            entry["vision"] = score_offers(offers, expected)
            entry["vision"]["review"] = len(reviews)
        report["pages"].append(entry)
        totals = report["stores"].setdefault(chain.id, {
            "pages": 0, "parser": dict.fromkeys(SUMMED, 0), "vision": dict.fromkeys(SUMMED + ("review",), 0)})
        totals["pages"] += 1
        for side in ("parser", "vision"):
            if side in entry:
                for key in totals[side]:
                    totals[side][key] += entry[side].get(key, 0)
    for totals in report["stores"].values():
        for side in ("parser", "vision"):
            totals[side].update(rates(totals[side]))
    return report


def _pct(value) -> str:
    return "—" if value is None else f"{round(value * 100)}%"


def format_report(report: dict) -> str:
    rows = [
        f"Golden pages, prompt v{report['promptVersion']}",
        "",
        "| Store | Pages | Printed | Vision found | Vision recall | Vision precision | Vision price ok "
        "| Vision pack size | Vision review | Parser recall | Parser precision | Parser price ok |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for store_id, totals in sorted(report["stores"].items()):
        v, p = totals["vision"], totals["parser"]
        rows.append(
            f"| {by_id(store_id).label} | {totals['pages']} | {v['expected'] or p['expected']} | {v['found']} "
            f"| {_pct(v['recall'])} | {_pct(v['precision'])} | {_pct(v['price'])} | {_pct(v['size'])} "
            f"| {v['review']} | {_pct(p['recall'])} | {_pct(p['precision'])} | {_pct(p['price'])} |"
        )
    if report["unanswered"]:
        rows += ["", f"No v{report['promptVersion']} answer yet (run `eval_vision.py read`): "
                 + ", ".join(report["unanswered"])]
    return "\n".join(rows) + "\n"


def baseline_from(report: dict) -> dict:
    return {store_id: {metric: totals["vision"][metric] for metric in METRICS}
            for store_id, totals in sorted(report["stores"].items())}


def regressions(report: dict, baseline: dict, tolerance: float = TOLERANCE) -> list[str]:
    problems = []
    for store_id, wanted in baseline.items():
        current = (report["stores"].get(store_id) or {}).get("vision") or {}
        for metric, floor in wanted.items():
            value = current.get(metric)
            if floor is not None and (value is None or value < floor - tolerance):
                problems.append(f"{store_id} {metric}: {_pct(value)} < baseline {_pct(floor)}")
    return problems


# --- command line ---------------------------------------------------------------------------------

def _download(url: str) -> bytes:
    response = requests.get(url, headers=HEADERS, timeout=180)
    response.raise_for_status()
    return response.content


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="capture one booklet page as a golden page")
    add.add_argument("--store", required=True)
    add.add_argument("--name", required=True, help="file name without extension")
    add.add_argument("--page", type=int, required=True, help="1-based page number")
    source = add.add_mutually_exclusive_group(required=True)
    source.add_argument("--pdf", help="PDF URL or local path")
    source.add_argument("--image", help="page image URL or local path (no text layer)")
    add.add_argument("--source", help="booklet source as the feed records it (default: --pdf/--image)")
    add.add_argument("--feed", type=Path, help="parser feed to take the page's published offers from")
    add.add_argument("--campaign", default="", help="campaign name for the page metadata")
    add.add_argument("--campaign-id", default="golden")

    read = commands.add_parser("read", help="ask Gemini for pages without an answer")
    read.add_argument("--store")
    read.add_argument("--refresh", action="store_true", help="read pages again even when answered")

    score = commands.add_parser("score", help="score vision and parser against the checked offers")
    score.add_argument("--store")
    score.add_argument("--json", action="store_true", help="print the full report as JSON")
    score.add_argument("--write-baseline", action="store_true",
                       help="record the vision scores the tests must not fall below")

    args = parser.parse_args(argv)
    if args.command == "add":
        location = args.pdf or args.image
        content = Path(location).read_bytes() if Path(location).is_file() else _download(location)
        if args.pdf:
            image, words = capture_pdf_page(content, args.page)
        else:
            image, words = to_jpeg(content), []
        booklet_source = args.source or location
        parser_list = parser_offers(args.feed, booklet_source, args.page) if args.feed else []
        meta = {"campaign": args.campaign or args.campaign_id, "campaignId": args.campaign_id,
                "source": booklet_source, "validFrom": None, "validUntil": None}
        path = add_page(args.store, args.name, meta, args.page, image, words, parser_list, booklet_source)
        print(f"{path.relative_to(ROOT)}: {len(words)} words, {len(parser_list)} parser offers")
        return 0
    if args.command == "read":
        print(f"Answered {read_pages(store=args.store, refresh=args.refresh)} page(s)")
        return 0

    report = score_pages(store=args.store)
    print(json.dumps(report, ensure_ascii=False, indent=1) if args.json else format_report(report))
    if args.write_baseline:
        with open(BASELINE, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(baseline_from(report), indent=1) + "\n")
        print(f"Baseline written to {BASELINE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
