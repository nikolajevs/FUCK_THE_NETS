#!/usr/bin/env python3
"""Collect Mego Latvia promotional offers from its weekly booklets.

Mego lists its booklets on https://mego.lv/akcijas-un-piedavajumi/ (read
through the WordPress API) with a PDF and an "Aktuālais periods" line per
promotion. This script finds the current booklets and their periods; the
shared booklet vision engine (``scripts/booklet_vision.py``) reads the
pages. Mego's registry ``extractor`` is ``"vision"``: there is no layout
parser, and a page the daily quota has not reached yet adds nothing until
it is read.
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path

import requests

try:
    import pymupdf as fitz
except ImportError:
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

STORE = by_id("mego")
IMG_DIR = Path("data/mego-img")

OFFERS_PAGE = "https://mego.lv/akcijas-un-piedavajumi/"
WP_API = "https://mego.lv/wp-json/wp/v2/pages?slug=akcijas-un-piedavajumi"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LatviaOffersBot/1.0; +https://github.com/nikolajevs/FUCK_THE_NETS)"
}
OUT = Path("data/mego-offers.json")


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def parse_period(text: str, today: date | None = None) -> tuple[str | None, str | None]:
    """Parse Latvian date ranges like '30.11. – 06.12.' or '30.11.2026 – 06.12.2026'."""
    today = today or date.today()
    text = text.replace("&#8211;", "–").replace("&ndash;", "–")
    m = re.search(
        r"(\d{1,2})\.(\d{1,2})\.?(?:\s*(\d{4}))?\s*[–—-]\s*(\d{1,2})\.(\d{1,2})\.?(?:\s*(\d{4}))?",
        text,
    )
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    year2 = int(y2) if y2 else today.year
    year1 = int(y1) if y1 else (year2 - 1 if int(m2) < int(m1) else year2)
    try:
        start = date(year1, int(m1), int(d1))
        end = date(year2, int(m2), int(d2))
        return start.isoformat(), end.isoformat()
    except ValueError:
        return None, None


def discover_booklets(sess: requests.Session) -> list[dict]:
    """Discover active PDF booklets from the WordPress offers page."""
    r = sess.get(WP_API, timeout=30)
    r.raise_for_status()
    pages = r.json()
    if not pages:
        raise RuntimeError("No offers page found via WP API")
    html = pages[0].get("content", {}).get("rendered", "")
    # Unescape JSON-embedded URLs
    cleaned = html.replace("\\/", "/")

    booklets: list[dict] = []
    # Match promotion cards with PDF source
    for block in re.finditer(
        r'data-promotion="([^"]+)".*?source["\s:]+["\']?(https://mego\.lv/wp-content/uploads/[^"\']+\.pdf)',
        cleaned,
        re.DOTALL | re.IGNORECASE,
    ):
        promo_id = block.group(1)
        pdf_url = block.group(2)
        # Try to find nearby title and period
        title_m = re.search(r"<h3>([^<]+)</h3>", cleaned[max(0, block.start() - 800) : block.start()])
        period_m = re.search(
            r"Aktuālais periods:\s*([^<]+)",
            cleaned[max(0, block.start() - 800) : block.end() + 200],
            re.IGNORECASE,
        )
        name = title_m.group(1).strip() if title_m else promo_id
        period_text = period_m.group(1).strip() if period_m else ""
        valid_from, valid_until = parse_period(period_text)
        booklets.append(
            {
                "id": promo_id,
                "name": name,
                "pdf": pdf_url,
                "validFrom": valid_from,
                "validUntil": valid_until,
                "periodText": period_text,
            }
        )

    # Fallback: any PDF links
    if not booklets:
        for pdf in sorted(set(re.findall(r"https://mego\.lv/wp-content/uploads/[^\s\"<>]+\.pdf", cleaned))):
            booklets.append(
                {
                    "id": Path(pdf).stem.lower(),
                    "name": Path(pdf).stem,
                    "pdf": pdf,
                    "validFrom": None,
                    "validUntil": None,
                    "periodText": "",
                }
            )
    return booklets


def main() -> None:
    if fitz is None:
        print("PyMuPDF not installed. Run: pip install pymupdf", file=sys.stderr)
        sys.exit(1)

    sess = session()
    print("Discovering Mego booklets...")
    booklets = discover_booklets(sess)
    if not booklets:
        raise RuntimeError("No Mego booklets discovered")

    print(f"Found {len(booklets)} booklet(s):")
    for b in booklets:
        print(f"  - {b['name']} [{b.get('validFrom')} – {b.get('validUntil')}] {b['pdf']}")

    all_offers: list[dict] = []
    all_review: list[dict] = []
    catalogues = []

    today = date.today().isoformat()
    with HybridReader(STORE, IMG_DIR) as engine:
        for booklet in booklets:
            # Prefer main weekly booklets
            if "zem-zem" in booklet["pdf"].lower() and len(booklets) > 1:
                # Skip long-running static catalogues for first version
                continue
            if booklet.get("validUntil") and booklet["validUntil"] < today:
                # mego.lv keeps ended booklets listed for a while; downloading them
                # would only re-parse expired prices and re-save their photos.
                print(f"Skipping ended booklet {booklet['name']} (until {booklet['validUntil']})")
                continue
            print(f"Downloading {booklet['pdf']} ...")
            r = sess.get(booklet["pdf"], timeout=60)
            r.raise_for_status()
            offers, review, vision = engine.read(
                r.content, meta_for_booklet(booklet, booklet["pdf"]))
            all_offers.extend(offers)
            all_review.extend(review)
            catalogues.append(
                {
                    **booklet,
                    "verifiedOffers": len(offers),
                    "reviewOffers": len(review),
                    "complete": len(offers) > 0,
                    **vision,
                }
            )

    # Deduplicate by offerId
    unique = {o["offerId"]: o for o in all_offers}
    offers = sorted(unique.values(), key=lambda x: (x["name"].casefold(), x["price"]))
    unique_rev = {o["offerId"]: o for o in all_review}
    review_offers = sorted(unique_rev.values(), key=lambda x: x["name"].casefold())

    # Reuse Maxima product grouping for now
    products = build_product_groups(offers) if offers else []
    prune_images(IMG_DIR, {o["image"] for o in offers if o.get("image")})

    observed_at = datetime.now().astimezone()
    payload = {
        "source": OFFERS_PAGE,
        "store": "mego",
        "updatedAt": observed_at.isoformat(timespec="seconds"),
        "catalogues": catalogues,
        "offers": offers,
        "reviewOffers": review_offers,
        "summary": {
            "offerVariants": len(offers),
            "uniqueProducts": len(products),
            "reviewOffers": len(review_offers),
            "catalogues": len(catalogues),
        },
    }

    write_feed(OUT, payload)
    print(f"Saved {len(offers)} offers → {OUT}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Mego scraper failed: {exc}", file=sys.stderr)
        raise
