import unittest
from datetime import date

from scripts.scrape_mego import discover_booklets, parse_period


class PeriodTests(unittest.TestCase):
    def test_short_range_takes_this_year(self):
        self.assertEqual(parse_period("30.11. – 06.12.", today=date(2026, 12, 5)),
                         ("2026-11-30", "2026-12-06"))

    def test_range_over_new_year(self):
        self.assertEqual(parse_period("28.12. &#8211; 03.01.2027", today=date(2026, 12, 28)),
                         ("2026-12-28", "2027-01-03"))

    def test_missing(self):
        self.assertEqual(parse_period("nav datuma"), (None, None))


class DiscoveryTests(unittest.TestCase):
    def test_promotion_card_gives_pdf_title_and_period(self):
        rendered = (
            '<h3>Nedēļas piedāvājumi</h3><p>Aktuālais periods: 30.11. – 06.12.</p>'
            '<div data-promotion="buklets-49" data-options=\'{"source":'
            '"https:\\/\\/mego.lv\\/wp-content\\/uploads\\/2026\\/11\\/buklets-49.pdf"}\'></div>'
        )

        class Response:
            def raise_for_status(self):
                pass
            def json(self):
                return [{"content": {"rendered": rendered}}]

        class Session:
            def get(self, url, timeout=0):
                return Response()

        booklets = discover_booklets(Session())
        self.assertEqual(len(booklets), 1)
        self.assertEqual(booklets[0]["id"], "buklets-49")
        self.assertEqual(booklets[0]["name"], "Nedēļas piedāvājumi")
        self.assertEqual(booklets[0]["pdf"], "https://mego.lv/wp-content/uploads/2026/11/buklets-49.pdf")
        self.assertEqual(booklets[0]["periodText"], "30.11. – 06.12.")


if __name__ == "__main__":
    unittest.main()
