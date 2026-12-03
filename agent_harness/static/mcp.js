"use strict";

(() => {
  const base = "/mcp/servers";
  let saved = [], presets = [], selectedId = "", discovered = [], picks = new Set();
  let currentView = 0;

  function selected() { return saved.find(item => item.id === selectedId); }
  function status(text) { $("mcpStatus").textContent = text; }
  function toolCount(n) { return n + (n === 1 ? " tool" : " tools"); }
  function show(id, visible) { $(id).hidden = !visible; }
  function route(path = "") { return base + "/" + encodeURIComponent(selectedId) + path; }
  function option(value, label) { const o = el("option", label); o.value = value; return o; }
  function forgetInputs() {
    for (const id of ["mcpToken", "mcpEmail", "mcpNewToken", "mcpNewEmail"]) $(id).value = "";
  }
  function renderList() {
    const host = $("mcpSaved"); host.replaceChildren();
    for (const server of saved) {
      const button = el("button"); button.type = "button"; button.className = "mcp-server";
      button.setAttribute("aria-pressed", String(server.id === selectedId));
      button.append(el("strong", server.name), el("small", toolCount(server.selected.length) + " enabled"));
      button.onclick = () => viewServer(server.id);
      host.append(button);
    }
    if (!saved.length) host.append(el("p", "No servers connected.", "muted"));
  }
  function newForm() {
    ++currentView; selectedId = ""; discovered = []; picks.clear(); forgetInputs(); renderList(); status("");
    show("mcpCreate", true); show("mcpDetail", false);
    $("mcpCreate").reset();
    $("mcpPreset").replaceChildren(...presets.map(p => option(p.id, p.name)));
    changePreset();
  }
  function changePreset() {
    const preset = presets.find(p => p.id === $("mcpPreset").value);
    if (!preset) return;
    $("mcpName").value = preset.id === "custom" ? "" : preset.name;
    $("mcpUrl").value = preset.url; $("mcpUrl").readOnly = preset.id !== "custom";
    const choices = {bearer: "Bearer token", basic: "Email and API token", oauth: "Browser sign-in", none: "No authentication"};
    const keys = preset.id === "github" ? ["bearer", "oauth"] :
      preset.id === "atlassian" ? ["basic", "oauth", "bearer"] : ["none", "bearer", "basic"];
    $("mcpAuth").replaceChildren(...keys.map(k => option(k, choices[k]))); $("mcpAuth").value = preset.auth;
    changeAuth();
  }
  function changeAuth() {
    const auth = $("mcpAuth").value, preset = $("mcpPreset").value;
    forgetInputs(); $("mcpTokenEnv").value = ""; $("mcpEmailEnv").value = "";
    show("mcpAuthFields", ["basic", "bearer"].includes(auth)); show("mcpEmailFields", auth === "basic");
    $("mcpAuthHint").textContent = auth === "oauth" ? "Save the connection, then sign in with your browser." :
      auth === "none" ? "" : preset === "github" ? "Use a GitHub personal access token with the repository permissions you need." :
      preset === "atlassian" && auth === "basic" ? "Use a scoped Atlassian personal API token and its account email. Your organization must enable API token authentication." :
      "Use a credential issued for this MCP endpoint.";
  }
  function viewServer(id) {
    ++currentView; selectedId = id; discovered = []; forgetInputs(); status(""); renderList();
    const server = selected();
    if (!server) { newForm(); return; }
    picks = new Set(server.selected);
    show("mcpDetail", true); show("mcpCreate", false); show("mcpToolSection", false);
    $("mcpDetailName").textContent = server.name; $("mcpDetailUrl").textContent = server.url;
    $("mcpCredentialState").textContent = server.auth === "none" ? "Authentication is off." :
      server.credential_ready ? "Credential is available." : "A credential is needed.";
    show("mcpReplace", ["basic", "bearer"].includes(server.auth)); show("mcpUpdateEmail", server.auth === "basic");
    show("mcpSignIn", server.auth === "oauth"); show("mcpForget", server.auth !== "none" && server.credential_ready);
    $("mcpReplace").open = false; $("mcpFilter").value = ""; $("mcpAllowWrites").checked = server.allow_writes;
    const env = [server.email_env, server.token_env].filter(Boolean);
    $("mcpEnvSummary").textContent = env.length ? "Environment variables: " + env.join(", ") : "";
    $("mcpSelectionCount").textContent = toolCount(server.selected.length) + " enabled for eligible agents.";
  }
  async function reload(id = selectedId) {
    const generation = currentView;
    const data = await api(base);
    if (generation !== currentView || !$("mcpDialog").open) return;
    presets = data.presets; saved = data.servers;
    if (saved.some(s => s.id === id)) viewServer(id);
    else if (saved.length) viewServer(saved[0].id);
    else newForm();
  }
  async function discover() {
    const generation = currentView;
    status("Testing connection and discovering tools…");
    const data = await api(route("/discover"), {});
    if (generation !== currentView || !$("mcpDialog").open) return;
    if (data.revision !== selected().revision) { await reload(); status("Connection changed. Discover tools again."); return; }
    discovered = data.tools; picks = new Set(selected().selected);
    show("mcpToolSection", true); renderTools();
    status("Connected. " + toolCount(discovered.length) + " discovered.");
  }
  function renderTools() {
    const host = $("mcpToolList"), allow = $("mcpAllowWrites").checked;
    const needle = $("mcpFilter").value.trim().toLowerCase();
    const visible = discovered.filter(t => t.access !== "blocked" && (allow || t.access === "read")
      && (!needle || (t.name + " " + t.description).toLowerCase().includes(needle)));
    host.replaceChildren();
    for (const tool of visible) {
      const label = el("label", undefined, "mcp-tool"), box = el("input");
      box.type = "checkbox"; box.checked = picks.has(tool.name);
      const info = el("span"); info.append(el("strong", tool.name), el("small", tool.description || tool.name));
      box.onchange = () => { if (box.checked) picks.add(tool.name); else picks.delete(tool.name); };
      label.append(box, info, el("small", tool.access === "read" ? "Read" : "Ask each time"));
      host.append(label);
    }
    if (!visible.length) host.append(el("p", needle ? "No matching tools." :
      allow ? "No selectable tools found." : "No recognized read-only tools. Enable per-call approval below to select other tools.", "muted"));
  }
  async function action(button, work) {
    button.disabled = true;
    const generation = currentView;
    try { await work(); }
    catch (err) { if (generation === currentView) status(err.message); }
    finally { button.disabled = false; }
  }
  function renderDialog() {
    $("mcpDialog").innerHTML = `
      <div class="dialog-head"><h2 id="mcpHeading">MCP servers</h2><button id="mcpClose" type="button" class="secondary">Close</button></div>
      <div class="mcp-layout"><aside><button id="mcpAdd" class="secondary" type="button">Add server</button><div id="mcpSaved"></div></aside>
      <div class="mcp-content"><form id="mcpCreate" hidden><h3>Add an MCP server</h3>
        <label>Provider<select id="mcpPreset"></select></label>
        <label>Display name<input id="mcpName" required maxlength="80" autocomplete="off"></label>
        <label>HTTP endpoint<input id="mcpUrl" type="url" required placeholder="https://mcp.example.com/mcp"></label>
        <label>Authentication<select id="mcpAuth"></select></label><p id="mcpAuthHint" class="muted"></p>
        <div id="mcpAuthFields"><p class="muted">Enter a value for this Agent Lab process or name an environment variable.</p>
          <div id="mcpEmailFields"><label>Account email<input type="email" id="mcpEmail" autocomplete="off"></label>
          <label>Email environment variable<input id="mcpEmailEnv" autocomplete="off" placeholder="ATLASSIAN_EMAIL"></label></div>
          <label>Token for this process<input type="password" id="mcpToken" autocomplete="off"></label>
          <label>Token environment variable<input id="mcpTokenEnv" autocomplete="off" placeholder="MCP_API_TOKEN"></label></div>
        <button class="primary" type="submit">Save connection</button></form>
      <section id="mcpDetail" hidden><h3 id="mcpDetailName"></h3><p id="mcpDetailUrl" class="mcp-url"></p>
        <p id="mcpCredentialState"></p><small id="mcpEnvSummary"></small><p id="mcpSelectionCount" class="muted"></p>
        <div class="mcp-actions"><button id="mcpSignIn" class="secondary" type="button" hidden>Sign in with browser</button>
          <button id="mcpDiscover" type="button" class="primary">Test and discover tools</button></div>
        <details id="mcpReplace"><summary>Update credential</summary><form id="mcpCredentialForm">
          <label id="mcpUpdateEmail">Account email<input id="mcpNewEmail" type="email" autocomplete="off"></label>
          <label>Token for this process<input type="password" id="mcpNewToken" autocomplete="off"></label>
          <button type="submit" class="secondary">Update credential</button></form></details>
        <div id="mcpToolSection" hidden><h3>Tools available to agents</h3>
          <label>Filter tools<input id="mcpFilter" type="search" placeholder="Search by name or description"></label>
          <div id="mcpToolList" aria-label="Discovered tools"></div>
          <label class="mcp-check"><input type="checkbox" id="mcpAllowWrites">Show writes and unclassified tools. Ask before every call.</label>
          <button type="button" id="mcpSaveTools" class="primary">Save tool selection</button></div>
        <div class="mcp-actions mcp-manage"><button id="mcpForget" type="button" class="secondary">Clear in-memory credential</button>
          <button id="mcpRemove" type="button" class="secondary">Remove server</button></div></section>
      </div></div><p id="mcpStatus" role="status" aria-live="polite"></p>`;
  }
  document.addEventListener("DOMContentLoaded", () => {
    const dialog = $("mcpDialog");
    renderDialog();
    $("mcpSettings").onclick = () => { dialog.showModal(); reload().catch(err => status(err.message)); };
    $("mcpClose").onclick = () => dialog.close();
    dialog.addEventListener("close", () => { ++currentView; forgetInputs(); });
    $("mcpAdd").onclick = newForm;
    $("mcpPreset").onchange = changePreset; $("mcpAuth").onchange = changeAuth;
    $("mcpCreate").onsubmit = evt => {
      evt.preventDefault();
      const body = {preset: $("mcpPreset").value, name: $("mcpName").value.trim(), url: $("mcpUrl").value.trim(),
        auth: $("mcpAuth").value, email: $("mcpEmail").value.trim(), token: $("mcpToken").value,
        email_env: $("mcpEmailEnv").value.trim(), token_env: $("mcpTokenEnv").value.trim()};
      const generation = currentView;
      action(evt.submitter, async () => {
        const item = await api(base, body);
        if (generation === currentView) { await reload(item.id); status("Connection saved. Test it to choose tools."); }
      });
    };
    $("mcpCredentialForm").onsubmit = evt => {
      evt.preventDefault(); const id = selectedId;
      const body = {revision: selected().revision, token: $("mcpNewToken").value, email: $("mcpNewEmail").value.trim()};
      action(evt.submitter, async () => {
        await api(route("/credential"), body);
        if (id === selectedId) { await reload(id); status("Credential updated."); }
      });
    };
    $("mcpDiscover").onclick = evt => action(evt.currentTarget, discover);
    $("mcpAllowWrites").onchange = () => {
      if (!$("mcpAllowWrites").checked) {
        const reads = new Set(discovered.filter(t => t.access === "read").map(t => t.name));
        picks = new Set([...picks].filter(name => reads.has(name)));
      }
      renderTools();
    };
    $("mcpFilter").oninput = renderTools;
    $("mcpSaveTools").onclick = evt => action(evt.currentTarget, async () => {
      const id = selectedId, supported = new Set(discovered.filter(t => t.access !== "blocked").map(t => t.name));
      await api(route("/tools"), {revision: selected().revision, tools: [...picks].filter(n => supported.has(n)),
        allow_writes: $("mcpAllowWrites").checked});
      if (id === selectedId) { await reload(id); status("Tool selection saved. It applies to new runs."); }
    });
    $("mcpSignIn").onclick = evt => action(evt.currentTarget, async () => {
      await window.batMcpSignIn(selectedId);
    });
    window.addEventListener("bat-mcp-credentials-changed", evt => {
      if (dialog.open && (!evt.detail?.id || evt.detail.id === selectedId)) reload().catch(err => status(err.message));
    });
    $("mcpForget").onclick = evt => action(evt.currentTarget, async () => {
      const id = selectedId;
      await api(route("/credential"), {revision: selected().revision});
      if (id === selectedId) { await reload(id); status("In-memory credential cleared."); }
    });
    $("mcpRemove").onclick = evt => action(evt.currentTarget, async () => {
      const item = selected();
      if (!window.confirm("Remove " + item.name + " and its tool selections?")) return;
      await api(route(), {revision: item.revision}, "DELETE"); await reload();
    });
  });
})();
