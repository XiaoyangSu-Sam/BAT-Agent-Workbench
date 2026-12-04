"use strict";

(() => {
 const dialog = $("sourceControlDialog");
 const detail = $("sourceGitDetails");
 const endpoint = "/source-control/workflow";
 const names = {
  stage: "Stage selected paths", unstage: "Unstage selected paths", commit: "Commit selected staged paths",
  branch: "Create and switch branch", switch: "Switch branch", fetch: "Fetch remote", pull: "Fast-forward pull",
  push: "Push feature branch", clone: "Clone repository"
 };
 let context, state, active, pending = false;
 let selected = new Map();

 function button(label, handler, cls = "secondary") {
  const node = el("button", label, cls);
  node.type = "button";
  node.onclick = handler;
  return node;
 }

 function field(label, input) {
  const wrapper = el("label", undefined, "git-field");
  wrapper.append(el("span", label), input);
  return wrapper;
 }

 function input(maxLength) {
  const node = el("input");
  node.type = "text";
  node.maxLength = maxLength;
  node.autocomplete = "off";
  return node;
 }

 const banner = el("p", undefined, "git-workflow-status");
 banner.setAttribute("role", "status");
 const fetching = el("p", undefined, "muted git-fetch-time");
 const openFolder = button("Open repository root", () => openWorkspace(state.root));
 openFolder.hidden = true;
 const openClone = button("Open cloned folder", () => openWorkspace(openClone.dataset.path));
 openClone.hidden = true;

 const clone = el("details", undefined, "git-clone");
 const cloneUrl = input(4096), cloneDirectory = input(4096);
 cloneUrl.placeholder = "https://git.example.test/team/project.git";
 const cloneButton = button("Review clone", () => preview("clone", {url: cloneUrl.value.trim(), directory: cloneDirectory.value.trim()}));
 const cloneFields = el("div", undefined, "git-fields");
 cloneFields.append(field("Git repository address", cloneUrl), field("New folder in this workspace", cloneDirectory), cloneButton);
 clone.append(el("summary", "Clone repository"), cloneFields);
 $("sourceGit").insertBefore(clone, detail);
 $("sourceGit").insertBefore(openFolder, detail);
 $("sourceGit").insertBefore(openClone, detail);

 const reviewPanel = el("section", undefined, "git-review");
 const reviewTitle = el("h4");
 reviewTitle.tabIndex = -1;
 const reviewInfo = el("dl");
 const reviewBody = el("div");
 const reviewActions = el("div", undefined, "source-toolbar");
 const approve = button("", apply, "primary");
 const cancel = button("Cancel review", cancelReview);
 reviewActions.append(approve, cancel);
 reviewPanel.append(reviewTitle, reviewInfo, reviewBody, reviewActions);
 reviewPanel.hidden = true;
 $("sourceGit").insertBefore(banner, detail);
 $("sourceGit").insertBefore(reviewPanel, detail);

 const paths = el("div", undefined, "source-toolbar git-path-actions");
 const stage = button("Review stage", () => preview("stage", {paths: [...selected.keys()]}));
 const unstage = button("Review unstage", () => preview("unstage", {paths: [...selected.keys()]}));
 const commit = button("Review commit", () => preview("commit", {paths: [...selected.keys()], message: message.value}));
 const message = el("textarea");
 message.maxLength = 4000;
 message.rows = 2;
 const commitFields = el("div", undefined, "git-commit-fields");
 commitFields.append(field("Commit message", message), commit);
 paths.append(stage, unstage);
 $("sourceChanges").after(paths, commitFields);

 const branchSelect = el("select"), newBranch = input(120), remoteSelect = el("select");
 const switchBranch = button("Review switch", () => preview("switch", {branch: branchSelect.value}));
 const createBranch = button("Review creation", () => preview("branch", {branch: newBranch.value.trim()}));
 const fetchRemote = button("Review fetch", () => preview("fetch", {remote: remoteSelect.value}));
 const pullRemote = button("Review pull", () => preview("pull"));
 const pushRemote = button("Review push", () => preview("push", {remote: remoteSelect.value}));
 pushRemote.title = "Read the selected remote refs and review the exact commits before pushing";
 pullRemote.title = "Read the upstream ref and review a fast-forward-only update";
 const branchFields = el("div", undefined, "git-fields");
 branchFields.append(field("Local branch", branchSelect), switchBranch, field("New branch", newBranch), createBranch);
 const remoteFields = el("div", undefined, "git-fields");
 remoteFields.append(field("Remote", remoteSelect), fetchRemote, pullRemote, pushRemote);
 const operations = el("div", undefined, "git-operations");
 operations.append(branchFields, remoteFields, fetching);
 detail.querySelector(".source-columns").after(operations);

 function current(ctx) {
  return ctx && context === ctx && dialog.open && ctx.revision === config.workspace_revision && ctx.session === sessionId;
 }

 function updateActions() {
  const blocked = pending || !!active;
  const local = state && state.atRoot && !blocked;
  const hasTip = local && state.head !== "(initial)";
  const namedTip = hasTip && state.branch !== "(detached)";
  const changes = [...selected.values()];
  for (const checkbox of $("sourceChanges").querySelectorAll("input[type=checkbox]")) checkbox.disabled = !local;
  stage.disabled = !local || !changes.length || changes.some(change => ".U".includes(change.working));
  const staged = local && changes.length && changes.every(change => !".U?".includes(change.index));
  unstage.disabled = !staged;
  commitFields.hidden = !staged || state.branch === "(detached)";
  commit.disabled = commitFields.hidden || !message.value.trim();
  switchBranch.disabled = !hasTip || !branchSelect.value || branchSelect.value === state.branch;
  createBranch.disabled = !hasTip || !newBranch.value.trim();
  fetchRemote.disabled = !local || !remoteSelect.value;
  pullRemote.disabled = !namedTip || !state.upstream;
  pushRemote.disabled = !namedTip || !remoteSelect.value;
  cloneButton.disabled = blocked || !cloneUrl.value.trim() || !cloneDirectory.value.trim();
  for (const control of [message, branchSelect, newBranch, remoteSelect, cloneUrl, cloneDirectory, openFolder, openClone]) {
   control.disabled = blocked;
  }
 }

 function report(message, warning = false) {
  banner.textContent = message;
  banner.dataset.warning = String(warning);
 }

 function reportError(err) {
  const finding = err.details?.finding;
  const location = finding ? ` ${finding.type} in ${finding.path}${finding.line ? `, line ${finding.line}` : ""}.` : "";
  report(err.message + location, true);
 }

 function showReceipts(items = []) {
  let list = $("gitConversationReceipts");
  if (!items.length) {
   list?.remove();
   return;
  }
  if (!list) {
   list = el("details", undefined, "tool-card git-conversation-receipts");
   list.id = "gitConversationReceipts";
   $("messages").append(list);
  }
  list.replaceChildren(el("summary", `Git operations (${items.length})`));
  for (const item of items) {
   const receipt = el("div", undefined, "git-conversation-receipt");
   receipt.append(el("strong", names[item.action]), el("p", item.message));
   const revision = item.remote_sha || (item.outcome === "applied" && item.sha);
   if (item.ref || revision) receipt.append(el("code", [item.ref, revision].filter(Boolean).join(" ")));
   list.append(receipt);
  }
 }

 async function refreshReceipts(ctx) {
  if (!ctx.session) return;
  try {
   const session = await api("/sessions/" + ctx.session);
   if (ctx.session === sessionId && ctx.revision === config.workspace_revision) showReceipts(session.git_receipts);
  } catch (err) {
   if (current(ctx)) console.debug("Git chat receipts could not be refreshed.", err.code || "request error");
  }
 }

 window.gitWorkflow = {showReceipts};

 async function refreshFetches(ctx) {
  try {
   const result = await api(endpoint + "/status");
   if (!current(ctx) || !state) return;
   state.fetches = result.fetches || [];
   showFetchTime();
  } catch (err) {
   if (current(ctx)) fetching.textContent = err.message;
  }
 }

 function showFetchTime() {
  const last = state?.fetches?.find(record => record.remote === remoteSelect.value);
  fetching.textContent = last
   ? `Last successful fetch ${new Date(last.fetched_at).toLocaleString()}${last.ref ? ` (${last.ref})` : ""}`
   : (remoteSelect.value ? "No fetch recorded here for this remote." : "");
 }

 function renderStatus(result) {
  const ctx = context;
  if (!current(ctx)) return;
  const root = result.root.replaceAll("\\", "/");
  const workspace = config.workspace.replaceAll("\\", "/");
  const atRoot = /^[a-z]:\/|^\/\//i.test(workspace) ? root.toLowerCase() === workspace.toLowerCase() : root === workspace;
  state = {...result, atRoot};
  openFolder.hidden = state.atRoot;
  selected = new Map();
  for (const [i, row] of [...$("sourceChanges").children].entries()) {
   const change = result.changes[i];
   if (!change) continue;
   const box = el("input");
   box.type = "checkbox";
   box.setAttribute("aria-label", `Select ${change.path}`);
   box.onchange = () => {
    if (box.checked) selected.set(change.path, change);
    else selected.delete(change.path);
    updateActions();
   };
   const title = row.firstChild;
   const label = el("label");
   label.append(box, title);
   row.prepend(label);
   row.classList.add("git-change-row");
  }
  const priorRemote = remoteSelect.value;
  remoteSelect.replaceChildren(...[...new Set(result.remotes.map(remote => remote.name))].map(name => new Option(name)));
  if ([...remoteSelect.options].some(option => option.value === priorRemote)) remoteSelect.value = priorRemote;
  branchSelect.replaceChildren(...result.branches.map(name => new Option(name)));
  branchSelect.value = result.branch;
  showFetchTime();
  updateActions();
  refreshFetches(ctx);
 }

 function renderReview(plan) {
  function row(name, value) {
   if (value !== undefined) reviewInfo.append(el("dt", name), el("dd", value ?? "New ref"));
  }
  reviewTitle.textContent = names[plan.action];
  reviewInfo.replaceChildren();
  reviewBody.replaceChildren();
  row("Repository", plan.root);
  row("Branch", plan.branch);
  if (plan.action !== "push") row("Current commit", plan.head === null ? "Initial commit pending" : plan.head);
  row("Target branch", plan.target_branch);
  row("Target commit", plan.target_sha);
  row("Remote", plan.remote);
  row("Destination", plan.destination);
  row("Ref", plan.ref);
  row("Current remote commit", plan.remote_sha);
  row(plan.action === "push" ? "Commit to push" : "Commit to pull", plan.sha);
  row("Folder", plan.directory);
  row("Credential scan", plan.credential_scan === "clear" ? "No matching credentials found" : undefined);
  if (plan.paths) {
   const files = el("ul", undefined, "source-rows");
   files.append(...plan.paths.map(path => el("li", path)));
   reviewBody.append(el("h4", "Selected paths"), files);
  }
  if (plan.message) reviewBody.append(el("h4", "Commit message"), el("pre", plan.message));
  if (plan.diff) {
   const diff = el("pre", plan.diff);
   diff.tabIndex = 0;
   diff.setAttribute("aria-label", "Selected staged diff");
   reviewBody.append(el("h4", "Selected staged diff"), diff);
  }
  if (plan.commits) {
   const commits = el("ul", undefined, "source-rows");
   for (const entry of plan.commits) {
    const item = el("li");
    item.append(el("code", entry.sha), el("small", entry.subject));
    commits.append(item);
   }
   reviewBody.append(el("h4", "Outgoing commits"), commits.children.length ? commits : el("p", "The remote already advertises these commits."));
  }
  approve.textContent = names[plan.action];
  reviewPanel.hidden = false;
  reviewTitle.focus();
 }

 async function preview(action, args = {}) {
  const ctx = context;
  if (pending || active || !current(ctx)) return;
  pending = true;
  updateActions();
  report(action === "push" || action === "pull" ? "Reading remote refs for review…" : "Preparing Git review…");
  try {
   const plan = await api(endpoint + "/preview", {action, ...args, session_id: ctx.session});
   if (!current(ctx)) return;
   active = plan;
   report("");
   renderReview(plan);
  } catch (err) {
   refreshReceipts(ctx);
   if (current(ctx)) reportError(err);
  } finally {
   if (current(ctx)) {
    pending = false;
    updateActions();
   }
  }
 }

 async function decide(path, plan, ctx) {
  return api(endpoint + path, {ticket: plan.ticket, confirmed: true, session_id: ctx.session});
 }

 async function apply() {
  const plan = active, ctx = context;
  if (!plan || pending || !current(ctx)) return;
  pending = approve.disabled = cancel.disabled = true;
  report("Running reviewed Git operation…");
  try {
   const result = await decide("/apply", plan, ctx);
   if (!current(ctx)) return;
   const sha = result.remote_sha || (result.outcome === "applied" && result.sha);
   report(result.message + (sha ? ` ${sha}` : ""), result.outcome !== "applied");
   if (result.outcome === "applied" && result.directory) {
    openClone.dataset.path = result.directory;
    openClone.hidden = false;
    clone.open = false;
   }
   if (plan.action === "commit" && result.outcome === "applied") message.value = "";
  } catch (err) {
   if (current(ctx)) reportError(err);
  } finally {
   refreshReceipts(ctx);
   if (current(ctx)) {
    active = null;
    pending = approve.disabled = cancel.disabled = false;
    reviewPanel.hidden = true;
    updateActions();
    $("refreshSourceGit").click();
   }
  }
 }

 async function cancelReview() {
  const plan = active, ctx = context;
  if (!plan || pending || !current(ctx)) return;
  active = null;
  reviewPanel.hidden = true;
  updateActions();
  try {
   const result = await decide("/cancel", plan, ctx);
   if (current(ctx)) report(result.message);
  } catch (err) {
   if (current(ctx)) reportError(err);
  } finally {
   refreshReceipts(ctx);
  }
 }

 async function openWorkspace(path) {
  try {
   const result = await api("/workspace/open", {path});
   localStorage.setItem("bat.workspace.selection", result.workspace_revision);
   await adoptWorkspace(result);
  } catch (err) {
   reportError(err);
  }
 }

 dialog.addEventListener("source-control-status", event => renderStatus(event.detail));
 $("sourceControlButton").addEventListener("click", () => {
  context = {session: sessionId, revision: config.workspace_revision};
  state = active = null;
  pending = approve.disabled = cancel.disabled = false;
  selected.clear();
  clone.open = false;
  reviewPanel.hidden = openFolder.hidden = openClone.hidden = true;
  report("");
  updateActions();
 });
 dialog.addEventListener("close", () => {
  const ctx = context;
  if (active && !pending) decide("/cancel", active, ctx).then(() => refreshReceipts(ctx)).catch(() => {});
  context = null;
 });
 for (const control of [message, branchSelect, newBranch, cloneUrl, cloneDirectory]) control.oninput = updateActions;
 remoteSelect.onchange = () => {
  showFetchTime();
  updateActions();
 };
})();
