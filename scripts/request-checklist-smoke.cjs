const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const {pathToFileURL} = require("node:url");

module.exports = async function checkRequest(browser, origin, exampleOutput) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  try {
    page.setDefaultTimeout(12000);
    page.setDefaultNavigationTimeout(60000);
    await page.goto(origin);
    async function open() {
      await page.locator("#agentsButton").click();
      const agents = page.locator("#agentsDialog");
      await agents.getByLabel("Workspace agent").selectOption("request-writer");
      await agents.getByRole("button", {name: "Request checklists", exact: true}).click();
    }
    const dialog = page.getByRole("dialog", {name: "Request checklists"});
    const input = page.getByRole("textbox", {name: "Message to the agent"});
    const picker = page.getByRole("button", {name: "Conversation agent", exact: true});
    const result = value => page.locator(".message.assistant .message-body").getByText(value, {exact: true});
    await open();
    await dialog.getByLabel("File in this workspace").fill("access-policy.csv");
    await dialog.getByRole("button", {name: "Preview", exact: true}).click();
    await page.locator("#requestPreviewText").getByText("row 3", {exact: true}).waitFor();
    await dialog.getByRole("button", {name: "Learn document"}).click();
    await page.locator("#requestSources").getByText(/access-policy.csv · current/).waitFor();
    await dialog.getByRole("button", {name: "Draft a request"}).click();
    await page.waitForFunction(() => document.querySelector("#prompt").value === "/draft-request ");
    assert.equal(await picker.getAttribute("value"), "request-writer");
    await input.fill("/draft-request I need read-only access to the demo dashboard. The owner is the Reporting Team.");
    await input.press("Control+Enter");
    const receipt = page.locator(".message.assistant .message-body").filter({hasText: /Saved checklist [a-f0-9]{32}, revision 1\./});
    await receipt.waitFor({timeout: 45000});
    const id = (await receipt.innerText()).match(/Saved checklist ([a-f0-9]{32}), revision 1\./)[1];
    const route = "/api/request-checklists/" + id + "/download";
    async function checkReceiptDownload() {
      const link = receipt.getByRole("link", {name: "Download checklist", exact: true});
      assert.equal(await link.getAttribute("href"), route);
      const [response, artifact] = await Promise.all([
        page.waitForResponse(response => new URL(response.url()).pathname === route),
        page.waitForEvent("download"),
        link.click()
      ]);
      assert.equal(response.status(), 200);
      assert.ok(await response.request().headerValue("x-harness-token"));
      assert.match(await response.headerValue("content-type"), /text\/html/);
      assert.equal(artifact.suggestedFilename(), "request-" + id + ".html");
      const html = await fs.readFile(await artifact.path(), "utf8");
      assert.match(html, /Draft revision 1/);
      assert.match(html, /Grant read-only access to the fictional demo dashboard/);
      assert.match(html, /access-policy\.csv.*row 2/s);
    }
    await checkReceiptDownload();
    const writer = await page.locator(".session-item.active").getAttribute("data-session-id");
    assert.ok(writer);
    await page.reload();
    await receipt.waitFor();
    assert.equal(await page.locator(".session-item.active").getAttribute("data-session-id"), writer);
    await checkReceiptDownload();
    const saved = page.locator('details[data-tool="save_request_checklist"]');
    await saved.locator(":scope > summary").click();
    await saved.getByRole("button", {name: "Audit revision 1"}).click();
    await result("Independent audit recorded for draft revision 1 · missing.").waitFor({timeout: 45000}).catch(async err => {
      const state = await page.locator("#runStatus, #error, #approvalText, .message.assistant .message-body").allTextContents();
      throw new Error(err.message + "\nAudit state: " + JSON.stringify(state));
    });
    assert.equal(await picker.getAttribute("value"), "request-auditor");
    assert.notEqual(await page.locator(".session-item.active").getAttribute("data-session-id"), writer);
    assert.equal(await page.locator(".message.user").count(), 1);
    await page.locator(`.session-item[data-session-id="${writer}"]`).click();
    await saved.locator(":scope > summary").click();
    await saved.getByText("Independent audit results", {exact: true}).click();
    await saved.getByText("missing", {exact: true}).waitFor();
    const [historical] = await Promise.all([page.waitForEvent("download"), saved.getByRole("button", {name: "Download audit report"}).click()]);
    assert.match(await fs.readFile(await historical.path(), "utf8"), /Historical independent audit.*Which requirements/s);
    await open();
    const record = page.locator("#requestList li").filter({hasText: "Example request for dashboard access"});
    await record.getByText(/ · missing$/).waitFor();
    const [download] = await Promise.all([page.waitForEvent("download"), record.getByRole("button", {name: "Download"}).click()]);
    assert.match(download.suggestedFilename(), /^request-.+\.html$/);
    const downloaded = path.join(path.dirname(await download.path()), download.suggestedFilename());
    await download.saveAs(downloaded);
    await dialog.getByRole("button", {name: "Close", exact: true}).click();
    await page.locator("#agentsButton").click();
    const agents = page.locator("#agentsDialog");
    await agents.getByLabel("Workspace agent").selectOption("inventory-helper");
    await agents.getByText("Try a request checklist", {exact: true}).click();
    await agents.getByLabel("Trial policy").selectOption("access-policy.csv");
    await agents.getByLabel("Fictional request").fill("/draft-request Save a fictional read-only dashboard request.");
    await agents.getByRole("button", {name: "Run trial"}).click();
    const trialLink = page.locator('a[href^="/api/request-trials/"]');
    await trialLink.waitFor({timeout: 45000});
    const [trialDownload] = await Promise.all([page.waitForEvent("download"), trialLink.click()]);
    assert.match(await fs.readFile(await trialDownload.path(), "utf8"), /access-policy\.csv.*row 2/s);
    await open();
    const policy = page.locator("#requestSources li").filter({hasText: "access-policy.csv"});
    await policy.getByRole("button", {name: "Retire", exact: true}).click();
    await policy.getByText("access-policy.csv · retired", {exact: true}).waitFor();
    await policy.getByRole("button", {name: "Refresh", exact: true}).click();
    await policy.getByText("access-policy.csv · current", {exact: true}).waitFor();
    await page.context().setOffline(true);
    await page.goto(pathToFileURL(downloaded).href);
    await page.getByRole("heading", {name: "Example request for dashboard access"}).waitFor();
    await page.getByRole("heading", {name: "Required items missing from the draft"}).waitFor();
    assert.match(await page.locator("main").innerText(), /access-policy\.csv · row 3/);
    assert.match(await page.locator("main").innerText(), /Approval.*Attach written approval/s);
    assert.deepEqual(errors, []);
    if (exampleOutput) await fs.copyFile(downloaded, exampleOutput, fs.constants.COPYFILE_EXCL);
    console.log("PASS: revision-specific audit, isolated specialist trial, policy retirement and refresh, and offline checklist download.");
  } finally {
    await page.close();
  }
};
