const assert = require("node:assert/strict");
const chooseAgent = require("./choose-workbench-agent.cjs");

module.exports = async function agentCommands(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(12000);
  page.setDefaultNavigationTimeout(60000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  try {
    await page.goto(origin, {waitUntil: "domcontentloaded"});
    await page.locator("#rolePicker[data-ready=true]").waitFor();
    await page.getByRole("button", {name: "New conversation"}).click();
    const picker = page.getByRole("button", {name: "Conversation agent", exact: true});
    await chooseAgent(page, "general");
    await page.getByLabel("Conversation approval mode").selectOption("all");
    const input = page.getByRole("textbox", {name: "Message to the agent"});
    const assistantLabel = reply => page.locator(".message.assistant")
      .filter({has: page.getByText(reply, {exact: true})}).locator(".message-label");
    async function checkAuthors() {
      assert.equal(await assistantLabel("Registered violet-reader.").innerText(), "General");
      assert.equal(await assistantLabel("Brief tag present.").innerText(), "violet-reader");
    }
    async function send(text) {
      await input.fill(text);
      await input.press("Control+Enter");
    }
    await send("/create agent Register violet-reader to read project notes.");
    await page.getByRole("button", {name: "Approve once"}).click({timeout: 45000});
    await page.locator(".message.assistant").getByText("Registered violet-reader.").waitFor({timeout: 45000});
    assert.equal(await picker.getAttribute("value"), "general");
    const session = await page.locator(".session-item.active").getAttribute("data-session-id");
    await page.locator("#send:enabled").waitFor();
    assert.equal(await picker.isEnabled(), true);
    await picker.click();
    await page.getByRole("listbox", {name: "Conversation agents"}).locator('[data-agent-id="violet-reader"]').waitFor();
    await input.press("Escape");
    await send("/agent violet-reader");
    await page.waitForFunction(() => document.querySelector("#rolePicker").value === "violet-reader");
    await page.locator(".message.assistant").getByText("Active agent: violet-reader").waitFor();
    assert.equal(await page.locator(".session-item.active").getAttribute("data-session-id"), session);
    await send("/agent bind brief-notes --always");
    await page.locator(".message.assistant").getByText("Preloaded Skills: brief-notes").waitFor();
    await send("check the brief tag");
    await page.locator(".message.assistant").getByText("Brief tag present.").waitFor();
    await checkAuthors();
    await page.locator("#send:enabled").waitFor();
    await send("/agent general");
    await page.locator(".message.assistant").getByText("Active agent: general").waitFor();

    await page.locator("#agentsButton").click();
    const dialog = page.locator("#agentsDialog");
    const yaml = "name: field-guide\ndescription: Read field notes.\ninstructions: Read the field note.\ntools: []\n";
    await dialog.getByLabel("Open a local profile").setInputFiles({
      name: "field-guide.yml", mimeType: "text/yaml", buffer: Buffer.from(yaml)
    });
    await page.waitForFunction(() => document.querySelector('[aria-label="Source format"]').value === "yaml");
    await dialog.getByRole("button", {name: "Preview", exact: true}).click();
    await dialog.getByText("Reviewed profile: field-guide").waitFor();
    await dialog.getByRole("button", {name: "Save agent", exact: true}).click();
    await dialog.getByText("Saved field-guide", {exact: true}).waitFor();
    await dialog.getByRole("button", {name: "Use in this chat"}).click();
    await page.locator(".message.assistant").getByText("Active agent: field-guide").waitFor();
    await page.reload();
    await page.waitForFunction(() => document.querySelector("#rolePicker")?.value === "field-guide");
    assert.equal(await page.locator(".session-item.active").getAttribute("data-session-id"), session);
    await page.locator(".message.assistant").getByText("Brief tag present.").waitFor();
    await checkAuthors();
    assert.deepEqual(errors, []);
  } finally {
    await page.close();
  }
};
