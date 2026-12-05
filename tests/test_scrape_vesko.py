import unittest

from scripts.scrape_vesko import discover_booklets, parse_period


class PeriodTests(unittest.TestCase):
    def test_full_range(self):
        self.assertEqual(parse_period("02.11.-29.11.2026."), ("2026-11-02", "2026-11-29"))

    def test_missing(self):
        self.assertEqual(parse_period("nav datuma"), (None, None))


class DiscoveryTests(unittest.TestCase):
    def test_booklet_modal_gives_pdf_and_period(self):
        html = """
        <div id="bookletModal91" class="modal"><div class="date-title"> 02.11.-29.11.2026. </div>
        <a href="/booklets/91/lv/pdf_download">Lejupielādēt</a></div>
        """

        class Response:
            text = html
            def raise_for_status(self):
                pass

        class Session:
            def get(self, url, timeout=0):
                return Response()

        self.assertEqual(discover_booklets(Session()), [{
            "id": "vesko-91", "name": "Vesko buklets",
            "pdf": "https://veskoveikals.lv/booklets/91/lv/pdf_download",
            "periodText": "02.11.-29.11.2026.",
            "validFrom": "2026-11-02", "validUntil": "2026-11-29",
        }])


if __name__ == "__main__":
    unittest.main()
