function showTurnChanges(run, loaded = false) {
  const receipt = run.change_receipt;
  if (!receipt || ["running", "awaiting_approval", "cancelling"].includes(run.status)) return;
  const id = "turn-files-" + run.id;
  if (document.getElementById(id)) return;
  const card = el("section", undefined, "turn-files");
  card.id = id;
  card.setAttribute("aria-label", "Workspace changes");
  const count = receipt.files.length;
  const title = count ? count + (count === 1 ? " file changed" : " files changed")
    : (receipt.partial ? "No changes confirmed in the inspected files" : "No workspace files changed");
  card.append(el("strong", title), el("code", receipt.workspace, "turn-root"));
  let full = loaded ? receipt : null;
  let loading;
  async function readFull() {
    if (!full) {
      loading ??= api("/runs/" + run.id + "/changes").then(data => {
        full = data;
        return data;
      }).finally(() => { loading = null; });
      await loading;
    }
    return full;
  }
  for (const file of receipt.files) {
    const item = el("details", undefined, "turn-file");
    const heading = el("summary");
    heading.append(el("span", file.status), el("code", file.path));
    if (file.added != null) {
      heading.append(el("b", "+" + file.added, "turn-add"), el("b", "−" + file.removed, "turn-remove"));
      heading.title = file.added + " lines added, " + file.removed + " removed";
    }
    item.append(heading);
    let rendered = false;
    item.addEventListener("toggle", async () => {
      if (!item.open || rendered) return;
      rendered = true;
      try {
        const result = (await readFull()).files.find(row => row.path === file.path);
        if (!result) return;
        if (result.diff) item.append(el("pre", result.diff));
        if (result.detail) item.append(el("p", result.detail));
        if (file.status !== "deleted" && config?.workspace === receipt.workspace) {
          const open = el("button", "Open file", "text-btn");
          open.type = "button";
          open.onclick = () => openFile(file.path).catch(e => error(e.message));
          item.append(open);
        }
      } catch (e) {
        rendered = false;
        error(e.message);
      }
    });
    card.append(item);
  }
  if (receipt.commands && count) card.append(el("small", "Includes changes observed during local commands."));
  if (receipt.partial) card.append(el("small", "Partial coverage. Some paths or earlier changes could not be compared."));
  $("messages").append(card);
}

function renderTranscriptWithChanges(messages, runs) {
  const byTurn = new Map(runs.map(run => [run.user_turn, run]));
  let number = 0;
  let current;
  for (const message of messages) {
    if (message._goal_continuation) continue;
    if (message.role === "user") {
      if (current) showTurnChanges(current);
      current = byTurn.get(++number);
      if(message._input_answer && current && current.id===runs[0]?.id)earlierActivity(message._input_answer);
      toolCards.clear();
    }
    if (["user", "assistant"].includes(message.role)) {
      addMessage(message.role, message.content, message._reasoning, message._model_elapsed_ms,
        authorName(current?.agent_name, current?.agent_id), message._request_downloads, message);
    }
    for (const call of message.tool_calls || []) {
      if (!call.function) continue;
      let args = call.function.arguments;
      if (typeof args === "string") {
        try { args = JSON.parse(args); } catch { /* Preserve the provider's original arguments. */ }
      }
      addToolCard(call.id, call.function.name, args);
    }
    if (message.role === "tool" && message.tool_call_id) {
      let output;
      try { output = JSON.parse(message.content); } catch { output = null; }
      showToolResult(message.tool_call_id, output && typeof output.ok === "boolean"
        ? output : {ok: true, result: message.content});
    }
  }
  if (current) showTurnChanges(current);
}
