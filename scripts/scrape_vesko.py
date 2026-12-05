#!/usr/bin/env python3
"""Collect Vesko Latvia (veskoveikals.lv) promotional offers from its PDF booklet.

Vesko publishes a monthly booklet ("Vesko buklets") linked from the
``#akcijas`` section of https://veskoveikals.lv/ as
``/booklets/<id>/lv/pdf_download`` with a printed validity period
(``02.11.-29.11.2026.``). This script finds the booklet covering today and
its period; the shared booklet vision engine (``scripts/booklet_vision.py``)
reads the pages. Vesko's registry ``extractor`` is ``"vision"``: there is no
layout parser, and a page the daily quota has not reached yet adds nothing
until it is read.
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

import requests

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    from scripts.product_identity import build_product_groups
    from scripts.common import write_feed
    from scripts.booklet_vision import HybridReader, meta_for_booklet
    from scripts.booklet_images import prune_images
    from scripts.stores import by_id
except ModuleNotFoundError:
    from product_identity import build_product_groups
    from common import write_feed
    from booklet_vision import HybridReader, meta_for_booklet
    from booklet_images import prune_images
    from stores import by_id

STORE = by_id("vesko")

BASE = "https://veskoveikals.lv"
HOME = BASE + "/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "lv-LV,lv;q=0.9,en;q=0.8",
}
OUT = Path("data/vesko-offers.json")
IMG_DIR = Path("data/vesko-img")

BOOKLET_RE = re.compile(
    r'id="bookletModal\d+".*?class="date-title">\s*([^<]+?)\s*</div>.*?'
    r'href="(/booklets/\d+/lv/pdf_download)"', re.S)
PERIOD_RE = re.compile(
    r"(\d{1,2})\.(\d{1,2})\.?(?:\s*(\d{4}))?\s*[–—-]\s*(\d{1,2})\.(\d{1,2})\.?(?:\s*(\d{4}))?")


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def parse_period(text: str, today: date | None = None) -> tuple[str | None, str | None]:
    today = today or date.today()
    m = PERIOD_RE.search(text or "")
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    year2 = int(y2) if y2 else today.year
    year1 = int(y1) if y1 else (year2 - 1 if int(m2) < int(m1) else year2)
    try:
        return date(year1, int(m1), int(d1)).isoformat(), date(year2, int(m2), int(d2)).isoformat()
    except ValueError:
        return None, None


def discover_booklets(sess: requests.Session) -> list[dict]:
    r = sess.get(HOME, timeout=60)
    r.raise_for_status()
    booklets: list[dict] = []
    seen: set[str] = set()
    for m in BOOKLET_RE.finditer(r.text):
        period_text = m.group(1).strip()
        pdf = urljoin(BASE, m.group(2))
        if pdf in seen:
            continue
        seen.add(pdf)
        bid = re.search(r"/booklets/(\d+)/", pdf).group(1)
        valid_from, valid_until = parse_period(period_text)
        booklets.append({
            "id": "vesko-" + bid,
            "name": "Vesko buklets",
            "pdf": pdf,
            "periodText": period_text,
            "validFrom": valid_from,
            "validUntil": valid_until,
        })
    return booklets


def main() -> None:
    if fitz is None:
        print("PyMuPDF not installed. Run: pip install pymupdf", file=sys.stderr)
        sys.exit(1)
    sess = session()
    print("Discovering Vesko booklets...")
    booklets = discover_booklets(sess)
    if not booklets:
        raise RuntimeError("No Vesko booklets discovered")
    # keep the booklet whose period covers today, else the first (current) one
    # unless its printed period has already ended
    today = date.today().isoformat()
    active = [b for b in booklets if b.get("validFrom") and b.get("validUntil")
              and b["validFrom"] <= today <= b["validUntil"]]
    chosen = active or [b for b in booklets[:1]
                        if not (b.get("validUntil") and b["validUntil"] < today)]
    print(f"Found {len(booklets)} booklet(s); using {len(chosen)}")

    all_offers, all_review, catalogues = [], [], []
    with HybridReader(STORE, IMG_DIR) as engine:
        for booklet in chosen:
            print(f"Downloading {booklet['pdf']} [{booklet.get('validFrom')} – {booklet.get('validUntil')}]")
            r = sess.get(booklet["pdf"], timeout=120)
            r.raise_for_status()
            offers, review, vision = engine.read(
                r.content, meta_for_booklet(booklet, booklet["pdf"]))
            all_offers.extend(offers)
            all_review.extend(review)
            catalogues.append({
                "id": booklet["id"], "name": booklet["name"], "source": booklet["pdf"],
                "validFrom": booklet.get("validFrom"), "validUntil": booklet.get("validUntil"),
                "verifiedOffers": len(offers), "reviewOffers": len(review),
                "complete": len(offers) > 0,
                **vision,
            })

    unique = {o["offerId"]: o for o in all_offers}
    offers = sorted(unique.values(), key=lambda x: (x["name"].casefold(), x["price"]))
    unique_rev = {o["offerId"]: o for o in all_review}
    reviews = sorted(unique_rev.values(), key=lambda x: x["name"].casefold())
    products = build_product_groups(offers) if offers else []
    prune_images(IMG_DIR, {o["image"] for o in offers if o.get("image")})

    payload = {
        "source": HOME,
        "store": "vesko",
        "updatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "catalogues": catalogues,
        "offers": offers,
        "reviewOffers": reviews,
        "summary": {
            "offerVariants": len(offers), "uniqueProducts": len(products),
            "reviewOffers": len(reviews), "catalogues": len(catalogues),
        },
    }
    write_feed(OUT, payload)
    print(f"Saved {len(offers)} offers ({len(reviews)} review) → {OUT}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Vesko scraper failed: {exc}", file=sys.stderr)
        raise