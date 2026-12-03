"""Shell client for the running loopback workbench."""
import argparse
import json
import os
import re
import sys
import time

import httpx


def session_id(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("Use a session ID from 'agent sessions'.")
    return value


def arguments(parser):
    parser.add_argument("--port", type=int, default=argparse.SUPPRESS, help="Local Agent Lab server port (default: 8765)")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="List workspace agents")
    actions.add_parser("sessions", help="Show session IDs and active agents in the current workspace")
    status = actions.add_parser("status", help="Show the active agent and Skills in a conversation")
    status.add_argument("--session", required=True, type=session_id)
    select = actions.add_parser("select", help="Select an agent for an existing or new standalone chat")
    select.add_argument("role_id", metavar="AGENT")
    select.add_argument("--session", type=session_id)
    chat = actions.add_parser("chat", help="Send one message and display the response")
    chat.add_argument("role_id", metavar="AGENT", nargs="?", help="Agent to select; new chats default to general")
    chat.add_argument("message", metavar="MESSAGE", help="Quoted chat request")
    chat.add_argument("--session", type=session_id, help="Continue this workbench conversation")


class ClientError(Exception):
    pass


def request(client, path, body=None):
    response = client.get("/api" + path) if body is None else client.post("/api" + path, json=body)
    if response.is_error:
        error = response.json().get("error", {})
        if error.get("code") == "invalid_token":
            raise ClientError("Invalid local workbench token. Refresh or unset BAT_HARNESS_TOKEN.")
        raise ClientError(error.get("message") or f"Local workbench returned HTTP {response.status_code}.")
    response.raise_for_status()
    return response.json()


def follow(client, run_id):
    after = 0
    print("Run: " + run_id, flush=True)
    while True:
        run = request(client, f"/runs/{run_id}?after={after}")
        for event in run["events"]:
            after = event["seq"]
            if event["type"] == "assistant":
                print(event["data"]["content"], flush=True)
            elif event["type"] == "approval_required":
                print("Approval requested for " + event["data"]["name"] + ". Open this conversation in Agent Lab to decide.",
                      file=sys.stderr, flush=True)
        if len(run["events"]) == 200:
            continue
        if run["status"] == "completed":
            return
        if run["status"] not in {"running", "awaiting_approval", "cancelling"}:
            raise ClientError((run.get("error") or {}).get("message") or "Run " + run["status"] + ".")
        time.sleep(.4)


def run(client, args):
    credential = os.environ.get("BAT_HARNESS_TOKEN")
    if not credential:
        page = client.get("/").raise_for_status()
        match = re.search(r'<meta name="harness-token" content="([A-Za-z0-9_-]+)">', page.text)
        if not match:
            raise ClientError("No Agent Lab workbench token found on this local port.")
        credential = match[1]
    client.headers["X-Harness-Token"] = credential
    selection = request(client, "/workspace/state")
    client.headers["X-BAT-Workspace-Revision"] = selection["workspace_revision"]
    print("Workspace: " + selection["workspace"], flush=True)
    if args.action == "list":
        agents = request(client, "/agents")
        for agent in agents["agents"]:
            print(agent["id"] + "\t" + agent["description"])
        for warning in agents["warnings"]:
            print(warning, file=sys.stderr)
        return
    if args.action == "sessions":
        for chat in request(client, "/sessions"):
            print("\t".join([chat["id"], chat["profile_id"] or chat["role_id"], chat["title"]]))
        return
    role_id = getattr(args, "role_id", None)
    if args.session:
        session = request(client, "/sessions/" + args.session)
    else:
        title = args.message[:60] if args.action == "chat" else "New task"
        session = request(client, "/sessions", {"role_id": role_id or "general", "title": title,
                                                "workspace": selection["workspace"]})
    sid = session["id"]
    print("Session: " + sid, flush=True)
    path = "/sessions/" + sid + "/runs"
    active = session["profile_id"] or session["role_id"]
    if role_id and role_id != active:
        changed = request(client, path, {"prompt": "/agent use " + role_id, "expected_role_id": active})
        active = changed["agent"]["id"]
    prompt = args.message if args.action == "chat" else "/agent status"
    result = request(client, path, {"prompt": prompt, "expected_role_id": active})
    if result.get("run_id"):
        follow(client, result["run_id"])
    else:
        print(result.get("message") or json.dumps(result.get("goal"), ensure_ascii=False))


def main(args):
    if not 1 <= args.port <= 65535:
        raise SystemExit("Use a local port between 1 and 65535.")
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, follow_redirects=False,
                          timeout=15) as client:
            run(client, args)
    except KeyboardInterrupt:
        raise SystemExit("Detached. Open the conversation in Agent Lab to check or stop the run.") from None
    except (ClientError, httpx.HTTPError, ValueError, KeyError) as exc:
        raise SystemExit(f"Agent Lab: {exc}") from None
