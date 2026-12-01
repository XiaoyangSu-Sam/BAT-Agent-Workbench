// Called by agent-workbench-smoke.cjs against the disposable workbench fixture.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

module.exports = async function exerciseNativeAgents(page) {
  const root = (await (await page.request.get("http://127.0.0.1:18768/metrics")).json()).root;
  const picker = page.getByLabel("Conversation agent");
  const dialog = page.locator("#agentsDialog");
  const source = dialog.locator("#profileSource");
  const inspect = page.getByRole("button", {name: "Inspect agent", exact: true});
  const close = dialog.getByRole("button", {name: "Close", exact: true});

  async function selectNew(role) {
    await page.getByRole("button", {name: "New conversation"}).click();
    await page.locator("#rolePicker:enabled").waitFor();
    await picker.selectOption(role);
  }

  async function openSource(relative, details) {
    await inspect.click();
    await dialog.locator("#agentSourcePath").filter({hasText: relative}).waitFor();
    for (const expected of details) {
      await dialog.locator("#agentDetails").filter({hasText: expected}).waitFor();
    }
    const original = fs.readFileSync(path.join(root, "workspace", relative), "utf8");
    await page.waitForFunction(value => document.getElementById("profileSource")?.value === value, original);
    return original;
  }

  async function probe(expected) {
    const run = page.waitForResponse(r => r.request().method() === "POST" && /\/api\/sessions\/[^/]+\/runs$/.test(r.url()));
    await page.getByRole("textbox", {name: "Message to the agent"}).fill("Check the native instructions for this conversation.");
    await page.getByRole("button", {name: "Send message"}).click();
    const started = await run;
    assert.equal(started.status(), 200, await started.text());
    await page.locator(".message.assistant .message-body").getByText(expected, {exact: true}).last().waitFor();
    await page.locator("#send:enabled").waitFor();
    assert.equal(await picker.isDisabled(), true);
    return new URL(started.url()).pathname.split("/")[3];
  }

  const examples = [
    {role: "ledger-reader", file: ".github/agents/ledger-reader.md", format: /Copilot/i,
      tool: "read_file", marker: "QA_PROFILE_LEDGER"},
    {role: "table-editor", file: ".codex/agents/table-editor.toml", format: /Codex/i,
      tool: "edit_file", marker: "QA_PROFILE_TABLE"}
  ];
  for (const {role, file, format, tool, marker} of examples) {
    await selectNew(role);
    const original = await openSource(file, [format, tool]);
    await close.click();
    const session = await probe(marker);
    await page.reload();
    await page.waitForFunction(role => document.getElementById("rolePicker")?.value === role, role);
    assert.equal(await picker.isDisabled(), true);
    assert.equal(await openSource(file, [format, tool]), original);
    const revised = original.replace(marker, marker + "_REVISED");
    await source.fill(revised);
    await dialog.getByRole("button", {name: "Preview", exact: true}).click();
    await dialog.getByRole("button", {name: "Save agent", exact: true}).click();
    await dialog.getByText("Saved " + role, {exact: true}).waitFor();
    assert.equal(fs.readFileSync(path.join(root, "workspace", file), "utf8"), revised);
    assert.equal(fs.existsSync(path.join(root, "workspace/.claude/agents", role + ".md")), false);
    await close.click();
    assert.equal(await probe(marker + "_REVISED"), session);
  }

  await selectNew("field-guide");
  await openSource(".claude/agents/field-guide.md", [/Claude/i, "read_skill", "reference-cards"]);
  await close.click();
  await probe("QA_PROFILE_GUIDE QA_PROFILE_NAMED_SKILL");
  await selectNew("agent");
  await openSource(".github/agent.md", [/Copilot/i]);
  await close.click();
  await probe("QA_PROFILE_INBOX");

  await selectNew("reviewer");
  await inspect.click();
  await dialog.locator("#agentSourcePath").filter({hasText: "config/prompts/reviewer.md"}).waitFor();
  await dialog.locator("#agentLoadedFrom").filter({hasText: "reviewer.md"}).waitFor();
  assert.ok((await source.inputValue()).trim());
  assert.equal(fs.existsSync(path.join(root, "config/prompts/reviewer.md")), false);
  await close.click();
};
