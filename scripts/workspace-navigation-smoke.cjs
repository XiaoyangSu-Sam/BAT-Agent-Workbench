// node scripts/workspace-navigation-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-folders-"));
  let server, exited, browser, release;
  try {
    server = spawn(process.argv[3], ["-u", path.join(__dirname, "slash_workbench_fixture.py"), scratch], {
      cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]
    });
    exited = once(server, "exit");
    const [port] = await Promise.race([once(readline.createInterface({input: server.stdout}), "line"),
      exited.then(([code]) => { throw new Error("Fixture exited before startup: " + code); })]);
    assert.match(port, /^\d+$/);
    const first = path.join(scratch, "workspace"), second = path.join(scratch, "other");
    fs.mkdirSync(path.join(first, "src", "empty"), {recursive: true});
    fs.writeFileSync(path.join(first, "src", "nested.txt"), "Nested file");
    fs.writeFileSync(path.join(first, "late.txt"), "First folder: delayed response");
    fs.writeFileSync(path.join(second, "notes.txt"), "Second folder on disk");
    fs.writeFileSync(path.join(second, "second-only.txt"), "Only the second folder");
    browser = await chromium.launch({headless: true, executablePath: process.env.BAT_TEST_BROWSER_EXECUTABLE});
    const context = await browser.newContext({viewport: {width: 1360, height: 900}});
    const [page, other] = await Promise.all([context.newPage(), context.newPage()]);
    const errors = [];
    for (const tab of [page, other]) {
      tab.setDefaultTimeout(30000);
      tab.on("pageerror", err => errors.push(err.message));
      await tab.goto("http://127.0.0.1:" + port);
      await tab.locator("#filesActivity").click();
    }
    const files = page.locator("#fileTree");
    const memo = "A conversation from the first working directory";
    await page.locator("#prompt").fill(memo);
    await page.locator("#prompt").press("Control+Enter");
    await page.locator("#runStatus").getByText("Completed", {exact: true}).waitFor({timeout: 30000});
    await page.locator(".message.user").getByText(memo, {exact: true}).waitFor();
    await files.getByRole("button", {name: "Expand src", exact: true}).click();
    await files.getByRole("button", {name: "nested.txt", exact: true}).waitFor();
    await files.getByRole("button", {name: "Open folder src", exact: true}).click();
    await files.getByRole("button", {name: "Open folder empty", exact: true}).click();
    await files.getByText("This folder is empty.").waitFor();
    await page.getByRole("button", {name: "Up one folder", exact: true}).click();
    await files.getByRole("button", {name: "nested.txt", exact: true}).waitFor();
    await page.getByRole("button", {name: "Back to previous folder", exact: true}).click();
    await files.getByText("This folder is empty.").waitFor();
    await page.locator("#fileLocation").getByRole("button", {name: "Workspace root"}).click();
    await files.getByRole("button", {name: "notes.txt", exact: true}).click();
    await page.locator(".cm-content").click();
    await page.keyboard.press("Control+End");
    await page.keyboard.insertText("Private local draft");
    await page.locator("#editorHint").getByText("Unsaved").waitFor();
    let captured;
    const waiting = new Promise(resolve => { captured = resolve; });
    const gate = new Promise(resolve => { release = resolve; });
    let dirtyCaptured;
    const dirtyWaiting = new Promise(resolve => { dirtyCaptured = resolve; });
    await page.route("**/api/workspace/file?path=notes.txt", async route => {
      const response = await route.fetch();
      dirtyCaptured(); await gate;
      await route.fulfill({response});
    }, {times: 1});
    await page.getByRole("button", {name: "Refresh files"}).click();
    await dirtyWaiting;
    await page.route("**/api/workspace/file?path=late.txt", async route => {
      const response = await route.fetch();
      captured(); await gate;
      await route.fulfill({response});
    });
    await files.getByRole("button", {name: "late.txt", exact: true}).click();
    await waiting;
    async function selectSibling(tab, folder) {
      await tab.locator("#openFolder").click();
      const dialog = tab.locator("#textDialog");
      await dialog.getByRole("button", {name: "Parent directory"}).click();
      await dialog.getByRole("button", {name: folder, exact: true}).click();
      await dialog.getByRole("button", {name: "Confirm", exact: true}).click();
      await dialog.waitFor({state: "hidden"});
    }
    await selectSibling(other, "other");
    await files.getByRole("button", {name: "second-only.txt", exact: true}).waitFor();
    assert.equal(await page.locator(".session-item").getByText(memo, {exact: true}).count(), 0);
    assert.equal(await page.locator(".message.user").getByText(memo, {exact: true}).count(), 0);
    const delivered = page.waitForResponse("**/api/workspace/file?path=late.txt");
    release(); await delivered;
    await files.getByRole("button", {name: "notes.txt", exact: true}).click();
    await page.locator(".cm-content").getByText("Second folder on disk").waitFor();
    assert.doesNotMatch(await page.locator("#editorHost").innerText(), /Private local draft|delayed response/);
    assert.equal(await page.locator("#editorTabs [title='late.txt']").count(), 0);
    await selectSibling(other, "workspace");
    await page.locator(".cm-content").getByText("Private local draft", {exact: false}).waitFor();
    await page.locator(".session-item").getByText(memo, {exact: true}).waitFor();
    assert.ok(await page.locator("#fileConflict").isHidden(), "A refresh from the previous folder must not flag this draft as conflicting.");
    await page.locator("#saveFile").click();
    await page.locator("#editorHint").getByText("Saved", {exact: true}).waitFor();
    assert.match(fs.readFileSync(path.join(first, "notes.txt"), "utf8"), /Private local draft/);
    assert.equal(fs.readFileSync(path.join(second, "notes.txt"), "utf8"), "Second folder on disk");
    await page.setViewportSize({width: 390, height: 700});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    assert.deepEqual(errors, []);
    console.log("PASS: folder expansion, drill-down, Up/Back, directory picker, two-tab synchronization, late reads and isolated drafts.");
  } finally {
    release?.();
    if (browser) await browser.close();
    if (server?.pid) { server.stdin.end(); await exited; }
    assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
    fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
