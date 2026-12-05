"use strict";

(() => {
 const dialog = $("sourceControlDialog");
 let request, listRequest, detailRequest, issue, originatingDraft, composerReference;

 function showView(showGit) {
  $("sourceGit").hidden = !showGit;
  $("sourceIssue").hidden = showGit;
  $("sourceGitView").setAttribute("aria-pressed", String(showGit));
  $("sourceIssueView").setAttribute("aria-pressed", String(!showGit));
  if (!showGit) {
   $("sourceIssueReference").focus();
   if (!listRequest) loadIssues();
  }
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
     const item = el("li"), button = el("button", "", "source-issue-row secondary");
     button.type = "button";
     button.append(el("span", "#" + row.number + " " + row.title), el("small", row.state));
     button.onclick = () => readIssue("https://" + repository + "/issues/" + row.number);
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

 function openControl(showGit, reference = "") {
  request = new AbortController();
  originatingDraft = composerDraftKey;
  composerReference = reference;
  issue = null;
  window.issueHandoff?.reset();
  $("sourceDiffMode").value = "working";
  $("sourceIssuePreview").hidden = true;
  $("sourceIssueReference").value = reference;
  $("sourceIssueStatus").textContent = "";
  $("readSourceIssue").disabled = false;
  dialog.showModal();
  showView(showGit);
  loadGit();
  if (reference) readIssue(reference);
 }

 function openIssueLink(reference) {
  if (!/^https:\/\/github\.com\/[a-z\d_-]+\/[a-z\d_.-]+\/issues\/[1-9]\d{0,9}\/?(?:[?#]\S*)?$/i.test(reference)) return false;
  openControl(false, reference);
  return true;
 }

 $("sourceControlButton").onclick = () => openControl(true);
 $("closeSourceControl").onclick = () => dialog.close();
 dialog.addEventListener("close", () => {
  request?.abort();
  listRequest?.abort();
  detailRequest?.abort();
  request = listRequest = detailRequest = null;
  window.issueHandoff?.reset();
 });
 $("sourceGitView").onclick = () => showView(true);
 $("sourceIssueView").onclick = () => showView(false);
 $("refreshSourceGit").onclick = loadGit;
 $("refreshSourceIssues").onclick = loadIssues;
 $("sourceDiffMode").onchange = () => loadDiff();
 $("sourceOpenFolder").onclick = () => {
  dialog.close();
  $("folderActivity").click();
 };
 async function readIssue(reference) {
  detailRequest?.abort();
  const current = detailRequest = new AbortController(), status = $("sourceIssueStatus");
  $("sourceIssueReference").value = reference;
  issue = null;
  window.issueHandoff?.reset();
  $("sourceIssuePreview").hidden = true;
  $("readSourceIssue").disabled = true;
  status.textContent = "Reading issue…";
  try {
   const result = await api("/source-control/issue", {reference}, "POST", current.signal);
   if (detailRequest !== current) return;
   issue = {result, revision: config.workspace_revision};
   renderIssue(result);
   window.issueHandoff?.preview(result, current.signal);
   status.textContent = "";
  } catch (err) {
   if (detailRequest === current) status.textContent = err.message;
  } finally {
   if (detailRequest === current) $("readSourceIssue").disabled = false;
  }
 }

 $("sourceIssueForm").onsubmit = event => {
  event.preventDefault();
  readIssue($("sourceIssueReference").value.trim());
 };
 $("useSourceIssue").onclick = () => {
  if (!issue || originatingDraft !== composerDraftKey || issue.revision !== config.workspace_revision) {
   $("sourceIssueStatus").textContent = "Open source control from the conversation where you want to use this issue.";
   return;
  }
  const input = $("prompt"), result = issue.result;
  const source = ["GitHub issue source", result.url, result.title, result.body,
   ...result.comments.map(comment => (comment.author || "GitHub user") + "\n" + comment.body)].filter(Boolean).join("\n\n");
  const inputText = input.value.trim();
  const draft = [(inputText !== composerReference && inputText) || "Please review this GitHub issue.", source].join("\n\n");
  if (draft.length > 50000) {
   $("sourceIssueStatus").textContent = "This issue and your draft exceed the message limit. Use the issue link or copy the relevant excerpts.";
   return;
  }
  input.value = draft;
  input.dispatchEvent(new Event("input"));
  dialog.close();
  input.focus();
 };
 window.sourceControl = {openIssueLink};
})();
