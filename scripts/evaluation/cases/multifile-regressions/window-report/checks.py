import unittest
from datetime import datetime, timezone

from instants import in_window, parse_instant
from report import totals_by_account


class WindowReportTests(unittest.TestCase):
    def test_preserves_instant_across_midnight(self):
        self.assertEqual(parse_instant("2024-03-02T00:15:00+02:00"),
                         datetime(2024, 3, 1, 22, 15, tzinfo=timezone.utc))

    def test_naive_input_rejected(self):
        with self.assertRaises(ValueError):
            parse_instant("2024-03-01T22:15:00")

    def test_adjacent_boundaries_have_single_owner(self):
        left = "2024-03-01T00:00:00Z"
        right = "2024-03-02T00:00:00Z"
        self.assertTrue(in_window("2024-02-29T19:00:00-05:00", left, right))
        self.assertFalse(in_window(right, left, right))
        self.assertFalse(in_window(left, left, left))

    def test_invalid_bounds_checked_even_without_records(self):
        with self.assertRaises(ValueError):
            totals_by_account(iter(()), "2024-03-02T00:00:00Z", "2024-03-01T00:00:00Z")

    def test_accumulates_only_eligible_signed_events(self):
        events = [
            {"at": "2024-03-01T12:00:00Z", "account": "a", "amount": 9},
            {"at": "2024-03-02T01:00:00+02:00", "account": "a", "amount": -9},
            {"at": "2024-03-01T16:00:00Z", "account": "b", "amount": 3},
            {"at": "2024-03-02T00:00:00Z", "account": "b", "amount": 5},
        ]
        original = [dict(event) for event in events]
        self.assertEqual(totals_by_account(iter(events), "2024-03-01T00:00:00Z",
                                           "2024-03-02T00:00:00Z"), {"a": 0, "b": 3})
        self.assertEqual(events, original)
