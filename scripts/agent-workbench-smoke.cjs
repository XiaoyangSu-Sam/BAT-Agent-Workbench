// Start scripts/workbench_fixture.py before running this offline browser check.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    const page = await browser.newPage({acceptDownloads: true});
    page.setDefaultTimeout(10000);
    const failures = [];
    page.on("response", async response => {
      if (response.status() >= 400 && response.url().includes("/api/")) console.error(response.status(), new URL(response.url()).pathname, await response.text());
    });
    page.on("pageerror", error => failures.push(error.message));
    await page.goto("http://127.0.0.1:18767");
    await page.evaluate(async () => {
      const token = document.querySelector('meta[name="harness-token"]').content;
      for (const id of ["specialist", "ordinary"]) {
        const response = await fetch("/api/models", {method:"POST", headers:{"Content-Type":"application/json","X-Harness-Token":token},
          body:JSON.stringify({id, endpoint:"http://127.0.0.1:18768/v1", model:"qa-model", auth_mode:"none"})});
        if (!response.ok) throw new Error("Could not configure fixture model: " + response.status);
      }
    });
    await page.reload();
    await page.locator("#rolePicker option[value=coding]").waitFor({state: "attached"});
    await page.locator("#agentsButton").click();
    const agents = page.locator("#agentsDialog");
    const name = "qa-facts-" + Date.now();
    const source = ["---", "name: " + name, "description: Read workspace facts.", "tools: [Read, Grep]", "---",
      "Report the relevant source lines."].join("\n");
    await agents.locator("#profileSource").fill(source);
    await agents.getByLabel("BAT model connection").selectOption("specialist");
    await agents.getByRole("button", {name:"Preview", exact:true}).click();
    await agents.getByText("Reviewed profile: " + name).waitFor();
    await agents.getByRole("button", {name:"Save agent"}).click();
    await agents.getByText("Saved " + name, {exact:true}).waitFor();
    await agents.getByLabel("Workspace agent").selectOption(name);
    for (const [format, filename] of [["claude", name+".md"], ["copilot", "agent.md"], ["codex", name+".toml"]]) {
      await agents.getByLabel("Export as").selectOption(format);
      await agents.getByRole("button", {name:"Preview export"}).click();
      await page.waitForFunction(name => document.querySelector('[aria-label="Exported definition"]')?.value.includes(name), name);
      const download = page.waitForEvent("download");
      await agents.getByRole("button", {name:"Export file"}).click();
      assert.equal((await download).suggestedFilename(), filename);
    }
    await agents.getByRole("button", {name:"Open chat"}).click();
    assert.equal(await page.locator("#rolePicker").inputValue(), name);
    assert.equal(await page.locator("#model").inputValue(), "specialist");
    assert.equal(await page.locator("#model").isDisabled(), true);
    await page.locator("#teamsButton").click();
    const teams = page.locator("#teamsDialog");
    const teamName = "Workbench delivery " + Date.now();
    await teams.waitFor({state:"visible"});
    if (!(await teams.locator("#teamName").isVisible())) await teams.getByText("Create a team", {exact:true}).click();
    await teams.locator("#teamName").fill(teamName);
    await teams.getByLabel("Coding profile", {exact:true}).selectOption(name);
    await teams.getByRole("button", {name:"Create team", exact:true}).click();
    await page.waitForFunction(name => document.querySelector("#teamPicker")?.selectedOptions[0]?.textContent === name, teamName);
    await teams.getByRole("heading", {name:"Member conversations"}).waitFor();
    await teams.getByLabel("From", {exact:true}).selectOption({label:"product-manager"});
    await teams.getByLabel("To", {exact:true}).selectOption({label:"coding · " + name});
    await teams.locator("#teamPrompt").fill("Keep the existing Python interface.");
    await teams.getByRole("button", {name:"Send message"}).click();
    const message = teams.locator("summary").filter({hasText:"Message · product-manager"}).first();
    await message.click().catch(async err => {throw new Error(err.message + "\nBoard: " + await teams.innerText());});
    await teams.getByText("Keep the existing Python interface.", {exact:true}).waitFor();
    await teams.getByRole("button", {name:"reviewer", exact:true}).click();
    await page.waitForFunction(() => document.querySelector("#rolePicker").value === "reviewer");
    assert.equal(await page.locator("#rolePicker").isDisabled(), true);
    assert.equal(await page.locator("#model").inputValue(), "ordinary");
    assert.equal(await page.locator("#model").isEnabled(), true);
    await page.reload();
    await page.waitForFunction(() => document.querySelector("#rolePicker").value === "reviewer");
    await require("./native-agent-workbench-smoke.cjs")(page);
    assert.deepEqual(failures, []);
    console.log("Agent creation, exports, team handoff, native source edits, Skill routing and chat reload passed.");
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
