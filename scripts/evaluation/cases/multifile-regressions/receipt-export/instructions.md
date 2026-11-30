# Receipt CSV export

The receipts service exports customer names and amounts to a UTF-8 CSV string. Names containing punctuation or newlines are splitting records. Half-cent values can be rounded differently between the preview and the CSV.

Repair `amount_text(value)` in `amounts.py` and `receipt_csv(rows)` in `export.py`. Amount inputs are decimal strings. Round to two decimal places using decimal half-up rounding and always return exactly two digits after the decimal point. Render rounded zero as `0.00` even for a negative input. Values that cannot be parsed as finite decimals must raise `ValueError`.

Each input row is a pair `(customer, amount)`. Export a CSV header with fields `customer` and `amount`, followed by each input row in order. Use CRLF record terminators, standard CSV quoting, and preserve customer text exactly. Empty input still yields the header. A one-pass iterable is supported.
