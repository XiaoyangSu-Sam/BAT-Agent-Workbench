"""A scripted local file demo, available only on an explicit request."""
import json
import uuid

CODE = """import json
from pathlib import Path
result = {"message": "Harness local execution works", "sum": sum(range(1, 6))}
Path("demo_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
"""
DEMO_TOOLS = {"read_file", "write_file", "run_python_script"}


def demo_turn(messages, mode):
    # JSON-mode tool results travel as user messages paired with assistant actions.
    results = []
    index = len(messages) - 1
    while index >= 2:
        message, previous = messages[index], messages[index - 1]
        if message["role"] == "tool" and previous.get("tool_calls"):
            results.append(json.loads(message["content"]))
        elif (mode == "json" and message["role"] == "user" and message["content"].startswith("TOOL_RESULT ")
              and previous["role"] == "assistant"):
            try:
                action = json.loads(previous["content"] or "null")
            except ValueError:
                break
            if not isinstance(action, dict) or action.get("action") != "tool":
                break
            results.append(json.loads(message["content"].removeprefix("TOOL_RESULT ")))
        else:
            break
        index -= 2
    prompt = messages[index]["content"] if index >= 0 and messages[index]["role"] == "user" else ""
    return prompt.partition("\n\n[Workspace context]\n")[0].strip().casefold(), list(reversed(results))


def reply(messages, schemas, mode):
    def finish(content):
        if mode == "json":
            content = json.dumps({"action": "final", "content": content})
        return {"role": "assistant", "content": content}

    prompt, results = demo_turn(messages, mode)
    if prompt not in {"demo", "run the offline demo", "run the demo"}:
        return finish("The offline provider is scripted. Choose a connected model to work on this request. "
                      "Send 'demo' to try the local Python example.")
    available = {entry["function"]["name"] for entry in schemas}
    if not DEMO_TOOLS <= available:
        return finish("The offline Python example requires local file reading, writing and Python execution in this chat.")
    step = len(results)
    if step == 0:
        name, args = "read_file", {"path": "demo_hello.py"}
    elif step == 1:
        name, args = "write_file", {"path": "demo_hello.py", "content": CODE,
                                    "expected_sha256": results[0].get("result", {}).get("sha256", "")}
    elif step == 2 and results[1].get("ok"):
        name, args = "run_python_script", {"path": "demo_hello.py"}
    elif step == 3 and results[2].get("result", {}).get("ok"):
        name, args = "read_file", {"path": "demo_result.json"}
    elif step == 4 and results[3].get("ok"):
        return finish("Offline demo completed. Agentlab wrote demo_hello.py, executed local Python and read "
                      "demo_result.json. The calculated sum is 15.")
    else:
        return finish("The offline example could not complete. Inspect the tool results for the failed operation.")
    if mode == "json":
        action = {"action": "tool", "name": name, "arguments": args}
        return {"role": "assistant", "content": json.dumps(action)}
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": "demo_" + uuid.uuid4().hex, "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)}}]}
