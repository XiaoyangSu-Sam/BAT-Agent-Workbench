const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const {pathToFileURL} = require("node:url");

module.exports = async function checkRequest(browser, origin, exampleOutput) {
  const page = await browser.newPage();
  try {
    page.setDefaultTimeout(12000);
    await page.goto(origin);
    const open = page.getByRole("button", {name: "Request checklists", exact: true});
    const dialog = page.getByRole("dialog", {name: "Request checklists"});
    const input = page.getByRole("textbox", {name: "Message to the agent"});
    const picker = page.getByLabel("Conversation agent");
    const result = value => page.locator(".message.assistant .message-body").getByText(value, {exact: true});
    await open.click();
    await dialog.getByLabel("File in this workspace").fill("access-policy.csv");
    await dialog.getByRole("button", {name: "Preview", exact: true}).click();
    await page.locator("#requestPreviewText").getByText("row 3", {exact: true}).waitFor();
    await dialog.getByRole("button", {name: "Learn document"}).click();
    await page.locator("#requestSources").getByText(/access-policy.csv · current/).waitFor();
    await dialog.getByRole("button", {name: "Draft a request"}).click();
    await page.waitForFunction(() => document.querySelector("#prompt").value === "/draft-request ");
    assert.equal(await picker.inputValue(), "request-writer");
    await input.fill("/draft-request I need read-only access to the demo dashboard. The owner is the Reporting Team.");
    await input.press("Control+Enter");
    await result("Request checklist saved.").waitFor({timeout: 45000});
    const writer = await page.evaluate(() => localStorage.getItem("bat.session"));
    await open.click();
    const record = page.locator("#requestList li").filter({hasText: "Example request for dashboard access"});
    await record.getByRole("button", {name: "Audit"}).click();
    await page.waitForFunction(() => document.querySelector("#prompt").value.startsWith("/audit-request "));
    assert.equal(await picker.inputValue(), "request-auditor");
    await input.press("Control+Enter");
    await result("Audit saved. Written approval is missing.").waitFor({timeout: 45000});
    assert.notEqual(await page.evaluate(() => localStorage.getItem("bat.session")), writer);
    assert.equal(await page.locator(".message.user").count(), 1);
    await open.click();
    await record.getByText(/ · missing$/).waitFor();
    const [download] = await Promise.all([page.waitForEvent("download"), record.getByRole("button", {name: "Download"}).click()]);
    assert.match(download.suggestedFilename(), /^request-.+\.html$/);
    const downloaded = path.join(path.dirname(await download.path()), download.suggestedFilename());
    await download.saveAs(downloaded);
    await page.context().setOffline(true);
    await page.goto(pathToFileURL(downloaded).href);
    await page.getByRole("heading", {name: "Example request for dashboard access"}).waitFor();
    await page.getByRole("heading", {name: "Required items missing from the draft"}).waitFor();
    assert.match(await page.locator("main").innerText(), /access-policy\.csv · row 3/);
    assert.match(await page.locator("main").innerText(), /Approval.*Attach written approval/s);
    if (exampleOutput) await fs.copyFile(downloaded, exampleOutput, fs.constants.COPYFILE_EXCL);
    console.log("PASS: learned a CSV, saved a draft, independently found an omitted requirement and opened the cited HTML offline.");
  } finally {
    await page.close();
  }
};
