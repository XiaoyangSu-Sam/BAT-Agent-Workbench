# Test a local web application

Testing Agent drives a dedicated, visible Edge window. It reads the page's visible controls and results, records check evidence and returns an HTML report in the test chat. Use a local application with synthetic data that can be shared with the configured model and stored in Activity.

## Start a test

1. Install the project's optional `browser` dependency through the approved package source and make the installed Edge browser available to Playwright. [Browser support](https://playwright.dev/python/docs/browsers)
2. Choose **Testing Agent** in the picker. Enter the loopback URL, user task and any allowed input values. Put a separate input on each line.
3. Add the expected row count, row IDs in order or visible alert when the outcome is known. Describe the action and when each check applies. If you give expectations in the task text, the agent records its interpretation before acting.
4. Start the test and use the chat's normal approvals. Open **Download test report** from the final reply or Activity. A pass requires an observed result for every stated check. Missing or incomplete evidence leaves the check blocked.

An unnamed results region is usable when the test view has one visible table. Label other result regions with an accessible name. Row ID checks use the first visible column. While a result is loading, the application should mark it busy so an intermediate result is never used as final evidence.

For the first pilot, use a prepared page without a sign-in step. The test window closes when the run ends or stops. A request the application has already accepted can finish on the application server.
