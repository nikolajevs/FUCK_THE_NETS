import unittest
from datetime import date

from scripts.common import period_dates


class PeriodDatesTests(unittest.TestCase):
    def test_new_year_week(self):
        for today in (date(2026, 12, 27), date(2026, 12, 29), date(2027, 1, 2)):
            with self.subTest(today=today):
                self.assertEqual(period_dates(28, 12, None, 3, 1, None, today),
                                 ("2026-12-28", "2027-01-03"))

    def test_next_week_announced_in_december(self):
        self.assertEqual(period_dates(4, 1, None, 10, 1, None, date(2026, 12, 29)),
                         ("2027-01-04", "2027-01-10"))

    def test_old_booklet_stays_in_the_past(self):
        self.assertEqual(period_dates(5, 11, None, 25, 11, None, date(2027, 6, 1)),
                         ("2026-11-05", "2026-11-25"))

    def test_printed_end_year_is_trusted(self):
        self.assertEqual(period_dates(28, 12, None, 3, 1, "2027", date(2026, 12, 29)),
                         ("2026-12-28", "2027-01-03"))

    def test_impossible_date(self):
        self.assertEqual(period_dates(31, 2, None, 3, 3, None, date(2026, 3, 1)), (None, None))


if __name__ == "__main__":
    unittest.main()
