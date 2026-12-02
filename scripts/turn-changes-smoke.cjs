// node scripts/turn-changes-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-turn-files-"));
  let browser, server, exited;
  try {
    server = spawn(process.argv[3], ["-u", path.join(__dirname, "slash_workbench_fixture.py"), scratch],
      {cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]});
    exited = once(server, "exit");
    const [port] = await Promise.race([once(readline.createInterface({input: server.stdout}), "line"),
      exited.then(([code]) => { throw new Error("Fixture exited before startup: " + code); })]);
    assert.match(port, /^\d+$/);
    browser = await chromium.launch({headless: true});
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    await page.goto("http://127.0.0.1:" + port);
    const input = page.getByRole("textbox", {name: "Message to the agent"});
    const cards = page.getByRole("region", {name: "Workspace changes"});
    await input.fill("/create agent Register violet-reader");
    await input.press("Control+Enter");
    await cards.getByText("1 file changed", {exact: true}).waitFor();
    const file = ".claude/agents/violet-reader.md";
    assert.ok(fs.existsSync(path.join(scratch, "workspace", file)));
    assert.equal(await cards.locator(".turn-root").textContent(), path.join(scratch, "workspace"));
    const toolSummaries = page.locator("#messages > .tool-card > summary");
    const liveTools = await toolSummaries.allTextContents();
    assert.equal(liveTools.length, 2);
    await input.fill("check the brief tag");
    await input.press("Control+Enter");
    await cards.getByText("No workspace files changed", {exact: true}).waitFor();
    await page.reload();
    await cards.getByText("No workspace files changed", {exact: true}).waitFor();
    assert.equal(await cards.count(), 2);
    assert.deepEqual(await toolSummaries.allTextContents(), liveTools);
    assert.equal(await cards.first().locator("summary code").textContent(), file);
    await cards.first().locator("summary").click();
    assert.match(await cards.first().locator("pre").innerText(), /\+name: violet-reader/);
    await cards.first().getByRole("button", {name: "Open file"}).click();
    await page.locator("#editorPanel:visible").waitFor();
    await page.locator('#editorTabs [aria-selected="true"][title="' + file + '"]').waitFor();
    await page.locator(".cm-content").filter({hasText: "name: violet-reader"}).waitFor();
    const order = await page.locator("#messages > .message, #messages > .turn-files").evaluateAll(
      nodes => nodes.map(n => n.matches(".turn-files") ? "receipt" : n.matches(".user") ? "user" : "assistant"));
    assert.match(order.join(" "), /^user (?:assistant )+receipt user (?:assistant )+receipt$/);
    assert.deepEqual(errors, []);
    console.log("Verified live and reopened turn receipts, file paths, diff, editor and transcript order.");
  } finally {
    if (browser) await browser.close();
    if (server) { server.stdin.end(); await exited; }
    assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
    fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
