# Warehouse reservations

The order importer calls `reserve(stock, lines)` in `reservations.py`. Each line is a pair of a case-insensitive SKU and a positive integer quantity. A duplicate SKU split across lines can currently bypass the availability check. Failed orders have also left stock partly debited.

Keep the public functions `requested(lines)` in `orders.py` and `reserve(stock, lines)`. Strip surrounding spaces and uppercase SKUs. Reject empty SKUs and non-positive or non-integer quantities (including booleans) with `ValueError`. Combine duplicate lines. The input can be a one-pass iterable.

Stock keys already use the canonical uppercase form. On success, deduct the entire order in place and return its combined SKU-to-quantity mapping. On an unknown or insufficient SKU, raise `ValueError` and preserve all original stock balances. An empty order returns an empty mapping.
