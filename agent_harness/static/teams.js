"use strict";

const teamWorkbench = (() => {
  let lastTeam = "", timer = 0;
  async function open(preferredId) {
    const dialog = $("teamsDialog");
    const teams = await api("/teams");
    const current = sessionRecords.find(s => s.id === sessionId);
    const chosen = preferredId || current?.team_id || lastTeam;
    const select = selectOptions(teams.map(t => [t.id, t.name]), teams.some(t => t.id === chosen) ? chosen : teams[0]?.id);
    select.id = "teamPicker";
    const status = el("p", "", "agent-status"); status.setAttribute("role", "status");
    const board = el("section"); board.id = "teamBoard";
    const details = el("details"); details.open = teams.length === 0;
    const name = el("input"); name.maxLength = 100; name.id = "teamName";
    const members = el("fieldset", undefined, "team-members");
    members.append(el("legend", "Members"));
    const defaultRoles = ["general", "product-manager", "planner", "coding", "reviewer", "challenger"];
    const profilePickers = new Map();
    const customRoles = agentWorkbench.all().filter(a => !a.builtin);
    for (const agent of agentWorkbench.all()) {
      const label = el("label"), check = el("input");
      check.type = "checkbox"; check.value = agent.id;
      check.checked = defaultRoles.includes(agent.id); check.disabled = agent.id === "general";
      label.append(check, document.createTextNode(agent.name)); members.append(label);
      if (customRoles.length && defaultRoles.includes(agent.id) && agent.id !== "general") {
        const profile = selectOptions([["", "Built-in profile"], ...customRoles.map(a => [a.id, a.name])]);
        const choice = labeledControl(agent.name + " profile", profile);
        choice.classList.add("team-profile"); members.append(choice);
        profilePickers.set(agent.id, profile); check.onchange = () => {profile.disabled = !check.checked;};
      }
    }
    const create = workbenchButton("Create team", async () => {
      if (!name.value.trim()) { name.focus(); throw new Error("Enter a team name."); }
      const roles = [...members.querySelectorAll("input:checked")].map(n => n.value);
      const roleProfiles = Object.fromEntries([...profilePickers].filter(([id, field]) => roles.includes(id) && field.value)
        .map(([id, field]) => [id, field.value]));
      const team = await api("/teams", {name: name.value.trim(), role_ids: roles, role_profiles: roleProfiles});
      lastTeam = team.id; await listSessions(); await open(team.id);
    }, true);
    details.append(el("summary", "Create a team"), labeledControl("Team name", name), members, create);
    dialog.replaceChildren(dialogHeader(dialog, "Teams", "teamsHeading"), details);
    if (teams.length) dialog.append(labeledControl("Current team", select), board);
    dialog.append(status);
    if (!dialog.open) dialog.showModal();
    function report(err) { status.textContent = err.message; }
    async function load() {
      clearInterval(timer);
      lastTeam = select.value;
      if (!select.value) return;
      const id = select.value, url = "/teams/" + encodeURIComponent(id);
      const data = await api(url);
      if (!dialog.open || select.value !== id || !board.isConnected) return;
      const members = data.members;
      const memberLabel = m => m.profile_id ? m.role_id + " · " + m.profile_id : m.role_id;
      const memberRows = members.map(m => [m.id, memberLabel(m)]);
      const from = selectOptions(memberRows, members.some(m => m.id === sessionId) ? sessionId : members[0]?.id);
      const to = selectOptions(memberRows, members.find(m => m.role_id === "coding")?.id || members[0]?.id);
      const text = el("textarea"); text.rows = 3; text.id = "teamPrompt";
      const chats = el("div", undefined, "team-chats");
      for (const m of members) {
        chats.append(workbenchButton(memberLabel(m), async () => {dialog.close(); await loadSession(m.id);}));
      }
      const available = agentWorkbench.all().filter(a => !members.some(m => m.role_id === a.id));
      if (available.length) {
        const picker = selectOptions(available.map(a => [a.id, a.name]));
        chats.append(labeledControl("Additional member", picker), workbenchButton("Add member", async () => {
          await api(url + "/members", {role_id: picker.value}); await listSessions(); await load();
        }));
      }
      const history = el("div", undefined, "team-history");
      let snapshot = data;
      const compose = el("div", undefined, "agent-actions");
      const post = async (kind) => {
        const content = text.value.trim();
        if (!content) { text.focus(); throw new Error("Enter a task or message."); }
        const payload = {from_session: from.value, to_session: to.value};
        if (kind === "tasks") payload.prompt = content; else payload.content = content;
        await api(url + "/" + kind, payload); text.value = ""; await update();
      };
      compose.append(workbenchButton("Assign task", () => post("tasks"), true),
        workbenchButton("Send message", () => post("messages")));
      const actors = el("div", undefined, "agent-actions"); actors.append(labeledControl("From", from), labeledControl("To", to));
      const approve = workbenchButton("Approve proposed plan", async () => {
        if (!snapshot.plan) throw new Error("No proposed plan.");
        await api(url + "/plan/approve", {plan_id: snapshot.plan.id}); await update();
      });
      const commands = el("div", undefined, "agent-actions");
      commands.append(workbenchButton("Refresh", () => update()));
      function paint(data) {
        snapshot = data;
        approve.hidden = !data.plan || data.plan.status === "approved";
        history.replaceChildren();
        function record(title, content) {
          const item = el("details", undefined, "team-record");
          item.append(el("summary", title), el("pre", content || "")); history.append(item);
          return item;
        }
        if (data.plan) {
          const plan = data.plan;
          const item = record("Plan · " + plan.status, [plan.content, "Scope\n" + plan.scope,
            "Acceptance conditions\n" + plan.acceptance].join("\n\n"));
          item.dataset.plan = plan.id; item.open = plan.status === "awaiting_user";
          if (plan.status !== "approved") item.append(approve);
        }
        for (const task of data.tasks || []) {
          const item = record((task.role_id || "Agent") + " · " + task.status + " · " + task.prompt,
            [task.id, task.result, task.revision && "Revision " + task.revision].filter(Boolean).join("\n"));
          const output = el("pre");
          const view = workbenchButton("View task run", async () => {
            const lines = [];
            let after = 0, result;
            do {
              result = await api("/runs/" + encodeURIComponent(task.run_id) + "?after=" + after);
              for (const event of result.events) {
                const detail = event.data.content || event.data.message || event.data.name || "";
                lines.push(event.type + (detail ? " · " + detail : "")); after = event.seq;
              }
            } while (result.events.length === 200);
            output.textContent = [result.id + " · " + result.status, ...lines].join("\n");
          });
          item.append(view, output);
          if (task.role_id === "coding" && task.status === "completed") {
            item.append(workbenchButton("Prepare release candidate", async () => {
              await api(url + "/release", {task_id: task.id}); await update();
            }));
          }
        }
        for (const review of data.reviews || []) record(review.role_id + " · " + review.verdict, review.evidence);
        for (const msg of data.messages || []) {
          const sender = members.find(m => m.id === msg.from_session)?.role_id || "Team";
          record("Message · " + sender, msg.content);
        }
        if (data.release_candidate) record("Release candidate · " + data.release_candidate.status, data.release_candidate.body);
        if (!history.childElementCount) history.append(el("p", "No tasks or messages yet.", "muted"));
      }
      let updating = false;
      async function update() {
        if (updating || !history.isConnected) return;
        updating = true;
        try { const value = await api(url); if (history.isConnected) paint(value); }
        finally { updating = false; }
      }
      board.replaceChildren(el("h3", "Member conversations"), chats, actors, labeledControl("Task or message", text),
        compose, el("h3", "Team activity"), commands, history);
      paint(data);
      timer = setInterval(() => { if (dialog.open && !history.querySelector("details[open]:not([data-plan])")) update().catch(report); }, 3500);
    }
    select.onchange = () => load().catch(report);
    dialog.onclose = () => clearInterval(timer);
    await load();
  }
  function init() { $("teamsButton").onclick = () => open().catch(e => error(e.message)); }
  function showHandoff(type, data) {
    const pending = type === "team_approval_required";
    const item = el("div", undefined, "tool-card");
    item.append(el("p", pending ? data.role_id + " needs approval for " + data.name
                                : "Assigned to " + data.role_id));
    item.append(workbenchButton("Open " + data.role_id + " chat", () => loadSession(data.session_id)),
      workbenchButton("Open team board", () => open(data.team_id)));
    $("messages").append(item); $("welcome").classList.add("hidden"); scrollChat();
  }
  return {init, showHandoff};
})();
