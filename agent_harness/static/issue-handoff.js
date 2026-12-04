"use strict";

window.issueHandoff = (() => {
  const panel = $("issueHandoffPanel");
  let previewRequest = 0, originRequest = 0, originTimer, originHost, originSnapshot;

  function reset() {
    previewRequest++;
    panel.replaceChildren();
    panel.hidden = true;
  }

  function issueLabel(task) {
    return "#" + task.issue.number + " " + task.issue.title;
  }

  function statusLabel(task) {
    return task.status === "queued" ? "Queued" : statuses[task.status] || task.status;
  }

  function sourceLink(task, label = "Open on GitHub") {
    const link = el("a", label);
    link.href = task.issue.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }

  function taskPath(task) {
    return "/teams/" + encodeURIComponent(task.team_id) + "/tasks/" + encodeURIComponent(task.id);
  }

  async function preview(issue, signal) {
    reset();
    const mine = previewRequest, activeSession = openedSession;
    panel.hidden = false;
    const status = el("p", "Loading teams and conversations…", "muted");
    status.setAttribute("role", "status");
    panel.append(el("h4", "Team handoff"), status);
    try {
      const [teams, sessions] = await Promise.all([
        api("/teams", undefined, "GET", signal), api("/sessions", undefined, "GET", signal),
      ]);
      if (mine !== previewRequest || signal?.aborted) return;
      if (activeSession && !sessions.some(session => session.id === activeSession.id)) sessions.unshift(activeSession);
      if (!teams.length || !sessions.length) {
        status.textContent = teams.length ? "Open a conversation to link this issue." : "Create a team in this workspace to hand off this issue.";
        return;
      }
      const current = sessions.find(session => session.id === activeSession?.id);
      const team = selectOptions([["", "Choose a team"], ...teams.map(item => [item.id, item.name])], current?.team_id || "");
      const conversation = selectOptions([["", "Choose a conversation"], ...sessions.map(item => [item.id, item.title])], current?.id || "");
      const target = el("div", undefined, "issue-handoff-fields");
      target.append(labeledControl("Team", team), labeledControl("Origin conversation", conversation));
      const enabled = () => Boolean(team.value && conversation.value);
      const actions = el("div", undefined, "issue-handoff-actions");
      let resultLink;
      const handoff = workbenchButton("Hand off to Team", async () => {
        status.textContent = "Checking the source and saving the task…";
        team.disabled = conversation.disabled = true;
        try {
          const result = await api("/source-control/issue/handoff", {
            url: issue.url, source_revision: issue.source_revision, team_id: team.value, origin_session: conversation.value,
          }, "POST", signal);
          if (mine !== previewRequest || signal?.aborted) return;
          const task = result.task;
          const state = result.created ? "Saved for " : result.refreshed ? "Source updated for " : "Already linked to ";
          status.textContent = state + task.team_name + (task.origin_title ? " · " + task.origin_title : "") + ".";
          resultLink?.remove();
          resultLink = workbenchButton("Open team task", () => {
            $("sourceControlDialog").close();
            return teamWorkbench.open(task.team_id, task.id);
          });
          actions.append(resultLink);
          if (task.origin_session === sessionId) showOrigin(sessionId);
        } catch (err) {
          if (mine === previewRequest && !signal?.aborted) status.textContent = err.message;
        } finally {
          team.disabled = conversation.disabled = false;
        }
      }, true, enabled);
      handoff.disabled = !enabled();
      team.onchange = conversation.onchange = () => { handoff.disabled = !enabled(); };
      actions.append(handoff);
      status.before(target, actions);
      status.textContent = "";
    } catch (err) {
      if (mine === previewRequest && !signal?.aborted) status.textContent = err.message;
    }
  }

  function clearOrigin() {
    originRequest++;
    clearTimeout(originTimer);
    originHost?.remove();
    originHost = originSnapshot = null;
  }

  async function showOrigin(id) {
    const mine = ++originRequest;
    clearTimeout(originTimer);
    if (!id || id !== sessionId) return;
    try {
      const tasks = await api("/sessions/" + encodeURIComponent(id) + "/issue-tasks");
      if (mine !== originRequest || id !== sessionId) return;
      const stamp = JSON.stringify(tasks);
      if (stamp !== originSnapshot || (tasks.length && !originHost?.isConnected)) {
        originSnapshot = stamp;
        originHost?.remove();
        if (!tasks.length) return;
        originHost = el("section", undefined, "issue-origin");
        originHost.setAttribute("aria-label", "GitHub issue tasks");
        for (const task of tasks) {
          const card = el("article", undefined, "tool-card issue-receipt");
          const title = el("strong", issueLabel(task));
          const result = task.result ? el("p", task.result, "issue-result") : null;
          const actions = el("div", undefined, "issue-handoff-actions");
          actions.append(workbenchButton("Open team task", () => teamWorkbench.open(task.team_id, task.id)), sourceLink(task));
          if (task.status === "awaiting_approval") {
            actions.prepend(workbenchButton("Open Coding chat", () => loadSession(task.to_session)));
          }
          card.append(title, el("p", task.team_name + " · " + statusLabel(task), "muted"));
          if (task.run_source_revision && task.run_source_revision !== task.source_revision) {
            card.append(el("p", "GitHub source updated since Coding started.", "muted"));
          }
          if (result) card.append(result);
          card.append(actions);
          originHost.append(card);
        }
        $("messages").append(originHost);
        $("welcome").classList.add("hidden");
      }
      if (tasks.some(task => ["queued", "running", "awaiting_approval", "cancelling"].includes(task.status))) {
        originTimer = setTimeout(() => showOrigin(id), 3500);
      }
    } catch {
      if (mine === originRequest && originHost?.isConnected) originTimer = setTimeout(() => showOrigin(id), 5000);
    }
  }

  async function draftPlannerRequest(task, dialog) {
    const draft = await api(taskPath(task) + "/planner-draft");
    dialog.close();
    await loadSession(draft.session_id);
    if (sessionId !== draft.session_id) return;
    const input = $("prompt");
    if (input.value.trim() && input.value.trim() !== draft.prompt
        && !window.confirm("Replace your unsent Planner draft with this issue?")) return;
    input.value = draft.prompt;
    input.dispatchEvent(new Event("input"));
    input.focus();
  }

  function decorateTask(item, task, board, dialog, update) {
    let host = item.querySelector(":scope > .issue-task-controls");
    if (!host) {
      host = el("div", undefined, "issue-task-controls");
      item.append(host);
    }
    const planner = board.members.some(member => member.role_id === "planner");
    const coding = board.members.some(member => member.role_id === "coding");
    const planMatches = board.plan?.issue_task_id === task.id && board.plan?.issue_source_revision === task.source_revision;
    const stamp = JSON.stringify([task.source_revision, task.run_source_revision, task.origin_session,
      task.status, board.plan?.id, board.plan?.status, planMatches, planner, coding]);
    if (host.dataset.snapshot === stamp) return;
    host.dataset.snapshot = stamp;

    const when = el("p", "Source updated " + new Date(task.issue.updated_at).toLocaleString());
    const revision = el("code", task.source_revision.slice(0, 12));
    revision.title = task.source_revision;
    when.append(" · ", revision, " · " + task.issue.state);
    host.replaceChildren(when);
    if (task.run_source_revision && task.run_source_revision !== task.source_revision) {
      const used = el("code", task.run_source_revision.slice(0, 12));
      used.title = task.run_source_revision;
      const previous = el("p", "Coding used source revision ");
      previous.append(used);
      host.append(previous);
    }

    const actions = el("div", undefined, "issue-handoff-actions");
    actions.append(sourceLink(task));
    if (task.origin_session) {
      actions.append(workbenchButton("Open origin conversation", () => {
        dialog.close();
        return loadSession(task.origin_session);
      }));
    }
    if (task.status === "queued") {
      if (planMatches && board.plan?.status === "approved" && coding) {
        actions.prepend(workbenchButton("Start Coding", async () => {
          await api(taskPath(task) + "/start-issue", {source_revision: task.source_revision, plan_id: board.plan.id});
          await update();
        }, true));
      } else {
        const message = !planMatches ? "Draft a Planner request for this issue revision."
          : board.plan.status === "approved" ? "Add a Coding member to start this issue."
            : "Approve the Planner proposal for this issue to start Coding.";
        host.append(el("p", message, "muted"));
      }
      if (planner) {
        actions.append(workbenchButton("Draft Planner request", () => draftPlannerRequest(task, dialog)));
      } else if (!planMatches) {
        host.append(el("p", "Add a Planner to draft the plan from this issue.", "muted"));
      }
    }
    host.append(actions);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && sessionId) showOrigin(sessionId);
  });

  return {reset, preview, showOrigin, clearOrigin, issueLabel, statusLabel, decorateTask};
})();
