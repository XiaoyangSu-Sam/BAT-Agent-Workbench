// node scripts/project-workbench-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-project-smoke-"));
  let server, exited, browser;
  try {
    server = spawn(process.argv[3], ["-u", path.join(__dirname, "slash_workbench_fixture.py"), scratch], {
      cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]
    });
    exited = once(server, "exit");
    const output = readline.createInterface({input: server.stdout});
    const [port] = await Promise.race([once(output, "line"), exited.then(([code]) => {
      throw new Error("Fixture exited before startup (code " + code + ").");
    })]);
    assert.match(port, /^\d+$/);
    browser = await chromium.launch({headless: true});
    const context = await browser.newContext({viewport: {width: 1280, height: 640}});
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    await page.goto("http://127.0.0.1:" + port);
    const project = page.getByLabel("Filter conversations by project");
    const sessions = page.getByRole("navigation", {name: "Conversation history"});
    await sessions.waitFor();
    assert.ok(await sessions.evaluate(nav => nav.clientHeight >= 64), "History needs room for a clickable conversation.");
    const older = "Notes for the first chat";
    const newer = "A separate conversation";
    const row = title => sessions.locator(".session-row").filter({has: page.getByText(title, {exact: true})});
    async function newChat(message) {
      await page.locator("#newSession").click();
      const prompt = page.getByRole("textbox", {name: "Message to the agent"});
      await prompt.fill(message);
      await prompt.press("Control+Enter");
      await row(message).waitFor();
      await page.locator("#runStatus").getByText("Completed", {exact: true}).waitFor();
    }
    async function move(title, destination) {
      const actions = row(title).getByRole("button", {name: /^Actions for/});
      await actions.click();
      const moveAction = row(title).getByRole("menuitem", {name: /^Move/});
      await moveAction.press("Escape");
      assert.ok(await moveAction.isHidden());
      await actions.press("Enter");
      await moveAction.click();
      const dialog = page.getByRole("dialog", {name: "Move conversation"});
      await dialog.getByLabel("Destination project").selectOption({label: destination});
      await dialog.getByRole("button", {name: "Move", exact: true}).click();
      await dialog.waitFor({state: "hidden"});
    }

    await project.waitFor();
    await newChat(older);
    await page.getByRole("button", {name: "Create project", exact: true}).click();
    await page.locator("#textDialogInput").fill("Release notes");
    await page.getByRole("button", {name: "Confirm", exact: true}).click();
    await row(older).waitFor({state: "hidden"});
    const secondTab = await context.newPage();
    await secondTab.goto(page.url());
    const secondFilter = secondTab.getByLabel("Filter conversations by project");
    await secondFilter.getByRole("option", {name: "Release notes"}).waitFor({state: "attached"});
    await secondFilter.selectOption({label: "Ungrouped"});
    await secondTab.locator(".session-item").getByText(older, {exact: true}).waitFor();
    await secondTab.waitForLoadState("networkidle");
    await secondTab.close();
    await newChat(newer);
    await project.selectOption({label: "All conversations"});
    await move(older, "Release notes");
    await project.selectOption({label: "Release notes"});
    await row(older).waitFor();
    await row(newer).waitFor();
    const search = page.getByLabel("Search conversations");
    await search.fill("separate");
    await row(older).waitFor({state: "hidden"});
    await row(newer).waitFor();
    await search.fill("");
    await row(older).locator(".session-item").click();
    const userMessages = page.locator(".message.user .message-body");
    await userMessages.getByText(older, {exact: true}).waitFor();
    assert.deepEqual(await userMessages.allTextContents(), [older]);
    await row(newer).locator(".session-item").click();
    await userMessages.getByText(newer, {exact: true}).waitFor();
    assert.deepEqual(await userMessages.allTextContents(), [newer]);
    await move(older, "Ungrouped");
    await row(older).waitFor({state: "hidden"});
    await page.reload();
    await row(newer).waitFor();
    await userMessages.getByText(newer, {exact: true}).waitFor();
    assert.equal(await project.locator("option:checked").textContent(), "Release notes");
    assert.equal(await row(older).count(), 0);
    // Deliver a sidebar response from before the approval change after the server has saved it.
    let releaseHistory, observeHistory, intercepted = false;
    const captured = new Promise(resolve => { observeHistory = resolve; });
    const released = new Promise(resolve => { releaseHistory = resolve; });
    const ungroupedUrl = "**/api/sessions?project_id=";
    await page.route(ungroupedUrl, async route => {
      if (intercepted) return route.continue();
      intercepted = true;
      const response = await route.fetch();
      observeHistory();
      await released;
      await route.fulfill({response});
    });
    await Promise.all([page.waitForRequest(ungroupedUrl), project.selectOption({label: "Ungrouped"})]);
    await captured;
    await row(older).waitFor();
    assert.equal(await row(newer).count(), 0);
    const policy = page.getByLabel("Conversation approval mode");
    const saved = page.waitForResponse(response => response.url().endsWith("/approval-mode"));
    await policy.selectOption("all");
    assert.equal((await saved).status(), 200);
    releaseHistory();
    await page.locator("#policyHelp").hover();
    await page.getByText("Ask before editing files or running code", {exact: true}).waitFor();
    await page.locator("#policyHelp").focus();
    await page.keyboard.press("Escape");
    assert.ok(await page.getByRole("tooltip").isHidden());
    await page.waitForLoadState("networkidle");
    assert.equal(await policy.inputValue(), "all");
    await page.unroute(ungroupedUrl);
    await page.locator("#folderActivity").click();
    await page.locator("#textDialogInput").fill(path.join(scratch, "other"));
    await page.getByRole("button", {name: "Confirm", exact: true}).click();
    await page.locator("#textDialog").waitFor({state: "hidden"});
    assert.equal(await project.locator("option:checked").textContent(), "All conversations");
    assert.equal(await project.getByRole("option", {name: "Release notes"}).count(), 0);
    assert.equal(await row(newer).count(), 0);
    assert.equal(await row(older).count(), 0);
    assert.deepEqual(errors, []);
    console.log("PASS: create a project, group existing and new chats, isolate history, move out, reload and switch workspaces.");
  } finally {
    try {
      if (browser) await browser.close();
    } finally {
      if (server?.pid) { server.stdin.end(); await exited; }
      assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
      fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
    }
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
