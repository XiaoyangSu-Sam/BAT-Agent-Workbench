"use strict";

function workbenchButton(label, action, primary = false) {
  const button = el("button", label, primary ? "primary" : "secondary");
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    try { await action(); }
    catch (err) {
      const status = button.closest("dialog")?.querySelector("[role=status]");
      if (status) status.textContent = err.message;
      else error(err.message);
    } finally { button.disabled = false; }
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
  let catalog = [], catalogWarnings = [], freeModel = "";
  const formats = [["claude", "Claude Code"], ["codex", "Codex"], ["copilot", "VS Code Copilot"]];
  function showRole(session) {
    const picker = $("rolePicker");
    const id = session?.profile_id || session?.role_id || picker.value || "general";
    if (![...picker.options].some(option => option.value === id)) {
      const unavailable = el("option", id + " (unavailable)");
      unavailable.value = id;
      picker.append(unavailable);
    }
    picker.value = id;
    picker.disabled = Boolean(sessionId) || busy;
    const model = $("model");
    const binding = catalog.find(agent => agent.id === id)?.model_id || "";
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
  async function refresh() {
    const workspace = config.workspace;
    const data = await api("/agents");
    if (workspace !== config.workspace) return;
    catalog = data.agents;
    catalogWarnings = data.warnings || [];
    const picker = $("rolePicker");
    const current = sessionRecords.find(s => s.id === sessionId);
    const selected = current?.profile_id || current?.role_id || picker.value || "general";
    picker.replaceChildren(...selectOptions(catalog.map(a => [a.id, a.name]), selected).options);
    picker.value = catalog.some(a => a.id === selected) ? selected : "general";
    showRole(current);
  }
  function download(text, filename) {
    const url = URL.createObjectURL(new Blob([text], {type: "text/plain;charset=utf-8"}));
    const link = el("a"); link.href = url; link.download = filename; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function open() {
    if (submitting) return;
    await refresh();
    const dialog = $("agentsDialog");
    const status = el("p", "", "agent-status");
    status.setAttribute("role", "status");
    const role = selectOptions(catalog.map(a => [a.id, a.name]), $("rolePicker").value || "general");
    const info = el("p", "", "muted");
    const format = selectOptions(formats, "claude");
    const source = el("textarea");
    source.rows = 10; source.maxLength = 80000; source.spellcheck = false; source.id = "profileSource";
    const file = el("input");
    file.type = "file"; file.accept = ".md,.toml,text/plain";
    const connection = selectOptions([["", "Inherit session connection"], ...config.models.map(m => [m.id, m.id])]);
    const inspect = el("pre", "", "agent-preview");
    let editingId = null, editingHash = "", importedFilename = "", previewed = "";
    const input = () => ({format: format.value, content: source.value, model_id: connection.value || null,
                          ...(importedFilename ? {filename: importedFilename} : {})});
    const preview = workbenchButton("Preview", async () => {
      const draft = input();
      const data = await api("/agents/preview", draft);
      if (JSON.stringify(input()) !== JSON.stringify(draft)) return;
      inspect.textContent = [data.agent.description, "Tools: " + (data.agent.tools || []).join(", "),
        "Skills: " + (data.agent.skills || []).join(", "), ...(data.warnings || [])].join("\n");
      previewed = JSON.stringify(draft);
      save.disabled = false;
      status.textContent = "Reviewed profile: " + data.agent.id;
    });
    const save = workbenchButton("Save agent", async () => {
      const value = input();
      if (!previewed || JSON.stringify(value) !== previewed) throw new Error("Preview the latest changes first.");
      const data = await api("/agents/save", {...value, expected_sha256: editingHash || ""});
      await refresh();
      await open();
      $("agentsDialog").querySelector("[role=status]").textContent = "Saved " + data.agent.id;
    }, true);
    const invalidate = () => { save.disabled = true; previewed = ""; inspect.textContent = ""; };
    save.disabled = true;
    source.oninput = invalidate; format.onchange = invalidate; connection.onchange = invalidate;
    file.onchange = async () => {
      const selected = file.files[0]; if (!selected) return;
      if (selected.size > 320000) { status.textContent = "Choose a profile with at most 80,000 characters."; return; }
      try {
        const imported = await selected.text();
        if (imported.length > 80000) throw new Error("Profiles can contain up to 80,000 characters.");
        source.value = imported; importedFilename = selected.name;
        format.value = selected.name.endsWith(".toml") ? "codex" : selected.name.endsWith(".agent.md") ? "copilot" : "claude";
        editingId = null; editingHash = ""; invalidate();
      } catch (err) { status.textContent = err.message; }
    };
    role.onchange = () => { info.textContent = catalog.find(a => a.id === role.value)?.description || ""; };
    role.onchange();
    const actions = el("div", undefined, "agent-actions");
    actions.append(workbenchButton("Open chat", async () => {
      dialog.close(); await loadSession(null, role.value); $("prompt").focus();
    }), workbenchButton("Load profile", async () => {
      const data = await api("/agents/" + encodeURIComponent(role.value) + "/export?format=claude");
      const entry = catalog.find(a => a.id === role.value);
      editingId = entry?.builtin ? null : role.value;
      editingHash = editingId ? data.sha256 : "";
      source.value = data.content; importedFilename = data.filename; format.value = "claude";
      connection.value = entry?.model_id || ""; invalidate();
      status.textContent = editingId ? "Edit the profile, then preview your changes." : "Give the template a new name to save a copy.";
    }));
    const exportFormat = selectOptions(formats);
    const exported = el("textarea"); exported.readOnly = true; exported.rows = 8;
    const exportedField = labeledControl("Exported definition", exported); exportedField.hidden = true;
    const showExport = workbenchButton("Preview export", async () => {
      const data = await api("/agents/" + encodeURIComponent(role.value) + "/export?format=" + exportFormat.value);
      exported.value = data.content; exportedField.hidden = false; exported.focus(); exported.select();
      status.textContent = [data.filename, ...(data.warnings || [])].join("\n");
    });
    const exportButton = workbenchButton("Export file", async () => {
      const data = await api("/agents/" + encodeURIComponent(role.value) + "/export?format=" + exportFormat.value);
      download(data.content, data.filename);
      status.textContent = [data.filename, ...(data.warnings || [])].join("\n");
    });
    const definition = el("details"); definition.open = true;
    definition.append(el("summary", "Create or import a profile"), labeledControl("Source format", format),
      labeledControl("Open a local profile", file), labeledControl("Profile definition", source),
      labeledControl("BAT model connection", connection));
    const controls = el("div", undefined, "agent-actions"); controls.append(preview, save);
    definition.append(controls, inspect);
    const exports = el("div", undefined, "agent-actions"); exports.append(labeledControl("Export as", exportFormat), showExport, exportButton);
    dialog.replaceChildren(dialogHeader(dialog, "Agents", "agentsHeading"), labeledControl("Workspace agent", role), info,
      actions, exports, exportedField, definition, status);
    if (catalogWarnings.length) status.textContent = catalogWarnings.map(w => typeof w === "string" ? w : w.message || JSON.stringify(w)).join("\n");
    if (!dialog.open) dialog.showModal();
  }
  function init() {
    $("rolePicker").onchange = () => showRole();
    $("agentsButton").onclick = () => open().catch(e => error(e.message));
  }
  return {init, refresh, showRole, current: () => catalog.find(a => a.id === $("rolePicker").value), all: () => catalog};
})();
