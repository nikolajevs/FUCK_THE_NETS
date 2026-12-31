import re
import threading
import unittest
from unittest import mock

import requests

from scripts import scrape_rimi
from scripts.scrape_rimi import (
    RETRY_DELAYS,
    card_to_offer,
    fetch_offers,
    fetch_page,
    is_alcohol,
    last_page,
    parse_cards,
)


def card(code="286441", name="Kartupeļi saldie kg", category="SH-2-2-13",
         label=None, price="2.39", old=None, unit="kg"):
    """Build a listing card fragment shaped like the real SSR markup."""
    label_html = ""
    if label is not None:
        major, cents = label.split(".")
        label_html = f"""
            <div class="price-label"  title="Piedāvājums spēkā tikai MansRimi kartes lietotājiem" >
    <div class="price-label__body">
        <div class="price-label__price">
            <span class="major">{major}</span>
            <div class="minor"><span class="cents">{cents}</span><span class="currency">€</span></div>
        </div>
        <div class="price-per-unit">{label.replace('.', ',')} €/{unit}</div>
    </div>
</div>"""
    old_html = ""
    wrapper = ""
    if old is not None:
        wrapper = " -has-discount"
        old_html = f"""
            <div class="old-price-tag card__old-price">
        <span class="sr-only">Regulārā cena: {old.replace('.', ',')} €</span>
        <span aria-hidden="true">{old.replace('.', ',')}€</span>
    </div>"""
    return f"""<li class="product-grid__item">
        <div data-product-code="{code}"
     class="js-product-container card"
     data-gtm-eec-product='{{"id":"{code}","name":"{name}","category":"{category}","brand":null,"price":2.39,"currency":"EUR"}}'
     >
            <a class="card__url js-gtm-eec-product-click" href="/e-veikals/lv/produkti/augli-un-darzeni/kartupeli-saldie-kg/p/{code}"
           aria-label="{name}"></a>
        <div class="label-badges"></div>
    <div class="card__image-wrapper">
        <div>
            <img src="https://rimibaltic-res.cloudinary.com/image/upload/MAT_{code}_KGM_LV" alt="{name}">
            {label_html}
        </div>
    </div>
    <div class="card__details">
        <p class="card__name">{name}</p>
        <div class="card__details-inner">
            <div class="price-and-favorite">
                <div class="card__price-wrapper{wrapper}">
        <div class="price-tag card__price">
    <span class="sr-only">
        {price} €
                    par {unit}
            </span>
    <span aria-hidden="true">2</span>
</div>
        <div>
            {old_html}
            <p class="card__price-per">
                <span class="sr-only">Cena par vienību: 9,99 €/{unit}</span>
            </p>
        </div>
    </div>
            </div>
        </div>
    </div>
    </div>
    </li>"""


def parse_one(fragment):
    cards = parse_cards(fragment)
    assert len(cards) == 1, cards
    return cards[0]


class ParseCardsTests(unittest.TestCase):
    def test_card_price_label_and_regular_price(self):
        raw = parse_one(card(label="1.19", price="2.39"))
        self.assertEqual(raw["code"], "286441")
        self.assertEqual(raw["name"], "Kartupeļi saldie kg")
        self.assertTrue(raw["hasCardLabel"])
        self.assertEqual(raw["cardPrice"], 1.19)
        self.assertEqual(raw["price"], 2.39)
        self.assertIsNone(raw["oldPrice"])
        self.assertEqual(raw["category"], "SH-2-2-13")
        self.assertIn("MAT_286441", raw["image"])
        self.assertTrue(raw["url"].endswith("/p/286441"))

    def test_regular_discount_with_old_price(self):
        raw = parse_one(card(code="223984", name="Sviests Exporta 82,5% 200g",
                             category="SH-11-7-17", price="1.59", old="2.19", unit="gab."))
        self.assertFalse(raw["hasCardLabel"])
        self.assertIsNone(raw["cardPrice"])
        self.assertEqual(raw["price"], 1.59)
        self.assertEqual(raw["oldPrice"], 2.19)

    def test_unit_price_is_not_mistaken_for_regular_price(self):
        raw = parse_one(card(price="1.59"))
        self.assertIsNone(raw["oldPrice"])
        self.assertEqual(raw["price"], 1.59)

    def test_multiple_cards_and_html_entities(self):
        page = card(code="1", name="Piens Alma 2,5% 1l") + card(code="2", name="Siers &amp; maize")
        cards = parse_cards(page)
        self.assertEqual([c["code"] for c in cards], ["1", "2"])
        self.assertEqual(cards[1]["name"], "Siers & maize")

    def test_attribute_and_class_order_changes_do_not_break_card_parsing(self):
        fragment = card(label="1.05", price="2.39", old="2.99")
        fragment = fragment.replace(
            '<li class="product-grid__item">',
            '<li data-layout="wide" class="tile product-grid__item">',
        ).replace(
            'data-product-code="286441"',
            "data-product-code='286441'",
        )
        raw = parse_one(fragment)
        self.assertEqual(raw["code"], "286441")
        self.assertEqual(raw["cardPrice"], 1.05)
        self.assertEqual(raw["price"], 2.39)
        self.assertEqual(raw["oldPrice"], 2.99)

    def test_generic_price_label_is_not_assumed_to_be_mans_rimi(self):
        fragment = card(label="1.19", price="2.39").replace(
            "Piedāvājums spēkā tikai MansRimi kartes lietotājiem",
            "Īpašā cena",
        )
        raw = parse_one(fragment)
        self.assertFalse(raw["hasCardLabel"])
        self.assertIsNone(raw["cardPrice"])
        offer = card_to_offer(raw)
        self.assertEqual(offer["price"], 2.39)
        self.assertEqual(offer["reviewReason"], "no_discount")

    def test_unreadable_mans_rimi_price_is_sent_to_review(self):
        fragment = card(label="1.19", price="2.39", old="3.19").replace(
            'class="cents">19<',
            'class="cents">xx<',
        )
        raw = parse_one(fragment)
        self.assertTrue(raw["hasCardLabel"])
        self.assertIsNone(raw["cardPrice"])
        offer = card_to_offer(raw)
        self.assertIsNone(offer["price"])
        self.assertTrue(offer["requiresCard"])
        self.assertEqual(offer["reviewReason"], "missing_price")

    def test_cents_keep_leading_zero(self):
        raw = parse_one(card(label="1.05", price="2.39"))
        self.assertEqual(raw["cardPrice"], 1.05)


class LastPageTests(unittest.TestCase):
    def test_reads_highest_page_reference(self):
        html = '<a data-page="2" href="?currentPage=2">2</a><a data-page="76" href="?currentPage=76">76</a>'
        self.assertEqual(last_page(html), 76)

    def test_single_page(self):
        self.assertEqual(last_page("<span>1</span>"), 1)

    def test_reads_unquoted_page_reference(self):
        html = '<a class="page" data-page=2 href="?currentPage=2">2</a>'
        self.assertEqual(last_page(html), 2)


class AlcoholTests(unittest.TestCase):
    def test_alcohol_categories_excluded(self):
        for code in ("SH-1", "SH-1-12-3", "SH-1-2-1", "SH-18", "SH-18-1"):
            self.assertTrue(is_alcohol(code), code)

    def test_non_alcoholic_and_food_categories_kept(self):
        for code in ("SH-5-1-1", "SH-5-1-2", "SH-5-12-19", "SH-11-7-17", "SH-2-2-13", "SH-12-1"):
            self.assertFalse(is_alcohol(code), code)

    def test_missing_category_kept(self):
        self.assertFalse(is_alcohol(None))
        self.assertFalse(is_alcohol(""))

    def test_alcoholic_card_drops_out(self):
        raw = parse_one(card(code="9", name="Alus Vietējais gaišais 5,6% 0,5l",
                             category="SH-1-12-1", price="1.29", old="1.79"))
        self.assertIsNone(card_to_offer(raw))


class OfferConversionTests(unittest.TestCase):
    def test_mans_rimi_card_price_offer(self):
        offer = card_to_offer(parse_one(card(label="1.19", price="2.39")))
        self.assertEqual(offer["offerId"], "rimi-286441")
        self.assertEqual(offer["price"], 1.19)
        self.assertEqual(offer["regularPrice"], 2.39)
        self.assertTrue(offer["requiresCard"])
        self.assertEqual(offer["cardName"], "Mans Rimi")
        self.assertEqual(offer["campaignId"], "mans-rimi-cena")
        self.assertEqual(offer["campaign"], "Mans Rimi cena")
        self.assertEqual(offer["store"], "rimi-eveikals")
        self.assertTrue(offer["source"].startswith("https://www.rimi.lv/"))
        self.assertIsNone(offer["validFrom"])
        self.assertIsNone(offer["validUntil"])
        self.assertNotIn("reviewReason", offer)

    def test_regular_discount_offer(self):
        offer = card_to_offer(parse_one(card(code="223984", name="Sviests Exporta 82,5% 200g",
                                             price="1.59", old="2.19")))
        self.assertEqual(offer["price"], 1.59)
        self.assertEqual(offer["regularPrice"], 2.19)
        self.assertFalse(offer["requiresCard"])
        self.assertNotIn("cardName", offer)
        self.assertEqual(offer["campaignId"], "akcija")
        self.assertNotIn("reviewReason", offer)

    def test_regular_price_not_above_sale_is_dropped(self):
        offer = card_to_offer(parse_one(card(label="2.39", price="1.19")))
        self.assertEqual(offer["price"], 2.39)
        self.assertIsNone(offer["regularPrice"])

    def test_missing_price_goes_to_review(self):
        fragment = card(price="2.39").replace('<span class="sr-only">\n        2.39 €', '<span class="sr-only">\n        Cena nav norādīta')
        offer = card_to_offer(parse_one(fragment))
        self.assertIsNone(offer["price"])
        self.assertEqual(offer["reviewReason"], "missing_price")

    def test_weak_name_goes_to_review(self):
        offer = card_to_offer(parse_one(card(name="AB", price="1.59", old="2.19")))
        self.assertEqual(offer["reviewReason"], "weak_name")

    def test_card_without_discount_goes_to_review(self):
        offer = card_to_offer(parse_one(card(price="1.59")))
        self.assertEqual(offer["price"], 1.59)
        self.assertIsNone(offer["regularPrice"])
        self.assertEqual(offer["reviewReason"], "no_discount")


class FakeRimi:
    """A listing of one-card pages; ``failures`` maps a page to its bad answers."""

    def __init__(self, pages=1, failures=None):
        self.pages = pages
        self.failures = dict(failures or {})
        self.calls = []
        self.lock = threading.Lock()

    def get(self, url, timeout=None):
        page = int(re.search(r"currentPage=(\d+)", url).group(1))
        with self.lock:
            self.calls.append(page)
            bad = self.failures.get(page, 0) > 0
            if bad:
                self.failures[page] -= 1
        response = requests.Response()
        response.url = url
        response.status_code = 502 if bad else 200
        response.encoding = "utf-8"
        response._content = b"" if bad else (
            card(code=str(1000 + page)) + f'<a data-page="{self.pages}"></a>').encode("utf-8")
        return response


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.waits = []
        for patcher in (mock.patch.object(scrape_rimi.time, "sleep", self.waits.append),
                        mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_page_is_retried_with_growing_waits(self):
        site = FakeRimi(failures={9: len(RETRY_DELAYS)})
        self.assertIn('data-product-code="1009"', fetch_page(site, 9))
        self.assertEqual(self.waits, list(RETRY_DELAYS))
        self.assertEqual(sorted(RETRY_DELAYS), list(RETRY_DELAYS))
        # A bad minute at Rimi must not cost the whole scrape.
        self.assertGreater(sum(RETRY_DELAYS), 120)

    def test_page_that_never_recovers_fails_without_a_last_wait(self):
        site = FakeRimi(failures={9: 100})
        with self.assertRaisesRegex(RuntimeError, "page 9 failed after 5 attempts: 502"):
            fetch_page(site, 9)
        self.assertEqual(len(site.calls), len(RETRY_DELAYS) + 1)
        self.assertEqual(self.waits, list(RETRY_DELAYS))

    def test_listing_survives_a_flaky_page_and_keeps_its_order(self):
        site = FakeRimi(pages=12, failures={9: 4, 3: 1})
        with mock.patch.object(scrape_rimi, "session", lambda: site):
            cards, pages = fetch_offers(site)
        self.assertEqual(pages, 12)
        self.assertEqual([c["code"] for c in cards], [str(1000 + n) for n in range(1, 13)])

    def test_listing_with_a_lost_page_is_not_published(self):
        site = FakeRimi(pages=6, failures={4: 100})
        with mock.patch.object(scrape_rimi, "session", lambda: site):
            with self.assertRaisesRegex(RuntimeError, "page 4 failed"):
                fetch_offers(site)


if __name__ == "__main__":
    unittest.main()
