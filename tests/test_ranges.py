import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from leafpress.api import UserError, check_ranges, describe_pages, parse_ranges  # noqa: E402


class ParseRangesTests(unittest.TestCase):
    def test_single_pages_and_ranges(self):
        self.assertEqual(parse_ranges("1", 10), [0])
        self.assertEqual(parse_ranges("1-3, 5, 8-", 10), [0, 1, 2, 4, 7, 8, 9])
        self.assertEqual(parse_ranges("-3", 10), [0, 1, 2])
        self.assertEqual(parse_ranges("4-4", 10), [3])
        self.assertEqual(parse_ranges("10", 10), [9])
        self.assertEqual(parse_ranges("1-", 1), [0])

    def test_order_and_repeats_are_kept(self):
        self.assertEqual(parse_ranges("3, 1-2", 5), [2, 0, 1])
        self.assertEqual(parse_ranges("2, 2", 5), [1, 1])

    def test_spaces_and_lenient_characters(self):
        self.assertEqual(parse_ranges("  1 - 3 ,5  ", 9), [0, 1, 2, 4])
        self.assertEqual(parse_ranges("1–3", 9), [0, 1, 2])          # en dash
        self.assertEqual(parse_ranges("١-٣، ٥", 9), [0, 1, 2, 4])     # Arabic-Indic digits and comma
        self.assertEqual(parse_ranges("۲", 9), [1])                   # Persian digit

    def assertBad(self, text, count, fragment):
        with self.assertRaises(UserError) as ctx:
            parse_ranges(text, count)
        self.assertIn(fragment, str(ctx.exception))

    def test_out_of_range(self):
        self.assertBad("0", 5, "numbered from 1")
        self.assertBad("0-2", 5, "numbered from 1")
        self.assertBad("6", 5, "page 6 is past the end: the file has 5 pages")
        self.assertBad("4-9", 5, "page 9 is past the end")
        self.assertBad("2", 1, "the file has 1 page")
        self.assertBad("12-", 5, "page 12 is past the end")

    def test_backwards(self):
        self.assertBad("5-3", 9, "runs backwards; write 3-5")

    def test_malformed(self):
        for text in ("abc", "1-2-3", "1..3", "--", "-", "1 2", "1;2", "+3", "1.5", "3-a", "p1", "1-3x"):
            with self.subTest(text=text):
                self.assertBad(text, 9, "is not a page number or a range")

    def test_empty(self):
        self.assertBad("", 9, "type the pages")
        self.assertBad("   ", 9, "type the pages")
        self.assertBad("1,,2", 9, "empty item")
        self.assertBad("1,", 9, "empty item")
        self.assertBad(",1", 9, "empty item")

    def test_wrong_types_and_limits(self):
        self.assertBad(None, 9, "type the pages")
        self.assertBad(5, 9, "type the pages")
        self.assertBad("1", 0, "no pages")
        self.assertBad("1," * 1500, 9, "too long")
        self.assertBad("1-30000", 30000, "at most")

    def test_describe(self):
        self.assertEqual(describe_pages([0, 1, 2, 4, 7, 8]), "1-3, 5, 8-9")
        self.assertEqual(describe_pages([2, 0, 1]), "3, 1-2")
        self.assertEqual(describe_pages([]), "")
        self.assertEqual(check_ranges("1-3, 5", 10), {"count": 4, "pages": "1-3, 5"})


if __name__ == "__main__":
    unittest.main()
