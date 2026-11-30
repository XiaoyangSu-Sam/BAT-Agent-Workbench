# Daily activity windows

A service groups signed event amounts by account for a monitoring window. The input contains ISO 8601 timestamps with UTC offsets or a trailing `Z`. Customers reported that an event appeared in two adjacent windows and another event moved days when its source offset changed.

Repair the public functions `parse_instant(value)` in `instants.py`, `in_window(value, start, end)` in that module and `totals_by_account(events, start, end)` in `report.py`. Compare actual instants in UTC. A window includes its start and excludes its end. An instant without an offset must raise `ValueError`. A reversed window must raise `ValueError`, including when there are no events. An empty window returns an empty result.

Each event is a mapping with `at`, `account` and a signed integer `amount`. Sum all matching events per account, including totals of zero, without changing the inputs. Callers can pass a one-pass iterable.
