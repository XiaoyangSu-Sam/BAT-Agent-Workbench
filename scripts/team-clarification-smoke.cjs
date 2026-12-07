// node scripts/team-clarification-smoke.cjs <installed Playwright module> <project Python>
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(path.resolve(process.argv[2]));
const withWorkbenchFixture = require("./with-workbench-fixture.cjs");

withWorkbenchFixture(process.argv[3], async ({origin, modelOrigin}) => {
  const browser = await chromium.launch({executablePath: process.env.BAT_TEST_BROWSER_EXECUTABLE});
  try {
    const context = await browser.newContext({viewport: {width: 1920, height: 1080}, deviceScaleFactor: 1.5});
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    await page.goto(origin);
    const token = await page.locator('meta[name="harness-token"]').getAttribute("content");
    async function api(route, body) {
      const response = await page.request.fetch(origin + "/api" + route,
        {method: body ? "POST" : "GET", data: body, headers: {"X-Harness-Token": token}});
      assert.equal(response.status(), 200, await response.text());
      return response.json();
    }
    await api("/models", {id: "default", endpoint: modelOrigin + "/v1", model: "qa-model", auth_mode: "none", tool_mode: "native"});
    await page.reload();
    const originTeam = page.locator("#conversationTeam");
    assert.equal(await originTeam.count(), 1, "The conversation header offers a link for its own team.");
    assert.ok(await originTeam.isHidden());
    // Exercise committed text from an input service, including revision of an interim transcript.
    const dictated = "Create a team to review the field guide.";
    const submitted = [];
    page.on("request", request => {
      if (request.method() === "POST" && /\/api\/sessions\/[^/]+\/runs$/.test(new URL(request.url()).pathname))
        submitted.push(request.postDataJSON().prompt);
    });
    const inputService = await page.context().newCDPSession(page);
    await page.locator("#prompt").focus();
    await inputService.send("Input.imeSetComposition", {text:"Create a team", selectionStart:13, selectionEnd:13});
    await inputService.send("Input.insertText", {text:dictated});
    await inputService.detach();
    assert.equal(await page.locator("#prompt").inputValue(), dictated);
    assert.deepEqual(submitted, []);
    await page.locator("#send").click();
    await originTeam.waitFor();
    await page.waitForFunction(() => document.querySelector("#runStatus").dataset.state === "completed");
    assert.deepEqual(submitted, [dictated]);
    assert.match(await page.locator("#events").textContent(), /Assemble team · Returned · Field guide/);
    await page.reload();
    await originTeam.click();
    await page.locator("#teamWorkspace").getByRole("heading", {name: "Field guide"}).waitFor();
    await page.getByRole("button", {name: /Back to conversation/}).click();
    await page.locator("#newSession").click();
    await originTeam.waitFor({state: "hidden"});
    const team = await api("/teams", {name: "Export team", role_ids: ["coding"]});
    const lead = team.members.find(member => member.role_id === "general").id;
    const coding = team.members.find(member => member.role_id === "coding").id;
    const teamPath = "/teams/" + team.id;
    const assignment = await api(teamPath + "/tasks", {from_session: lead, to_session: coding,
      prompt: "Confirm the export scope for the team smoke check."});
    await page.reload();
    const badge = page.locator("#teamActivityButton");
    await badge.filter({hasText: /1 question/}).waitFor();
    async function checkViewport(expectedScale) {
      const layout = await page.evaluate(() => ({
        scale: Number(getComputedStyle(document.documentElement).zoom),
        bodyBottom: document.body.getBoundingClientRect().bottom,
        height: innerHeight, width: innerWidth,
        right: document.querySelector("#workbench").getBoundingClientRect().right
      }));
      assert.equal(layout.scale, expectedScale);
      assert.ok(Math.abs(layout.bodyBottom - layout.height) < 2 && Math.abs(layout.right - layout.width) < 2,
        "The workbench should fill the visible viewport.");
    }
    await checkViewport(1.125);
    await page.locator("#filesActivity").click();
    const editor = page.locator("#editorPanel");
    const initial = await editor.boundingBox();
    const grip = await page.locator("#editorResize").boundingBox();
    const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x - 65, y);
    await page.mouse.up();
    assert.ok(Math.abs((await editor.boundingBox()).width - initial.width - 65) < 3, "Editor grip tracks the pointer.");
    await page.locator("#closeEditor").click();
    const prompt = page.locator("#prompt");
    await prompt.fill("/");
    const palette = page.locator("#slashPalette");
    await palette.waitFor();
    const anchorBox = await page.locator("#composer").boundingBox(), popBox = await palette.boundingBox();
    assert.ok(Math.abs(anchorBox.x - popBox.x) < 2 && Math.abs(anchorBox.width - popBox.width) < 2,
      "The command palette aligns with the scaled composer.");
    await prompt.press("Escape");
    await prompt.fill("");
    await page.locator("#teamsButton").click();
    const board = page.locator("#teamWorkspace");
    const open = board.getByRole("button", {name: "Answer in chat"});
    await open.click();
    const card = page.locator(".question-card.waiting");
    await card.getByRole("button", {name: "Decide later"}).click();
    await page.setViewportSize({width: 390, height: 844});
    await checkViewport(1);
    await badge.click();
    await open.click();
    const choice = card.getByLabel("Filtered rows", {exact: true});
    await choice.check();
    const width = await choice.evaluate(radio => radio.getBoundingClientRect().width);
    assert.ok(width >= 10 && width <= 24, "The radio must leave room for its label.");
    await card.getByRole("button", {name: "Send answer"}).click();
    await page.getByText("The team will export the filtered rows.", {exact: true}).waitFor();
    await page.reload();
    await page.getByRole("button", {name: "What happens to column order?"}).click();
    assert.equal(await page.locator("#prompt").inputValue(), "What happens to column order?");
    const result = await api(teamPath);
    assert.deepEqual(result.pending_questions, []);
    assert.equal(result.tasks.length, 1);
    assert.equal(result.tasks[0].id, assignment.id);
    assert.equal(result.tasks[0].from_session, lead);
    assert.equal(result.tasks[0].status, "completed");
    assert.deepEqual(result.messages.filter(m => m.kind === "operator_answer").map(m => m.content), ["Filtered rows"]);
    await page.setViewportSize({width: 1440, height: 900});
    const originChat = await api("/sessions", {role_id:"general", title:"Export coordination"});
    await page.reload();
    await page.locator('.session-item[data-session-id="' + originChat.id + '"]').click();
    await prompt.fill("Ask a planner to confirm the export scope.");
    await page.locator("#send").click();
    await card.getByText("Which rows should the CSV include?", {exact: true}).waitFor();
    const originId = await page.locator(".session-item.active").getAttribute("data-session-id");
    const memberTab = await context.newPage();
    memberTab.on("pageerror", err => errors.push(err.message));
    await memberTab.goto(origin);
    await memberTab.locator("#teamActivityButton").filter({hasText: /1 question/}).click();
    await memberTab.locator("#teamWorkspace").getByRole("button", {name:"Answer in chat"}).click();
    const memberCard = memberTab.locator(".question-card.waiting");
    await memberCard.getByLabel("Filtered rows", {exact:true}).check();
    await memberCard.getByRole("button", {name:"Send answer"}).click();
    await memberTab.getByText("The team will export the filtered rows.", {exact:true}).waitFor();
    const delivery = "The planner confirmed that only filtered rows will be exported.";
    await page.locator("#messages").getByText(delivery, {exact:true}).waitFor();
    assert.equal(await page.locator(".session-item.active").getAttribute("data-session-id"), originId);
    const chat = await api("/sessions/" + originId);
    assert.equal(chat.messages.filter(m => m.role === "assistant" && m.content === delivery).length, 1);
    await memberTab.close();
    assert.deepEqual(errors, []);
    console.log("Composer input, team creation and reopening, Activity, and automatic cross-tab delivery verified.");
  } finally {
    await browser.close();
  }
}).catch(error => { console.error(error); process.exitCode = 1; });
