"use strict";

function workbenchButton(label, action, primary = false, enabled = () => true) {
  const button = el("button", label, primary ? "primary" : "secondary");
  button.type = "button";
  button.onclick = async () => {
    const hadFocus = document.activeElement === button;
    button.disabled = true;
    try { await action(); }
    catch (err) {
      const status = button.closest("dialog")?.querySelector("[role=status]");
      if (status) status.textContent = err.message;
      else error(err.message);
    } finally {
      button.disabled = !enabled();
      if (hadFocus && !button.disabled && document.activeElement === document.body && button.getClientRects().length) {
        button.focus({preventScroll: true});
      }
    }
  };
  return button;
}

function labeledControl(label, control) {
  const wrapper = el("label", label, "agent-field");
  control.setAttribute("aria-label", label);
  wrapper.append(control);
  return wrapper;
}

function dialogHeader(dialog, title, id) {
  const heading = el("h2", title);
  heading.id = id;
  const header = el("div", undefined, "dialog-head");
  const close = workbenchButton("Close", () => dialog.close());
  header.append(heading, close);
  return header;
}

function selectOptions(rows, selected) {
  const control = el("select");
  for (const [value, label] of rows) {
    const option = el("option", label);
    option.value = value;
    control.append(option);
  }
  if (selected !== undefined) control.value = selected;
  return control;
}

const agentWorkbench = (() => {
  let catalog = [], catalogWarnings = [], catalogRevision, freeModel = "", latestRefresh;
  let commandPending = false;
  const formats = [["claude", "Claude Code"], ["codex", "Codex"], ["copilot", "VS Code Copilot"]];
  const formatNames = {claude: "Claude Code Markdown", codex: "Codex TOML", copilot: "GitHub Copilot Markdown",
    yaml: "Agent YAML", prompt: "Built-in Markdown prompt"};

  function pickerLocked(session = openedSession || sessionRecords.find(s => s.id === sessionId)) {
    return busy || commandPending || catalogRevision !== config?.workspace_revision || Boolean(sessionId && !session);
  }

  function showRole(session) {
    const picker = $("rolePicker");
    const id = session?.profile_id || session?.role_id || picker.value || "general";
    const profile = all().find(agent => agent.id === id);
    picker.value = id;
    const fallback = id === "general" ? "General" : id;
    const ready = catalogRevision === config.workspace_revision;
    $("agentName").textContent = profile?.name || (session && ready ? fallback + " (unavailable)" : fallback);
    picker.dataset.ready = String(ready);
    const seat = session?.team_id ? "Team seat: " + session.role_id + ". " : "";
    picker.title = sessionId ? seat + "Choose another agent to open a new conversation." : "Choose an agent with /agent";
    picker.disabled = pickerLocked(session);
    setRunStatus($("runStatus").dataset.state);
    const model = $("model");
    const binding = profile?.model_id || "";
    if (binding && !model.dataset.bound) freeModel = model.value;
    const freeChoice = [freeModel, localStorage.getItem("bat.model"), config.default_model]
      .find(value => config.models.some(m => m.id === value && m.ready));
    const desired = binding || (model.dataset.bound ? freeChoice || "" : model.value);
    const changed = model.value !== desired;
    if (binding) model.dataset.bound = binding; else delete model.dataset.bound;
    model.disabled = busy || Boolean(binding);
    model.title = binding ? "Model connection selected by " + id + ": " + binding : "";
    if (changed) {
      model.value = desired; contextUsage = {}; renderContext(); showProvider(); checkSelectedModel();
    }
    $("modelNotice").classList.toggle("hidden", Boolean(model.value));
  }

  function roleOptions(picker, selected, keepUnavailable) {
    const rows = catalog.map(agent => [agent.id, agent.name]);
    if (selected && keepUnavailable && !catalog.some(agent => agent.id === selected)) {
      rows.push([selected, selected + " (unavailable)"]);
    }
    picker.replaceChildren(...selectOptions(rows).options);
    picker.value = rows.some(([id]) => id === selected) ? selected : "general";
  }

  function refresh() {
    const workspace = config.workspace, revision = config.workspace_revision;
    const request = api("/agents?workspace=" + encodeURIComponent(workspace)).then(data => {
      if (revision !== config.workspace_revision) return;
      if (request !== latestRefresh) return latestRefresh;
      catalog = data.agents;
      catalogWarnings = data.warnings || [];
      const picker = $("rolePicker");
      const current = catalogRevision === revision && (openedSession || sessionRecords.find(s => s.id === sessionId));
      catalogRevision = revision;
      if (!current && !catalog.some(agent => agent.id === picker.value)) picker.value = "general";
      showRole(current);
      slashCommands.update();
    });
    latestRefresh = request;
    return request;
  }

  function download(text, filename) {
    const url = URL.createObjectURL(new Blob([text], {type: "text/plain;charset=utf-8"}));
    const link = el("a"); link.href = url; link.download = filename; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function choose(id) {
    if (pickerLocked() || submitting || savingApprovalMode ||
        !all().some(agent => agent.id === id)) return;
    if (id === "testing") { await open(false, id); return; }
    if (id === $("rolePicker").value) return;
    if (sessionId) await loadSession(null, id);
    else {
      openComposerDraft(null, id);
      showRole({role_id: id});
      await loadSkills();
    }
  }

  function skillScope(agent) {
    if (agent.skills === null) return "Installed Skill catalog. Instructions load on demand.";
    const skills = agent.skills || [];
    if (!skills.length) return "No Skills configured.";
    const onDemand = skills.filter(id => agent.skill_load_modes?.[id] === "on-demand");
    const preloaded = skills.filter(id => !onDemand.includes(id));
    const lines = [];
    if (preloaded.length) lines.push("Always loaded: " + preloaded.join(", "));
    if (onDemand.length) lines.push("On demand: " + onDemand.join(", "));
    return lines.join(" · ");
  }

  async function command(prompt, fromComposer = false) {
    if (submitting || busy || savingApprovalMode) return;
    const revision = config.workspace_revision, draft = $("prompt").value;
    submitting = commandPending = true;
    $("rolePicker").disabled = true;
    try {
      if (!sessionId) {
        const created = await createDraftSession("New task");
        if (revision !== config.workspace_revision || sessionId) return;
        adoptDraftSession(created);
      }
      const id = sessionId, previous = $("rolePicker").value;
      const statusOnly = /^\/agent(?:\s+(?:status|list))?$/i.test(prompt.trim());
      const data = await api("/sessions/" + id + "/runs",
        {prompt, expected_role_id: statusOnly ? undefined : previous});
      if (id !== sessionId || revision !== config.workspace_revision) return;
      if (fromComposer && $("prompt").value === draft) { $("prompt").value = ""; saveComposerDraft(); }
      if (!data.team_id && openedSession) openedSession.role_id = data.agent.id;
      if (previous !== data.agent.id) selectedSkills.clear();
      await listSessions();
      await refresh();
      await loadSkills();
      if (id !== sessionId || revision !== config.workspace_revision) return;
      error("");
      addMessage("user", prompt);
      addMessage("assistant", data.message, undefined, undefined, "Agent Lab");
      slashCommands.update();
    } catch (err) {
      if (revision === config.workspace_revision) error(err.message);
    } finally {
      submitting = commandPending = false;
      $("rolePicker").disabled = pickerLocked();
    }
  }

  function notes(title, warnings) {
    const block = el("details", undefined, "agent-notes");
    const list = el("ul");
    for (const warning of warnings) list.append(el("li", typeof warning === "string" ? warning : warning.message || JSON.stringify(warning)));
    block.append(el("summary", title + " (" + warnings.length + ")"), list);
    block.hidden = warnings.length === 0;
    return block;
  }

  function showDetails(host, agent, local) {
    host.replaceChildren();
    if (!agent) {
      host.append(el("p", "This role is unavailable in the current workspace."));
      return;
    }
    const facts = el("dl", undefined, "agent-facts");
    function fact(label, text, id, code = false) {
      const value = el("dd", text, code ? "agent-code" : "");
      if (id) value.id = id;
      facts.append(el("dt", label), value);
    }
    fact("Source format", formatNames[agent.source_format]);
    const target = local?.source_path || agent.source_path;
    if (target) fact(agent.builtin ? "Local override" : "Source file", target, "agentSourcePath", true);
    if (agent.builtin && local && local.loaded_from !== target) fact("Loaded from", local.loaded_from, "agentLoadedFrom", true);
    fact("Model connection", agent.model_id || "Inherit chat connection");
    fact("Skills", skillScope(agent));
    if (agent.skill_names?.some(name => !agent.skills?.includes(name))) fact("Named in source", agent.skill_names.join(", "));
    fact("Configured tools", agent.tools?.join(", ") || "No tools configured.", null, true);
    host.append(el("p", agent.description, "agent-description"), facts, notes("Profile notes", agent.warnings || []));
  }

  function sourceText(original, value) {
    // Textareas normalize line endings. Keep the disk representation of unchanged lines.
    const endings = original.match(/\r\n|\r|\n/g);
    if (!endings || !original.includes("\r")) return value;
    const before = original.split(/\r\n|\r|\n/), after = value.split("\n");
    let suffix = 0;
    while (suffix < Math.min(before.length, after.length) && before.at(-1 - suffix) === after.at(-1 - suffix)) suffix++;
    return after.map((line, i) => {
      if (i === after.length - 1) return line;
      const oldIndex = i >= after.length - suffix - 1 ? i + before.length - after.length : i;
      return line + (endings[oldIndex] || endings[0]);
    }).join("");
  }

  async function open(editSelected = false, preferredRole = null) {
    const dialog = $("agentsDialog"), workspace = config.workspace;
    const status = el("p", "Loading agents…", "agent-status");
    status.setAttribute("role", "status");
    const active = () => dialog.open && status.parentElement === dialog && workspace === config.workspace;
    async function result(request, valid = active) {
      try { const data = await request; return valid() ? data : null; }
      catch (err) { if (valid()) status.textContent = err.message; return null; }
    }
    const header = dialogHeader(dialog, "Agents", "agentsHeading");
    dialog.oncancel = null;
    dialog.replaceChildren(header, status);
    if (!dialog.open) dialog.showModal();
    try { await refresh(); } catch (err) { if (active()) status.textContent = err.message; return; }
    if (!active()) return;

    const role = el("select"), facts = el("section");
    facts.id = "agentDetails";
    facts.setAttribute("aria-label", "Agent configuration");
    roleOptions(role, preferredRole || $("rolePicker").value, true);
    const format = selectOptions([...formats, ["yaml", "Standalone agent YAML"]], "claude");
    const file = el("input");
    file.type = "file"; file.accept = ".md,.toml,.yaml,.yml,text/plain";
    const connection = selectOptions([["", "Inherit session connection"], ...config.models.map(m => [m.id, m.id])]);
    const source = el("textarea"); source.id = "profileSource";
    source.rows = 10; source.maxLength = 80000; source.spellcheck = false;
    const sourceLabel = labeledControl("Profile definition", source);
    const imports = el("div"), connectionField = labeledControl("Agent Lab model connection", connection);
    imports.append(el("p", "New profiles are saved in .claude/agents/ as Claude Code Markdown.", "muted"),
      labeledControl("Source format", format), labeledControl("Open a local profile", file));
    const promptHint = el("p", "These instructions apply to this Agent Lab installation. Create a custom copy to change tools or preloaded Skills.", "muted");
    const definition = el("details"), editorTitle = el("summary");
    definition.open = true;
    const previewText = el("pre", "", "agent-preview");
    const exportFormat = selectOptions(formats), exported = el("textarea");
    exported.readOnly = true; exported.rows = 8;
    const exportedField = labeledControl("Exported definition", exported); exportedField.hidden = true;

    let selectedId = role.value, selection = 0, revision = 0, exportRequest = 0;
    let nativeMode = false, original = null, filename = "", baseline = "", reviewed = null, saving = false;
    let chosenFormat = "";
    const entry = () => catalog.find(agent => agent.id === selectedId);
    const agentPath = () => "/agents/" + encodeURIComponent(selectedId);
    const query = "workspace=" + encodeURIComponent(workspace);
    const canSave = () => reviewed !== null && !saving;
    const ready = () => !saving && (!nativeMode || original !== null);
    const preview = workbenchButton("Preview", previewDraft, false, ready);
    const save = workbenchButton("Save agent", saveDraft, true, canSave);
    const fresh = workbenchButton("Create or import", () => {
      if (mayDiscard()) { setEditor(false); status.textContent = ""; source.focus(); }
    });
    const load = workbenchButton("Load profile", () => {
      if (mayDiscard()) return selectRole(true);
    }, false, () => Boolean(entry()));
    const copy = workbenchButton("Create custom copy", async () => {
      if (!mayDiscard()) return;
      invalidate();
      const mine = selection, draft = revision;
      const valid = () => active() && mine === selection && draft === revision;
      const data = await result(api(agentPath() + "/export?format=claude&" + query), valid);
      if (!data) return;
      setEditor(false, data.content, data.filename);
      status.textContent = ["Give the copy a new name and configure its tools and Skills.", ...(data.warnings || [])].join("\n");
      source.focus();
    });
    const chat = workbenchButton("Open chat", async () => {
      if (submitting || busy) throw new Error("Finish or stop the current task before opening a chat.");
      if (!mayDiscard()) return;
      const id = selectedId;
      dialog.close(); await loadSession(null, id); $("prompt").focus();
    }, false, () => Boolean(entry()));
    const switchChat = workbenchButton("Use in this chat", async () => {
      if (!mayDiscard() || busy || submitting || savingApprovalMode) return;
      dialog.close(); await command("/agent use " + selectedId); $("prompt").focus();
    });
    const session = openedSession || sessionRecords.find(s => s.id === sessionId);
    switchChat.hidden = !session || Boolean(session.team_id) || busy;
    const checklists = workbenchButton("Request checklists", async () => {
      if (!mayDiscard()) return;
      dialog.close();
      await requestWorkbench.open();
    });
    checklists.id = "checklistsButton";
    const teaching = el("details");
    const correction = el("textarea");
    correction.rows = 3;
    correction.maxLength = 8000;
    const teach = workbenchButton("Send to Agent Builder", async () => {
      if (submitting || busy) throw new Error("Finish or stop the current task before teaching an agent.");
      if (!mayDiscard()) return;
      const agent = entry(), text = correction.value.trim();
      if (!text) { correction.focus(); return; }
      const data = await result(api(agentPath() + "/teach", {workspace, correction: text, expected_sha256: agent.sha256}));
      if (!data) return;
      dialog.close();
      await loadSession(data.session_id);
    });
    teaching.append(el("summary", "Teach future behavior"), labeledControl("Reusable correction", correction), teach);
    const trial = el("details");
    const trialPolicy = selectOptions([["", "Choose a learned policy"]]);
    const sample = el("textarea");
    sample.rows = 3;
    sample.maxLength = 8000;
    sample.value = "Save a fictional request for view-only access to an inventory dashboard. The manager is pending.";
    trial.ontoggle = async () => {
      if (!trial.open || !active()) return;
      const data = await result(api("/knowledge/documents?" + query), () => active() && trial.open);
      if (!data) return;
      const current = data.documents.filter(doc => doc.status === "current");
      const choices = [["", "Choose a learned policy"], ...current.map(doc => [doc.path, doc.path])];
      trialPolicy.replaceChildren(...selectOptions(choices).options);
      if (current.length === 1) trialPolicy.value = current[0].path;
      if (current.length === 0) status.textContent = "Learn a policy document before running a trial.";
    };
    const startTrial = workbenchButton("Run trial", async () => {
      if (submitting || busy) throw new Error("Finish or stop the current task before starting a trial.");
      if (!mayDiscard()) return;
      if (!trialPolicy.value || !sample.value.trim()) throw new Error("Choose a learned policy and enter a fictional request.");
      const data = await result(api(agentPath() + "/trial", {workspace, expected_sha256: entry().sha256,
        policy_path: trialPolicy.value, prompt: sample.value.trim(), model_id: $("model").value || null}));
      if (!data) return;
      dialog.close();
      await loadSession(data.session_id);
    });
    trial.append(el("summary", "Try a request checklist"), labeledControl("Trial policy", trialPolicy),
      labeledControl("Fictional request", sample), startTrial);
    const browser = el("details"), target = el("input"), persona = el("input"), task = el("textarea"), values = el("textarea");
    const shareWithTeam = el("input"); shareWithTeam.type = "checkbox";
    const shareField = labeledControl("Save scenario for this team", shareWithTeam);
    shareField.hidden = !session?.team_id;
    target.type = "url"; target.placeholder = "http://127.0.0.1:8080/";
    persona.maxLength = 160; task.rows = 3; values.rows = 3;
    const expectedChecks = el("section");
    const checkRows = [];
    function addCheck() {
      const row = el("fieldset"), expected = el("input"), region = el("input");
      const kind = selectOptions([["row_count", "Row count"], ["row_ids", "Row IDs in order"], ["visible_alert", "Visible alert"]]);
      const id = "Check " + (checkRows.length + 1);
      row.append(el("legend", id), labeledControl("Check type", kind), labeledControl("Expected value", expected),
        labeledControl("Results region", region));
      const removed = workbenchButton("Remove check", () => {row.remove();});
      const hints = {row_count: "0", row_ids: "T01, T02", visible_alert: "yes or no"};
      kind.onchange = () => {expected.placeholder = hints[kind.value];};
      kind.onchange();
      row.append(removed); expectedChecks.append(row);
      checkRows.push({row, id, kind, expected, region});
    }
    const startBrowser = workbenchButton("Run browser test", async () => {
      if (busy || submitting) throw new Error("Finish or stop the current task before starting a browser test.");
      if (!mayDiscard()) return;
      if (!target.value.trim() || !task.value.trim()) throw new Error("Enter the local URL and the task to test.");
      const checks = checkRows.filter(item => item.row.isConnected).map(item => {
        const kind = item.kind.value, value = item.expected.value.trim();
        if (kind === "row_count" && !/^\d+$/.test(value)) throw new Error("Enter a row count as a number.");
        if (kind === "visible_alert" && !/^(yes|no)$/i.test(value)) throw new Error("Enter yes or no for a visible alert.");
        const expected = kind === "row_count" ? Number(value) : kind === "visible_alert" ? value.toLowerCase() === "yes"
          : value.split(",").map(id => id.trim()).filter(Boolean);
        return {id: item.id, kind, expected, region: item.region.value.trim()};
      });
      const data = await result(api("/browser-tests", {url: target.value.trim(), persona: persona.value.trim(),
        task: task.value.trim(), inputs: values.value.split(/\r?\n/).filter(value => value.trim()), checks,
        team_id: shareWithTeam.checked ? session?.team_id : null}));
      if (!data) return;
      dialog.close(); await loadSession(data.session_id);
    }, true);
    browser.append(el("summary", "Test a local web page"), labeledControl("Local test URL", target), labeledControl("Persona", persona),
      labeledControl("Task and expected steps", task), labeledControl("Test inputs, one per line", values),
      expectedChecks, workbenchButton("Add a check", addCheck), shareField, startBrowser);

    function syncControls() {
      preview.disabled = !ready(); save.disabled = !canSave();
      source.readOnly = !ready(); format.disabled = file.disabled = connection.disabled = saving;
    }
    function invalidate() {
      revision++; reviewed = null; previewText.textContent = ""; syncControls();
    }
    function mayDiscard() {
      return source.value === baseline || window.confirm("Discard unsaved changes to this agent definition?");
    }
    function setEditor(native, text = "", name = "", local = null) {
      nativeMode = native; original = local; filename = name;
      source.value = text; baseline = source.value;
      file.value = ""; format.value = "claude"; chosenFormat = ""; connection.value = "";
      imports.hidden = connectionField.hidden = native;
      promptHint.hidden = !native || !entry()?.builtin;
      fresh.hidden = !native;
      editorTitle.textContent = native ? (entry()?.builtin ? "Edit local instructions" : "Edit source file") : "Create or import a profile";
      definition.open = true; invalidate();
    }
    function draft() {
      if (nativeMode) return {content: sourceText(original.content, source.value), expected_sha256: original.sha256,
                              source_path: original.source_path, workspace};
      return {format: format.value, content: source.value, model_id: connection.value || null, filename, workspace};
    }
    async function previewDraft() {
      if (!ready()) return;
      const mine = revision, data = draft();
      const valid = () => active() && mine === revision;
      const path = nativeMode ? agentPath() + "/source/preview" : "/agents/preview";
      const checked = await result(api(path, data), valid);
      if (!checked || JSON.stringify(draft()) !== JSON.stringify(data)) return;
      const agent = checked.agent;
      previewText.textContent = [agent.description, "Tools: " + (agent.tools?.join(", ") || "None"),
        skillScope(agent), ...(checked.warnings || [])].join("\n");
      reviewed = JSON.stringify(data);
      status.textContent = "Reviewed profile: " + agent.id;
      syncControls();
    }
    async function saveDraft() {
      if (!ready() || !canSave()) return;
      const data = draft(), mine = revision, wasNative = nativeMode;
      if (JSON.stringify(data) !== reviewed) throw new Error("Preview the latest changes first.");
      const path = wasNative ? agentPath() + "/source" : "/agents/save";
      saving = true; syncControls();
      let saved;
      try {
        saved = await api(path, wasNative ? data : {...data, expected_sha256: ""});
        if (workspace !== config.workspace) return;
        await refresh();
        if (!active()) return;
        if (mine !== revision) { roleOptions(role, selectedId, true); return; }
        selectedId = saved.agent.id;
        roleOptions(role, selectedId, true);
        if (!wasNative) setEditor(false);
        const selectionAfterSave = selection + 1;
        if (await selectRole(wasNative) && selection === selectionAfterSave) status.textContent = "Saved " + selectedId;
        if ($("rolePicker").value === saved.agent.id) loadSkills(true).catch(e => error(e.message));
      } catch (err) {
        if (active() && mine === revision) status.textContent = (saved ? "Saved " + saved.agent.id + ". " : "") + err.message;
      } finally { saving = false; syncControls(); }
    }
    function clearExport() {
      exportRequest++; exported.value = ""; exportedField.hidden = true;
    }
    async function exportRole(asFile) {
      const mine = ++exportRequest, format = exportFormat.value;
      const valid = () => active() && mine === exportRequest;
      const data = await result(api(agentPath() + "/export?format=" + format + "&" + query), valid);
      if (!data) return;
      if (asFile) download(data.content, data.filename);
      else { exported.value = data.content; exportedField.hidden = false; exported.focus(); exported.select(); }
      status.textContent = [data.filename, ...(data.warnings || [])].join("\n");
    }
    const previewExport = workbenchButton("Preview export", () => exportRole(false), false, () => Boolean(entry()));
    const exportFile = workbenchButton("Export file", () => exportRole(true), false, () => Boolean(entry()));

    async function selectRole(edit) {
      const mine = ++selection, agent = entry();
      const valid = () => active() && mine === selection;
      clearExport();
      if (edit) setEditor(Boolean(agent));
      else invalidate();
      showDetails(facts, agent);
      load.textContent = agent?.builtin ? "Edit local instructions" : "Load profile";
      load.disabled = chat.disabled = switchChat.disabled = previewExport.disabled = exportFile.disabled = !agent;
      copy.hidden = !agent?.builtin;
      checklists.hidden = !agent?.tools?.some(tool => ["save_request_checklist", "audit_request_checklist"].includes(tool));
      teaching.hidden = agent?.builtin !== false;
      trial.hidden = agent?.builtin !== false || !agent.tools.includes("save_request_checklist");
      browser.hidden = agent?.id !== "testing";
      if (!browser.hidden) browser.open = true;
      chat.hidden = agent?.id === "testing";
      status.textContent = "";
      if (!agent) return false;
      // A workspace role already carries its source path in the catalog. Built-ins also have a packaged fallback.
      if (!edit && !agent.builtin) return true;
      if (edit) status.textContent = "Loading source…";
      const draftAtLoad = revision;
      const local = await result(api(agentPath() + "/source?" + query), () => valid() && (!edit || draftAtLoad === revision));
      if (!local) return false;
      showDetails(facts, agent, local);
      if (edit && nativeMode) { setEditor(true, local.content, "", local); status.textContent = ""; }
      return true;
    }
    role.onchange = () => {
      if (nativeMode && !mayDiscard()) { role.value = selectedId; return; }
      selectedId = role.value;
      correction.value = "";
      selectRole(nativeMode);
    };
    const changed = () => { invalidate(); status.textContent = ""; };
    source.oninput = connection.onchange = changed;
    format.onchange = () => { chosenFormat = format.value; changed(); };
    file.onchange = async () => {
      const selected = file.files[0];
      if (!selected) { filename = ""; changed(); return; }
      if (selected.size > 320000) { status.textContent = "Choose a profile with at most 80,000 characters."; return; }
      invalidate();
      const mine = revision;
      const text = await result(selected.text(), () => active() && mine === revision);
      if (text === null) return;
      if (text.length > 80000) { status.textContent = "Profiles can contain up to 80,000 characters."; return; }
      source.value = text; baseline = ""; filename = selected.name;
      const name = filename.toLowerCase();
      if (name.endsWith(".toml")) format.value = "codex";
      else if (/\.ya?ml$/.test(name)) format.value = "yaml";
      else format.value = chosenFormat || (name === "agent.md" ? "copilot" : "claude");
      invalidate(); status.textContent = "";
    };
    exportFormat.onchange = clearExport;
    header.querySelector("button").onclick = () => { if (mayDiscard()) dialog.close(); };
    dialog.oncancel = event => { if (!mayDiscard()) event.preventDefault(); };
    const actions = el("div", undefined, "agent-actions"); actions.append(chat, switchChat, checklists, load, copy, fresh);
    const controls = el("div", undefined, "agent-actions"); controls.append(preview, save);
    definition.append(editorTitle, imports, promptHint, sourceLabel, connectionField, controls, previewText);
    const exports = el("div", undefined, "agent-actions"); exports.append(labeledControl("Export as", exportFormat), previewExport, exportFile);
    const exportSection = el("section", undefined, "agent-export");
    exportSection.append(el("h3", "Export profile"), exports, exportedField);
    dialog.replaceChildren(header, labeledControl("Workspace agent", role), facts, actions, teaching, trial, browser, definition, status, exportSection,
      notes("Catalog warnings", catalogWarnings));
    setEditor(false);
    await selectRole(editSelected);
  }

  function init() {
    $("rolePicker").onclick = () => slashCommands.browseAgents();
    $("agentsButton").onclick = () => open().catch(e => error(e.message));
    $("inspectAgentButton").onclick = () => open(true).catch(e => error(e.message));
  }
  function all() { return catalogRevision === config?.workspace_revision ? catalog : []; }
  return {init, refresh, showRole, choose, command, pickerLocked, all, current: () => all().find(a => a.id === $("rolePicker").value)};
})();
