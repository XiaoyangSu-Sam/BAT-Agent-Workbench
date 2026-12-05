// node scripts/team-activity-smoke.cjs <Playwright module> <existing Python> [progress screenshot]
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-team-activity-"));
  const second = path.join(scratch, "another-workspace");
  const profiles = path.join(scratch, "workspace", ".github", "agents");
  fs.mkdirSync(profiles, {recursive: true});
  fs.writeFileSync(path.join(profiles, "release-engineer.md"), [
    "---", "name: Release Engineer", "description: Prepare and verify changes.",
    "tools: [read, edit, execute]", "---", "Verify the assigned change."
  ].join("\n"));
  fs.mkdirSync(second);
  const server = spawn(process.argv[3], ["-u", path.join(__dirname, "workbench_server_fixture.py"), scratch, "--demo"],
    {cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]});
  const exited = once(server, "exit");
  let browser;
  try {
    const lines = readline.createInterface({input: server.stdout});
    const [port] = await Promise.race([once(lines, "line"), exited.then(() => {throw Error("Fixture stopped during startup.");})]);
    assert.match(port, /^\d+$/);
    const origin = "http://127.0.0.1:" + port;
    browser = await chromium.launch();
    const page = await browser.newPage({viewport: {width: 1180, height: 810}});
    page.setDefaultTimeout(15000);
    const errors = [], boards = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      const route = new URL(request.url()).pathname;
      if (request.method() === "GET" && /^\/api\/teams\/[a-f0-9]{32}$/.test(route)) boards.push(route);
    });
    await page.goto(origin);
    const token = await page.locator('meta[name="harness-token"]').getAttribute("content");
    async function api(route, data) {
      const response = await page.request.fetch(origin + "/api" + route,
        {method: data ? "POST" : "GET", data, headers: {"X-Harness-Token": token}});
      assert.equal(response.status(), 200, await response.text());
      return response.json();
    }
    const team = await api("/teams", {name: "Delivery group", role_ids: ["coding", "reviewer"],
      role_profiles: {coding: "release-engineer"}});
    const quiet = await api("/teams", {name: "Waiting room", role_ids: []});
    const independent = await api("/sessions", {title: "Archive / Separate conversation"});
    const originRun = await api("/sessions/" + independent.id + "/runs", {prompt: "Review the exported sample.\n".repeat(80)});
    await page.reload();
    await page.locator('[data-session-id="' + independent.id + '"]').click();
    await page.locator("#conversationTitle").getByText("Archive / Separate conversation", {exact: true}).waitFor();
    await page.locator("#messages .message.assistant").waitFor();
    assert.equal((await api("/runs/" + originRun.run_id)).status, "completed");
    const general = team.members.find(member => member.role_id === "general").id;
    const reviewer = team.members.find(member => member.role_id === "reviewer").id;
    const engineer = team.members.find(member => member.role_id === "coding").id;
    const url = "/teams/" + team.id;
    await api(url + "/tasks", {from_session: general, to_session: reviewer, prompt: "Check wording"});
    const {run_id} = await api("/sessions/" + engineer + "/runs", {prompt: "demo"});
    const badge = page.locator("#teamActivityButton"), dialog = page.locator("#teamsDialog");
    await badge.filter({hasText: /approval/i}).waitFor();
    assert.match(await badge.innerText(), /Release Engineer/);
    assert.equal(await page.locator(".session-item.active").getAttribute("data-session-id"), independent.id);
    assert.ok(await dialog.isHidden());
    assert.deepEqual(boards, []);
    const prompt = page.locator("#prompt");
    await prompt.fill("git status");
    await page.locator("#composerCapability").getByText("Git · Draft command").waitFor();
    const originalDraft = "Use the first check.\nKeep the output readable.";
    await prompt.fill(originalDraft);
    await page.locator("#composerCapability").waitFor({state: "hidden"});
    await prompt.evaluate(field => field.setSelectionRange(8, 12));
    const originalScroll = await page.locator("#messages").evaluate(async messages => {
      messages.scrollTop = 120;
      await new Promise(resolve => requestAnimationFrame(resolve));
      return messages.scrollTop;
    });
    assert.equal(originalScroll, 120);
    const folder = page.locator(".team-folder").filter({has: page.locator(".team-folder-name", {hasText: "Delivery group"})});
    const disclosure = folder.locator(".team-disclosure");
    if (await disclosure.getAttribute("aria-expanded") === "true") await disclosure.click();
    assert.equal(await disclosure.getAttribute("aria-expanded"), "false");
    await disclosure.click();
    await page.locator('[data-session-id="' + engineer + '"]').getByText("Release Engineer · Coding").waitFor();
    await page.locator(".team-folder-name", {hasText: "Delivery group"}).click();
    const workspace = page.locator("#teamWorkspace");
    await workspace.getByRole("button", {name: "Coordination", pressed: true}).waitFor();
    await workspace.getByText("Check wording", {exact: true}).waitFor();
    await page.setViewportSize({width: 375, height: 750});
    assert.ok(await badge.isVisible());
    await badge.click();
    const progress = workspace.locator(".team-progress");
    await progress.getByText("Awaiting approval", {exact: true}).waitFor();
    assert.match(await progress.innerText(), /Release Engineer/);
    assert.match(await progress.innerText(), /1 of 2 recorded tasks completed/i);
    await workspace.getByRole("button", {name: "Assignments", pressed: true}).waitFor();
    if (process.argv[4]) {
      await page.setViewportSize({width: 1242, height: 893});
      await page.screenshot({path: path.resolve(process.argv[4])});
      await page.setViewportSize({width: 375, height: 750});
    }
    const task = workspace.locator(".assignment-row", {hasText: "Check wording"});
    await task.click();
    await workspace.getByRole("heading", {name: "Task timeline"}).waitFor();
    await workspace.getByText("Task assigned", {exact: true}).waitFor();
    await workspace.getByRole("button", {name: "Open member chat", exact: true}).click();
    await page.locator("#conversationTitle").getByText(/Reviewer/).waitFor();
    await page.getByRole("button", {name: "Back to team task"}).click();
    await workspace.getByRole("heading", {name: "Check wording"}).waitFor();
    await workspace.getByRole("button", {name: /Back to team queue/}).click();
    assert.ok(await task.evaluate(button => button === document.activeElement));
    await api(url + "/messages", {from_session: reviewer, content: "A second contribution."});
    await workspace.getByRole("button", {name: "Coordination", exact: true}).click();
    await workspace.getByText("A second contribution.", {exact: true}).waitFor();
    await page.setViewportSize({width: 1180, height: 810});
    await workspace.getByRole("button", {name: /Back to conversation/}).click();
    await page.waitForFunction(() => document.activeElement?.id === "prompt");
    assert.equal(await prompt.inputValue(), originalDraft);
    assert.deepEqual(await prompt.evaluate(field => [field.selectionStart, field.selectionEnd]), [8, 12]);
    assert.equal(await page.locator("#messages").evaluate(messages => messages.scrollTop), originalScroll);
    await badge.click();
    await workspace.getByRole("button", {name: "Manage team"}).click();
    const manageProgress = dialog.locator(".team-progress");
    const draft = dialog.locator("#teamPrompt");
    await draft.fill("Keep this unfinished assignment");
    const run = await api("/runs/" + run_id);
    const approval = run.events.findLast(event => event.type === "approval_required").data.approval_id;
    await api("/runs/" + run_id + "/approval", {approval_id: approval, approved: false});
    await manageProgress.getByText(/1 failed/i).waitFor();
    assert.equal(await draft.inputValue(), "Keep this unfinished assignment");
    assert.ok(await draft.evaluate(field => field === document.activeElement));
    await dialog.locator("#teamPicker").selectOption(quiet.id);
    await manageProgress.getByText(/no recorded tasks/i).waitFor();
    await dialog.getByRole("button", {name: "Close", exact: true}).click();
    await workspace.getByRole("button", {name: /Back to conversation/}).click();
    const selectedBoards = boards.length;
    const summaryRoute = "**/api/teams/activity*";
    await page.route(summaryRoute, route => route.fulfill({status: 503, contentType: "application/json", body: "{}"}));
    await badge.filter({hasText: /unavailable/i}).waitFor();
    await page.unroute(summaryRoute);
    await badge.filter({hasText: /idle/i}).waitFor();
    assert.equal(boards.length, selectedBoards);
    await page.setViewportSize({width: 1180, height: 810});
    await page.locator("#folderActivity").click();
    await page.locator("#textDialogInput").fill(second);
    await page.locator("#textDialogForm .primary").click();
    await page.waitForFunction(folder => document.querySelector("#workspaceLabel").title === folder, second);
    await badge.waitFor({state: "hidden"});
    assert.deepEqual(errors, []);
    console.log("Team progress, approvals, background polling, history, drafts and workspace isolation passed.");
  } finally {
    await browser?.close();
    server.stdin.end();
    await exited;
    fs.rmSync(scratch, {recursive: true, force: true});
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
