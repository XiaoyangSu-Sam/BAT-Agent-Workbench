// node scripts/connection-capabilities-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(path.resolve(process.argv[2]));
const withWorkbenchFixture = require("./with-workbench-fixture.cjs");

withWorkbenchFixture(process.argv[3], async ({origin, modelOrigin}) => {
  const browser = await chromium.launch({headless: true});
  const page = await browser.newPage();
  const errors = [], probes = [], saves = [], diagnostics = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname === "/api/models/probe") probes.push(request.postDataJSON());
    if (url.pathname.startsWith("/api/diagnostics/")) diagnostics.push(url.pathname);
    if (url.pathname === "/api/models" && request.method() === "POST") saves.push(request.postDataJSON());
  });
  const report = page.locator("#capabilityPanel");
  const row = label => report.locator("dl > div").filter({has: page.getByText(label, {exact: true})}).locator("dd");
  async function testConnection() {
    await page.click("#testConnection");
    const result = page.locator("#connectionResult.success, #connectionResult.failure");
    await result.waitFor();
    assert.match(await result.getAttribute("class"), /success/, await result.innerText());
    await report.waitFor();
  }
  async function saveAndReopen() {
    await page.click("#enterWorkspace");
    await page.locator("#connectionScreen").waitFor({state:"hidden"});
    await page.click("#settingsButton");
    await report.waitFor();
  }
  async function interruptProbe(interrupt) {
    // Hold the optional check so cancellation is deterministic on a fast loopback service.
    let pending;
    await page.route("**/api/models/probe", route => {pending = route;}, {times:1});
    const started = page.waitForRequest(request => request.url().endsWith("/api/models/probe"));
    await page.click("#runProbe");
    await started;
    const aborted = page.waitForEvent("requestfailed", request => request.url().endsWith("/api/models/probe"));
    await interrupt();
    await pending.continue();
    await aborted;
  }
  try {
    await page.goto(origin);
    await page.fill("#endpoint", modelOrigin + "/capabilities/v1");
    await page.getByText("Advanced settings", {exact:true}).click();
    assert.equal(await page.inputValue("#completionBudget"), "");
    await page.fill("#contextWindow", "24000");
    await page.fill("#completionBudget", "200000");
    await page.click("#findModels");
    await page.selectOption("#discoveredModels", "rich");
    assert.equal(await page.inputValue("#contextWindow"), "24000");
    await testConnection();
    assert.match(await row("Context window").innerText(), /32,000 tokens\s+Reported by service/);
    assert.match(await row("Manual context window").innerText(), /24,000 tokens\s+Entered manually/);
    assert.match(await row("Maximum output per request").innerText(), /16,000 tokens\s+Reported by service/);
    assert.match(await row("Supported request parameters").innerText(), /max_tokens, temperature/);
    assert.match(await row("Native tool calling").innerText(), /Unavailable for this deployment/);
    assert.match(await row("Your output budget").innerText(), /200,000 tokens\s+Entered manually/);
    assert.match(await page.locator("#effectiveBudget").innerText(), /16,000 tokens/);
    assert.equal(probes.length, 0);
    await page.setViewportSize({width:320,height:700});
    const fits = await page.locator("#connectionScreen").evaluate(node => node.scrollWidth <= node.clientWidth + 1);
    assert.equal(fits, true);
    await page.locator("#probeControls summary").press("Enter");
    assert.match(await page.locator("#probeHelp").innerText(), /one synthetic chat request/);
    await page.click("#runProbe");
    await row("Enforced output limit").waitFor();
    assert.match(await row("Enforced output limit").innerText(), /8,000 tokens/);
    assert.match(await page.locator("#effectiveBudget").innerText(), /limits differ.*8,000 tokens/);
    await saveAndReopen();
    assert.match(await page.locator("#visionHelp").innerText(), /two requests.*2,048 output tokens/);
    assert.equal(saves[0].auto_output, false);
    assert.equal(saves[0].max_tokens, 200000);
    assert.ok(saves[0].capability_check_id);
    assert.equal(await page.inputValue("#completionBudget"), "200000");
    assert.equal(await page.inputValue("#contextWindow"), "24000");
    assert.match(await row("Enforced output limit").innerText(), /8,000 tokens/);

    // Older saved settings always carried an explicit max_tokens and had no auto_output flag.
    await page.route("**/api/config", async route => {
      const response = await route.fetch(), body = await response.json();
      for (const model of body.models) delete model.auto_output;
      await route.fulfill({response, json:body});
    });
    await page.reload();
    await page.click("#settingsButton");
    await page.locator("#connectionScreen").waitFor();
    assert.equal(await page.inputValue("#completionBudget"), "200000");
    await page.unroute("**/api/config");
    await page.setViewportSize({width:1280,height:800});
    await page.click("#useSavedModel");
    await page.fill("#prompt", "Confirm the connection budget.");
    await page.click("#send");
    await page.locator("#runStatus").filter({hasText:"Completed"}).waitFor();
    await page.locator("#contextGauge").press("Enter");
    const detail = await page.locator("#contextDetails").innerText();
    assert.match(detail, /output 2\./);
    assert.match(detail, /Output allowance reserved: 8,000 tokens \(max_tokens\)/);
    const metrics = await (await page.request.get(modelOrigin + "/metrics")).json();
    assert.equal(metrics.chat_allowance, 8000);
    await page.click("#diagnose");
    assert.match(await page.locator("#diagnosticBudget").innerText(), /three requests.*1,024 output tokens/);
    assert.equal(diagnostics.length, 0);
    await page.locator("#runDiagnostic").press("Enter");
    await page.locator("#diagnosticResult").filter({hasText:'"chat": "passed"'}).waitFor();
    assert.equal(diagnostics.length, 1);
    await page.click("#closeDiagnostic");
    await page.click("#settingsButton");
    await page.click("#addModel");
    await page.fill("#endpoint", modelOrigin + "/capabilities/v1");
    await page.fill("#modelName", "sparse");
    await testConnection();
    assert.equal(await row("Maximum output per request").innerText(), "Not reported");
    assert.equal(await row("Supported request parameters").innerText(), "Not reported");
    assert.match(await row("Output field used in test").innerText(), /max_completion_tokens\s+Request accepted/);
    assert.match(await row("Rejected parameters").innerText(), /max_tokens\s+Rejected by service/);
    assert.match(await page.locator("#effectiveBudget").innerText(), /Automatic working budget: 4,096/);
    assert.equal(probes.length, 1);
    await page.click("#probeControls summary");
    await page.selectOption("#probeBudget", "8192");
    await page.click("#runProbe");
    await page.locator("#probeResults").getByText("Allowance check · Request accepted").waitFor();
    assert.match(await page.locator("#probeResults").innerText(), /8,192 tokens requested · 2 tokens generated/);
    assert.equal(await row("Maximum output per request").innerText(), "Not reported");

    await page.selectOption("#probeBudget", "32768");
    await interruptProbe(() => page.click("#cancelCheck"));
    assert.equal(await page.locator("#probeStatus").innerText(), "Check cancelled.");
    assert.equal(await page.locator("#enterWorkspace").isEnabled(), true);
    await interruptProbe(() => page.fill("#endpoint", modelOrigin + "/other/v1"));
    assert.equal(await report.isVisible(), false);
    assert.equal(await page.locator("#enterWorkspace").isEnabled(), false);

    await page.fill("#endpoint", modelOrigin + "/capabilities/v1");
    await testConnection();
    await saveAndReopen();
    assert.ok(saves[1].capability_check_id);
    assert.equal(saves[1].auto_output, true);
    assert.equal(saves[1].max_tokens, 4096);
    assert.equal(await page.inputValue("#completionBudget"), "");
    assert.equal(await page.inputValue("#contextWindow"), "");
    assert.equal(probes.length, 4);
    assert.deepEqual(errors, []);
    console.log("PASS: scoped limits, manual and automatic budgets, short probe usage, cancellation, stale drafts and saved settings.");
  } finally { await browser.close(); }
}).catch(error => { console.error(error); process.exitCode = 1; });
