import unittest
from datetime import date

from bs4 import BeautifulSoup

from scripts.scrape_maxima import (
    campaign_dates_from_soup,
    campaign_index_metadata,
    reconcile_paldies_prices,
    partition_review_offers,
    build_review_summary,
    _catalogue_for_pdf_page,
    collect_paldies_catalog,
    discover_active_catalogues,
    find_paldies_filter_id,
    offer_dates,
    parse_paldies_card,
    prices_from,
    price_quality,
    repair_cp1251_utf8_mojibake,
    store_formats_from_text,
)


class MaximaScraperTests(unittest.TestCase):
    def test_repairs_cp1251_utf8_mojibake_in_product_names(self):
        self.assertEqual(repair_cp1251_utf8_mojibake("ApelsД«nu Еѕeleja"), "Apelsīnu želeja")
        self.assertEqual(repair_cp1251_utf8_mojibake("AromДЃtiskДЃ svece"), "Aromātiskā svece")
        self.assertEqual(repair_cp1251_utf8_mojibake("Сыр 200 g"), "Сыр 200 g")

    def test_prices_ignore_unit_price_and_parse_split_digits(self):
        text = "Olīvas 360 g (9,14 €/kg); (12,47 €/kg) 3 29 4 49"
        self.assertEqual(prices_from(text), [3.29, 4.49])

    def test_unit_prices_are_removed_without_parentheses(self):
        text = "Olīvas 360 g 9,14 €/kg; 12,47 €/kg 3 29 4 49"
        self.assertEqual(prices_from(text), [3.29, 4.49])

    def test_lithuanian_style_single_month_name_range(self):
        self.assertEqual(
            offer_dates("24.-30. novembris", today=date(2026, 11, 27)),
            ("2026-11-24", "2026-11-30"),
        )

    def test_range_spanning_new_year(self):
        self.assertEqual(
            offer_dates("17. novembris - 4. janvāris", today=date(2026, 11, 27)),
            ("2026-11-17", "2027-01-04"),
        )

    def test_numeric_date_range_with_explicit_year(self):
        self.assertEqual(
            offer_dates("24.11. - 30.11.2026", today=date(2026, 11, 27)),
            ("2026-11-24", "2026-11-30"),
        )

    def test_numeric_new_year_range_year_after_end_date(self):
        self.assertEqual(
            offer_dates("17.11. - 04.01.2027", today=date(2026, 11, 27)),
            ("2026-11-17", "2027-01-04"),
        )

    def test_named_month_new_year_range_year_after_end_date(self):
        self.assertEqual(
            offer_dates("17. novembris - 4. janvāris 2027", today=date(2026, 11, 27)),
            ("2026-11-17", "2027-01-04"),
        )

    def test_campaign_dates_are_read_from_matching_dom_card(self):
        html = """
        <div class="campaign"><h2>Black Friday cenu festivāls</h2><p>26.-30. novembris</p></div>
        <div class="campaign"><h2>Iknedēļas piedāvājums</h2><p>24.-30. novembris</p><a href="/bukleti/ONUKB-W48">Lasīt</a></div>
        <div class="campaign"><h2>Dāvanu katalogs</h2><p>17. novembris - 4. janvāris</p></div>
        """
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(
            campaign_dates_from_soup(
                soup, soup.get_text(" "), "Iknedēļas piedāvājums",
                today=date(2026, 11, 27),
            ),
            ("2026-11-24", "2026-11-30"),
        )

    def test_campaign_index_returns_dates_and_own_detail_url(self):
        html = """
        <div class="campaign">
          <h1>Black Friday cenu festivāls</h1>
          <h2>26.-30. novembris</h2>
          <a href="/bukleti/ONUKB-W48-BF">Lasīt</a>
        </div>
        <div class="campaign">
          <h1>Well Done Premium</h1>
          <h2>24.-30. novembris</h2>
          <a href="/bukleti/ONUKB-W48-WDP">Lasīt</a>
        </div>
        """
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(
            campaign_index_metadata(soup, "Well Done Premium", today=date(2026, 11, 27)),
            (
                "2026-11-24",
                "2026-11-30",
                "https://www.maxima.lv/bukleti/ONUKB-W48-WDP",
            ),
        )

    def test_diaper_size_and_weight_are_not_mistaken_for_shelf_prices(self):
        cases = [
            (
                "Autiņb. PAMPERS PC S7 17+kg 27gab. "
                "(0,48 €/gab.); (0,88 €/gab.) 12 99 23 69",
                [12.99, 23.69],
            ),
            (
                "Autiņb.biks.PAMPERS PC S5 11-17kg 34gab. "
                "(0,38 €/gab.); (0,68 €/gab.) 12 99 22 99",
                [12.99, 22.99],
            ),
            (
                "Autiņb.PAMPERS Pants S6 13-19kg 42gab. "
                "(0,31 €/gab.); (0,57 €/gab.) 12 99 23 99",
                [12.99, 23.99],
            ),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(prices_from(text), expected)

    def test_pack_volume_count_and_size_ranges_are_not_mistaken_for_shelf_prices(self):
        cases = [
            ("Dzēriens OKF Big Ball Grape 0,34L D 2 49 2 99", [2.49, 2.99]),
            ("Enerģ.d.RED BULL Festive Edition 0,25L D 1 79 2 49", [1.79, 2.49]),
            ("Kaps.tr.m.maš. SOMAT Exc.Prem.5in1 42gb. 1 42 2 99", [1.42, 2.99]),
            ("Kazas piena mais. KABRITA 3 12+ 800g 14 99 19 99", [14.99, 19.99]),
            ("Veļ.mazg.līdz.PERSIL Regular 88m.r.3,96L 3 96 8 99", [3.96, 8.99]),
            ("Sporta zeķes PUMA QUARTER izmēri 35-38, 39-42, 43-46 5 49 8 99", [5.49, 8.99]),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(prices_from(text), expected)

    def test_price_per_pair_is_not_mistaken_for_shelf_price(self):
        text = "Zeķes 1 iepak./2 pāri (0,18 €/pāri) 3 99 5 49"
        self.assertEqual(prices_from(text), [3.99, 5.49])

    def test_unit_price_per_piece_is_not_mistaken_for_shelf_price(self):
        text = "Zobu birste (0,99 €/gab.); (1,49 €/gab.) 3 99 4 99"
        self.assertEqual(prices_from(text), [3.99, 4.99])

    def test_find_paldies_filter_id_by_official_label(self):
        soup = BeautifulSoup("""
            <form id="sales-filters-form">
              <a class="lv-filter-category">Latvijas produkti
                <input type="checkbox" name="filters[]" value="20">
              </a>
              <a class="lv-filter-category">Ar PALDIES karti
                <input type="checkbox" name="filters[]" value="18">
              </a>
            </form>
        """, "html.parser")
        self.assertEqual(find_paldies_filter_id(soup), "18")

    def test_parse_paldies_card_keeps_product_id_prices_and_validity(self):
        soup = BeautifulSoup("""
          <div class="item paldies-card offer-2-l-sp-sku units-price"
               data-product-id="261106"
               data-dates-interval="24.11. - 30.11.2026.">
            <img alt="Paldies" src="/images/front/icons/paldies-icon.png">
            <img alt="Olīvas pildītas ar apelsīniem WELL DONE PREMIUM, 360 g"
                 src="/uploads/olives.png">
            <div class="price">(9,14 €/kg); (12,47 €/kg) 3 29 4 49</div>
          </div>
        """, "html.parser")
        card = soup.select_one(".item")
        offer = parse_paldies_card(card, "https://www.maxima.lv/piedavajumi/?filters%5B%5D=18")
        self.assertEqual(offer["sourceProductId"], "261106")
        self.assertEqual(offer["price"], 3.29)
        self.assertEqual(offer["regularPrice"], 4.49)
        self.assertEqual(offer["paldiesPrice"], 3.29)
        self.assertEqual(offer["priceWithoutPaldies"], 4.49)
        self.assertTrue(offer["requiresPaldies"])
        self.assertTrue(offer["paldiesMarkerDetected"])
        self.assertEqual(offer["validFrom"], "2026-11-24")
        self.assertEqual(offer["validUntil"], "2026-11-30")
        self.assertEqual(offer["quality"]["priceStatus"], "verified")

    def test_collect_paldies_catalog_walks_every_offset(self):
        def card_html(product_id, name, price):
            return f"""
              <div class="item paldies-card" data-product-id="{product_id}"
                   data-dates-interval="24.11. - 30.11.2026.">
                <img alt="Paldies" src="/images/front/icons/paldies-icon.png">
                <img alt="{name}" src="/uploads/{product_id}.png">
                <div class="price">{price} 4 99</div>
              </div>
            """

        first_page_html = """
          <form id="sales-filters-form">
            <a class="lv-filter-category">Ar PALDIES karti
              <input type="checkbox" name="filters[]" value="18">
            </a>
            <input id="ajax-load-more-url" value="/ajax/salesloadmore">
            <input name="sort_by" value="newest">
            <select id="filter_limit"><option value="2">2</option><option value="1">1</option></select>
          </form>
        """

        class FakeResponse:
            def __init__(self, value):
                self.value = value
                self.text = value if isinstance(value, str) else ""

            def raise_for_status(self):
                return None

            def json(self):
                return self.value

        class FakeSession:
            def __init__(self):
                self.offsets = []

            def get(self, url, headers=None, timeout=None, params=None):
                if url == "https://www.maxima.lv/piedavajumi/":
                    return FakeResponse(first_page_html)
                query = dict(params or [])
                self.offsets.append(int(query.get("offset", "0")))
                offset = int(query.get("offset", "0"))
                pages = {
                    0: card_html("sku-1", "Jogurts VALMIERA, 180 g", "2 29"),
                    2: card_html("sku-3", "Siers WELL DONE, 200 g", "3 29"),
                }
                html = pages.get(offset, "")
                if offset == 0:
                    html += card_html("sku-2", "Piens VALMIERA, 1 l", "1 29")
                return FakeResponse({"totalItems": 3, "html": html})

        session = FakeSession()
        offers, reviews, metadata = collect_paldies_catalog(session)
        self.assertEqual(session.offsets, [0, 2])
        self.assertEqual(len(offers), 3)
        self.assertEqual(reviews, [])
        self.assertEqual(metadata["expectedOffers"], 3)
        self.assertEqual(metadata["collectedProducts"], 3)
        self.assertEqual(metadata["pages"], 2)
        self.assertTrue(metadata["complete"])

    def test_discover_active_catalogues_uses_current_dates_and_pdf_links(self):
        class FakeResponse:
            def __init__(self, text):
                self.text = text

            def raise_for_status(self):
                return None

        class FakeSession:
            def get(self, url, headers=None, timeout=None):
                if url == "https://www.maxima.lv/bukleti/":
                    return FakeResponse("""
                      <div class="campaign">
                        <h2>Black Friday cenu festivāls</h2>
                        <p>26.11. - 30.11.2026.</p>
                        <a href="/bukleti/black-friday">Lasīt</a>
                      </div>
                      <div class="campaign">
                        <h2>Pagājušās nedēļas akcija</h2>
                        <p>10.11. - 16.11.2026.</p>
                        <a href="/bukleti/old">Lasīt</a>
                      </div>
                    """)
                return FakeResponse("""
                  <h1>Black Friday cenu festivāls</h1>
                  <p>Piedāvājums spēkā visos MAXIMA X, XX un XXX veikalos</p>
                  <a href="/uploads/test.pdf">Lasīt PDF formātā</a>
                """)

        catalogues = discover_active_catalogues(
            FakeSession(), BeautifulSoup("""
              <div class="campaign">
                <h2>Black Friday cenu festivāls</h2>
                <p>26.11. - 30.11.2026.</p>
                <a href="/bukleti/black-friday">Lasīt</a>
              </div>
              <div class="campaign">
                <h2>Pagājušās nedēļas akcija</h2>
                <p>10.11. - 16.11.2026.</p>
                <a href="/bukleti/old">Lasīt</a>
              </div>
            """, "html.parser"),
            date(2026, 11, 27),
        )
        self.assertEqual(len(catalogues), 1)
        self.assertEqual(catalogues[0]["name"], "Black Friday cenu festivāls")
        self.assertEqual(catalogues[0]["pdfSources"], ["https://www.maxima.lv/uploads/test.pdf"])
        self.assertEqual(catalogues[0]["storeFormats"], ["X", "XX", "XXX"])

    def test_partition_review_offers_excludes_downgraded_items_from_verified_feed(self):
        verified = {"offerId": "verified-1", "quality": {"priceStatus": "verified"}}
        downgraded = {
            "offerId": "review-1",
            "quality": {"priceStatus": "review", "issues": ["ambiguous_paldies_prices"]},
        }
        missing_status = {"offerId": "review-2"}
        kept, review = partition_review_offers([verified, downgraded, missing_status])
        self.assertEqual(kept, [verified])
        self.assertEqual(review, [downgraded, missing_status])

    def test_review_summary_counts_issues_campaigns_and_examples(self):
        reviews = [
            {
                "campaign": "Weekly",
                "name": "Product A",
                "price": 1.99,
                "quality": {"issues": ["price_mismatch", "product_name_ambiguous"]},
                "reviewEvidence": {"rawCellText": "Product A 1 99"},
            },
            {
                "campaign": "Weekly",
                "name": "Product B",
                "price": 2.99,
                "quality": {"issues": ["price_mismatch"]},
            },
            {
                "campaign": "Black Friday",
                "name": "Product C",
                "price": 3.99,
                "quality": {"issues": []},
            },
        ]
        summary = build_review_summary(reviews)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["byIssue"]["price_mismatch"], 2)
        self.assertEqual(summary["byIssue"]["product_name_ambiguous"], 1)
        self.assertEqual(summary["byIssue"]["unspecified_review"], 1)
        self.assertEqual(summary["byCatalogue"]["Weekly"], 2)
        self.assertEqual(summary["byCatalogue"]["Black Friday"], 1)
        self.assertEqual(
            summary["examplesByIssue"]["price_mismatch"][0]["rawCellText"],
            "Product A 1 99",
        )

    def test_reconcile_pdf_paldies_prices_from_official_catalogue(self):
        scope = {
            "validFrom": "2026-11-24",
            "validUntil": "2026-11-30",
            "storeFormats": ["X", "XX", "XXX"],
        }
        pdf_offers = [{
            "canonicalProductId": "product-123",
            "sourceId": "maxima-well-done-premium",
            "requiresPaldies": True,
            **scope,
            "price": 7.99,
            "regularPrice": None,
            "paldiesPrice": 7.99,
            "priceWithoutPaldies": None,
            "discountPercent": None,
            "quality": {"priceStatus": "verified", "issues": []},
        }]
        paldies_offers = [{
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 5.99,
            "regularPrice": 7.99,
            "paldiesPrice": 5.99,
            "priceWithoutPaldies": 7.99,
            "discountPercent": 25,
            "quality": {"priceStatus": "verified"},
        }]
        count = reconcile_paldies_prices(pdf_offers, paldies_offers)
        self.assertEqual(count, 1)
        self.assertEqual(pdf_offers[0]["price"], 5.99)
        self.assertEqual(pdf_offers[0]["regularPrice"], 7.99)
        self.assertEqual(pdf_offers[0]["discountPercent"], 25)

    def test_reconcile_refuses_different_paldies_dates_or_store_formats(self):
        scope = {
            "validFrom": "2026-11-24",
            "validUntil": "2026-11-30",
            "storeFormats": ["X", "XX"],
        }
        pdf_offer = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 7.99,
            "quality": {"priceStatus": "verified", "issues": []},
        }
        source = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 5.99,
            "regularPrice": 7.99,
            "discountPercent": 25,
            "quality": {"priceStatus": "verified"},
        }

        date_mismatch = {**source, "validFrom": "2026-11-25"}
        self.assertEqual(
            reconcile_paldies_prices([dict(pdf_offer)], [date_mismatch]),
            0,
        )
        self.assertEqual(pdf_offer["price"], 7.99)

        format_mismatch = {**source, "storeFormats": ["XXX"]}
        offer_copy = dict(pdf_offer)
        self.assertEqual(
            reconcile_paldies_prices([offer_copy], [format_mismatch]),
            0,
        )
        self.assertEqual(offer_copy["price"], 7.99)

    def test_reconcile_marks_conflicting_paldies_prices_for_review(self):
        scope = {
            "validFrom": "2026-11-24",
            "validUntil": "2026-11-30",
            "storeFormats": ["X", "XX", "XXX"],
        }
        offer = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 7.99,
            "quality": {"priceStatus": "verified", "issues": []},
        }
        source = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 5.99,
            "regularPrice": 7.99,
            "discountPercent": 25,
            "quality": {"priceStatus": "verified"},
        }
        conflicting = {**source, "price": 6.29}

        self.assertEqual(
            reconcile_paldies_prices([offer], [source, conflicting]),
            0,
        )
        self.assertEqual(offer["price"], 7.99)
        self.assertEqual(offer["quality"]["priceStatus"], "review")
        self.assertIn("ambiguous_paldies_prices", offer["quality"]["issues"])
        self.assertEqual(len(offer["reviewEvidence"]["paldiesCandidates"]), 2)

    def test_reconcile_marks_paldies_discount_mismatch_for_review(self):
        scope = {
            "validFrom": "2026-11-24",
            "validUntil": "2026-11-30",
            "storeFormats": ["X", "XX", "XXX"],
        }
        offer = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 7.99,
            "quality": {"priceStatus": "verified", "issues": []},
        }
        source = {
            "canonicalProductId": "product-123",
            "requiresPaldies": True,
            **scope,
            "price": 5.99,
            "regularPrice": 7.99,
            "discountPercent": 20,
            "quality": {"priceStatus": "verified"},
        }

        self.assertEqual(reconcile_paldies_prices([offer], [source]), 0)
        self.assertEqual(offer["price"], 7.99)
        self.assertEqual(offer["quality"]["priceStatus"], "review")
        self.assertIn(
            "paldies_discount_percent_mismatch",
            offer["quality"]["issues"],
        )
        self.assertEqual(
            offer["reviewEvidence"]["paldiesCandidate"]["computedDiscountPercent"],
            25,
        )

    def test_well_done_page_is_detected_with_one_text_mention(self):
        weekly = {"id": "maxima-weekly", "name": "Iknedēļas piedāvājums"}
        premium = {"id": "maxima-well-done-premium", "name": "Well Done Premium"}
        result = _catalogue_for_pdf_page(
            "WELL DONE PREMIUM Aitas siers 150 g 3 99 4 99",
            [weekly, premium],
            weekly,
        )
        self.assertEqual(result["id"], "maxima-well-done-premium")

    def test_campaign_sharing_the_pdf_is_found_by_its_printed_title(self):
        weekly = {"id": "maxima-weekly", "name": "Iknedēļas piedāvājums"}
        premium = {"id": "maxima-well-done-premium", "name": "Well Done Premium"}
        weekend = {"id": "maxima-catalogue-maximali-izdevigas-brivdienas",
                   "name": "Maximāli izdevīgas brīvdienas"}
        # The KC49 weekly PDF's last page; its text layer drops the drawn "x".
        page = ("Saldēts Ražots Latvijā +0,10 € depozīts ma imāli izdevīgas brīvdienas "
                "Atlaides nesummējas 03.12. - 07.12.2026 Atlantijas laša fileja WELL DONE 100 g")
        self.assertEqual(_catalogue_for_pdf_page(page, [weekly, premium, weekend], weekly)["id"],
                         weekend["id"])
        # One shared word is not a title.
        self.assertEqual(_catalogue_for_pdf_page("Izdevīgas cenas augļiem", [weekly, weekend],
                                                 weekly)["id"], "maxima-weekly")

    def test_detect_all_explicit_store_formats(self):
        text = "Piedāvājums spēkā visos MAXIMA X, XX un XXX veikalos"
        self.assertEqual(store_formats_from_text(text), ["X", "XX", "XXX"])

    def test_detect_single_explicit_store_format(self):
        self.assertEqual(
            store_formats_from_text("Piedāvājums spēkā MAXIMA XX veikalos"),
            ["XX"],
        )

    def test_reversed_pdf_price_order_is_normalized_to_promo_then_regular(self):
        price, regular, discount, issues = price_quality(
            [44.95, 6.99],
            "Aromāta 1 gab. 44,95 6 99",
        )
        self.assertEqual((price, regular), (6.99, 44.95))
        self.assertEqual(discount, 84)
        self.assertEqual(issues, [])

    def test_multi_buy_price_order_remains_ambiguous(self):
        price, regular, discount, issues = price_quality(
            [2.98, 1.49],
            "Biezpiena krēms EMMA 2x 200 g 1+1 1 49",
        )
        self.assertEqual(price, 2.98)
        self.assertIsNone(regular)
        self.assertIsNone(discount)
        self.assertIn("ambiguous_multi_buy_price_order", issues)

    def test_discount_mismatch_requires_review(self):
        _, _, _, issues = price_quality([3.29, 4.49], "3 29 4 49 -20%")
        self.assertIn("discount_percent_mismatch", issues)

    def test_more_than_two_shelf_prices_requires_review(self):
        _, _, _, issues = price_quality([1.00, 2.00, 3.00], "1,00 2,00 3,00")
        self.assertIn("ambiguous_multiple_price_values", issues)

    def test_paired_unit_prices_are_removed_only_when_shelf_prices_remain(self):
        self.assertEqual(
            prices_from(
                "Maltā kafija MERRILD IN 400 g (12,48 19,98 €/kg) 1 49 3 19"
            ),
            [1.49, 3.19],
        )
        # If no shelf-price tokens remain, preserve the current conservative
        # review evidence rather than treating a unit price as a sale price.
        self.assertEqual(
            prices_from("Mini Fuet WELL DONE 320 g (21,84 37,47 €/kg) 11"),
            [21.84],
        )


if __name__ == "__main__":
    unittest.main()
