import unittest
from datetime import date

from scripts.booklet_vision import HybridReader, PageReader, VisionCache, replace_read_pages
from scripts.scrape_maxima import STORE, adapt_vision_items, vision_page_meta

WEEKLY = {
    "id": "maxima-weekly", "name": "Iknedēļas piedāvājums",
    "source": "https://www.maxima.lv/bukleti/ONUKB-W48",
    "detailSource": "https://www.maxima.lv/bukleti/ONUKB-W48",
    "pdfSources": ["https://www.maxima.lv/uploads/releases/pdf/weekly.pdf"],
    "validFrom": "2026-11-24", "validUntil": "2026-11-30",
    "storeFormats": ["X", "XX", "XXX"], "city": None, "storeDescription": None,
    "storeScopeSource": "campaign-page",
}
WDP = {
    **WEEKLY, "id": "maxima-well-done-premium", "name": "Well Done Premium",
    "pdfSources": ["https://www.maxima.lv/uploads/releases/pdf/wdp.pdf"],
}


def vision_offer(**overrides):
    item = {"offerId": "maxima-maxima-weekly-p7-abc", "name": "Kraukšķi ĀDAŽU SIERA BUMBAS 165 g",
            "price": 1.79, "regularPrice": 2.99, "requiresCard": True, "store": "maxima",
            "campaign": "Iknedēļas piedāvājums", "campaignId": "maxima-weekly", "pdfPage": 7,
            "priceSource": "vision", "packageSize": "165 g"}
    item.update(overrides)
    return item


class PageMetaTests(unittest.TestCase):
    def setUp(self):
        self.meta_for = vision_page_meta(WEEKLY, [WEEKLY, WDP], date(2026, 11, 28))

    def test_weekly_page_takes_the_campaign_dates_and_pdf(self):
        meta = self.meta_for(3, "Čipsi ĀDAŽU 130 g")
        self.assertEqual((meta["campaignId"], meta["source"]), ("maxima-weekly", WEEKLY["pdfSources"][0]))
        self.assertEqual((meta["validFrom"], meta["validUntil"]), ("2026-11-24", "2026-11-30"))

    def test_well_done_premium_page_belongs_to_its_campaign(self):
        meta = self.meta_for(9, "WELL DONE PREMIUM steiks")
        self.assertEqual((meta["campaignId"], meta["source"]), ("maxima-well-done-premium", WDP["pdfSources"][0]))

    def test_black_friday_pages_of_the_weekly_pdf_are_skipped(self):
        self.assertIsNone(self.meta_for(40, "BLACK FRIDAY cenu festivāls"))


class AdapterTests(unittest.TestCase):
    def test_vision_offer_gets_maxima_fields(self):
        items = [vision_offer(), {"offerId": "parser", "name": "x", "sourceId": "maxima-weekly"}]
        adapt_vision_items(items, [WEEKLY, WDP], "2026-11-28T10:00:00+02:00", review=False)
        offer = items[0]
        self.assertEqual((offer["sourceId"], offer["store"], offer["campaignSource"]),
                         ("maxima-weekly", "Maxima", WEEKLY["detailSource"]))
        self.assertTrue(offer["requiresPaldies"] and offer["paldis"])
        self.assertEqual((offer["paldiesPrice"], offer["priceWithoutPaldies"]), (1.79, 2.99))
        self.assertEqual(offer["storeFormats"], ["X", "XX", "XXX"])
        self.assertEqual(offer["quality"], {"priceStatus": "verified", "issues": [], "source": "vision"})
        self.assertTrue(offer["canonicalProductId"] and offer["identityKey"])
        self.assertEqual(items[1], {"offerId": "parser", "name": "x", "sourceId": "maxima-weekly"})

    def test_card_free_offer_and_review_items(self):
        items = [vision_offer(requiresCard=False, regularPrice=None, reviewReason="low_confidence")]
        adapt_vision_items(items, [WEEKLY], "t", review=True)
        item = items[0]
        self.assertFalse(item["requiresPaldies"])
        self.assertIsNone(item["paldiesPrice"])
        self.assertEqual(item["quality"]["priceStatus"], "review")
        self.assertEqual(item["quality"]["issues"], ["low_confidence"])

    def test_well_done_premium_prices_always_need_paldies(self):
        items = [vision_offer(requiresCard=False, campaignId="maxima-well-done-premium")]
        adapt_vision_items(items, [WEEKLY, WDP], "t", review=False)
        self.assertTrue(items[0]["requiresPaldies"])


class MergeTests(unittest.TestCase):
    def test_page_only_matching_for_combined_pdfs(self):
        parser = [{"offerId": "a", "source": "https://other.pdf", "pdfPage": 7},
                  {"offerId": "b", "source": "https://weekly.pdf", "pdfPage": 8}]
        merged = replace_read_pages(parser, None, {7}, [{"offerId": "v", "pdfPage": 7}])
        self.assertEqual([item["offerId"] for item in merged], ["b", "v"])

    def test_engine_failure_keeps_the_parser_offers(self):
        hybrid = HybridReader(STORE)
        hybrid.reader = PageReader(STORE, VisionCache("maxima-test", prompt="t"))
        offers = [{"offerId": "a"}]
        self.assertEqual(hybrid.merge(b"not a pdf", {}, offers, [], match_source=False),
                         (offers, [], {}))

    def test_maxima_is_hybrid_with_the_gemini_secret(self):
        self.assertEqual(STORE.extractor, "hybrid")
        self.assertIn("GEMINI_API_KEY", STORE.secrets)
        self.assertTrue(STORE.required)


if __name__ == "__main__":
    unittest.main()
