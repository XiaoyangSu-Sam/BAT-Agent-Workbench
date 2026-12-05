// node scripts/layout-workbench-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require(path.resolve(process.argv[2]));

(async () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-layout-smoke-"));
  let server, exited, browser;
  try {
    server = spawn(process.argv[3], ["-u", path.join(__dirname, "slash_workbench_fixture.py"), scratch], {
      cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"]
    });
    exited = once(server, "exit");
    const lines = readline.createInterface({input: server.stdout});
    const [port] = await Promise.race([once(lines, "line"), exited.then(() => { throw Error("Fixture stopped during startup."); })]);
    assert.match(port, /^\d+$/);
    for (let i = 0; i < 40; i++) {
      const folder = path.join(scratch, "workspace", "folder-" + String(i).padStart(2, "0"));
      fs.mkdirSync(folder);
      fs.writeFileSync(path.join(folder, "sample.txt"), "Fixture file\n");
    }
    browser = await chromium.launch({headless: true});
    const page = await browser.newPage({viewport: {width: 1500, height: 900}});
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const item = id => page.locator("#" + id);
    const box = id => item(id).boundingBox();
    const key = (id, name) => item(id).press(name);
    async function drag(id, dx, dy) {
      const rect = await box(id);
      assert.ok(rect, id + " is visible");
      const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
      assert.equal(await page.evaluate(({x, y, id}) => document.elementFromPoint(x, y)?.id === id, {x, y, id}), true, id + " accepts pointer input");
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + dx, y + dy, {steps: 5});
      await page.mouse.up();
    }
    const near = (actual, expected, label) => assert.ok(Math.abs(actual - expected) <= 2, label + ": " + actual + " vs " + expected);
    await page.goto("http://127.0.0.1:" + port);
    await item("prompt").waitFor();
    const history = await box("sidebar"), group = await box("chatControls"), prompt = await box("prompt");
    await drag("historyResize", 90, 0);
    near((await box("sidebar")).width, history.width + 90, "history width");
    await key("historyResize", "ArrowLeft");
    assert.ok((await box("sidebar")).width < history.width + 90);
    await key("historyResize", "Enter");
    near((await box("sidebar")).width, history.width, "default history width");
    await drag("composerWidthResize", -70, 0);
    near((await box("chatControls")).width, group.width - 140, "centered composer width");
    await drag("composerHeightResize", 0, -40);
    near((await box("chatControls")).height, group.height + 40, "bottom composer grows upward");
    near((await box("prompt")).height, prompt.height + 40, "typing area grows with composer");
    await item("prompt").fill("Describe the sample folders.");
    await key("prompt", "Control+Enter");
    await item("messages").getByText("Fixture reply.", {exact: true}).waitFor();
    const message = await page.locator(".message.assistant").boundingBox(), form = await box("composer");
    near(message.x, form.x, "message and composer left edges");
    near(message.x + message.width, form.x + form.width, "message and composer right edges");
    const active = await box("chatControls"), writing = await box("prompt");
    await drag("composerHeightResize", 0, 26);
    near((await box("chatControls")).height, active.height - 26, "active conversation height");
    near((await box("prompt")).height, writing.height - 26, "typing area shrinks");
    const savedWidth = (await box("chatControls")).width, savedHeight = (await box("chatControls")).height;
    await page.reload();
    await item("messages").getByText("Fixture reply.", {exact: true}).waitFor();
    near((await box("chatControls")).width, savedWidth, "restored composer width");
    near((await box("chatControls")).height, savedHeight, "restored composer height");
    await item("composerHeightResize").dblclick();
    near((await box("prompt")).height, prompt.height, "automatic textarea height");
    const dock = await box("chatControls");
    await item("prompt").fill(Array(15).fill("Write a check for the exported report.").join("\n"));
    const expanded = await box("chatControls");
    near(expanded.y + expanded.height, dock.y + dock.height, "expanded composer keeps its bottom anchor");
    assert.ok(await item("prompt").evaluate(el => {
      const maxHeight = Math.min(parseFloat(getComputedStyle(el).lineHeight) * 6 + 3, document.querySelector("#chatPanel").clientHeight / 4);
      return el.clientHeight <= maxHeight && el.scrollHeight > el.clientHeight;
    }));
    await item("prompt").fill("");
    near((await box("prompt")).height, prompt.height, "empty composer returns to one line");

    await item("filesActivity").click();
    const editor = await box("editorPanel"), tree = await box("fileExplorer");
    await drag("editorResize", -70, 0);
    near((await box("editorPanel")).width, editor.width + 70, "coding space width");
    await drag("explorerResize", 0, 120);
    near((await box("fileExplorer")).height, tree.height + 120, "file explorer height");
    await page.getByText("folder-39", {exact: true}).click();
    await page.locator('[title="folder-39/sample.txt"]').click();
    await item("editorTabs").getByText("sample.txt").waitFor();
    await page.locator(".cm-content").click();
    await page.keyboard.press("Control+End");
    await page.keyboard.insertText("Unsaved text");
    for (const id of ["historyResize", "editorResize", "explorerResize"]) await key(id, "End");
    assert.ok((await box("chatPanel")).width >= 310, "chat remains readable at simultaneous limits");
    assert.ok((await box("editorHost")).height >= 68, "code stays visible under a tall explorer");
    assert.ok(await item("editorPanel").getByText("Unsaved", {exact: true}).isVisible());
    await item("fileExplorer").locator(":scope > summary").click();
    assert.equal(await item("explorerResize").isVisible(), false);
    await item("fileExplorer").locator(":scope > summary").click();
    await item("expandEditor").click();
    assert.equal(await item("editorResize").isVisible(), false);
    await item("expandEditor").click();
    await page.setViewportSize({width: 900, height: 480});
    assert.equal(await item("sidebar").isVisible(), false);
    assert.ok((await box("chatPanel")).width >= 310);
    await item("chatActivity").click();
    await key("historyResize", "Home");
    const drawer = await box("sidebar");
    await drag("historyResize", 48, 0);
    near((await box("sidebar")).width, drawer.width + 48, "tablet drawer width");
    await key("historyResize", "Escape");
    assert.equal(await item("sidebar").isVisible(), false);
    await page.setViewportSize({width: 390, height: 350});
    await key("explorerResize", "End");
    assert.ok((await box("editorHost")).height >= 48);
    await item("fileExplorer").locator(":scope > summary").click();
    await item("fileExplorer").locator(":scope > summary").click();
    await item("closeEditor").click();
    await key("composerHeightResize", "Home");
    await key("composerWidthResize", "End");
    assert.ok((await box("messages")).height >= 28);
    await item("prompt").fill("Draft at a small viewport");
    await item("send").scrollIntoViewIfNeeded();
    assert.ok(await item("send").isVisible());
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    assert.deepEqual(errors, []);
    console.log("PASS: panel drag, keyboard and reset, editor and tree access, shared reading width, writing space, saved sizes and responsive bounds.");
  } finally {
    try { if (browser) await browser.close(); }
    finally {
      if (server?.pid) { server.stdin.end(); await exited; }
      assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
      fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
    }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
