import unittest

from orders import requested
from reservations import reserve


class ReservationTests(unittest.TestCase):
    def test_combines_normalized_keys_from_one_pass_input(self):
        self.assertEqual(requested(iter([(" ab ", 2), ("AB", 1), ("x", 4)])),
                         {"AB": 3, "X": 4})

    def test_quantity_and_sku_validation(self):
        for line in [("  ", 1), ("A", 0), ("A", -1), ("A", True), ("A", 1.5), ("A", "1")]:
            with self.subTest(line=line), self.assertRaises(ValueError):
                requested([line])

    def test_rejects_collective_shortfall_without_mutation(self):
        stock = {"A": 3, "B": 10}
        with self.assertRaises(ValueError):
            reserve(stock, [("A", 2), ("a", 2)])
        self.assertEqual(stock, {"A": 3, "B": 10})

    def test_later_unknown_sku_preserves_all_balances(self):
        stock = {"B": 6}
        with self.assertRaises(ValueError):
            reserve(stock, [("B", 4), ("UNKNOWN", 1)])
        self.assertEqual(stock, {"B": 6})

    def test_exact_fill_and_empty_order(self):
        stock = {"A": 3, "B": 5}
        self.assertEqual(reserve(stock, iter([("a", 1), (" A ", 2)])), {"A": 3})
        self.assertEqual(reserve(stock, []), {})
        self.assertEqual(stock, {"A": 0, "B": 5})
