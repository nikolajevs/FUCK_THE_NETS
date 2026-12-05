import unittest
from datetime import date

from scripts.scrape_rimi_booklets import _carry_forward_booklet, _offer_is_current, parse_validity


class TitleValidityTests(unittest.TestCase):
    def test_year_day_month_title(self):
        self.assertEqual(
            parse_validity("Rimi Akciju Buklets 2026.24.11.-2026.30.11. (Nr23.2)"),
            ("2026-11-24", "2026-11-30"))

    def test_year_month_day_title(self):
        # From week 24 Rimi switched to year.month.day; read as day.month it
        # gave 12 January - 12 July and the weekly booklet was skipped as ended.
        self.assertEqual(
            parse_validity("Rimi Akciju Buklets 2026.12.01. - 2026.12.07. (Nr.24.1)"),
            ("2026-12-01", "2026-12-07"))

    def test_day_month_year_title(self):
        self.assertEqual(
            parse_validity("Rimi Latgales piedāvājumi 24.11.-30.11.2026."),
            ("2026-11-24", "2026-11-30"))


class CarryForwardValidityTests(unittest.TestCase):
    def test_offer_is_current_through_its_final_valid_day(self):
        offer = {"validFrom": "2026-11-24", "validUntil": "2026-11-28"}
        self.assertTrue(_offer_is_current(offer, date(2026, 11, 28)))

    def test_expired_and_not_yet_active_offers_are_not_carried(self):
        expired = {"validUntil": "2026-11-27"}
        future = {"validFrom": "2026-11-29"}
        today = date(2026, 11, 28)
        self.assertFalse(_offer_is_current(expired, today))
        self.assertFalse(_offer_is_current(future, today))

    def test_missing_or_unreadable_dates_do_not_drop_an_offer(self):
        self.assertTrue(_offer_is_current({}, date(2026, 11, 28)))
        self.assertTrue(_offer_is_current({"validUntil": "unknown"}, date(2026, 11, 28)))

    def test_failed_booklet_keeps_only_its_unexpired_offers_and_marks_them_stale(self):
        booklet = {"id": "weekly", "name": "Current weekly", "source": "https://example.test/weekly"}
        previous_offers = [
            {"offerId": "current", "campaignId": "weekly", "validUntil": "2026-11-28"},
            {"offerId": "expired", "campaignId": "weekly", "validUntil": "2026-11-27"},
            {"offerId": "other", "campaignId": "mini"},
        ]
        previous_reviews = [{"offerId": "review", "campaignId": "weekly"}]
        previous_catalogues = [{"id": "weekly", "name": "Previous weekly", "complete": True}]
        previous_campaigns = [{"id": "weekly", "name": "Previous weekly"}]

        offers, reviews, catalogue, campaign = _carry_forward_booklet(
            booklet, previous_offers, previous_reviews, previous_catalogues,
            previous_campaigns, date(2026, 11, 28),
        )

        self.assertEqual([offer["offerId"] for offer in offers], ["current"])
        self.assertTrue(offers[0]["stale"])
        self.assertTrue(reviews[0]["stale"])
        self.assertEqual(catalogue["name"], "Previous weekly")
        self.assertTrue(catalogue["stale"])
        self.assertEqual(catalogue["offerVariants"], 1)
        self.assertEqual(catalogue["reviewOffers"], 1)
        self.assertEqual(campaign["name"], "Previous weekly")


if __name__ == "__main__":
    unittest.main()
