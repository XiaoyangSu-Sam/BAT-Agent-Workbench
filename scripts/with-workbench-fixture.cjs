const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");

// With a Python argument, each check owns its model, workspace and loopback ports.
// A manually started workbench_fixture.py also supports the original one-argument commands.
module.exports = async function withWorkbenchFixture(python, check) {
  let server, exited, scratch;
  try {
    let origin = "http://127.0.0.1:18767";
    if (python) {
      scratch = fs.mkdtempSync(path.join(os.tmpdir(), "bat-workbench-qa-"));
      server = spawn(python, ["-u", path.join(__dirname, "workbench_fixture.py"), "--auto", scratch],
        {windowsHide: true, stdio: ["pipe", "pipe", "inherit"]});
      exited = once(server, "exit");
      const lines = readline.createInterface({input: server.stdout});
      [origin] = await Promise.race([once(lines, "line"), exited.then(([code]) => {
        throw new Error("Workbench fixture exited before startup: " + code);
      })]);
      assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
    }
    const response = await fetch(origin + "/_test/workbench-fixture");
    assert.equal(response.status, 200, "Start workbench_fixture.py or pass its Python interpreter.");
    const fixture = await response.json();
    assert.equal(fixture.origin, origin);
    await check(fixture);
  } finally {
    if (server?.pid) server.stdin.end();
    const [code] = server?.pid ? await exited : [];
    if (scratch) {
      assert.equal(path.dirname(path.resolve(scratch)), path.resolve(os.tmpdir()));
      fs.rmSync(scratch, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
    }
    if (server?.pid) assert.equal(code, 0, "Workbench fixture failed to stop cleanly.");
  }
};
