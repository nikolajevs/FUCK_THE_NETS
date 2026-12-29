#!/usr/bin/env python3
"""Collect Maxima campaigns and brochures and merge identical products.

Campaign web pages and the PALDIES catalogue are read from their HTML.
Brochure PDFs are read page by page by the booklet vision engine
(scripts/booklet_vision.py); pages it has not read yet add nothing until
the free Gemini quota or the local Qwen step reaches them.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

try:
    from scripts.product_identity import build_product_groups, product_identity
except ModuleNotFoundError:  # Running the file directly from the scripts/ directory.
    from product_identity import build_product_groups, product_identity

try:
    from scripts.common import period_dates, fold, write_feed
except ModuleNotFoundError:
    from common import period_dates, fold, write_feed

try:
    from scripts.booklet_images import prune_images
    from scripts.booklet_vision import HybridReader
    from scripts.stores import by_id
except ModuleNotFoundError:  # Running the file directly from the scripts/ directory.
    from booklet_images import prune_images
    from booklet_vision import HybridReader
    from stores import by_id

BROCHURES_URL = "https://www.maxima.lv/bukleti/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LatviaOffersBot/1.0; +https://github.com/nikolajevs/FUCK_THE_NETS)"
}
OUT = Path("data/offers.json")
STORE = by_id("maxima")
PDF_IMG_DIR = Path("data/maxima-img")
PALDIES_PAGE_URL = "https://www.maxima.lv/piedavajumi/"
PALDIES_CATALOG_ID = "maxima-paldies-catalogue"
PALDIES_CATALOG_NAME = "Piedāvājumi ar PALDIES karti"
PALDIES_PAGE_SIZE = 75

CAMPAIGNS = [
    {
        "id": "maxima-weekly",
        "name": "Iknedēļas piedāvājums",
        "url": "https://www.maxima.lv/piedavajumi/",
    },
    {
        "id": "maxima-well-done-premium",
        "name": "Well Done Premium",
        "url": "https://www.maxima.lv/premium",
    },
]

PRICE_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,3})(?:[,.]\s*|\s+)(\d{2})(?!\d)")
MULTI_BUY_RE = re.compile(r"\b\d+\s*\+\s*\d+\b|\b(?:pērkot|iegādājoties|saņemot)\b", re.IGNORECASE)
DISCOUNT_RE = re.compile(r"-\s*(\d{1,2})\s*%")
MONTHS = {
    "janvāris": 1, "janv": 1, "februāris": 2, "febr": 2,
    "marts": 3, "mar": 3, "aprīlis": 4, "apr": 4,
    "maijs": 5, "mai": 5, "jūnijs": 6, "jūn": 6,
    "jūlijs": 7, "jūl": 7, "augusts": 8, "aug": 8,
    "septembris": 9, "sept": 9, "septem": 9, "oktobris": 10, "okt": 10,
    "novembris": 11, "nov": 11, "decembris": 12, "dec": 12,
}
MONTH_PATTERN = "|".join(sorted((re.escape(k) for k in MONTHS), key=len, reverse=True))
IGNORED_NAMES = {"not found", "paldies", "image", "maxima"}
IGNORED_PROMOTIONS = {
    "adventes kalendāriem",
    "rotaļlietām (izņemot konstruktoriem lego)",
}
LATVIAN_DIACRITICS = "āčēģīķļņšūž"
CP1251_UTF8_MOJIBAKE_MARKERS = tuple(
    character.encode("utf-8").decode("cp1251")
    for character in LATVIAN_DIACRITICS + LATVIAN_DIACRITICS.upper()
)
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def repair_cp1251_utf8_mojibake(text: str) -> str:
    """Repair UTF-8 Latvian letters that were mistakenly decoded as CP1251."""
    if not any(marker in text for marker in CP1251_UTF8_MOJIBAKE_MARKERS):
        return text
    try:
        repaired = text.encode("cp1251").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text

    # Require a real Latvian diacritic and fewer Cyrillic characters after the
    # reversible conversion, so ordinary Cyrillic product names stay intact.
    if (
        not any(character in repaired.casefold() for character in LATVIAN_DIACRITICS)
        or len(CYRILLIC_RE.findall(repaired)) >= len(CYRILLIC_RE.findall(text))
    ):
        return text
    return repaired


def product_id(name: str, unit: str | None = None) -> str:
    raw = unicodedata.normalize("NFKD", f"{name} {unit or ''}").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")[:100]


def prices_from(text: str) -> list[float]:
    """Read shelf prices, excluding €/kg and €/l unit prices."""
    # Some PDFs print two unit prices in one parenthesis but attach the
    # €/kg label only to the second value, e.g. "(12,48 19,98 €/kg)".
    # Remove both only when a separate shelf-price token remains outside it.
    unit_pair = re.search(
        r"\(\s*\d{1,3}[,.]\s*\d{2}\s*(?:[;,]\s*|\s+)"
        r"\d{1,3}[,.]\s*\d{2}\s*€\s*/\s*"
        r"(?:kg|l|100\s*g|100\s*ml|gab\.?|pcs?|rull\w*|pāri|pāris)\b[^)]*\)",
        text,
        flags=re.IGNORECASE,
    )
    if unit_pair:
        without_unit_pair = text[:unit_pair.start()] + " " + text[unit_pair.end():]
        if PRICE_TOKEN_RE.search(without_unit_pair):
            text = without_unit_pair

    cleaned = re.sub(
        r"(?<!\d)\d{1,3}[,.]\s*\d{2}\s*€\s*/\s*(?:kg|l|100\s*g|100\s*ml|gab\.?|pcs?|rull\w*|pāri|pāris)\b",
        " ", text, flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\([^)]*€\s*/\s*[^)]*\)", " ", cleaned)
    # Product sizes and pack quantities can resemble shelf prices:
    # 0,33L -> €0.33, 42gab -> €1.42, S7 17+kg -> €7.17,
    # and age/size ranges such as "3 12+" or "35-38, 39-42".
    cleaned = re.sub(
        r"\bS\s*\d{1,2}\s+\d{1,2}(?:\s*[-–]\s*\d{1,2})?\s*\+?\s*kg\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b\d{1,3}(?:[,.]\s*\d{1,3})?\s*(?:kg|g|ml|l|gab\.?|gb)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b\d{1,2}\s+\d{1,2}\+(?!\d)", " ", cleaned)
    cleaned = re.sub(r"\b\d{2}\s*[-–]\s*\d{2}\b(?!\s*%)", " ", cleaned)
    # Pampers and other diaper packs encode size and weight as "S7 17+kg"
    # or "S5 11-17kg". Without removing this, "7 17" is falsely read as €7.17.
    cleaned = re.sub(
        r"\bS\s*\d{1,2}\s+\d{1,2}(?:\s*[-–]\s*\d{1,2})?\s*\+?\s*kg\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    values = [
        int(euros) + int(cents) / 100
        for euros, cents in PRICE_TOKEN_RE.findall(cleaned)
    ]
    result: list[float] = []
    for value in values:
        if 0.01 <= value <= 9999 and value not in result:
            result.append(round(value, 2))
    return result


def offer_dates(text: str, today: date | None = None) -> tuple[str | None, str | None]:
    """Parse Latvian campaign date ranges, including end-year dates across New Year."""
    today = today or date.today()
    text = " ".join(text.replace("\xa0", " ").split()).casefold()

    match = re.search(
        rf"(?P<d1>\d{{1,2}})\.?\s*(?P<m1>{MONTH_PATTERN})\.?\s*[-–—]\s*"
        rf"(?P<d2>\d{{1,2}})\.?\s*(?P<m2>{MONTH_PATTERN})\.?",
        text,
    )
    if match:
        d1, m1, d2, m2 = match.group("d1", "m1", "d2", "m2")
        month1, month2 = MONTHS[m1.rstrip(".")], MONTHS[m2.rstrip(".")]
    else:
        match = re.search(
            rf"(?P<d1>\d{{1,2}})\.?\s*[-–—]\s*(?P<d2>\d{{1,2}})\.?\s*"
            rf"(?P<m>{MONTH_PATTERN})\.?",
            text,
        )
        if match:
            d1, d2, month_name = match.group("d1", "d2", "m")
            month1 = month2 = MONTHS[month_name.rstrip(".")]
        else:
            match = re.search(
                r"(?P<d1>\d{1,2})\.(?P<m1>\d{1,2})\.?\s*[-–—]\s*"
                r"(?P<d2>\d{1,2})\.(?P<m2>\d{1,2})\.?",
                text,
            )
            if not match:
                return None, None
            d1, m1, d2, m2 = match.group("d1", "m1", "d2", "m2")
            month1, month2 = int(m1), int(m2)

    # In Latvian catalogues the year is often printed only after the end date:
    # "17.11. - 04.01.2027". Treat it as the end year, not the start year.
    end_year_match = re.search(r"\b(20\d{2})\b", text[match.end():match.end() + 12])
    start_year_match = re.search(r"\b(20\d{2})\b", text[:match.start()])
    if end_year_match:
        year2 = int(end_year_match.group(1))
        year1 = year2 - (1 if month2 < month1 else 0)
    elif start_year_match:
        year1 = int(start_year_match.group(1))
        year2 = year1 + (1 if month2 < month1 else 0)
    else:
        return period_dates(d1, month1, None, d2, month2, None, today)

    try:
        start_date = date(year1, month1, int(d1))
        end_date = date(year2, month2, int(d2))
    except ValueError:
        return None, None
    if end_date < start_date:
        return None, None
    return start_date.isoformat(), end_date.isoformat()

def campaign_dates_from_soup(
    soup: BeautifulSoup,
    page_text: str,
    campaign_name: str,
    today: date | None = None,
) -> tuple[str | None, str | None]:
    """Prefer dates from the smallest DOM container holding the exact campaign heading."""
    candidates: list[tuple[int, int, tuple[str | None, str | None]]] = []
    for text_node in soup.find_all(
        string=lambda value: value and campaign_name.casefold() in str(value).casefold()
    ):
        node = text_node.parent
        for depth in range(1, 8):
            if not isinstance(node, Tag):
                break
            container_text = node.get_text(" ", strip=True)
            if len(container_text) <= 500:
                title_match = re.search(re.escape(campaign_name), container_text, flags=re.IGNORECASE)
                if title_match:
                    tail = container_text[title_match.end():title_match.end() + 140]
                    dates = offer_dates(tail, today=today)
                    if dates != (None, None):
                        candidates.append((len(container_text), depth, dates))
            node = node.parent
    if candidates:
        return min(candidates, key=lambda item: (item[0], item[1]))[2]

    # The weekly product listing itself may include the current date range.
    matches = list(re.finditer(re.escape(campaign_name), page_text, flags=re.IGNORECASE))
    for match in matches:
        dates = offer_dates(page_text[match.end():match.end() + 100], today=today)
        if dates != (None, None):
            return dates
    return None, None


def campaign_index_metadata(
    soup: BeautifulSoup,
    campaign_name: str,
    today: date | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve dates and brochure URL using campaign headings or nearby brochure links."""
    candidates: list[tuple[int, int, str | None, str | None, str | None]] = []

    # First inspect the heading and its nearest card-like ancestors.
    for heading in soup.find_all(
        lambda tag: isinstance(tag, Tag)
        and tag.name in {"h1", "h2", "h3", "h4", "p"}
        and campaign_name.casefold() in tag.get_text(" ", strip=True).casefold()
    ):
        node: Tag | None = heading
        for depth in range(1, 9):
            if not isinstance(node, Tag):
                break
            container_text = node.get_text(" ", strip=True)
            if len(container_text) <= 900 and campaign_name.casefold() in container_text.casefold():
                title_match = re.search(re.escape(campaign_name), container_text, flags=re.IGNORECASE)
                tail = container_text[title_match.end():title_match.end() + 220] if title_match else ""
                valid_from, valid_until = offer_dates(tail, today=today)
                detail_url = next(
                    (
                        urljoin(BROCHURES_URL, anchor["href"])
                        for anchor in node.find_all("a", href=True)
                        if "/bukleti/" in anchor["href"]
                    ),
                    None,
                )
                if detail_url or valid_from or valid_until:
                    candidates.append(
                        (len(container_text), depth, valid_from, valid_until, detail_url)
                    )
            node = node.parent if isinstance(node.parent, Tag) else None

    # Some Maxima page versions place "Lasīt" outside the heading wrapper.
    # Walk upward from every brochure link and test its surrounding card text.
    for anchor in soup.find_all("a", href=True):
        if "/bukleti/" not in anchor.get("href", ""):
            continue
        node: Tag | None = anchor
        for depth in range(1, 9):
            if not isinstance(node, Tag):
                break
            container_text = node.get_text(" ", strip=True)
            if len(container_text) <= 900 and campaign_name.casefold() in container_text.casefold():
                title_match = re.search(re.escape(campaign_name), container_text, flags=re.IGNORECASE)
                tail = container_text[title_match.end():title_match.end() + 220] if title_match else ""
                valid_from, valid_until = offer_dates(tail, today=today)
                candidates.append((
                    len(container_text),
                    depth,
                    valid_from,
                    valid_until,
                    urljoin(BROCHURES_URL, anchor["href"]),
                ))
            node = node.parent if isinstance(node.parent, Tag) else None

    if not candidates:
        return None, None, None
    _, _, valid_from, valid_until, detail_url = min(
        candidates,
        key=lambda item: (item[0], item[1], item[4] is None),
    )
    return valid_from, valid_until, detail_url

def store_formats_from_text(text: str) -> list[str]:
    """Return only formats explicitly named in the campaign's store-scope sentence."""
    formats: set[str] = set()
    for match in re.finditer(r"\bMAXIMA\b", text, flags=re.IGNORECASE):
        segment = text[match.end():match.end() + 180]
        store_word = re.search(r"\bveikal\w*", segment, flags=re.IGNORECASE)
        if not store_word:
            continue
        scope_text = segment[:store_word.start()].upper()
        formats.update(re.findall(r"(?<![A-Z])(?:XXX|XX|X)(?![A-Z])", scope_text))
    return [fmt for fmt in ("X", "XX", "XXX") if fmt in formats]


def fetch_campaign_store_formats(
    session: requests.Session,
    detail_url: str | None,
) -> tuple[list[str], str | None]:
    if not detail_url:
        return [], None
    try:
        response = session.get(detail_url, headers=HEADERS, timeout=25)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        formats = store_formats_from_text(soup.get_text(" ", strip=True))
        return formats, detail_url if formats else None
    except requests.RequestException as exc:
        print(
            f"Warning: could not verify store formats from {detail_url}: {exc}",
            file=sys.stderr,
        )
        return [], None


def has_paldies_marker(card: Tag) -> bool:
    for marker in card.find_all("img"):
        alt = (marker.get("alt") or "").strip().casefold()
        src = (marker.get("src") or marker.get("data-src") or "").casefold()
        if alt == "paldies" or "paldies" in Path(src.split("?", 1)[0]).name:
            return True
    return False


def image_url(img: Tag, base_url: str) -> str | None:
    for attribute in ("src", "data-src", "data-original"):
        value = img.get(attribute)
        if value:
            return urljoin(base_url, value)
    srcset = img.get("srcset")
    if srcset:
        first = srcset.split(",")[0].strip().split()[0]
        return urljoin(base_url, first)
    return None


def find_product_card(img: Tag) -> tuple[Tag, str, list[float]] | None:
    candidates: list[tuple[int, Tag, str, list[float]]] = []
    node: Tag | None = img
    for _ in range(8):
        if node is None:
            break
        card_text = node.get_text(" ", strip=True)
        image_count = len(node.find_all("img")) if isinstance(node, Tag) else 0
        prices = prices_from(card_text)
        if prices and len(card_text) < 1200 and 1 <= image_count <= 3:
            candidates.append((len(card_text), node, card_text, prices))
        node = node.parent if isinstance(node.parent, Tag) else None
    if not candidates:
        return None
    _, card, card_text, prices = min(candidates, key=lambda item: item[0])
    return card, card_text, prices


def price_quality(
    prices: list[float],
    card_text: str,
) -> tuple[float | None, float | None, int | None, list[str]]:
    """Return promo price, comparable price, printed/computed discount and issues."""
    issues: list[str] = []
    if not prices:
        return None, None, None, ["price_not_found"]

    price = prices[0]
    regular: float | None = None
    if len(prices) == 2:
        if prices[1] > price:
            regular = prices[1]
        elif MULTI_BUY_RE.search(card_text):
            # In multi-buy promotions, two extracted values may mean a bundle
            # price and a per-item price rather than promo/regular prices.
            issues.append("ambiguous_multi_buy_price_order")
        else:
            # PDF text order is not always visual order: separate price boxes
            # may be emitted regular-first even when the offer price is lower.
            price, regular = sorted(prices)
    elif len(prices) > 2:
        issues.append("ambiguous_multiple_price_values")

    printed_match = DISCOUNT_RE.search(card_text)
    printed_discount = int(printed_match.group(1)) if printed_match else None
    computed_discount = round((1 - price / regular) * 100) if regular else None

    if printed_discount is not None and computed_discount is not None:
        if abs(printed_discount - computed_discount) > 1:
            issues.append("discount_percent_mismatch")
        discount = printed_discount
    else:
        discount = printed_discount if printed_discount is not None else computed_discount

    if not 0.01 <= price <= 9999:
        issues.append("price_out_of_range")
    return price, regular, discount, issues


def stable_offer_id(
    campaign_id: str,
    canonical_product_id: str,
    image: str | None,
    product_source: str,
    store_formats: list[str],
    requires_paldies: bool,
    source_product_id: str | None = None,
) -> str:
    payload = "|".join([
        campaign_id,
        canonical_product_id,
        image or "",
        product_source,
        ",".join(store_formats),
        str(requires_paldies),
        source_product_id or "",
    ])
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def parse_campaign(
    session: requests.Session,
    campaign: dict,
    campaign_index: BeautifulSoup,
) -> tuple[list[dict], list[dict], dict]:
    response = session.get(campaign["url"], headers=HEADERS, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    valid_from, valid_until, detail_url = campaign_index_metadata(
        campaign_index, campaign["name"]
    )
    if not valid_from or not valid_until:
        page_dates = campaign_dates_from_soup(
            soup, page_text, campaign["name"]
        )
        valid_from = valid_from or page_dates[0]
        valid_until = valid_until or page_dates[1]

    store_formats, store_scope_source = fetch_campaign_store_formats(session, detail_url)
    offers_by_id: dict[str, dict] = {}
    reviews_by_id: dict[str, dict] = {}

    for img in soup.find_all("img"):
        name = repair_cp1251_utf8_mojibake((img.get("alt") or "").strip())
        if len(name) < 4 or name.casefold() in IGNORED_NAMES | IGNORED_PROMOTIONS:
            continue

        card_result = find_product_card(img)
        if not card_result:
            continue
        card, card_text, prices = card_result
        price, regular, discount, price_issues = price_quality(prices, card_text)
        if price is None:
            continue

        requires_paldies = has_paldies_marker(card)
        card_link = card.find("a", href=True)
        product_source = urljoin(campaign["url"], card_link["href"]) if card_link else campaign["url"]
        image = image_url(img, campaign["url"])
        identity = product_identity(name)
        legacy_product_id = product_id(name)
        offer_id = stable_offer_id(
            campaign["id"],
            identity["canonicalProductId"],
            image,
            product_source,
            store_formats,
            requires_paldies,
        )
        quality = {
            "priceStatus": "review" if price_issues else "verified",
            "dateStatus": "verified" if valid_from and valid_until else "unknown",
            "storeScopeStatus": "verified" if store_formats else "unknown",
            "issues": price_issues,
        }
        offer = {
            "offerId": offer_id,
            "sourceId": campaign["id"],
            "productId": legacy_product_id,
            "canonicalProductId": identity["canonicalProductId"],
            "identityKey": identity["identityKey"],
            "packageSize": identity["packageSize"],
            "name": name,
            "brand": None,
            "image": image,
            "price": price,
            "regularPrice": regular,
            "paldiesPrice": price if requires_paldies else None,
            "priceWithoutPaldies": regular if requires_paldies else None,
            "unit": None,
            "discountPercent": discount,
            "requiresPaldies": requires_paldies,
            "paldis": requires_paldies,
            "validFrom": valid_from,
            "validUntil": valid_until,
            "city": None,
            "store": "Maxima",
            "storeFormats": store_formats,
            "storeScopeSource": store_scope_source,
            "campaign": campaign["name"],
            "campaignSource": campaign["url"],
            "source": product_source,
            "checkedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "quality": quality,
        }

        # Duplicate image/title nodes within one campaign collapse to one offer variant.
        existing = offers_by_id.get(offer_id) or reviews_by_id.get(offer_id)
        if existing and existing["quality"]["priceStatus"] == "verified" and quality["priceStatus"] == "review":
            continue
        if quality["priceStatus"] == "review":
            reviews_by_id[offer_id] = offer
        else:
            offers_by_id[offer_id] = offer
            reviews_by_id.pop(offer_id, None)

    campaign_offers = sorted(
        offers_by_id.values(),
        key=lambda item: (item["name"].casefold(), item["price"]),
    )
    campaign_reviews = sorted(
        reviews_by_id.values(),
        key=lambda item: (item["name"].casefold(), item["price"]),
    )
    metadata = {
        "id": campaign["id"],
        "name": campaign["name"],
        "source": campaign["url"],
        "detailSource": detail_url,
        "validFrom": valid_from,
        "validUntil": valid_until,
        "storeFormats": store_formats,
        "storeScopeSource": store_scope_source,
        "verifiedOffers": len(campaign_offers),
        "reviewOffers": len(campaign_reviews),
    }
    return campaign_offers, campaign_reviews, metadata


def find_paldies_filter_id(soup: BeautifulSoup) -> str:
    """Find the official 'Ar PALDIES karti' filter instead of hard-coding its ID."""
    for field in soup.select('input[name="filters[]"]'):
        container = field.find_parent(class_="lv-filter-category") or field.parent
        label = container.get_text(" ", strip=True).casefold() if isinstance(container, Tag) else ""
        if "ar paldies karti" in label:
            value = str(field.get("value", "")).strip()
            if value:
                return value
    raise RuntimeError("Could not find the official 'Ar PALDIES karti' filter on Maxima offers page")


def parse_paldies_card(
    card: Tag,
    source_url: str,
    checked_at: str | None = None,
) -> dict:
    """Turn one product card from the PALDIES-filtered catalogue into an offer."""
    source_product_id = str(card.get("data-product-id") or "").strip() or None
    product_images = [
        img for img in card.find_all("img")
        if (img.get("alt") or "").strip()
        and (img.get("alt") or "").strip().casefold() not in {"paldies", "image", "maxima"}
    ]
    product_image = product_images[0] if product_images else None
    name = (product_image.get("alt") or "").strip() if product_image else ""
    if not name:
        name_node = card.select_one(".name, .title, h2, h3, h4")
        name = name_node.get_text(" ", strip=True) if name_node else ""
    issues: list[str] = []
    if not name:
        name = f"Maxima PALDIES product {source_product_id or 'unknown'}"
        issues.append("product_name_not_found")
    name = repair_cp1251_utf8_mojibake(name)
    if not source_product_id:
        issues.append("source_product_id_missing")

    card_text = card.get_text(" ", strip=True)
    prices = prices_from(card_text)
    price, regular, discount, price_issues = price_quality(prices, card_text)
    issues.extend(price_issues)

    valid_from, valid_until = offer_dates(str(card.get("data-dates-interval") or ""))
    has_marker = has_paldies_marker(card)
    classes = card.get("class", [])
    source_marks_paldies = "paldies-card" in classes
    if not has_marker and not source_marks_paldies:
        issues.append("paldies_marker_missing")

    image = image_url(product_image, PALDIES_PAGE_URL) if product_image else None
    identity = product_identity(name)
    legacy_product_id = product_id(name)
    offer_id = stable_offer_id(
        PALDIES_CATALOG_ID,
        identity["canonicalProductId"],
        image,
        source_url,
        [],
        True,
        source_product_id,
    )
    quality = {
        "priceStatus": "review" if issues else "verified",
        "dateStatus": "verified" if valid_from and valid_until else "unknown",
        "storeScopeStatus": "unknown",
        "issues": issues,
    }
    return {
        "offerId": offer_id,
        "sourceId": PALDIES_CATALOG_ID,
        "sourceProductId": source_product_id,
        "productId": legacy_product_id,
        "canonicalProductId": identity["canonicalProductId"],
        "identityKey": identity["identityKey"],
        "packageSize": identity["packageSize"],
        "name": name,
        "brand": None,
        "image": image,
        "price": price,
        "regularPrice": regular,
        "paldiesPrice": price,
        "priceWithoutPaldies": regular,
        "unit": None,
        "discountPercent": discount,
        "requiresPaldies": True,
        "paldis": True,
        "paldiesMarkerDetected": has_marker,
        "validFrom": valid_from,
        "validUntil": valid_until,
        "validityText": str(card.get("data-dates-interval") or "") or None,
        "city": None,
        "store": "Maxima",
        "storeFormats": [],
        "storeScopeSource": None,
        "campaign": PALDIES_CATALOG_NAME,
        "campaignSource": source_url,
        "source": source_url,
        "checkedAt": checked_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "quality": quality,
    }


def collect_paldies_catalog(
    session: requests.Session,
) -> tuple[list[dict], list[dict], dict]:
    """Collect every product exposed by Maxima's PALDIES card filter, across all pages."""
    page_response = session.get(PALDIES_PAGE_URL, headers=HEADERS, timeout=30)
    page_response.raise_for_status()
    page_soup = BeautifulSoup(page_response.text, "html.parser")
    filter_id = find_paldies_filter_id(page_soup)

    limit_options = []
    limit_select = page_soup.find(id="filter_limit")
    if isinstance(limit_select, Tag):
        for option in limit_select.find_all("option"):
            try:
                value = int(option.get("value", ""))
                if 1 <= value <= PALDIES_PAGE_SIZE:
                    limit_options.append(value)
            except (TypeError, ValueError):
                continue
    page_size = max(limit_options) if limit_options else PALDIES_PAGE_SIZE

    sort_by = "newest"
    sort_select = page_soup.find(id="filter_sort_by")
    if isinstance(sort_select, Tag):
        selected = sort_select.find("option", selected=True)
        if isinstance(selected, Tag) and selected.get("value"):
            sort_by = str(selected["value"])
    hidden_sort = page_soup.select_one('#sales-filters-form input[name="sort_by"]')
    if isinstance(hidden_sort, Tag) and hidden_sort.get("value"):
        sort_by = str(hidden_sort["value"])

    ajax_input = page_soup.find(id="ajax-load-more-url")
    if not isinstance(ajax_input, Tag) or not ajax_input.get("value"):
        raise RuntimeError("Maxima PALDIES catalogue page does not expose its AJAX endpoint")
    ajax_url = urljoin(PALDIES_PAGE_URL, str(ajax_input["value"]))
    source_url = PALDIES_PAGE_URL + "?" + requests.compat.urlencode({"filters[]": filter_id})

    ajax_headers = {
        **HEADERS,
        "Referer": PALDIES_PAGE_URL,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }

    def fetch_page(offset: int) -> tuple[int, list[Tag]]:
        params = [
            ("filters[]", filter_id),
            ("sort_by", sort_by),
            ("limit", str(page_size)),
            ("ajax", "1"),
            ("offset", str(offset)),
        ]
        response = session.get(
            ajax_url,
            params=params,
            headers=ajax_headers,
            timeout=45,
        )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Maxima PALDIES AJAX response is not JSON at offset {offset}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("html"), str):
            raise RuntimeError(f"Maxima PALDIES AJAX response has an unexpected shape at offset {offset}")
        try:
            total_items = int(payload.get("totalItems", 0))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Maxima PALDIES AJAX response has no valid totalItems count") from exc
        if total_items <= 0:
            raise RuntimeError("Maxima PALDIES filter returned zero products; refusing to publish an empty catalogue")
        result_soup = BeautifulSoup(payload["html"], "html.parser")
        cards = [
            card for card in result_soup.select(".item.paldies-card")
            if isinstance(card, Tag)
        ]
        return total_items, cards

    first_total, first_cards = fetch_page(0)
    if not first_cards:
        raise RuntimeError("Maxima PALDIES catalogue returned no product cards on its first page")

    all_cards: list[Tag] = []
    seen_source_ids: set[str] = set()
    pages = 0
    observed_at = datetime.now().astimezone().isoformat(timespec="seconds")

    # Offsets are the parameter used by Maxima's own load-more endpoint.
    for offset in range(0, first_total, page_size):
        total_items, cards = (first_total, first_cards) if offset == 0 else fetch_page(offset)
        if total_items != first_total:
            raise RuntimeError(
                f"Maxima PALDIES total changed during collection ({first_total} -> {total_items}); retry next run"
            )
        expected_count = min(page_size, first_total - offset)
        if len(cards) != expected_count:
            raise RuntimeError(
                f"Incomplete PALDIES page at offset {offset}: expected {expected_count}, got {len(cards)}"
            )

        page_ids = [
            str(card.get("data-product-id") or "").strip()
            for card in cards
        ]
        if any(not item_id for item_id in page_ids):
            raise RuntimeError(f"PALDIES page at offset {offset} contains a card without data-product-id")
        if len(set(page_ids)) != len(page_ids):
            raise RuntimeError(f"PALDIES page at offset {offset} contains duplicate product IDs")
        overlap = seen_source_ids.intersection(page_ids)
        if overlap:
            raise RuntimeError(
                f"PALDIES pagination repeated {len(overlap)} products at offset {offset}; refusing partial catalogue"
            )

        seen_source_ids.update(page_ids)
        all_cards.extend(cards)
        pages += 1

    if len(seen_source_ids) != first_total:
        raise RuntimeError(
            f"PALDIES catalogue incomplete: server reports {first_total}, collected {len(seen_source_ids)} unique products"
        )

    offers: list[dict] = []
    reviews: list[dict] = []
    for card in all_cards:
        offer = parse_paldies_card(card, source_url, observed_at)
        if offer["quality"]["priceStatus"] == "verified":
            offers.append(offer)
        else:
            reviews.append(offer)

    metadata = {
        "id": PALDIES_CATALOG_ID,
        "name": PALDIES_CATALOG_NAME,
        "source": source_url,
        "apiSource": ajax_url,
        "filterName": "Ar PALDIES karti",
        "filterId": filter_id,
        "detailSource": None,
        "validFrom": None,
        "validUntil": None,
        "storeFormats": [],
        "storeScopeSource": None,
        "expectedOffers": first_total,
        "collectedProducts": len(all_cards),
        "pages": pages,
        "verifiedOffers": len(offers),
        "reviewOffers": len(reviews),
        "complete": len(seen_source_ids) == first_total,
    }
    return offers, reviews, metadata


def _catalogue_id(title: str) -> str:
    folded = title.casefold()
    if "iknedēļas piedāvājums" in folded:
        return "maxima-weekly"
    if "well done premium" in folded:
        return "maxima-well-done-premium"
    if "grāmatu festivāls" in folded:
        return "maxima-book-festival"
    slug = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
    return f"maxima-catalogue-{slug or hashlib.sha1(title.encode()).hexdigest()[:8]}"


def discover_active_catalogues(
    session: requests.Session,
    index_soup: BeautifulSoup,
    today: date,
) -> list[dict]:
    """Discover every currently active brochure from Maxima's own catalogue index."""
    discovered: dict[str, dict] = {}
    for anchor in index_soup.find_all("a", href=True):
        detail_url = urljoin(BROCHURES_URL, anchor["href"])
        if "/bukleti/" not in detail_url or detail_url.rstrip("/") == BROCHURES_URL.rstrip("/"):
            continue

        candidates: list[tuple[int, int, Tag, str, str, str]] = []
        node: Tag | None = anchor
        for depth in range(1, 10):
            node = node.parent if isinstance(node.parent, Tag) else None
            if node is None:
                break
            heading = node.find(["h1", "h2", "h3", "h4"])
            if not isinstance(heading, Tag):
                continue
            title = heading.get_text(" ", strip=True)
            card_text = node.get_text(" ", strip=True)
            if not title or len(card_text) > 1600:
                continue
            valid_from, valid_until = offer_dates(card_text, today=today)
            if valid_from and valid_until:
                candidates.append((len(card_text), depth, node, title, valid_from, valid_until))

        if not candidates or detail_url in discovered:
            continue
        _, _, card, title, valid_from, valid_until = min(
            candidates, key=lambda item: (item[0], item[1])
        )
        if not (valid_from <= today.isoformat() <= valid_until):
            continue

        try:
            response = session.get(detail_url, headers=HEADERS, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Warning: could not read active Maxima catalogue {detail_url}: {exc}", file=sys.stderr)
            continue

        detail_soup = BeautifulSoup(response.text, "html.parser")
        pdf_urls = list(dict.fromkeys(
            urljoin(detail_url, link["href"])
            for link in detail_soup.find_all("a", href=True)
            if ".pdf" in link["href"].casefold()
        ))
        detail_text = detail_soup.get_text(" ", strip=True)
        formats, scope_source = fetch_campaign_store_formats(session, detail_url)
        if not formats:
            explicit_format = re.search(r"\bMAXIMA\s+(XXX|XX|X)\b", detail_text, flags=re.IGNORECASE)
            if explicit_format:
                formats = [explicit_format.group(1).upper()]
                scope_source = detail_url

        store_match = re.search(
            r"MAXIMA\s+veikalā\s+(.{2,100}?)(?:\.|Preču daudzums|Atpakaļ|$)",
            detail_text,
            flags=re.IGNORECASE,
        )
        store_description = store_match.group(1).strip(" ,") if store_match else None
        city = "Roja" if store_description and "roj" in store_description.casefold() else None
        source_id = _catalogue_id(title)
        discovered[detail_url] = {
            "id": source_id,
            "name": title,
            "source": detail_url,
            "detailSource": detail_url,
            "pdfSources": pdf_urls,
            "validFrom": valid_from,
            "validUntil": valid_until,
            "storeFormats": formats,
            "storeScopeSource": scope_source or (detail_url if store_description else None),
            "storeDescription": store_description,
            "city": city,
            "verifiedOffers": 0,
            "reviewOffers": 0,
            "pdfPages": 0,
            "complete": bool(pdf_urls),
        }

    return sorted(discovered.values(), key=lambda item: (item["validFrom"], item["name"].casefold()))


def _catalogue_for_pdf_page(page_text: str, catalogues: list[dict], fallback: dict) -> dict:
    folded = page_text.casefold()
    book_mentions = len(re.findall(r"\bgrāmata\b", folded))
    if "grāmatu festivāls" in folded or book_mentions >= 2:
        match = next((item for item in catalogues if "grāmatu festivāls" in item["name"].casefold()), None)
        if match:
            return match
    if folded.count("well done premium") >= 1:
        match = next((item for item in catalogues if "well done premium" in item["name"].casefold()), None)
        if match:
            return match
    # A campaign that shares the PDF prints its own title on its pages, e.g.
    # "Maximāli izdevīgas brīvdienas" on the weekly PDF's last page.
    page_words = re.findall(r"[a-z0-9]+", fold(page_text))
    printed = [item for item in catalogues
               if item.get("id") != fallback.get("id")
               and len(title := re.findall(r"[a-z0-9]+", fold(item.get("name", "")))) >= 2
               and _title_printed(title, page_words)]
    if printed:
        return max(printed, key=lambda item: len(item.get("name", "")))
    return fallback


def _one_edit(a: str, b: str) -> bool:
    """Whether ``b`` is ``a`` with at most one letter added, dropped or changed."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _title_printed(title: list[str], words: list[str]) -> bool:
    """Whether the title's words are printed in a row among the page's words.

    The text layer may lose a letter drawn as artwork and split the word
    there ("Maximāli" printed as "ma imāli"), so a long word may differ by
    one letter and may be spread over two words.
    """
    def close(token: str, text: str) -> bool:
        return token == text or (len(token) >= 5 and _one_edit(token, text))

    for start in range(len(words)):
        position = start
        for token in title:
            if position < len(words) and close(token, words[position]):
                position += 1
            elif position + 1 < len(words) and close(token, words[position] + words[position + 1]):
                position += 2
            else:
                break
        else:
            return True
    return False


def vision_page_meta(primary: dict, related: list[dict], today: date):
    """Per-page campaign metadata for the vision engine: campaign, source and dates."""
    def meta_for(page_number: int, page_text: str) -> dict | None:
        # The weekly PDF repeats the standalone Black Friday campaign: skip it.
        if primary["id"] == "maxima-weekly" and re.search(
            r"black\s*friday|cenu\s+festivāls", page_text.casefold()
        ):
            return None
        page_catalogue = _catalogue_for_pdf_page(page_text, related, primary)
        page_dates = offer_dates(page_text, today=today)
        if page_dates != (None, None):
            valid_from, valid_until = page_dates
        elif "piedāvājumu periods var būt atšķirīgs" in page_text.casefold():
            valid_from, valid_until = None, None
        else:
            valid_from, valid_until = page_catalogue["validFrom"], page_catalogue["validUntil"]
        return {
            "campaign": page_catalogue["name"],
            "campaignId": page_catalogue["id"],
            "source": page_catalogue.get("pdfSources", [page_catalogue["source"]])[0],
            "validFrom": valid_from,
            "validUntil": valid_until,
        }
    return meta_for


def adapt_vision_items(items: list[dict], catalogues: list[dict], observed_at: str,
                       review: bool) -> None:
    """Give vision offers the fields Maxima's feed, PALDIES reconciliation and site use."""
    by_id_ = {catalogue["id"]: catalogue for catalogue in catalogues}
    for item in items:
        if item.get("priceSource") != "vision" or "sourceId" in item:
            continue
        catalogue = by_id_.get(item.get("campaignId"), {})
        # Maxima's loyalty card is PALDIES; Well Done Premium prices all need it.
        paldies = bool(item.get("requiresCard")) or catalogue.get("id") == "maxima-well-done-premium"
        identity = product_identity(item["name"])
        item.update({
            "sourceId": catalogue.get("id", item.get("campaignId")),
            "productId": product_id(item["name"]),
            "canonicalProductId": identity["canonicalProductId"],
            "identityKey": identity["identityKey"],
            "packageSize": item.get("packageSize") or identity["packageSize"],
            "requiresCard": paldies,
            "requiresPaldies": paldies,
            "paldis": paldies,
            "paldiesPrice": item.get("price") if paldies else None,
            "priceWithoutPaldies": item.get("regularPrice") if paldies else None,
            "city": catalogue.get("city"),
            "store": catalogue.get("storeDescription") or "Maxima",
            "storeFormats": catalogue.get("storeFormats", []),
            "storeScopeSource": catalogue.get("storeScopeSource"),
            "campaignSource": catalogue.get("detailSource"),
            "checkedAt": observed_at,
            "quality": {
                "priceStatus": "review" if review else "verified",
                "issues": [item["reviewReason"]] if review and item.get("reviewReason") else [],
                "source": "vision",
            },
        })
        if paldies:
            item["cardName"] = "PALDIES"


def partition_review_offers(offers: list[dict]) -> tuple[list[dict], list[dict]]:
    """Fail closed: only explicitly verified offers may enter the public feed."""
    verified: list[dict] = []
    review: list[dict] = []
    for offer in offers:
        if offer.get("quality", {}).get("priceStatus") == "verified":
            verified.append(offer)
        else:
            review.append(offer)
    return verified, review


def build_review_summary(review_offers: list[dict]) -> dict:
    """Summarize review causes and provide a few compact examples for diagnostics."""
    by_issue: dict[str, int] = defaultdict(int)
    by_catalogue: dict[str, int] = defaultdict(int)
    examples: dict[str, list[dict]] = defaultdict(list)

    for offer in review_offers:
        by_catalogue[offer.get("campaign") or offer.get("sourceId") or "unknown"] += 1
        issues = sorted(set(offer.get("quality", {}).get("issues") or ["unspecified_review"]))
        for issue in issues:
            by_issue[issue] += 1
            if len(examples[issue]) < 3:
                evidence = offer.get("reviewEvidence") or {}
                examples[issue].append({
                    "campaign": offer.get("campaign") or offer.get("sourceId"),
                    "name": offer.get("name"),
                    "price": offer.get("price"),
                    "regularPrice": offer.get("regularPrice"),
                    "pdfPage": offer.get("pdfPage"),
                    "rawCellText": evidence.get("rawCellText"),
                })

    return {
        "total": len(review_offers),
        "byIssue": dict(sorted(by_issue.items())),
        "byCatalogue": dict(sorted(by_catalogue.items())),
        "examplesByIssue": dict(examples),
    }


def reconcile_paldies_prices(
    pdf_offers: list[dict],
    paldies_offers: list[dict],
) -> int:
    """Reconcile only unambiguous, compatible official PALDIES offers."""
    by_product: dict[str, list[dict]] = defaultdict(list)
    for source in paldies_offers:
        if source.get("quality", {}).get("priceStatus") != "verified":
            continue
        if not source.get("requiresPaldies"):
            continue
        canonical_id = source.get("canonicalProductId")
        if canonical_id:
            by_product[canonical_id].append(source)

    reconciled = 0
    for offer in pdf_offers:
        if not offer.get("requiresPaldies"):
            continue
        candidates = []
        for source in by_product.get(offer.get("canonicalProductId"), []):
            # Never transfer prices between different validity periods or
            # store formats, including unknown store scopes.
            if not offer.get("validFrom") or not offer.get("validUntil"):
                continue
            if (source.get("validFrom"), source.get("validUntil")) != (
                offer.get("validFrom"), offer.get("validUntil")
            ):
                continue
            formats = offer.get("storeFormats") or []
            source_formats = source.get("storeFormats") or []
            if not formats or set(formats) != set(source_formats):
                continue
            candidates.append(source)

        # Multiple identical cards are harmless; conflicting prices are not.
        variants = {
            (s.get("price"), s.get("regularPrice"), s.get("discountPercent"))
            for s in candidates
        }
        if len(variants) != 1:
            if len(variants) > 1:
                quality = offer.setdefault("quality", {})
                quality["priceStatus"] = "review"
                issues = quality.setdefault("issues", [])
                if "ambiguous_paldies_prices" not in issues:
                    issues.append("ambiguous_paldies_prices")
                offer.setdefault("reviewEvidence", {})["paldiesCandidates"] = [
                    {
                        "price": candidate.get("price"),
                        "regularPrice": candidate.get("regularPrice"),
                        "discountPercent": candidate.get("discountPercent"),
                        "validFrom": candidate.get("validFrom"),
                        "validUntil": candidate.get("validUntil"),
                        "storeFormats": candidate.get("storeFormats") or [],
                    }
                    for candidate in candidates[:10]
                ]
            continue

        source = candidates[0]
        price = source.get("price")
        regular = source.get("regularPrice")
        discount = source.get("discountPercent")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        if regular is not None:
            if not isinstance(regular, (int, float)) or regular <= price:
                continue
            computed = round((1 - price / regular) * 100)
            if discount is not None and abs(discount - computed) > 1:
                quality = offer.setdefault("quality", {})
                issues = quality.setdefault("issues", [])
                if "paldies_discount_percent_mismatch" not in issues:
                    issues.append("paldies_discount_percent_mismatch")
                quality["priceStatus"] = "review"
                offer.setdefault("reviewEvidence", {})["paldiesCandidate"] = {
                    "price": price,
                    "regularPrice": regular,
                    "discountPercent": discount,
                    "computedDiscountPercent": computed,
                }
                continue

        offer["price"] = price
        offer["regularPrice"] = regular
        offer["paldiesPrice"] = price
        offer["priceWithoutPaldies"] = source.get("priceWithoutPaldies", regular)
        offer["discountPercent"] = discount
        reconciled += 1
    return reconciled


def main():
    session = requests.Session()
    # The weekly offers page exposes the active campaign cards and their own brochure links.
    campaign_index_response = session.get(CAMPAIGNS[0]["url"], headers=HEADERS, timeout=30)
    campaign_index_response.raise_for_status()
    brochure_index = BeautifulSoup(campaign_index_response.text, "html.parser")

    all_offers: list[dict] = []
    all_reviews: list[dict] = []
    campaign_metadata: list[dict] = []

    for campaign in CAMPAIGNS:
        offers, reviews, metadata = parse_campaign(session, campaign, brochure_index)
        if not offers and not reviews:
            print(
                f"Warning: no priced product cards detected for {campaign['name']}",
                file=sys.stderr,
            )
            continue
        all_offers.extend(offers)
        all_reviews.extend(reviews)
        campaign_metadata.append(metadata)

    paldies_offers, paldies_reviews, paldies_metadata = collect_paldies_catalog(session)
    all_offers.extend(paldies_offers)
    all_reviews.extend(paldies_reviews)
    campaign_metadata.append(paldies_metadata)

    if not paldies_metadata["complete"]:
        raise RuntimeError("PALDIES catalogue did not pass completeness verification")
    # Discover every currently active brochure from Maxima's catalogue index.
    today = date.today()
    active_catalogues = discover_active_catalogues(session, brochure_index, today)
    catalogue_offers: list[dict] = []
    catalogue_reviews: list[dict] = []
    catalogue_stats: dict[str, dict] = {
        item["id"]: {"verifiedOffers": 0, "reviewOffers": 0, "pdfPages": 0}
        for item in active_catalogues
    }

    # Some brochure detail pages publish the exact same combined PDF under
    # different URLs. Download each URL, fingerprint the bytes, and read each
    # distinct PDF only once. The weekly campaign is the fallback for combined
    # brochures; explicit WDP/book-festival pages are assigned by their headings.
    downloaded_pdfs: dict[str, dict] = {}
    failed_pdf_catalogues: set[str] = set()
    for catalogue in active_catalogues:
        for pdf_url in catalogue.get("pdfSources", []):
            try:
                pdf_response = session.get(pdf_url, headers=HEADERS, timeout=120)
                pdf_response.raise_for_status()
                pdf_bytes = pdf_response.content
                digest = hashlib.sha256(pdf_bytes).hexdigest()
                entry = downloaded_pdfs.setdefault(digest, {
                    "content": pdf_bytes,
                    "urls": [],
                    "catalogues": [],
                })
                if pdf_url not in entry["urls"]:
                    entry["urls"].append(pdf_url)
                if catalogue["id"] not in entry["catalogues"]:
                    entry["catalogues"].append(catalogue["id"])
            except requests.RequestException as exc:
                failed_pdf_catalogues.add(catalogue["id"])
                print(f"Warning: could not download brochure PDF {pdf_url}: {exc}", file=sys.stderr)

    # Every page goes to the vision engine; a page it has not read yet adds
    # nothing until the free quota (or the local Qwen step) reaches it.
    with HybridReader(STORE, PDF_IMG_DIR) as engine:
        for pdf_entry in downloaded_pdfs.values():
            related_catalogues = [
                catalogue for catalogue in active_catalogues
                if catalogue["id"] in pdf_entry["catalogues"]
            ]
            if not related_catalogues:
                continue
            primary_catalogue = next(
                (item for item in related_catalogues if item["id"] == "maxima-weekly"),
                related_catalogues[0],
            )
            page_counts: dict[str, int] = defaultdict(int)
            meta_for = vision_page_meta(primary_catalogue, related_catalogues, today)

            def counted_meta(page_number: int, page_text: str, meta_for=meta_for, page_counts=page_counts):
                meta = meta_for(page_number, page_text)
                if meta is not None:
                    page_counts[meta["campaignId"]] += 1
                return meta

            try:
                pdf_offers, pdf_reviews, vision = engine.read(pdf_entry["content"], counted_meta)
            except Exception as exc:
                failed_pdf_catalogues.update(item["id"] for item in related_catalogues)
                print(
                    f"Warning: could not read brochure PDF {pdf_entry['urls'][0]}: {exc!r}",
                    file=sys.stderr,
                )
                continue
            checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
            adapt_vision_items(pdf_offers, related_catalogues, checked_at, review=False)
            adapt_vision_items(pdf_reviews, related_catalogues, checked_at, review=True)
            catalogue_offers.extend(pdf_offers)
            catalogue_reviews.extend(pdf_reviews)
            for catalogue_id, page_count in page_counts.items():
                stats = catalogue_stats.setdefault(
                    catalogue_id, {"verifiedOffers": 0, "reviewOffers": 0, "pdfPages": 0}
                )
                stats["pdfPages"] += page_count
                # A catalogue's pages are read with the rest of its PDF, so it
                # carries that PDF's reading progress.
                stats["pageCount"] = stats.get("pageCount", 0) + vision["pageCount"]
                stats["visionPages"] = stats.get("visionPages", 0) + vision["visionPages"]
                stats["visionComplete"] = stats.get("visionComplete", True) and vision["visionComplete"]

    reconciled_paldies = reconcile_paldies_prices(catalogue_offers, paldies_offers)
    if reconciled_paldies:
        print(f"Reconciled {reconciled_paldies} brochure prices against the official PALDIES catalogue")

    # Reconciliation can downgrade a PDF offer read by vision to review.
    # Move those offers out of the verified feed before it is written.
    catalogue_offers, reconciliation_reviews = partition_review_offers(catalogue_offers)
    if reconciliation_reviews:
        catalogue_reviews.extend(reconciliation_reviews)
        print(
            f"Moved {len(reconciliation_reviews)} PALDIES-reconciliation offers "
            "from verified PDF data to manual review"
        )

    # PDF variants that duplicate the same product/price already collected from its
    # HTML campaign page are redundant. Keep new catalogue entries and price values.
    existing_offer_keys = {
        (
            item.get("sourceId"),
            item.get("canonicalProductId"),
            item.get("price"),
            item.get("regularPrice"),
            item.get("validFrom"),
            item.get("validUntil"),
        )
        for item in all_offers
    }
    for offer in catalogue_offers:
        key = (
            offer.get("sourceId"),
            offer.get("canonicalProductId"),
            offer.get("price"),
            offer.get("regularPrice"),
            offer.get("validFrom"),
            offer.get("validUntil"),
        )
        if key in existing_offer_keys:
            continue
        all_offers.append(offer)
        existing_offer_keys.add(key)
        catalogue_stats.setdefault(
            offer["sourceId"], {"verifiedOffers": 0, "reviewOffers": 0, "pdfPages": 0}
        )["verifiedOffers"] += 1

    existing_review_keys = {
        (
            item.get("sourceId"),
            item.get("canonicalProductId"),
            item.get("price"),
            item.get("regularPrice"),
            item.get("validFrom"),
            item.get("validUntil"),
        )
        for item in all_reviews
    }
    for offer in catalogue_reviews:
        key = (
            offer.get("sourceId"),
            offer.get("canonicalProductId"),
            offer.get("price"),
            offer.get("regularPrice"),
            offer.get("validFrom"),
            offer.get("validUntil"),
        )
        if key in existing_review_keys:
            continue
        all_reviews.append(offer)
        existing_review_keys.add(key)
        catalogue_stats.setdefault(
            offer["sourceId"], {"verifiedOffers": 0, "reviewOffers": 0, "pdfPages": 0}
        )["reviewOffers"] += 1

    for catalogue in active_catalogues:
        catalogue.update(catalogue_stats.get(
            catalogue["id"], {"verifiedOffers": 0, "reviewOffers": 0, "pdfPages": 0}
        ))
        catalogue["complete"] = (
            bool(catalogue.get("pdfSources"))
            and catalogue["pdfPages"] > 0
            and catalogue["id"] not in failed_pdf_catalogues
            and bool(catalogue.get("visionComplete"))
        )
        if not catalogue["complete"]:
            print(
                f"Warning: active catalogue was not fully read yet: {catalogue['name']} "
                f"(PDF pages: {catalogue['pdfPages']}, vision read "
                f"{catalogue.get('visionPages', 0)}/{catalogue.get('pageCount', 0)} pages of its PDF)",
                file=sys.stderr,
            )

    if not all_offers:
        raise RuntimeError("No verified product offers detected; refusing to overwrite the feed.")

    # Remove accidental duplicate variants from overlapping DOM nodes across page sections.
    unique_offers = {offer["offerId"]: offer for offer in all_offers}
    offers = sorted(
        unique_offers.values(),
        key=lambda item: (item["name"].casefold(), item["price"], item["campaign"]),
    )
    unique_reviews = {offer["offerId"]: offer for offer in all_reviews}
    review_offers = sorted(
        unique_reviews.values(),
        key=lambda item: (item["name"].casefold(), item["campaign"]),
    )

    prune_images(PDF_IMG_DIR, {
        item["image"] for item in offers + review_offers if isinstance(item.get("image"), str)
    })
    grouped_products = build_product_groups(offers)
    observed_at = datetime.now().astimezone()

    payload = {
        "source": BROCHURES_URL,
        "sources": list(dict.fromkeys(
            [metadata["source"] for metadata in campaign_metadata]
            + [item["source"] for item in active_catalogues]
            + [pdf for item in active_catalogues for pdf in item.get("pdfSources", [])]
        )),
        "updatedAt": observed_at.isoformat(timespec="seconds"),
        "campaigns": campaign_metadata,
        "catalogues": active_catalogues,
        "offers": offers,
        "reviewOffers": review_offers,
        "reviewSummary": build_review_summary(review_offers),
        "summary": {
            "offerVariants": len(offers),
            "uniqueProducts": len(grouped_products),
            "reviewOffers": len(review_offers),
            "paldiesExpected": paldies_metadata["expectedOffers"],
            "paldiesCollected": paldies_metadata["collectedProducts"],
            "paldiesPages": paldies_metadata["pages"],
            "activeCatalogues": len(active_catalogues),
            "catalogueOffers": sum(item["verifiedOffers"] for item in active_catalogues),
            "catalogueReviewOffers": sum(item["reviewOffers"] for item in active_catalogues),
        },
    }
    write_feed(OUT, payload)

    catalogue_offer_count = sum(item["verifiedOffers"] for item in active_catalogues)
    catalogue_review_count = sum(item["reviewOffers"] for item in active_catalogues)
    print(
        f"Saved {len(offers)} offer variants grouped into {len(grouped_products)} products; "
        f"{len(review_offers)} variants need review; "
        f"{len(active_catalogues)} active brochures, {catalogue_offer_count} verified PDF offers "
        f"and {catalogue_review_count} PDF items need review"
    )
    review_summary = payload["reviewSummary"]
    print("REVIEW_SUMMARY", json.dumps({
        "total": review_summary["total"],
        "byIssue": review_summary["byIssue"],
        "byCatalogue": review_summary["byCatalogue"],
    }, ensure_ascii=False))
    for issue, examples in review_summary["examplesByIssue"].items():
        print("REVIEW_EXAMPLES", json.dumps({
            "issue": issue,
            "examples": examples,
        }, ensure_ascii=False))

    for catalogue in active_catalogues:
        print("ACTIVE_CATALOGUE", json.dumps({
            key: catalogue.get(key) for key in (
                "id", "name", "validFrom", "validUntil", "storeFormats", "city",
                "verifiedOffers", "reviewOffers", "pdfPages", "complete"
            )
        }, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Scraper failed: {exc}", file=sys.stderr)
        raise
