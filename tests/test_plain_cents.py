import unittest

from scripts.booklet_vision import price_in_words
from scripts.common import plain_cents
from scripts.scrape_lidl import dec_val


class PlainCentsTests(unittest.TestCase):
    def test_superscript_cents(self):
        self.assertEqual(plain_cents("2,³⁹"), "2,39")
        self.assertEqual(plain_cents("14.⁹⁹"), "14.99")

    def test_footnote_marks_stay(self):
        for text in ("1,99¹", "1,¹", "m²", "2,³⁹¹"):
            self.assertEqual(plain_cents(text), text)

    def test_lidl_price_token(self):
        self.assertEqual(dec_val("2,³⁹"), 2.39)

    def test_printed_price_is_found(self):
        self.assertTrue(price_in_words(2.39, [(0, 0, 1, 1, plain_cents("2,³⁹"))]))


if __name__ == "__main__":
    unittest.main()
