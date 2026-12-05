"use strict";

(() => {
 const dialog = $("sourceControlDialog");
 const views = [$("sourceGitView"), $("sourceIssueView")];
 let request, listRequest, detailRequest, latestIssue, listPosition, gitRequested;

 function showView(tab) {
  const showGit = tab === views[0];
  if (tab.getAttribute("aria-selected") !== "true") dialog.scrollTop = 0;
  $("sourceGit").hidden = !showGit;
  $("sourceIssue").hidden = showGit;
  for (const view of views) {
   view.setAttribute("aria-selected", String(view === tab));
   view.tabIndex = view === tab ? 0 : -1;
  }
  tab.focus({preventScroll: true});
  if (showGit && !gitRequested) loadGit();
  if (!showGit && !listRequest) loadIssues();
 }

 function rows(id, values, empty) {
  $(id).replaceChildren(...(values.length ? values : [el("li", empty, "muted")]));
 }

 function renderGit(status) {
  $("sourceBranch").textContent = status.branch === "(detached)" ? "Detached HEAD" : (status.branch || "");
  $("sourceRepository").textContent = status.root;
  $("sourceUpstream").textContent = status.upstream
   ? [status.upstream, status.ahead + " ahead", status.behind + " behind", "local tracking ref"].join(" · ")
   : "No upstream is set.";
  const labels = {M:"modified", A:"added", D:"deleted", R:"renamed", C:"copied", U:"conflicted", T:"type changed"};
  rows("sourceChanges", status.changes.map(change => {
   const path = change.original_path ? change.original_path + " → " + change.path : change.path;
   const item = el("li", path);
   const stages = change.index === "?" ? ["Untracked"] : [
    labels[change.index] && "Staged " + labels[change.index],
    labels[change.working] && "Working tree " + labels[change.working]
   ].filter(Boolean);
   if (stages.length) item.append(el("small", stages.join(" · ")));
   return item;
  }), "No local changes in this folder.");
  rows("sourceHistory", status.history.map(commit => {
   const item = el("li");
   item.append(el("code", commit.id), " " + commit.subject);
   return item;
  }), "No commits.");
  rows("sourceBranches", status.branches.map(branch => el("li", branch)), "No local branches.");
  rows("sourceRemotes", status.remotes.map(remote => el("li", [remote.name, remote.mode, remote.url].join(" · "))), "No remotes.");
  $("sourceGitDetails").hidden = false;
  $("sourceGitStatus").textContent = status.truncated ? "Showing part of a large status result." : "";
  dialog.dispatchEvent(new CustomEvent("source-control-status", {detail: status}));
 }

 async function loadDiff(current = request) {
  const mode = $("sourceDiffMode"), output = $("sourceDiff");
  mode.disabled = true;
  output.textContent = "Reading diff…";
  try {
   const result = await api("/source-control/diff?staged=" + (mode.value === "staged"), undefined, "GET", current.signal);
   if (request === current) output.textContent =
    (result.diff || "No text diff.") + (result.truncated ? "\n\nShowing part of a large diff." : "");
  } catch (err) {
   if (request === current) output.textContent = err.message;
  } finally {
   if (request === current) mode.disabled = false;
  }
 }

 async function loadGit() {
  gitRequested = true;
  const current = request, status = $("sourceGitStatus");
  $("refreshSourceGit").disabled = true;
  $("sourceOpenFolder").hidden = true;
  $("sourceGitDetails").hidden = true;
  $("sourceBranch").textContent = "";
  status.textContent = "Reading Git status…";
  try {
   const result = await api("/source-control/status", undefined, "GET", current.signal);
   if (request !== current) return;
   renderGit(result);
   await loadDiff(current);
  } catch (err) {
   if (request !== current) return;
   status.textContent = err.message;
   $("sourceOpenFolder").hidden = err.code !== "git_read_failed";
  } finally {
   if (request === current) $("refreshSourceGit").disabled = false;
  }
 }

 async function loadIssues() {
  listRequest?.abort();
  const current = listRequest = new AbortController();
  const refresh = $("refreshSourceIssues"), list = $("sourceIssueRows"), status = $("sourceIssueListStatus");
  const heading = $("sourceIssuesRepository"), numbers = new Set();
  let page = 1, repository;
  refresh.disabled = true;
  list.replaceChildren();
  list.hidden = true;
  heading.textContent = "Workspace issues";
  status.textContent = "Loading issues…";
  try {
   do {
    const result = await api("/source-control/issues?page=" + page, undefined, "GET", current.signal);
    if (listRequest !== current) return;
    if (repository && repository !== result.repository) throw new Error("The workspace origin changed. Refresh the issue list.");
    repository = result.repository;
    heading.textContent = repository;
    for (const row of result.issues) {
     if (numbers.has(row.number)) continue;
     numbers.add(row.number);
     const item = el("li"), button = el("button", "", "source-issue-row");
     button.type = "button";
     button.append(el("span", "#" + row.number + " " + row.title), el("small", row.state));
     button.onclick = () => readIssue("https://" + repository + "/issues/" + row.number, button, row.number);
     item.append(button);
     list.append(item);
    }
    list.hidden = !numbers.size;
    page = result.next_page;
    status.textContent = page ? "Loading issues… " + numbers.size + " loaded" :
     numbers.size ? numbers.size + (numbers.size === 1 ? " issue" : " issues") : "This repository has no issues.";
   } while (page);
  } catch (err) {
   if (listRequest === current) status.textContent = (numbers.size ? numbers.size + " issues loaded. " : "") + err.message;
  } finally {
   if (listRequest === current) refresh.disabled = false;
  }
 }

 function renderIssue(result) {
  const shown = result.comments.length;
  $("sourceIssueTitle").textContent = result.title;
  $("sourceIssueInfo").textContent = [result.repository + " #" + result.number, result.state,
   "Updated " + new Date(result.updated_at).toLocaleString()].join(" · ");
  $("sourceIssueBody").textContent = result.body || "This issue has no description.";
  $("sourceIssueComments").open = false;
  $("sourceIssueComments").hidden = !shown;
  $("sourceIssueCommentCount").textContent = shown < result.comment_count
   ? "Comments · showing " + shown + " of " + result.comment_count : "Comments · " + shown;
  $("sourceIssueCommentList").replaceChildren(...result.comments.map(comment => {
   const item = el("div");
   item.append(el("strong", comment.author || "GitHub user"), el("pre", comment.body));
   return item;
  }));
  $("sourceIssueLink").href = result.url;
  $("sourceIssuePreview").hidden = false;
 }

 function openControl() {
  request = new AbortController();
  gitRequested = false;
  listPosition = null;
  window.issueHandoff?.reset();
  $("sourceDiffMode").value = "working";
  $("sourceIssueDetail").hidden = true;
  $("sourceIssueList").hidden = false;
  $("sourceIssueReference").value = "";
  $("sourceIssueReferenceHint").textContent = "";
  dialog.showModal();
  dialog.scrollTop = 0;
  showView(views[0]);
 }

 $("sourceControlButton").onclick = openControl;
 $("closeSourceControl").onclick = () => dialog.close();
 dialog.addEventListener("close", () => {
  request?.abort();
  listRequest?.abort();
  detailRequest?.abort();
  request = listRequest = detailRequest = null;
  window.issueHandoff?.reset();
 });
 for (const tab of views) tab.onclick = () => showView(tab);
 $("sourceControlTabs").onkeydown = event => {
  if (!views.includes(event.target)) return;
  let tab;
  if (event.key === "Home") tab = views[0];
  if (event.key === "End") tab = views[1];
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") tab = views[1 - views.indexOf(event.target)];
  if (!tab) return;
  event.preventDefault();
  showView(tab);
 };
 $("refreshSourceGit").onclick = loadGit;
 $("refreshSourceIssues").onclick = loadIssues;
 $("sourceDiffMode").onchange = () => loadDiff();
 $("sourceOpenFolder").onclick = () => {
  dialog.close();
  $("folderActivity").click();
 };
 async function readIssue(reference, opener, number) {
  detailRequest?.abort();
  const current = detailRequest = new AbortController(), status = $("sourceIssueStatus");
  const workspace = config.workspace, revision = config.workspace_revision;
  const isCurrent = () => detailRequest === current && dialog.open &&
   config.workspace === workspace && config.workspace_revision === revision;
  const back = $("backSourceIssue");
  listPosition = {opener, rows: $("sourceIssueRows").scrollTop, dialog: dialog.scrollTop};
  latestIssue = null;
  window.issueHandoff?.reset();
  $("sourceIssuePreview").hidden = true;
  $("sourceIssueList").hidden = true;
  $("sourceIssueDetail").hidden = false;
  dialog.scrollTop = 0;
  back.focus({preventScroll: true});
  status.textContent = "GitHub Issues · Reading" + (number ? " #" + number : "") + "…";
  try {
   const result = await api("/source-control/issue", {reference}, "POST", current.signal);
   if (!isCurrent()) return;
   renderIssue(result);
   latestIssue = {url: result.url, workspace, revision};
   window.issueHandoff?.preview(result, current.signal);
   status.textContent = "GitHub Issues · Loaded #" + result.number;
   if (document.activeElement === back) $("sourceIssueTitle").focus({preventScroll: true});
  } catch (err) {
   if (isCurrent()) status.textContent = err.message;
  }
 }

 $("backSourceIssue").onclick = () => {
  detailRequest?.abort();
  detailRequest = null;
  window.issueHandoff?.reset();
  $("sourceIssueDetail").hidden = true;
  $("sourceIssueList").hidden = false;
  const {opener, rows, dialog: scroll} = listPosition;
  listPosition = null;
  (opener.isConnected ? opener : $("sourceIssueReference")).focus({preventScroll: true});
  $("sourceIssueRows").scrollTop = rows;
  dialog.scrollTop = scroll;
 };
 const referenceInput = $("sourceIssueReference");
 const enteredNumber = () => referenceInput.value.trim().match(/^#?([1-9]\d{0,9})$/)?.[1];
 referenceInput.oninput = () => {
  const number = enteredNumber();
  $("sourceIssueReferenceHint").textContent = number ? "GitHub Issues · Reference #" + number : "";
 };
 $("sourceIssueForm").onsubmit = event => {
  event.preventDefault();
  readIssue(referenceInput.value.trim(), referenceInput, enteredNumber());
 };
 window.sourceControl = {
  issueReference() {
   if (latestIssue?.revision !== config?.workspace_revision || latestIssue?.workspace !== config?.workspace) latestIssue = null;
   return latestIssue?.url ?? null;
  },
 };
})();
