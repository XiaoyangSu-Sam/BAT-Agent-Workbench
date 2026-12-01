import json
import sqlite3
import sys
import time
from pathlib import Path

from agent_harness.tests.test_workbench import client_for


def test_directory_views_include_empty_folders_and_page_without_traversing_other_roots(settings):
    root = settings.workspace
    (root / "empty").mkdir()
    nested = root / "src" / "deep"
    nested.mkdir(parents=True)
    (nested / "hello.txt").write_text("hello")
    (root / ".env").write_text("secret")
    for n in range(210):
        (root / f"item{n:03}.txt").touch()
    with client_for(settings.root) as client:
        browse = "/api/workspace/directory"
        first = client.get(browse).json()
        assert [(e["name"], e["kind"]) for e in first.get("entries", [])[:2]] == [
            ("empty", "directory"), ("src", "directory")]
        page = client.get(browse, params={"offset": first["next_offset"]}).json()
        names = [e["name"] for e in first["entries"] + page["entries"]]
        assert len(names) == len(set(names)) == 212 and ".env" not in names
        assert page["next_offset"] is None
        assert client.get(browse, params={"path": "empty"}).json()["entries"] == []
        deep = client.get(browse, params={"path": "src/deep"}).json()
        assert deep["parent"] == "src" and deep["entries"] == [
            {"name": "hello.txt", "path": "src/deep/hello.txt", "kind": "file"}]
        assert client.get(browse, params={"path": ".."}).status_code == 400
        chooser = client.get("/api/workspace/folders", params={"path": str(root.parent)}).json()
        assert str(root) in [e["path"] for e in chooser["entries"]]
        assert chooser["parent"] == str(root.parent.parent)
        assert client.get("/api/config").json()["workspace"] == str(root)


def test_stale_tab_cannot_read_write_select_or_start_against_another_workspace(settings):
    old = settings.workspace
    new = settings.root / "second"
    new.mkdir()
    for folder in (old, new):
        (folder / "shared.txt").write_text("identical")
    with client_for(settings.root) as client:
        state = client.get("/api/config").json()
        revision = state.get("workspace_revision")
        assert revision, "The browser needs a workspace selection identity."
        headers = {"X-BAT-Workspace-Revision": revision}
        chat = client.post("/api/sessions", json={"title": "First folder"}, headers=headers).json()["id"]
        original = client.get("/api/workspace/file", params={"path": "shared.txt"}, headers=headers).json()
        assert client.post("/api/workspace/open", json={"path": str(new)}, headers=headers).is_success
        requests = [
            ("get", "/api/projects", None), ("get", "/api/sessions", None),
            ("get", "/api/workspace/directory", None), ("get", "/api/workspace/file?path=shared.txt", None),
            ("post", "/api/workspace/file", {"path": "shared.txt", "content": "wrong root", "expected_sha256": original["sha256"]}),
            ("post", "/api/workspace/open", {"path": str(old)}), ("post", "/api/sessions", {"title": "stale"}),
            ("post", f"/api/sessions/{chat}/runs", {"prompt": "Stale request"})]
        for method, route, body in requests:
            res = client.request(method, route, json=body, headers=headers)
            assert (res.status_code, res.json()["error"]["code"]) == (409, "workspace_changed"), route
        assert client.get("/api/sessions").json() == []
        assert not client.get(f"/api/sessions/{chat}").is_success
        assert (new / "shared.txt").read_text() == "identical"
        assert client.post("/api/workspace/open", json={"path": str(old)}).is_success
        assert client.get(f"/api/sessions/{chat}").json()["workspace"] == str(old)
        assert client.get("/api/workspace/directory", headers=headers).status_code == 409


def test_upgrade_uses_the_last_recorded_run_folder_when_an_ordinary_chat_has_no_project(settings):
    old = settings.root / "original"
    old.mkdir()
    path = settings.state_dir / "runs.sqlite3"
    path.parent.mkdir()
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, created REAL, messages TEXT);
            CREATE TABLE runs (id TEXT PRIMARY KEY, session_id TEXT, model_id TEXT, status TEXT, created REAL, error TEXT);
            CREATE TABLE events (seq INTEGER PRIMARY KEY, run_id TEXT, time REAL, type TEXT, data TEXT);
            INSERT INTO sessions VALUES ('old','Previous task',1,'[{"role":"user","content":"Keep my draft"}]');
            INSERT INTO runs VALUES ('run','old','demo','completed',1,NULL);
        """)
        db.execute("INSERT INTO events VALUES (1,'run',1,'run_started',?)", (json.dumps({"workspace": str(old)}),))
    with client_for(settings.root) as client:
        assert client.get("/api/sessions").json() == []
        assert client.post("/api/workspace/open", json={"path": str(old)}).is_success
        assert client.get("/api/sessions/old").json()["messages"][0]["content"] == "Keep my draft"
    with client_for(settings.root) as client:
        assert client.get("/api/sessions/old").json()["workspace"] == str(old)


def test_turn_reads_edits_and_launches_a_real_process_in_the_selected_workspace(settings):
    root = settings.workspace
    selected = settings.root / "second"
    selected.mkdir()
    for directory in (root, selected):
        (directory / "marker.txt").write_text(directory.name)
    connection = settings.root / "config/model.yaml"
    connection.parent.mkdir()
    connection.write_text("endpoint: http://loopback.invalid/v1\nmodel: fixture\n")

    class Model:
        def __init__(self, config):
            pass

        async def complete(self, messages, schemas, emit, tools=True):
            results = [json.loads(m["content"])["result"] for m in messages if m["role"] == "tool"]
            if not results:
                name, args = "read_file", {"path": "marker.txt"}
            elif len(results) == 1:
                name, args = "edit_file", {"path": "marker.txt", "old_text": "second", "new_text": "edited",
                                          "expected_sha256": results[0]["sha256"]}
            elif len(results) == 2:
                name, args = "run_command", {"argv": [sys.executable, "-c",
                    "from pathlib import Path; print(Path.cwd()); Path('cwd.txt').write_text(Path('marker.txt').read_text())"]}
            else:
                return {"role": "assistant", "content": results[-1]["stdout"].strip()}
            return {"role": "assistant", "content": None, "tool_calls": [{"id": str(len(results)), "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}}]}

    with client_for(settings.root, Model) as client:
        assert client.post("/api/workspace/open", json={"path": str(selected)}).is_success
        chat = client.post("/api/sessions", json={"approval_mode": "trusted"}).json()
        assert chat.get("workspace") == str(selected)
        run = client.post(f"/api/sessions/{chat['id']}/runs", json={"prompt": "Inspect the working directory."}).json()["run_id"]
        for _ in range(200):
            result = client.get(f"/api/runs/{run}").json()
            if result["status"] != "running":
                break
            time.sleep(.02)
        assert result["status"] == "completed", result
        receipt = result["change_receipt"]
        assert receipt["workspace"] == str(selected) and receipt["commands"]
        marker = next(file for file in receipt["files"] if file["path"] == "marker.txt")
        assert (marker["status"], marker["added"], marker["removed"]) == ("modified", 1, 1)
        assert Path(client.get(f"/api/sessions/{chat['id']}").json()["messages"][-1]["content"]) == selected
        assert (selected / "marker.txt").read_text() == (selected / "cwd.txt").read_text() == "edited"
        assert (root / "marker.txt").read_text() == root.name and not (root / "cwd.txt").exists()
