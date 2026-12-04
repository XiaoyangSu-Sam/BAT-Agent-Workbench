"use strict";

const requestWorkbench = (() => {
  const supported = /\.(docx|pdf|csv|xlsx|md|txt)$/i;
  let previewPath = "", nextStart = null, previewGeneration = 0, openGeneration = 0;
  let panelWorkspace = "";
  const checklistDownload = /^\/api\/(?:request-checklists|request-trials\/[a-f0-9]{32}\/checklists)\/([a-f0-9]{32})\/download$/;
  const browserReport = /^\/api\/runs\/([a-f0-9]{32})\/browser-report$/;
  const feedbackDraft = /^\/api\/runs\/([a-f0-9]{32})\/feedback-draft$/;
  const requestAudit = /^\/api\/runs\/([a-f0-9]{32})\/request-audit-report$/;
  function scopedPath(route, params = {}) {
    return route + "?" + new URLSearchParams({...params, workspace: panelWorkspace});
  }
  function status(message) { $("requestStatus").textContent = message; }
  function onClick(button, action) {
    button.onclick = async () => {
      button.disabled = true;
      try { await action(); } catch (err) { status(err.message); } finally { button.disabled = false; }
    };
  }
  function button(label, action) {
    const node = el("button", label, "secondary");
    node.type = "button";
    onClick(node, action);
    return node;
  }
  function row(name) {
    const item = el("li");
    item.append(el("span", name, "request-item-name"));
    return item;
  }
  async function refresh() {
    const generation = ++openGeneration;
    const [catalog, saved] = await Promise.all([api(scopedPath("/knowledge/documents")), api(scopedPath("/request-checklists"))]);
    if (generation !== openGeneration || !$("requestDialog").open) return;
    const sources = $("requestSources"), list = $("requestList");
    sources.replaceChildren(); list.replaceChildren();
    for (const doc of catalog.documents) {
      const item = row(doc.path + " · " + doc.status);
      if (doc.warnings?.length) item.firstChild.append(el("small", doc.warnings.join(" ")));
      item.append(button("Read", () => preview(doc.path)));
      if (doc.status !== "current") item.append(button("Refresh", () => learn(doc.path)));
      if (doc.status !== "retired") item.append(button("Retire", () => retire(doc)));
      sources.append(item);
    }
    if (!catalog.documents.length) sources.append(row("No documents learned in this workspace."));
    for (const entry of saved.checklists) {
      const state = entry.audit_status || "unaudited";
      const item = row(entry.title + " · " + state.replaceAll("_", " "));
      item.append(button("Audit", () => startChat("request-auditor", "/audit-request " + entry.id)),
        button("Download", () => download(entry.download_url, panelWorkspace)));
      list.append(item);
    }
    if (!saved.checklists.length) list.append(row("No saved requests in this workspace."));
  }
  async function preview(path, start = 1) {
    if (!path) { status("Choose a workspace file first."); return; }
    const generation = ++previewGeneration;
    previewPath = path; nextStart = null;
    $("requestSourcePath").value = path;
    $("requestMore").hidden = true;
    $("requestPreviewPanel").hidden = true;
    status("Reading document…");
    const result = await api(scopedPath("/knowledge/preview", {path, start, limit: 15}));
    if (generation !== previewGeneration || !$("requestDialog").open) return;
    $("requestPreviewTitle").textContent = result.path;
    const host = $("requestPreviewText"); host.replaceChildren();
    for (const item of result.items) host.append(el("strong", item.location), el("p", item.text));
    if (!result.items.length) host.append(el("p", "No readable text at this location."));
    nextStart = result.next_start;
    $("requestMore").hidden = !nextStart;
    $("requestPreviewPanel").hidden = false;
    host.scrollTop = 0;
    status((result.warnings || []).join(" "));
  }
  async function learn(path) {
    if (!path) { status("Choose a workspace file first."); return; }
    status("Learning document…");
    const doc = await api(scopedPath("/knowledge/documents"), {path});
    await refresh(); status(["Learned " + path, ...(doc.warnings || [])].join(" "));
  }
  async function retire(doc) {
    await api(scopedPath("/knowledge/documents/retire"), {path: doc.path, expected_sha256: doc.sha256});
    await refresh(); status("Retired " + doc.path);
  }
  async function download(route, workspace) {
    const checklist = checklistDownload.exec(route), report = browserReport.exec(route), feedback = feedbackDraft.exec(route);
    const audit = requestAudit.exec(route);
    if (!checklist && !report && !feedback && !audit) throw new Error("Invalid artifact download.");
    const response = await fetch(route + "?" + new URLSearchParams({workspace}),
      {headers: {"X-Harness-Token": token}});
    if (!response.ok) throw new Error((await response.json()).error?.message || "Download failed.");
    const url = URL.createObjectURL(await response.blob());
    const link = el("a");
    link.href = url;
    if (checklist) link.download = "request-" + checklist[1] + ".html";
    if (report) link.download = "browser-test-" + report[1] + ".html";
    if (feedback) link.download = "product-feedback-" + feedback[1] + ".md";
    if (audit) link.download = "request-audit-" + audit[1] + ".html";
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  async function startChat(role, prompt, reuseCurrent = false) {
    if (submitting || busy) { status("Wait for the current task to finish or stop it before opening a new chat."); return; }
    const pending = sessionId && !reuseCurrent ? sessionStorage.getItem(draftKey(null)) : $("prompt").value;
    if (pending?.trim() && !window.confirm("Replace the unsent draft with a request checklist prompt?")) return;
    $("requestDialog").close();
    if (!reuseCurrent) await loadSession(null, role);
    $("prompt").value = prompt;
    $("prompt").focus();
  }
  async function open(path) {
    const dialog = $("requestDialog");
    panelWorkspace = config.workspace;
    $("requestSources").replaceChildren(); $("requestList").replaceChildren();
    status("");
    ++previewGeneration; nextStart = null; previewPath = "";
    $("requestSourcePath").value = path || "";
    $("requestPreviewPanel").hidden = true;
    $("requestFileOptions").replaceChildren();
    if (!dialog.open) dialog.showModal();
    const workspace = panelWorkspace;
    const [tree] = await Promise.all([api("/workspace/tree"), refresh()]);
    if (!dialog.open || workspace !== panelWorkspace) return;
    $("requestFileOptions").replaceChildren(...tree.files.filter(name => supported.test(name)).map(name => {
      const option = el("option"); option.value = name; return option;
    }));
    if (path) await preview(path);
  }
  document.addEventListener("DOMContentLoaded", () => {
    $("requestClose").onclick = () => $("requestDialog").close();
    onClick($("requestPreview"), () => preview($("requestSourcePath").value.trim()));
    onClick($("requestMore"), () => preview(previewPath, nextStart));
    onClick($("requestDraft"), () => {
      const agent = agentWorkbench.current();
      if (agent?.builtin === false) {
        if (!agent.tools.includes("save_request_checklist")) {
          status("This agent cannot save drafts. Choose a drafting agent.");
          return;
        }
        return startChat(agent.id, "/draft-request ", true);
      }
      return startChat("request-writer", "/draft-request ");
    });
    $("requestSourceForm").onsubmit = async evt => {
      evt.preventDefault();
      const submit = evt.currentTarget.querySelector("button[type=submit]");
      submit.disabled = true;
      try { await learn($("requestSourcePath").value.trim()); } catch (err) { status(err.message); } finally { submit.disabled = false; }
    };
  });
  function bindDownloads(body, routes, workspace) {
    const labels = Array.from(body.querySelectorAll("a")).filter(a =>
      ["Download checklist", "Download test report", "Download audit report"].includes(a.textContent));
    routes.forEach((route, index) => {
      if (!labels[index] || !(checklistDownload.test(route) || browserReport.test(route) || requestAudit.test(route))) return;
      const link = labels[index];
      link.href = route;
      link.onclick = event => {
        event.preventDefault();
        download(route, workspace).catch(err => error(err.message));
      };
    });
  }
  function addAuditActions(card, record, originSession, workspace) {
    if (!originSession || !record.download_url?.startsWith("/api/request-checklists/")) return;
    const route = "/request-checklists/" + encodeURIComponent(record.id) + "/audit-handoffs";
    const start = el("button", "Audit revision " + record.revision, "secondary");
    start.type = "button";
    onClick(start, async () => {
      try {
        if (busy || submitting) throw new Error("Wait for the current task to finish before starting an audit.");
        const job = await api(route + "?" + new URLSearchParams({workspace}), {
          revision: record.revision, origin_session_id: originSession, model_id: $("model").value || null
        });
        if (sessionId === originSession) await loadSession(job.session_id);
      } catch (err) { error(err.message); }
    });
    const history = el("details"), results = el("ul");
    history.append(el("summary", "Independent audit results"), results);
    history.ontoggle = async () => {
      if (!history.open) return;
      try {
        const params = new URLSearchParams({origin_session_id: originSession, revision: record.revision});
        const {audits} = await api(route + "?" + params);
        results.replaceChildren();
        if (!audits.length) results.append(row("No independent audits for this revision."));
        for (const audit of audits) {
          const item = row(audit.status.replaceAll("_", " "));
          const open = el("button", "Open auditor chat", "secondary");
          open.type = "button";
          open.onclick = () => loadSession(audit.session_id).catch(err => error(err.message));
          item.append(open);
          if (audit.download_url) {
            const save = el("button", "Download audit report", "secondary");
            save.type = "button";
            save.onclick = () => download(audit.download_url, workspace).catch(err => error(err.message));
            item.append(save);
          }
          results.append(item);
        }
      } catch (err) { error(err.message); }
    };
    card.append(start, history);
  }
  return {open, download, bindDownloads, addAuditActions, openSource: path => open(path).catch(err => status(err.message))};
})();
