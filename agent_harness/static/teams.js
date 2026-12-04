"use strict";

const teamWorkbench = (() => {
  let lastTeam = "", timer = 0;
  let workspace = "", summary = [], activityTimer, activityRequest = 0, openRequest = 0, updateProgress, preferredTeam = "";
  const roleName = id => agentWorkbench.all().find(agent => agent.id === id)?.name || id;
  const profileName = actor => roleName(actor.profile_id || actor.role_id);
  const awaiting = team => team.active.some(actor => actor.status === "awaiting_approval") || team.plan_status === "awaiting_user";

  function paintBadge(unavailable = false) {
    const badge = $("teamActivityButton");
    const working = summary.filter(team => team.active.length);
    const waiting = summary.filter(awaiting);
    const target = waiting[0] || working[0] || summary.find(team => Object.keys(team.counts).length) || summary[0];
    preferredTeam = target?.id || "";
    badge.hidden = !target && !unavailable;
    if (badge.hidden) return;
    const actors = working.flatMap(team => team.active);
    const pending = actors.filter(actor => actor.status === "awaiting_approval");
    const failed = summary.reduce((n, team) => n + (team.counts.failed || 0), 0);
    let state = "idle", label = "Teams idle" + (failed ? " · " + failed + " failed" : "");
    if (unavailable) {
      state = "unknown"; label = "Team status unavailable";
    } else if (waiting.length) {
      state = "waiting"; label = pending.length === 1 ? "Approval needed · " + profileName(pending[0]) : "Team approval needed";
    } else if (actors.length) {
      state = "working"; label = actors.length + " agents working";
      if (actors.length === 1) label = (actors[0].status === "cancelling" ? "Stopping · " : "Working · ") + profileName(actors[0]);
    }
    badge.dataset.state = state;
    if (badge.textContent !== label) badge.firstElementChild.textContent = label;
    badge.title = unavailable ? "Team activity could not be refreshed" : [label, ...working.map(team =>
      team.name + " · " + team.active.map(actor => profileName(actor) + " (" + statuses[actor.status] + ")").join(", "))].join("\n");
    badge.setAttribute("aria-label", "Team activity · " + label);
  }

  async function pollActivity() {
    clearTimeout(activityTimer);
    const mine = ++activityRequest, key = workspace;
    if (!key || document.hidden) return;
    try {
      const result = await api("/teams/activity?workspace=" + encodeURIComponent(key));
      if (mine !== activityRequest || key !== result.workspace) return;
      summary = result.teams;
      paintBadge();
      updateProgress?.();
    } catch {
      if (mine === activityRequest) { paintBadge(true); updateProgress?.(true); }
    } finally {
      if (mine === activityRequest && !document.hidden) activityTimer = setTimeout(pollActivity, summary.some(t => t.active.length) ? 1600 : 4000);
    }
  }
  function workspaceChanged() {
    if (workspace === config.workspace) return;
    workspace = config.workspace; summary = []; preferredTeam = lastTeam = ""; updateProgress = null;
    if ($("teamsDialog").open) $("teamsDialog").close();
    paintBadge(); pollActivity();
  }

  function renderProgress(host, team, unavailable) {
    const stamp = JSON.stringify([team, unavailable, team?.active.map(profileName)]);
    if (host.dataset.snapshot === stamp) return;
    host.dataset.snapshot = stamp;
    const heading = el("h3", "Team progress");
    host.replaceChildren(heading);
    if (unavailable || !team) { host.append(el("p", unavailable ? "Team status unavailable" : "Loading team progress…")); return; }
    const total = Object.values(team.counts).reduce((a, b) => a + b, 0), done = team.counts.completed || 0;
    const label = total ? done + " of " + total + " recorded tasks completed" : "No recorded tasks yet";
    host.append(el("p", label));
    if (total) {
      const bar = el("progress"); bar.max = total; bar.value = done; bar.setAttribute("aria-label", label); host.append(bar);
    }
    const inactive = ["failed", "cancelled", "interrupted"].filter(state => team.counts[state])
      .map(state => team.counts[state] + " " + (state === "cancelled" ? "stopped" : state));
    if (inactive.length) host.append(el("p", inactive.join(" · "), "team-outcomes"));
    if (team.plan_status === "awaiting_user") host.append(el("p", "Plan awaiting your approval", "team-attention"));
    for (const actor of team.active) {
      const row = el("div", undefined, "team-actor");
      row.append(el("strong", profileName(actor)), el("span", statuses[actor.status] || actor.status),
        workbenchButton("Open chat", async () => { $("teamsDialog").close(); await loadSession(actor.session_id); }));
      row.dataset.state = actor.status; host.append(row);
    }
  }
  async function open(preferredId, preferredTask) {
    const mine = ++openRequest, key = workspace;
    const dialog = $("teamsDialog");
    const teams = await api("/teams");
    if (mine !== openRequest || key !== workspace) return;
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
      lastTeam = team.id; pollActivity(); await listSessions(); await open(team.id);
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
      const targetTask = id === chosen ? preferredTask : null;
      const boardUrl = targetTask ? url + "?task_id=" + encodeURIComponent(targetTask) : url;
      const data = await api(boardUrl);
      if (!dialog.open || select.value !== id || !board.isConnected) return;
      const members = data.members;
      const memberLabel = m => m.profile_id ? profileName(m) + " · " + roleName(m.role_id) : roleName(m.role_id);
      const memberRows = members.map(m => [m.id, memberLabel(m)]);
      const from = selectOptions(memberRows, members.some(m => m.id === sessionId) ? sessionId : members[0]?.id);
      const recipient = members.find(m => m.id !== from.value && m.role_id === "coding") || members.find(m => m.id !== from.value) || members[0];
      const to = selectOptions(memberRows, recipient?.id);
      const text = el("textarea"); text.rows = 3; text.id = "teamPrompt";
      const chats = el("div", undefined, "team-chats");
      for (const m of members) {
        chats.append(workbenchButton(memberLabel(m), async () => {dialog.close(); await loadSession(m.id);}));
      }
      const available = agentWorkbench.all().filter(a => !members.some(m => m.role_id === a.id));
      if (available.length) {
        const picker = selectOptions(available.map(a => [a.id, a.name]));
        const addMember = el("div", undefined, "team-add-member");
        addMember.append(labeledControl("Additional member", picker), workbenchButton("Add member", async () => {
          await api(url + "/members", {role_id: picker.value}); await listSessions(); await load();
        }));
        chats.append(addMember);
      }
      const history = el("div", undefined, "team-history");
      const progress = el("section", undefined, "team-progress");
      updateProgress = unavailable => renderProgress(progress, summary.find(t => t.id === id), unavailable);
      updateProgress();
      pollActivity();
      const records = new Map();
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
      function showTaskRun(task, item) {
        const output = el("pre", "", "task-run-output");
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
      }
      function paint(data) {
        snapshot = data;
        approve.hidden = !data.plan || data.plan.status === "approved";
        const order = [];
        function record(key, title, content) {
          let item = records.get(key);
          if (!item) {
            item = el("details", undefined, "team-record"); item.append(el("summary"), el("pre")); records.set(key, item);
          }
          if (item.firstChild.textContent !== title) item.firstChild.textContent = title;
          if (item.children[1].textContent !== (content || "")) item.children[1].textContent = content || "";
          order.push(item);
          return item;
        }
        if (data.plan) {
          const plan = data.plan;
          const item = record("plan-" + plan.id, "Plan · " + (plan.status === "awaiting_user" ? "Awaiting your approval" : plan.status), [plan.content, "Scope\n" + plan.scope,
            "Acceptance conditions\n" + plan.acceptance].join("\n\n"));
          if (!item.dataset.plan) item.open = plan.status === "awaiting_user";
          item.dataset.plan = plan.id;
          if (plan.status !== "approved" && approve.parentElement !== item) item.append(approve);
        }
        for (const task of data.tasks || []) {
          const issue = task.issue && window.issueHandoff;
          const title = issue ? issue.issueLabel(task) : task.prompt;
          const status = issue ? issue.statusLabel(task) : statuses[task.status] || task.status;
          const item = record("task-" + task.id, (profileName(task) || "Agent") + " · " + status + " · " + title,
            [task.id, task.result, task.revision && "Revision " + task.revision].filter(Boolean).join("\n"));
          if (issue) issue.decorateTask(item, task, data, dialog, update);
          if (task.run_id && !item.querySelector(".task-run-output")) showTaskRun(task, item);
          if (task.role_id === "coding" && task.status === "completed" && !item.querySelector(".prepare-release")) {
            const release = workbenchButton("Prepare release candidate", async () => {
              await api(url + "/release", {task_id: task.id}); await update();
            });
            release.classList.add("prepare-release"); item.append(release);
          }
        }
        for (const review of data.reviews || []) record("review-" + review.id, roleName(review.role_id) + " · " + review.verdict.replaceAll("_", " "), review.evidence);
        for (const msg of data.messages || []) {
          const sender = members.find(m => m.id === msg.from_session);
          record("message-" + msg.id, "Message · " + (sender ? profileName(sender) : "Team"), msg.content);
        }
        if (data.release_candidate) record("candidate", "Release candidate · " + data.release_candidate.status.replaceAll("_", " "), data.release_candidate.body);
        const visible = new Set(order);
        for (const [key, node] of records) if (!visible.has(node)) { node.remove(); records.delete(key); }
        if (order.length) history.querySelector(":scope > p")?.remove();
        order.forEach((node, i) => { if (history.children[i] !== node) history.insertBefore(node, history.children[i] || null); });
        if (!history.childElementCount) history.append(el("p", "No tasks or messages yet.", "muted"));
      }
      let updating = false;
      async function update() {
        if (updating || !history.isConnected) return;
        updating = true;
        try { const value = await api(boardUrl); if (dialog.open && history.isConnected) paint(value); }
        finally { updating = false; }
      }
      board.replaceChildren(progress, el("h3", "Member conversations"), chats, actors, labeledControl("Task or message", text),
        compose, el("h3", "Team activity"), commands, history);
      paint(data);
      const target = records.get("task-" + targetTask);
      if (target) {
        target.open = true;
        target.firstElementChild.focus({preventScroll: true});
        target.scrollIntoView({block: "nearest"});
      }
      timer = setInterval(() => { if (dialog.open && !document.hidden) update().catch(report); }, 3500);
    }
    select.onchange = () => load().catch(report);
    dialog.onclose = () => { clearInterval(timer); updateProgress = null; };
    await load();
  }
  function init() {
    $("teamsButton").onclick = () => open().catch(e => error(e.message));
    $("teamActivityButton").onclick = () => open(preferredTeam).catch(e => error(e.message));
    document.addEventListener("visibilitychange", pollActivity);
  }
  function showHandoff(type, data) {
    const pending = type === "team_approval_required";
    const item = el("div", undefined, "tool-card");
    item.append(el("p", pending ? data.role_id + " needs approval for " + data.name
                                : "Assigned to " + data.role_id));
    item.append(workbenchButton("Open " + data.role_id + " chat", () => loadSession(data.session_id)),
      workbenchButton("Open team board", () => open(data.team_id)));
    $("messages").append(item); $("welcome").classList.add("hidden"); scrollChat();
  }
  return {init, open, showHandoff, workspaceChanged};
})();
