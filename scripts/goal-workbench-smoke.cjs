// node scripts/goal-workbench-smoke.cjs <Playwright module> <existing Python> [--unattended]
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));
const python = process.argv[3];
const unattended = process.argv.includes("--unattended");

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-goal-workbench-"));
  let browser, server, exited, page;
  try {
    server = spawn(python, ["-u", path.join(__dirname, "goal_workbench_fixture.py"), scratch,
      ...(unattended ? ["--unattended"] : [])], {windowsHide: true, stdio: ["pipe", "pipe", "inherit"]});
    exited = once(server, "exit");
    const lines = readline.createInterface({input: server.stdout});
    const [port] = await Promise.race([once(lines, "line"), exited.then(() => { throw Error("Fixture failed to start."); })]);
    assert.match(port, /^\d+$/);
    const origin = "http://127.0.0.1:" + port;
    browser = await chromium.launch({headless: true});
    const context = await browser.newContext();
    page = await context.newPage();
    const errors = [];
    const observe = p => { p.setDefaultTimeout(30000); p.on("pageerror", e => errors.push(e.message)); };
    observe(page);
    await page.goto(origin);
    const prompt = () => page.getByRole("textbox", {name: "Message to the agent"});
    await prompt().fill("/goal");
    await page.getByRole("option").getByText("/goal", {exact: true}).click();
    await prompt().fill("/goal Deliver the release text and confirm it from the live target.");
    await page.getByRole("button", {name: "Send message"}).click();
    await page.locator("#goalPanel").waitFor();
    const session = await page.evaluate(() => localStorage.getItem("bat.session"));
    assert.ok(session);
    if (!unattended) {
      await page.locator("#approvalText").filter({hasText: "Disposable release target"}).waitFor();
      assert.ok(await page.locator("#allowAll").isHidden());
      await page.close();
      page = await context.newPage(); observe(page);
      await page.goto(origin);
      await page.locator("#approvalText").filter({hasText: "Disposable release target"}).waitFor();
      assert.match(await page.locator("#approvalText").innerText(), /Revision [a-f\d]{64}/);
      await page.locator("#approvalCommand").filter({hasText: "operator_release.py"}).waitFor();
      await page.locator("#approve").click();
    } else {
      const token = await page.locator('meta[name="harness-token"]').getAttribute("content");
      const getGoal = async () => {
        const response = await context.request.get(origin + "/api/sessions/" + session + "/goal",
          {headers: {"X-Harness-Token": token}});
        assert.equal(response.status(), 200);
        return (await response.json()).goal;
      };
      assert.equal((await getGoal()).status, "active");
      await page.close();
      const deadline = Date.now() + 45000;
      let finished;
      do {
        await new Promise(resolve => setTimeout(resolve, 150));
        finished = await getGoal();
      } while (finished.status === "active" && Date.now() < deadline);
      assert.equal(finished.status, "complete", finished.reason);
      page = await context.newPage(); observe(page);
      await page.goto(origin);
    }
    await page.locator("#goalState").filter({hasText: /^complete\b/i}).waitFor();
    await page.reload();
    await page.locator("#goalState").filter({hasText: /^complete\b/i}).waitFor();
    const audit = await page.evaluate(async id => {
      const headers = {"X-Harness-Token": document.querySelector('meta[name="harness-token"]').content};
      const get = async url => (await fetch(url, {headers})).json();
      const {goal} = await get("/api/sessions/" + id + "/goal");
      const events = [];
      let batch;
      do {
        batch = (await get("/api/runs/" + goal.run_id + "?after=" + (events.at(-1)?.seq || 0))).events;
        events.push(...batch);
      } while (batch.length === 200);
      return {goal, events, live: await get("/fixture/live"), transcript: (await get("/api/sessions/" + id)).messages};
    }, session);
    assert.ok(audit.goal.rounds >= 2);
    assert.equal(audit.live.feature, "The release is ready.");
    assert.match(audit.live.revision, /^[a-f\d]{64}$/);
    assert.equal(fs.readFileSync(path.join(scratch, "release-count.txt"), "utf8").trim(), "published");
    const checks = audit.events.filter(e => e.type === "tool_result" && e.data.name === "verify_goal_project");
    assert.deepEqual(checks.map(e => e.data.result.receipt.status), ["failed", "passed"]);
    const receipts = audit.events.filter(e => e.type === "tool_result" && e.data.result?.receipt)
      .map(e => e.data.result.receipt);
    const delivered = receipts.filter(r => r.status === "passed");
    assert.deepEqual(delivered.map(r => r.stage), ["verify", "deploy", "health"]);
    assert.ok(delivered.every(r => r.revision === audit.live.revision));
    const activity = page.locator("#activityPanel");
    await activity.locator(":scope > summary").click();
    await activity.getByRole("button", {name: "Activity", exact: true}).click();
    for (const expected of ["failed", "passed"]) {
      const entry = activity.locator("#events > details")
        .filter({has: page.locator("summary").filter({hasText: "verify_goal_project"})})
        .filter({has: page.locator("pre").filter({hasText: '"status": "' + expected + '"'})});
      await entry.locator("summary").click();
      assert.equal(JSON.parse(await entry.locator("pre").innerText()).result.receipt.status, expected);
    }
    await activity.locator(":scope > summary").click();
    const failedCheck = page.locator(".tool-card.failed").filter({hasText: "verify_goal_project"}).first();
    await failedCheck.locator("summary").click();
    await failedCheck.locator("pre").filter({hasText: '"status": "failed"'}).waitFor();
    assert.ok(audit.events.some(e => e.type === "context_compacted"));
    assert.ok(audit.transcript.some(m => m.role === "tool" && m.content.includes("Prior investigation.")));
    assert.equal(audit.events.some(e => e.type === "approval_required" && e.data.name === "deploy_goal_project"), !unattended);
    await page.locator("#contextGauge").click();
    await page.locator("#contextDetails").filter({hasText: "Working context compacted"}).waitFor();
    if (!unattended) {
      await page.locator("#newSession").click();
      await prompt().fill("/goal --local pause-probe");
      await prompt().press("Control+Enter");
      await page.locator("#goalPause").click();
      await page.locator("#goalState").filter({hasText: /^paused\b/i}).waitFor();
      await page.locator("#goalResume").click();
      await page.locator("#goalPause").waitFor();
      await prompt().fill("/goal pause");
      await page.getByRole("button", {name: "Send message"}).click();
      await page.locator("#goalState").filter({hasText: /^paused\b/i}).waitFor();
      await page.locator("#goalClear").click();
      await page.locator("#goalObjective").filter({hasText: "No goal"}).waitFor();
    }
    assert.deepEqual(errors, []);
    console.log("PASS " + (unattended ? "preauthorized" : "approval and reload") +
      ": goal persisted across " + audit.goal.rounds + " rounds, compacted, repaired a failing check, deployed once and passed a separate live health check.");
  } catch (err) {
    if (page && !page.isClosed()) {
      const state = await page.locator("#goalPanel, #error, #runStatus").allTextContents();
      const activity = await page.locator("#events summary").allTextContents();
      console.error("Workbench:", state, activity.slice(-14));
    }
    throw err;
  } finally {
    if (browser) await browser.close();
    if (server && server.exitCode === null) server.stdin.end();
    if (exited) await exited;
    if (path.dirname(path.resolve(scratch)) === path.resolve(os.tmpdir()) && path.basename(scratch).startsWith("bat-goal-workbench-")) {
      fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 200});
    }
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
