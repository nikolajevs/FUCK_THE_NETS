import json
import tempfile
import unittest
from pathlib import Path

from scripts.eval_vision import (
    BASELINE, GOLDEN_DIR, add_page, answer_key, capture_pdf_page, fitz, golden_files, load_page,
    match_offers, name_score, rates, regressions, score_offers, score_pages, _tokens,
)


def offer(name, price, regular=None):
    return {"name": name, "price": price, "regularPrice": regular}


class MatchingTests(unittest.TestCase):
    def test_names_match_across_spelling_and_order(self):
        self.assertEqual(name_score(_tokens("PIENS ALMA 1 l"), _tokens("Piens Alma 2,5% Valio 1 l")), 1.0)
        self.assertLess(name_score(_tokens("Piens Alma 2,5% Valio 1 l"), _tokens("PIENS ALMA 1 l")), 1.0)
        self.assertGreaterEqual(name_score(_tokens("ŠOKOLĀDE LAIMA"), _tokens("Šokolāde Laima 5 veidi")), 0.5)
        self.assertEqual(name_score(set(), _tokens("x")), 0.0)

    def test_best_pairs_and_price_tie_break(self):
        expected = [offer("Zefīrs Roshen 70g", 0.89), offer("Zefīrs 260g", 1.49)]
        found = [offer("Zefīrs 4 veidi 260 g", 1.49), offer("Zefīrs Roshen Yummi", 0.89)]
        self.assertEqual(sorted(match_offers(found, expected)), [(0, 1), (1, 0)])

    def test_score_lists_misses_extras_and_wrong_prices(self):
        expected = [offer("Piens Alma", 0.89, 1.25), offer("Maize Rudzu", 1.10), offer("Kefīrs Alma", 1.05)]
        found = [offer("PIENS ALMA", 0.89, 1.25), offer("Kefīrs Alma", 1.59), offer("Sviests Smiltene", 2.49)]
        result = score_offers(found, expected)
        self.assertEqual((result["matched"], result["priceOk"], result["regularOk"]), (2, 1, 2))
        self.assertEqual(result["missed"], ["Maize Rudzu"])
        self.assertEqual(result["extra"], ["Sviests Smiltene"])
        self.assertEqual(result["wrongPrice"], [{"name": "Kefīrs Alma", "expected": 1.05, "found": 1.59}])
        self.assertEqual(rates(result)["recall"], 0.667)

    def test_regressions_against_baseline(self):
        report = {"stores": {"lidl": {"vision": {"recall": 0.9, "precision": 1.0, "price": 0.97}}}}
        self.assertEqual(regressions(report, {"lidl": {"recall": 0.91, "precision": 1.0, "price": 0.98}}), [])
        self.assertEqual(regressions(report, {"lidl": {"recall": 1.0, "precision": 1.0, "price": 1.0}}),
                         ["lidl recall: 90% < baseline 100%", "lidl price: 97% < baseline 100%"])
        self.assertEqual(regressions({"stores": {}}, {"lidl": {"recall": 1.0}}),
                         ["lidl recall: — < baseline 100%"])


@unittest.skipIf(fitz is None, "PyMuPDF not installed")
class CaptureTests(unittest.TestCase):
    def test_pdf_page_round_trip(self):
        document = fitz.open()
        document.new_page().insert_text((50, 100), "Piens Alma 0,89", fontsize=12)
        content = document.tobytes()
        document.close()
        image, words = capture_pdf_page(content, 1)
        self.assertTrue(image.startswith(b"\xff\xd8"))
        self.assertIn("Alma", [w[4] for w in words])
        with tempfile.TemporaryDirectory() as temp:
            path = add_page("lidl", "demo-p1", {"campaignId": "demo"}, 1, image, words,
                            [offer("Piens Alma", 0.89)], "https://x/demo.pdf", Path(temp))
            record, page = load_page(path)
            self.assertEqual(record["expected"][0]["checked"], "parser")
            self.assertEqual(page.render(), image)
            self.assertEqual((page.number, page.mime), (1, "image/jpeg"))
            self.assertEqual(golden_files(Path(temp)), [path])


class GoldenPagesTests(unittest.TestCase):
    """The committed golden pages: the engine must not get worse on them."""

    def setUp(self):
        self.paths = golden_files()
        if not self.paths:
            self.skipTest("no golden pages")

    def test_every_page_is_complete(self):
        for path in self.paths:
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue((path.parent / record["image"]).is_file(), path)
            self.assertEqual(path.parent.name, record["store"], path)
            for item in record["expected"]:
                self.assertGreater(item["price"], 0, (path, item))
                self.assertIn(item["checked"], ("image", "agree", "parser"), (path, item))

    def test_every_page_has_an_answer_for_the_current_prompt(self):
        missing = [str(path.relative_to(GOLDEN_DIR)) for path in self.paths
                   if answer_key(path.parent.name)
                   not in json.loads(path.read_text(encoding="utf-8")).get("answers", {})]
        self.assertEqual(missing, [], "prompt changed: run `python scripts/eval_vision.py read` "
                                      "and commit the answers")

    def test_scores_do_not_fall_below_the_baseline(self):
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        report = score_pages()
        self.assertEqual(regressions(report, baseline), [],
                         "the engine reads golden pages worse than the recorded baseline")


if __name__ == "__main__":
    unittest.main()
