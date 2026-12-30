import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import gemini_pdf_review as ledger
from scripts.booklet_images import find_photo_in_box
from scripts.booklet_vision import (
    HybridReader, PageReader, VisionCache, attach_photos, fitz, meta_for_booklet, open_pdf_pages,
    pending_queue, process_pending, replace_read_pages,
)
from scripts.stores import Store, by_id

HYBRID = Store("demo", "Demo", "scrape_demo.py", "data/demo-offers.json", "x", extractor="hybrid")
PARSER = Store("demo", "Demo", "scrape_demo.py", "data/demo-offers.json", "x")
SOURCE = "https://x/demo.pdf"
BOOKLET = {"id": "demo-1", "name": "Demo buklets", "validFrom": "2026-11-24", "validUntil": "2026-11-30"}


def card(name="Piens Alma", price=0.99, box=(100, 100, 300, 400)):
    return {"name": name, "price": price, "regularPrice": 1.39, "discountPercent": 29,
            "box_2d": list(box), "confidence": 0.9, "evidence": "0,99"}


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "usage.json"
        self.env = mock.patch.dict(os.environ, {"GEMINI_USAGE_LEDGER": str(self.path),
                                                "GEMINI_DAILY_BUDGET": "10"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_reservations_share_the_daily_budget(self):
        self.assertEqual(ledger.reserve_requests(6, "2026-11-28"), 6)
        self.assertEqual(ledger.reserve_requests(6, "2026-11-28"), 4)  # only 4 left
        self.assertEqual(ledger.reserve_requests(1, "2026-11-28"), 0)
        self.assertEqual(ledger.release_requests(3, "2026-11-28"), 7)   # 3 were not sent
        self.assertEqual(ledger.reserve_requests(5, "2026-11-28"), 3)
        self.assertEqual(ledger.reserve_requests(5, "2026-11-29"), 5)   # a new day
        self.assertFalse(self.path.with_suffix(".lock").exists())

    def test_a_top_up_leaves_room_for_scrapers_that_start_later(self):
        self.assertEqual(ledger.reserve_requests(6, "2026-11-28"), 6)
        self.assertEqual(ledger.reserve_requests(10, "2026-11-28", keep=3), 1)
        self.assertEqual(ledger.reserve_requests(10, "2026-11-28", keep=3), 0)
        self.assertEqual(ledger.reserve_requests(3, "2026-11-28"), 3)  # the kept share

    def test_a_scraper_past_its_share_takes_the_unused_budget(self):
        from scripts import booklet_vision
        answer = {"candidates": [{"content": {"parts": [{"text": json.dumps({"results": []})}]}}]}
        env = {"BOOKLET_VISION_MAX_REQUESTS": "4", "GEMINI_DAILY_BUDGET": "30",
               "GEMINI_MIN_INTERVAL": "0"}
        with mock.patch.dict(os.environ, env),                 mock.patch.object(booklet_vision, "load_api_key", return_value="k"),                 mock.patch.object(ledger.GeminiClient, "_post", return_value=(200, answer, "")):
            os.environ.pop(booklet_vision.NO_GEMINI_ENV, None)
            ledger.reserve_requests(5, "x")  # another day's entry is ignored
            with booklet_vision.gemini_client(HYBRID) as client:
                answers = [client.generate(b"png", "p") for _ in range(40)]
            # 4 of its own share, then 10 + 10 + 2: 4 stay for the next scraper.
            self.assertEqual(sum(answer is not None for answer in answers), 26)
            self.assertTrue(client.quota_exhausted)
            today = time.strftime("%Y-%m-%d", time.gmtime())
            self.assertEqual(ledger.reserve_requests(10, today), 4)

            # Late in the run the scraper keeps to its share.
            with mock.patch.object(booklet_vision, "_STARTED", time.monotonic() - 3600),                     mock.patch.dict(os.environ, {"GEMINI_DAILY_BUDGET": "100"}):
                with booklet_vision.gemini_client(HYBRID) as client:
                    late = [client.generate(b"png", "p") for _ in range(10)]
            self.assertEqual(sum(answer is not None for answer in late), 4)

    def test_requests_are_spaced_across_processes(self):
        now = [1000.0]
        slept = []

        def sleep(seconds):
            slept.append(round(seconds, 2))
            now[0] += seconds

        ledger.wait_turn(4.5, sleep=sleep, clock=lambda: now[0])   # first request: no wait
        now[0] += 1.0                                                # another process, 1 s later
        ledger.wait_turn(4.5, sleep=sleep, clock=lambda: now[0])
        self.assertEqual(slept, [3.5])
        self.assertFalse(self.path.with_suffix(".lock").exists())

    def test_stale_lock_is_broken(self):
        lock = self.path.with_suffix(".lock")
        lock.write_text("", encoding="utf-8")
        old = time.time() - ledger.STALE_LOCK_SECONDS - 5
        os.utime(lock, (old, old))
        self.assertEqual(ledger.reserve_requests(2, "2026-11-28"), 2)


class MergeTests(unittest.TestCase):
    def test_read_pages_replace_parser_items_of_that_booklet_only(self):
        parser = [{"offerId": "a", "source": SOURCE, "pdfPage": 1},
                  {"offerId": "b", "source": SOURCE, "pdfPage": 2},
                  {"offerId": "c", "source": "https://x/other.pdf", "pdfPage": 1}]
        vision = [{"offerId": "v", "source": SOURCE, "pdfPage": 1}]
        merged = replace_read_pages(parser, SOURCE, {1}, vision)
        self.assertEqual([item["offerId"] for item in merged], ["b", "c", "v"])

    def test_meta_for_booklet(self):
        self.assertEqual(meta_for_booklet(BOOKLET, SOURCE),
                         {"campaign": "Demo buklets", "campaignId": "demo-1", "source": SOURCE,
                          "validFrom": "2026-11-24", "validUntil": "2026-11-30"})

    def test_parser_chains_are_left_alone(self):
        offers = [{"offerId": "a"}]
        with HybridReader(PARSER) as hybrid:
            self.assertEqual(hybrid.merge(b"%PDF", {}, offers, []), (offers, [], {}))


@unittest.skipIf(fitz is None, "PyMuPDF not installed")
class HybridPdfTests(unittest.TestCase):
    def pdf(self, pages=2, photo=None):
        document = fitz.open()
        for number in range(pages):
            page = document.new_page(width=600, height=800)
            page.insert_text((70, 110), f"PIENS ALMA {number}", fontsize=12)
            page.insert_text((70, 220), "0,99", fontsize=20)
            if photo is not None:
                pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 60), False)
                pixmap.set_rect(pixmap.irect, (200, 30, 30))
                page.insert_image(fitz.Rect(*photo), pixmap=pixmap)
        content = document.tobytes()
        document.close()
        return content

    def test_hybrid_merge_takes_vision_pages_and_keeps_the_rest(self):
        content = self.pdf()
        digest = hashlib.sha256(content).hexdigest()
        parser = [{"offerId": "p1", "name": "x", "source": SOURCE, "pdfPage": 1},
                  {"offerId": "p2", "name": "y", "source": SOURCE, "pdfPage": 2}]
        with tempfile.TemporaryDirectory() as temp:
            cache = VisionCache("demo", Path(temp), prompt="t")
            cache.put(f"pdf:{digest}:p1", {"results": [card()]}, "m")
            hybrid = HybridReader(HYBRID)
            hybrid.reader = PageReader(HYBRID, cache)  # no Gemini today
            offers, reviews, stats = hybrid.merge(content, meta_for_booklet(BOOKLET, SOURCE), parser, [])
        self.assertEqual(stats, {"pageCount": 2, "visionPages": 1, "visionComplete": False})
        self.assertEqual([o.get("offerId") for o in offers][0], "p2")
        vision = offers[1]
        self.assertEqual((vision["pdfPage"], vision["price"], vision["campaignId"]), (1, 0.99, "demo-1"))
        self.assertEqual(vision["cardBox"], [0.1, 0.1, 0.4, 0.3])

    @staticmethod
    def booklet(price="0,99", title="demo"):
        document = fitz.open()
        page = document.new_page(width=600, height=800)
        for line in range(12):
            page.insert_text((70, 300 + 20 * line), f"PRECE NUMURS {line}", fontsize=10)
        page.insert_text((70, 220), price, fontsize=20)
        document.set_metadata({"title": title})
        content = document.tobytes()
        document.close()
        return content

    def page_of(self, content):
        with open_pdf_pages(content, lambda n, t: {}, key_by_text=True) as pages:
            return pages[0]

    def test_uploaded_again_pdf_keeps_its_answers(self):
        first, again = self.booklet(title="a"), self.booklet(title="b")
        self.assertNotEqual(first, again)
        with tempfile.TemporaryDirectory() as temp:
            cache = VisionCache("demo", Path(temp), prompt="t")
            # Stored before pages were known by their text.
            cache.put(f"pdf:{hashlib.sha256(first).hexdigest()}:p1", {"results": [card()]}, "m")
            reader = PageReader(HYBRID, cache)
            self.assertEqual(reader.read(self.page_of(first))[1], "m")
            self.assertEqual(reader.read(self.page_of(again))[1], "m")
            self.assertEqual(reader.read(self.page_of(self.booklet(price="0,89"))), (None, None))

    def test_page_with_little_text_is_known_by_its_file(self):
        self.assertTrue(self.page_of(self.pdf(pages=1)).key.startswith("pdf:"))

    def test_photo_inside_the_card_box(self):
        # The card box covers x 0.1-0.4, y 0.1-0.3 of a 600 x 800 page.
        content = self.pdf(pages=1, photo=(80, 120, 200, 220))
        with tempfile.TemporaryDirectory() as temp:
            with open_pdf_pages(content, lambda n, t: meta_for_booklet(BOOKLET, SOURCE)) as pages:
                page = pages[0].pdf_page
                self.assertIsNotNone(find_photo_in_box(page, (0.1, 0.1, 0.4, 0.3)))
                self.assertIsNone(find_photo_in_box(page, (0.6, 0.6, 0.9, 0.9)))
                offers = [{"offerId": "demo-x", "pdfPage": 1, "cardBox": [0.1, 0.1, 0.4, 0.3]},
                          {"offerId": "demo-y", "pdfPage": 1, "cardBox": [0.6, 0.6, 0.9, 0.9]}]
                self.assertEqual(attach_photos(pages, offers, Path(temp) / "img"), 1)
            self.assertTrue((Path(temp) / "img").joinpath(Path(offers[0]["image"]).name).is_file())
            self.assertNotIn("image", offers[1])

    def test_page_wide_art_is_not_a_photo(self):
        content = self.pdf(pages=1, photo=(0, 0, 600, 400))
        with open_pdf_pages(content, lambda n, t: {}) as pages:
            self.assertIsNone(find_photo_in_box(pages[0].pdf_page, (0.0, 0.0, 1.0, 0.5)))


class QwenQueueTests(unittest.TestCase):
    def fill(self, root: Path, store_id: str, count: int) -> None:
        folder = root / store_id
        folder.mkdir(parents=True)
        for number in range(count):
            (folder / f"{number:02d}.json").write_text(
                json.dumps({"key": f"{store_id}:{number}", "number": number + 1}), encoding="utf-8")
            (folder / f"{number:02d}.png").write_bytes(b"png")

    def test_chains_take_turns(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fill(root, "lidl", 3)
            self.fill(root, "vesko", 1)
            order = [(store.id, path.stem) for store, path in pending_queue(root)]
        self.assertEqual(order, [("lidl", "00"), ("vesko", "00"), ("lidl", "01"), ("lidl", "02")])

    def test_time_budget_stops_the_step(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.fill(root, "beta", 3)
            ticks = iter([0, 0, 30, 61 * 60, 61 * 60])
            updated = process_pending(root, run=lambda image, prompt: {"results": []},
                                      cache_dir=root / "cache", minutes=60, clock=lambda: next(ticks))
            self.assertEqual(updated, {"beta"})
            self.assertEqual(len(list((root / "beta").glob("*.json"))), 1)
            self.assertEqual(len(VisionCache(by_id("beta").id, root / "cache").pages), 2)


if __name__ == "__main__":
    unittest.main()
