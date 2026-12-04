"use strict";

(() => {
 const mount = document.querySelector(".hub-heading-actions");
 if (!mount) return;
 const button = el("button", "Computer Use", "secondary");
 button.type = "button";
 button.id = "computerUseButton";
 button.setAttribute("aria-haspopup", "dialog");
 button.setAttribute("aria-controls", "computerUseDialog");
 mount.prepend(button);

 const dialog = el("dialog");
 dialog.id = "computerUseDialog";
 dialog.setAttribute("aria-labelledby", "computerUseHeading");
 dialog.innerHTML = `
  <div class="dialog-head">
   <h2 id="computerUseHeading">Computer Use</h2>
   <button id="computerUseClose" class="secondary" type="button">Close</button>
  </div>
  <form id="computerUseForm" class="computer-use-form">
   <div id="computerUseApps" class="computer-use-apps" hidden>
    <label for="computerUseApp">Configured local application</label>
    <div class="computer-use-actions">
     <select id="computerUseApp"></select>
     <button id="computerUseLaunch" class="secondary" type="button">Launch</button>
    </div>
   </div>
   <label for="computerUseUrl">Page address</label>
   <input id="computerUseUrl" type="url" required maxlength="1500" autocomplete="off" spellcheck="false"
    placeholder="http://localhost:8000 or https://…" aria-describedby="computerUseAddressHelp">
   <p id="computerUseAddressHelp" class="muted">Enter the exact address of a running local app or an HTTPS page you are authorized to view.</p>
   <button id="computerUseOpen" class="primary" type="submit">Open in Edge</button>
  </form>
  <div id="computerUseConnected" hidden>
   <p id="computerUseTarget"></p>
   <p id="computerUseMode" class="muted"></p>
   <div class="computer-use-actions">
    <button id="computerUseResume" class="primary" type="button">Return to Agent</button>
    <button id="computerUseTakeover" class="secondary" type="button">Take control</button>
    <button id="computerUseStop" class="secondary" type="button">Stop browser</button>
   </div>
  </div>
  <p id="computerUseStatus" class="agent-status" role="status"></p>`;
 document.body.append(dialog);

 const urlField = $("computerUseUrl"), form = $("computerUseForm");
 const appField = $("computerUseApp"), launch = $("computerUseLaunch");
 const open = $("computerUseOpen"), resume = $("computerUseResume"), takeover = $("computerUseTakeover");
 const stop = $("computerUseStop"), status = $("computerUseStatus");
 let request = 0, appsRequest = 0;

 const path = (id, action = "") => "/sessions/" + encodeURIComponent(id) + "/computer-use" + action;
 const addressKey = () => "bat.computerUse.page." + JSON.stringify(config.workspace);
 const matches = (revision, id) => config?.workspace_revision === revision && sessionId === id;

 function display(state) {
  const connected = state.state !== "closed";
  form.hidden = connected;
  $("computerUseConnected").hidden = !connected;
  $("computerUseTarget").textContent = state.url || "";
  $("computerUseMode").textContent = state.read_only ? "HTTPS page · Read only" : "Local application";
  resume.hidden = state.state !== "manual";
  takeover.hidden = state.state !== "agent";
  open.disabled = connected;
  status.textContent = {
   opening: "Opening the approved page in Edge…",
   manual: "You have control in Edge. Sign in if needed, open the approved page, then return control here.",
   agent: "Agent Lab has control. Send your task in this conversation.",
   closed: ""
  }[state.state] || "";
 }

 async function configuredApps(revision) {
  const mine = ++appsRequest;
  $("computerUseApps").hidden = true;
  try {
   const data = await api("/local-browser-apps");
   if (mine !== appsRequest || revision !== config?.workspace_revision) return;
   appField.replaceChildren(...data.apps.map(app => {
    const option = el("option", app.name);
    option.value = app.name;
    option.title = app.cwd;
    return option;
   }));
   $("computerUseApps").hidden = !data.apps.length;
  } catch (error) {
   if (mine === appsRequest && revision === config?.workspace_revision && error.status !== 404) {
    status.textContent = error.message;
   }
  }
 }

 button.onclick = async () => {
  if (!config || dialog.open) return;
  const id = sessionId, revision = config.workspace_revision, mine = ++request;
  urlField.value = sessionStorage.getItem(addressKey()) || "";
  display({state:"closed"});
  dialog.showModal();
  configuredApps(revision);
  if (!id) return;
  open.disabled = true;
  try {
   const state = await api(path(id));
   if (mine === request && matches(revision, id)) display(state);
  } catch (error) {
   if (mine === request && matches(revision, id)) {
    open.disabled = false;
    status.textContent = error.message;
   }
  }
 };
 $("computerUseClose").onclick = () => dialog.close();

 launch.onclick = async () => {
  const revision = config.workspace_revision, name = appField.value;
  if (!name) return;
  launch.disabled = true;
  open.disabled = true;
  status.textContent = "Starting " + name + "…";
  try {
   const result = await api("/local-browser-apps/" + encodeURIComponent(name) + "/start", {});
   if (revision !== config?.workspace_revision) return;
   urlField.value = result.url;
   status.textContent = result.status === "ready"
    ? name + " is ready. Open the page in Edge to use it in this conversation."
    : name + " is starting. Open the page in Edge when the application is ready.";
   urlField.focus();
  } catch (error) {
   if (revision === config?.workspace_revision) status.textContent = error.message;
  } finally {
   launch.disabled = false;
   if (!form.hidden) open.disabled = false;
  }
 };

 form.onsubmit = async event => {
  event.preventDefault();
  if (busy || submitting) {
   status.textContent = "Wait for this conversation to finish before opening an Edge session.";
   return;
  }
  const url = urlField.value.trim(), revision = config.workspace_revision, mine = ++request;
  open.disabled = true;
  let id = sessionId;
  try {
   if (!id) {
    const created = await createDraftSession("Computer Use");
    if (mine !== request || !matches(revision, id)) return;
    adoptDraftSession(created);
    id = created.id;
    listSessions().catch(() => {});
   }
   display({state:"opening", url});
   const state = await api(path(id), {url});
   if (mine !== request || !matches(revision, id)) return;
   sessionStorage.setItem(addressKey(), state.url);
   display(state);
  } catch (error) {
   if (mine === request && matches(revision, id)) {
    display({state:"closed"});
    status.textContent = error.message;
   }
  }
 };

 async function change(action) {
  const id = sessionId, revision = config.workspace_revision, mine = ++request;
  if (!id) return;
  resume.disabled = takeover.disabled = true;
  stop.disabled = action === "/stop";
  status.textContent = action === "/stop" ? "Closing Edge…" : "Changing browser control…";
  try {
   const state = await api(path(id, action), {});
   if (mine === request && matches(revision, id)) display(state);
  } catch (error) {
   if (mine === request && matches(revision, id)) status.textContent = error.message;
  } finally {
   if (mine === request) resume.disabled = takeover.disabled = stop.disabled = false;
  }
 }

 resume.onclick = () => change("/resume");
 takeover.onclick = () => change("/takeover");
 stop.onclick = () => change("/stop");
})();
