import csv
from io import StringIO
import unittest

from amounts import amount_text
from export import receipt_csv


class ReceiptExportTests(unittest.TestCase):
    def test_rounds_decimal_half_cents_symmetrically(self):
        self.assertEqual([amount_text(s) for s in ("1.005", "-2.675", "12", "0.005")],
                         ["1.01", "-2.68", "12.00", "0.01"])

    def test_strips_negative_zero_without_discarding_cents(self):
        self.assertEqual(amount_text("-0.004"), "0.00")
        self.assertEqual(amount_text("-0.006"), "-0.01")

    def test_invalid_amounts(self):
        for value in ("invalid", "Infinity", "NaN", "-Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                amount_text(value)

    def test_empty_file_header_and_line_terminators(self):
        self.assertEqual(receipt_csv(iter(())), "customer,amount\r\n")

    def test_roundtrip_preserves_punctuation_and_embedded_newlines(self):
        names = ['Mae, Jr.', 'The "Co-op"', 'Two\r\nRows', 'Zoë']
        data = receipt_csv(zip(names, ["1.005", "0", "-0.001", "12.5"]))
        self.assertEqual(list(csv.reader(StringIO(data, newline=""))),
                         [["customer", "amount"], [names[0], "1.01"], [names[1], "0.00"],
                          [names[2], "0.00"], [names[3], "12.50"]])
        self.assertTrue(data.endswith("\r\n"))
