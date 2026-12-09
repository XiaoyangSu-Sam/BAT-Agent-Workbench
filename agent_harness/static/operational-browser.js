"use strict";

window.operationalBrowser = (() => {
 const verbs = ["open", "observe", "act", "wait", "download"];
 const browserTools = new Set(verbs.map(verb => "browser_use_" + verb));
 const legacyNames = new Map(verbs.map(verb => ["computer_" + verb, "browser_use_" + verb]));
 function publicToolName(name) { return legacyNames.get(name) || name; }
 const approvals = new Map();
 let controls = [], lastTool, revision = 0, changing = false;

 function button(label, action, className = "secondary") {
  const element = el("button", label, className);
  element.type = "button";
  element.onclick = action;
  return element;
 }

 function targets(detail, tool) {
  return [detail, tool].filter(Boolean);
 }

 function runtimeApprovalText(data) {
  const args = data.arguments;
  if (publicToolName(data.name) !== "browser_use_open" || !args?.browser_python) return "";
  const action = args.install_dependency ? "Install " + args.install_dependency + " in " : "Run the browser with ";
  return action + args.browser_python + " and open " + (args.url || args.app) + ".";
 }

 function approval(data, detail, tool) {
  const forms = [];
  async function choose(approved) {
   if (approvalId !== data.approval_id || !approvals.has(data.approval_id)) return;
   const buttons = forms.flatMap(form => [...form.querySelectorAll("button")]);
   for (const item of buttons) item.disabled = true;
   await decide(approved);
   if (!$("approval").classList.contains("hidden")) {
    for (const item of buttons) item.disabled = false;
   }
  }
  for (const host of targets(detail, tool)) {
   const form = el("div", undefined, "computer-use-card");
   const actions = el("div", undefined, "computer-use-actions");
   actions.append(button("Decline", () => choose(false)), button("Approve once", () => choose(true), "primary"));
   form.append(el("p", "Approval required"));
   const runtimeText = runtimeApprovalText(data);
   if (runtimeText) form.append(el("p", runtimeText));
   if (host === tool && data.operation_preview) form.append(el("pre", JSON.stringify(data.operation_preview, null, 2)));
   form.append(actions);
   host.append(form);
   forms.push(form);
  }
  const args = data.arguments || {};
  const ticketOpen = publicToolName(data.name) === "browser_use_open" && Object.keys(args).length === 1 &&
    /\/(?:browse|issues)\/[A-Z][A-Z0-9_]*-[1-9][0-9]*(?:[/?#]|$)/i.test(args.url || "");
  approvals.set(data.approval_id, {forms, ticketOpen});
 }

 function acceptsTypedApproval(content) {
  return approvals.get(approvalId)?.ticketOpen && !($("approval").classList.contains("hidden")) &&
    /^(?:yes|ok(?:ay)?|sure|go ahead|可以|好的?|(?:yes|ok(?:ay)?|sure)[,\s]+(?:please\s+)?use browser use|(?:please\s+)?use browser use)[.!。！]*$/i.test(content);
 }

 function path(id) {
  return "/sessions/" + encodeURIComponent(id) + "/browser-use";
 }

 function clearControls() {
  for (const {card} of controls) card.remove();
  controls = [];
 }

 function clearApprovals() {
  for (const {forms} of approvals.values()) for (const panel of forms) panel.remove();
  approvals.clear();
 }

 function display(state, restoreFocus = false) {
  for (const {card, message, address, resume, takeover, stop} of controls) {
   const focused = restoreFocus && card.contains(document.activeElement);
   address.textContent = state.url || "";
   address.hidden = !state.url;
   resume.hidden = state.state !== "manual";
   takeover.hidden = state.state !== "agent";
   stop.hidden = state.state === "closed";
   stop.textContent = state.work_edge ? "Release Edge window" : "Stop browser";
   message.textContent = (state.sign_in_ready ? "Edge is back on the approved site. Return to Agent to verify the requested page." : state.reason) || {
    opening: "Opening the approved page in Edge…",
    manual: "Complete the manual step in Edge, then return control here.",
    agent: state.read_only ? "Agent can read this page." : "Agent has control of the approved page.",
    closed: "Browser closed."
   }[state.state] || "";
   if (focused) (state.state === "manual" ? resume : state.state === "agent" ? takeover : message).focus();
  }
 }

 async function change(action, request, feedback) {
  if (changing || !sessionId) return;
  const id = sessionId, current = ++revision;
  const pending = request || questionCards.current();
  changing = true;
  for (const {resume, takeover, stop} of controls) resume.disabled = takeover.disabled = stop.disabled = true;
  try {
   const answer = action === "resume" && pending?.browser_read?.action === "sign_in";
   const state = await api(path(id) + "/" + action, answer ? {run_id: pending.run_id} : {});
   if (id !== sessionId || current !== revision) return;
   if (state.run_id || (action === "stop" && pending?.browser_read)) {
    await loadSession(id, undefined, false, false, true);
    return;
   }
   for (const {resume, takeover, stop} of controls) resume.disabled = takeover.disabled = stop.disabled = false;
   display(state, true);
  } catch (error) {
   if (id !== sessionId || current !== revision) return;
   if (feedback) feedback.textContent = error.message;
   for (const {message, resume, takeover, stop} of controls) {
    message.textContent = error.message;
    resume.disabled = takeover.disabled = stop.disabled = false;
   }
  } finally {
   if (current === revision) changing = false;
  }
 }

 function questionActions(request) {
  const id = sessionId, track = request.browser_read;
  const current = () => sessionId === id && questionCards.current()?.run_id === request.run_id;
  const group = el("div", undefined, "computer-use-card");
  const actions = el("div", undefined, "computer-use-actions");
  const feedback = el("p");
  feedback.setAttribute("role", "status");
  const status = el("p");
  status.dataset.browserQuestionStatus = "";
  status.setAttribute("role", "status");
  const open = track.action === "open"
   ? button("Open in Edge", () => sendQuestionAnswer(request, "Use Browser Use"), "primary")
   : button("Return to Agent", () => change("resume", request, feedback), "primary");
  const stop = button("Stop task", async () => {
   if (!current()) return;
   stop.disabled = true;
   try {
    await api("/runs/" + encodeURIComponent(request.run_id) + "/cancel", {});
    if (current()) await loadSession(id, undefined, false, false, true);
   } catch (error) {
    if (current()) feedback.textContent = error.message;
   } finally {
    stop.disabled = false;
   }
  });
  const target = el("a", track.url, "computer-use-address");
  target.href = track.url;
  target.target = "_blank";
  target.rel = "noreferrer";
  actions.append(open, stop);
  group.append(target, actions, status, feedback);
  return group;
 }

 async function refresh({hideClosed = false, tool} = {}) {
  if (!sessionId || !controls.length || changing) return;
  const id = sessionId, current = revision;
  try {
   const live = await api(path(id));
   if (id !== sessionId || current !== revision) return;
   if (hideClosed && live.state === "closed") clearControls();
   else {
    display(live);
    if (hideClosed && live.state === "manual" && tool) tool.open = true;
   }
  } catch {
   // The event still describes what happened during the run.
  }
 }

 function attachSession(state, detail, tool, initial) {
  clearControls();
  changing = false;
  const current = ++revision;
  if (state.state === "closed") return;
  for (const host of targets(detail, tool)) {
   const card = el("div", undefined, "computer-use-card");
   const address = el("p", undefined, "computer-use-address");
   const message = el("p");
   message.setAttribute("role", "status");
   message.tabIndex = -1;
   const resume = button("Return to Agent", () => change("resume"), "primary");
   const takeover = button("Take control", () => change("takeover"));
   const stop = button("Stop browser", () => change("stop"));
   const actions = el("div", undefined, "computer-use-actions");
   actions.append(resume, takeover, stop);
   card.append(address, message, actions);
   host.append(card);
   if (!initial && state.state === "manual") host.open = true;
   controls.push({card, address, message, resume, takeover, stop});
  }
  display(state);
  if (initial) queueMicrotask(() => {
   if (current === revision) refresh({hideClosed: true, tool});
  });
 }

 function render(event, detail, tool, initial) {
  const data = event.data;
  const name = publicToolName(data.name);
  if (browserTools.has(name) && tool) lastTool = tool;
  if (event.type === "approval_required" && browserTools.has(name)) approval(data, detail, tool);
  if (event.type === "approval_resolved") {
   for (const panel of approvals.get(data.approval_id)?.forms || []) panel.remove();
   approvals.delete(data.approval_id);
  }
  if (event.type === "tool_result" && name === "browser_use_open") {
   if (data.ok) attachSession(data.result, detail, tool, initial);
   else if (!initial && tool) tool.open = true;
  } else if (event.type === "computer_state") {
   attachSession(data, detail, tool || lastTool, initial);
  } else if (["completed", "cancelled", "error"].includes(event.type)) {
   clearApprovals();
   if (!initial) refresh();
  }
 }

 function reset() {
  revision++;
  clearApprovals();
  clearControls();
  lastTool = undefined;
  changing = false;
 }

 window.addEventListener("focus", () => refresh());
 return {render, reset, runtimeApprovalText, publicToolName, questionActions, acceptsTypedApproval};
})();
