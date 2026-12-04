# Endpoint capabilities implementation plan

**Goal** — Test a new connection, explain its reported and tested limits, and apply the usable output capacity without crowding out useful input.

**Architecture** — The quick test collects scoped metadata and a short chat result. Save evidence with the connection. A request-budget calculation shared by context preparation and model transport selects the allowance. Browser controls distinguish automatic and manual budgets and reserve extra probes for explicit user action.

**Stack** — Existing Python, FastAPI, Pydantic, httpx and browser JavaScript. Follow the [approved design](../specs/2026-12-04-endpoint-capabilities-design.md).

## Constraints and review focus

Preserve old YAML and custom endpoint paths. Keep model credentials inside the configured connection. Unknown fields, mismatched models, model-catalog data, accepted-but-ignored options and one-prompt overflows must retain their distinct meanings. Check that retries, compacted turns and new connections send the allowance shown in the UI.

## Implementation and checks

- [x] Add coverage for rich, sparse and unavailable listings, named output-limit errors and a short reply to a high allowance. Extend discovery, the connection test and optional bounded probes. Return a capability report and a server-issued check ID scoped to the tested target.
- [x] Add persistent typed evidence and legacy-compatible connection settings. Save only matching evidence; invalidate stale tests. Keep unknown values blank in the connection form. Expose quick results and optional cancellable probes, including their bounded request cost, in the existing workbench.
- [x] Test configured and automatic budgets with a 32,000-token window and 8,000-token ceiling. Carry the effective allowance through compaction, retries, events and wire transport. Respect supported parameters and the lower of conflicting limits.
- [x] Exercise the complete flow with a loopback service and browser. Update user-facing configuration guidance, run the full Python suite, inspect the release diff, and build a locally verifiable release candidate from the current mainline.
