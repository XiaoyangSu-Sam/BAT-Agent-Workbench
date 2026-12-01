// node scripts/mcp-workbench-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-mcp-"));
  let bat, exited, browser;
  const requests = [];
  const remote = http.createServer(async (req, res) => {
    const parts = [];
    for await (const part of req) parts.push(part);
    const body = JSON.parse(Buffer.concat(parts).toString());
    requests.push(body.method);
    if (body.method === "notifications/initialized") { res.writeHead(202).end(); return; }
    const result = body.method === "initialize" ? {
      protocolVersion: "2025-11-25", serverInfo: {name: "fixture", version: "1"}, capabilities: {tools: {}}
    } : {tools: [{name: "lookup_example", description: "Read a fictional example", inputSchema: {type: "object"}}]};
    res.writeHead(200, {"Content-Type": "application/json"}).end(JSON.stringify({jsonrpc: "2.0", id: body.id, result}));
  });
  try {
    remote.listen(0, "127.0.0.1"); await once(remote, "listening");
    const endpoint = "http://127.0.0.1:" + remote.address().port + "/mcp";
    bat = spawn(process.argv[3], ["-u", path.join(__dirname, "slash_workbench_fixture.py"), scratch], {
      cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]
    });
    exited = once(bat, "exit");
    const [port] = await Promise.race([once(readline.createInterface({input: bat.stdout}), "line"),
      exited.then(([code]) => { throw new Error("BAT fixture exited at startup: " + code); })]);
    assert.match(port, /^\d+$/);
    browser = await chromium.launch({headless: true, executablePath: process.env.BAT_TEST_BROWSER_EXECUTABLE});
    const page = await browser.newPage({viewport: {width: 1280, height: 850}});
    const errors = [];
    page.on("pageerror", err => errors.push(err.message)); page.setDefaultTimeout(8000);
    await page.goto("http://127.0.0.1:" + port);
    await page.getByRole("button", {name: "MCP servers"}).click();
    const dialog = page.getByRole("dialog", {name: "MCP servers"});
    await dialog.getByRole("heading", {name: "Add an MCP server"}).waitFor();
    assert.equal(await dialog.getByLabel("HTTP endpoint").inputValue(), "https://api.githubcopilot.com/mcp/");
    await dialog.getByLabel("Provider").selectOption("atlassian");
    assert.equal(await dialog.getByLabel("HTTP endpoint").inputValue(), "https://mcp.atlassian.com/v2/mcp?tools=all");
    await dialog.getByLabel("Authentication").selectOption("oauth");
    await dialog.getByRole("button", {name: "Save connection"}).click();
    await dialog.getByRole("button", {name: "Sign in with browser"}).waitFor();
    await dialog.getByRole("button", {name: "Add server", exact: true}).click();
    await dialog.getByLabel("Provider").selectOption("custom");
    await dialog.getByLabel("Display name").fill("Loopback examples");
    await dialog.getByLabel("HTTP endpoint").fill(endpoint);
    await dialog.getByRole("button", {name: "Save connection"}).click();
    await dialog.getByRole("heading", {name: "Loopback examples"}).waitFor();
    await dialog.getByRole("button", {name: "Test and discover tools"}).click();
    await dialog.getByText("Connected. 1 tool discovered.").waitFor();
    assert.deepEqual(requests, ["initialize", "notifications/initialized", "tools/list"]);
    await dialog.getByLabel("Show writes and unclassified tools", {exact: false}).check();
    await dialog.getByRole("checkbox", {name: /lookup_example/}).check();
    await dialog.getByRole("button", {name: "Save tool selection"}).click();
    await dialog.getByText("Tool selection saved. It applies to new runs.").waitFor();
    await page.reload();
    await page.getByRole("button", {name: "MCP servers"}).click();
    await dialog.getByRole("button", {name: /Loopback examples/}).click();
    await dialog.getByText("1 tool enabled for eligible agents.").waitFor();
    await page.setViewportSize({width: 390, height: 760});
    assert.ok(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1));
    assert.deepEqual(errors, []);
    console.log("PASS: hosted presets, OAuth control, loopback discovery, opt-in permission, persistence and narrow dialog.");
  } finally {
    if (browser) await browser.close();
    if (bat?.pid) { bat.stdin.end(); await exited; }
    await new Promise(resolve => remote.close(resolve));
    assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
    fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
