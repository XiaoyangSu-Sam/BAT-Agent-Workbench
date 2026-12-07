"use strict";

const teamWorkbench = (() => {
  let lastTeam = "", timer = 0;
  let workspace = "", summary = [], activityTimer, activityRequest = 0, openRequest = 0, updateProgress, preferredTeam = "";
  let panel, content, heading, teamName, teamChooser, progress, tabs, backToTask, boardStatus;
  let state = null, origin = null, visiting = false, boardRequest = 0, boardTimer = 0, rosterRefresh = false;
  let previousBoard = "", returnFocus = "", returnScroll = 0, returnView = "assignments", assignmentMode = "map";
  let returnMapScroll = [0,0];
  const roleName = id => agentWorkbench.all().find(agent => agent.id === id)?.name || id;
  const profileName = actor => roleName(actor.profile_id || actor.role_id);
  const approvalCount = team => team.active.filter(actor => actor.status === "awaiting_approval").length +
    (team.plan_status === "awaiting_user" ? 1 : 0);
  const needsAttention = team => team.question_count || approvalCount(team);
  const countLabel = (count, noun) => count + " " + noun + (count === 1 ? "" : "s");
  const memberLabel = member => {
    const profile = profileName(member), role = roleName(member.role_id);
    return profile !== role ? profile + " · " + role : profile;
  };
  function memberSubtitle(member) {
    const prefix = sidebarTeams.find(team => team.id === member.team_id)?.name + " / ";
    const title = member.title.startsWith(prefix) ? member.title.slice(prefix.length) : member.title;
    return member.assignment?.trim().split(/\r?\n/,1)[0].slice(0,160) ||
      ([profileName(member), roleName(member.role_id), memberLabel(member)].includes(title) ? "" : title);
  }
  const visible = () => Boolean(panel && !panel.hidden);
  const visibleTeam = () => visible() ? state?.id : null;
  const taskStatus = status => statuses[status] || (status === "queued" ? "Queued" : status);
  const timeLabel = timestamp => new Date(timestamp * 1000).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
  const taskTitle = task => task.issue ? "#" + task.issue.number + " " + task.issue.title : task.prompt;
  const teamPath = id => "/teams/" + encodeURIComponent(id);

  function syncSidebarAttention() {
    for (const node of $("sessions").querySelectorAll("[data-team-attention]")) {
      const team = summary.find(item => item.id === node.dataset.teamAttention);
      const approvals = team && approvalCount(team);
      node.textContent = [team?.question_count && countLabel(team.question_count, "question"),
        approvals && countLabel(approvals, "approval") + " needed"].filter(Boolean).join(" · ");
    }
  }

  function paintBadge(unavailable = false) {
    const badge = $("teamActivityButton");
    const working = summary.filter(team => team.active.length);
    const waiting = summary.filter(needsAttention);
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
      const questions = waiting.reduce((n, team) => n + (team.question_count || 0), 0);
      const approvals = waiting.reduce((n, team) => n + approvalCount(team), 0);
      state = "waiting";
      label = questions ? [countLabel(questions, "question"), approvals && countLabel(approvals, "approval")].filter(Boolean).join(" · ") :
        pending.length === 1 ? "Approval needed · " + profileName(pending[0]) : "Team approval needed";
    } else if (actors.length) {
      state = "working"; label = actors.length + " agents working";
      if (actors.length === 1) label = (actors[0].status === "cancelling" ? "Stopping · " : "Working · ") + profileName(actors[0]);
    }
    badge.dataset.state = state;
    const activity=badge.querySelector(".team-badge-activity");
    if (activity.textContent !== label) activity.textContent = label;
    badge.title = unavailable ? "Team activity could not be refreshed" : [label, ...working.map(team =>
      team.name + " · " + team.active.map(actor => profileName(actor) + " (" + statuses[actor.status] + ")").join(", "))].join("\n");
    badge.setAttribute("aria-label", "Team queue · " + label);
  }

  async function pollActivity() {
    clearTimeout(activityTimer);
    const mine = ++activityRequest, key = workspace;
    if (!key || document.hidden) return;
    try {
      const result = await api("/teams/activity?workspace=" + encodeURIComponent(key));
      if (mine !== activityRequest || key !== result.workspace) return;
      const counts=JSON.stringify(result.teams.map(team=>[team.id,team.counts]));
      const previous=JSON.stringify(summary.map(team=>[team.id,team.counts]));
      summary = result.teams;
      paintBadge();
      updateProgress?.();
      syncSidebarAttention();
      if (visible()) updateWorkspaceProgress();
      if (sessionListWorkspace===key && counts!==previous && !rosterRefresh) {
        rosterRefresh=true;
        listSessions().catch(err=>error(err.message)).finally(()=>{rosterRefresh=false;});
      }
    } catch {
      if (mine === activityRequest) { paintBadge(true); updateProgress?.(true); }
    } finally {
      if (mine === activityRequest && !document.hidden) activityTimer = setTimeout(pollActivity, summary.some(t => t.active.length) ? 1600 : 4000);
    }
  }
  function workspaceChanged() {
    if (workspace === config.workspace) return;
    closeWorkspace();
    state = origin = null; backToTask.hidden = true;
    workspace = config.workspace; summary = []; preferredTeam = lastTeam = ""; updateProgress = null;
    if ($("teamsDialog").open) $("teamsDialog").close();
    paintBadge(); pollActivity();
  }

  function renderProgress(host, team, unavailable, navigate, pendingQuestions) {
    const pendingTaskCount=pendingQuestions?.filter(question=>question.task_id).length || 0;
    const questions=pendingQuestions?.length ?? team?.question_count ?? 0;
    const stamp = JSON.stringify([team, unavailable, team?.active.map(profileName),pendingTaskCount,questions]);
    if (host.dataset.snapshot === stamp) return;
    host.dataset.snapshot = stamp;
    host.replaceChildren();
    if (!navigate) host.append(el("h3", "Team progress"));
    if (unavailable || !team) { host.append(el("p", unavailable ? "Team status unavailable" : "Loading team progress…")); return; }
    const total = Object.values(team.counts).reduce((a, b) => a + b, 0), done = team.counts.completed || 0;
    const label = total ? done + " of " + total + " recorded tasks completed" : "No recorded tasks yet";
    host.append(el("p", label));
    if (total) {
      const bar = el("progress"); bar.max = total; bar.value = done; bar.setAttribute("aria-label", label); host.append(bar);
    }
    const inactive = ["blocked", "failed", "cancelled", "interrupted"].filter(state => team.counts[state])
      .map(state => team.counts[state] + " " + taskStatus(state).toLowerCase());
    const otherInput=(team.counts.needs_input||0)-pendingTaskCount;
    if(otherInput>0)inactive.unshift(countLabel(otherInput,"task")+" ended needing input");
    if (inactive.length) host.append(el("p", inactive.join(" · "), "team-outcomes"));
    if (team.plan_status === "awaiting_user") host.append(el("p", "Plan awaiting your approval", "team-attention"));
    if (questions) host.append(el("p", countLabel(questions, "open question"), "team-attention"));
    for (const actor of team.active) {
      const row = el("div", undefined, "team-actor");
      row.append(el("strong", profileName(actor)), el("span", taskStatus(actor.status)),
        workbenchButton("Open chat", navigate ? () => navigate(actor.session_id) :
          async () => { $("teamsDialog").close(); await loadSession(actor.session_id); }));
      row.dataset.state = actor.status; host.append(row);
    }
  }
  async function manage(preferredId, preferredTask, preferredPlan) {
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
      lastTeam = team.id; pollActivity(); await listSessions(); await manage(team.id);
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
      let snapshot = data;
      updateProgress = unavailable => renderProgress(progress, summary.find(t => t.id === id), unavailable, null, snapshot.pending_questions);
      updateProgress();
      pollActivity();
      const records = new Map();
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
          record("message-" + msg.id, msg.kind === "operator_answer" ? "Answer · You" :
            "Message · " + (sender ? profileName(sender) : "Team"), msg.content);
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
      const openBoard = workbenchButton("Open team overview", async () => {
        dialog.close();
        await open(id, null, "assignments");
      });
      board.replaceChildren(openBoard, progress, el("h3", "Member conversations"), chats, actors, labeledControl("Task or message", text),
        compose, el("h3", "Team activity"), commands, history);
      paint(data);
      const target = records.get("task-" + targetTask) || (id === chosen && records.get("plan-" + preferredPlan));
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

  function closeWorkspace() {
    boardRequest++;
    clearTimeout(boardTimer);
    if (!panel) return;
    panel.hidden = true;
    $("chatPanel").classList.remove("showing-team");
    $("chatPanel").setAttribute("aria-label","Chat");
  }

  function beforeConversation() {
    closeWorkspace();
    if (!visiting) { origin=null; state=null; backToTask.hidden=true; }
  }

  function recordOrigin() {
    const chat=$("messages"), prompt=$("prompt");
    saveComposerDraft();saveComposerSelection();
    return {id:sessionId, workspace, project:chatProjects.filter(), role:$("rolePicker").value,
      scroll:chat.scrollTop, atEnd:followChatEnd, approval:draftApprovalMode, skills:[...selectedSkills],
      attach:$("attachFile").checked, promptFocused:document.activeElement===prompt,
      selection:draftSelections.get(composerDraftKey)};
  }
  async function restoreOrigin() {
    const saved=origin;
    if (!saved || saved.workspace!==workspace) return;
    closeWorkspace();
    state=origin=null;backToTask.hidden=true;
    if (chatProjects.filter()!==saved.project) await chatProjects.selectFilter(saved.project);
    if(saved.selection)draftSelections.set(draftKey(saved.id),saved.selection);
    if (saved.id!==sessionId || !saved.id && saved.role!==$("rolePicker").value) {
      await loadSession(saved.id, saved.role);
    } else renderSessions();
    if (workspace!==saved.workspace || sessionId!==saved.id) return;
    if (!saved.id) draftApprovalMode=saved.approval;
    selectedSkills=new Set(saved.skills);$("attachFile").checked=saved.attach;updateContext();renderApprovalMode();
    refreshComposer();
    followChatEnd=saved.atEnd;
    if (saved.atEnd) scrollChat();
    else $("messages").scrollTop=saved.scroll;
    if (saved.promptFocused || !saved.id || $("prompt").value) $("prompt").focus({preventScroll:true});
    else $("conversationTitle").focus({preventScroll:true});
    restoreComposerSelection();
  }
  async function visitMember(id) {
    if (submitting) return;
    visiting=true;
    const opening=loadSession(id);
    visiting=false;
    backToTask.textContent=state?.task ? "Back to team task" : "Back to team";
    backToTask.hidden=false;
    await opening;
  }
  async function answerInChat(question) {
    await visitMember(question.session_id);
    if(!visible() && sessionId===question.session_id)questionCards.focus(question.run_id);
  }

  function updateWorkspaceProgress() {
    renderProgress(progress, summary.find(team=>team.id===state?.id), false, visitMember,state?.pendingQuestions);
  }
  function who(board, id, fallback) {
    const member = [...board.members, ...(board.participants || [])].find(item=>item.id===id);
    return member ? memberLabel(member) : fallback;
  }
  function assignmentParties(board, task) {
    const direct=task.to_session && task.from_session===task.to_session;
    return [direct?"Direct chat":who(board,task.from_session,task.issue && !task.from_session?"GitHub issue":"Former member"),
      who(board,task.to_session,task.to_session?"Former member":"Unassigned")];
  }
  function taskStep(task) {
    const status=taskStatus(task.status);
    if (task.status==="queued" && task.issue) return "Awaiting assignment";
    const step=task.latest_step, tool=toolLabels[step?.name]||step?.name;
    if (task.status==="awaiting_approval" && step?.type==="approval_required" && tool) return "Approval needed · "+tool;
    if (task.status==="running") {
      if (step?.type==="tool_started" && tool) return "Running · "+tool;
      if (step?.type==="tool_result" && tool) return "Tool returned · "+tool;
      if (step?.type==="team_delegated" && step.role_id) return "Handed off to "+roleName(step.role_id);
    }
    return status;
  }
  function selectTask(id) {
    if (!state.task) {
      returnFocus=document.activeElement?.dataset.boardKey || "task-"+id;
      returnScroll=content.scrollTop;
      returnView=state.view;
      const map=content.querySelector(".team-assignment-map");
      returnMapScroll=[map?.scrollLeft||0,map?.scrollTop||0];
    }
    return open(state.id,id,"assignments");
  }
  async function backToQueue() {
    const selected=returnFocus, scroll=returnScroll;
    await open(state.id,null,returnView);
    content.scrollTop=scroll;
    content.querySelector(".team-assignment-map")?.scrollTo(...returnMapScroll);
    content.querySelector('[data-board-key="'+selected+'"]')?.focus({preventScroll:true});
  }
  function boardButton(text, key, action) {
    const button=workbenchButton(text,async()=>{
      try{await action();}catch(err){boardStatus.textContent=err.message;}
    });
    button.dataset.boardKey=key;
    return button;
  }
  function assignmentRow(board, task, depth) {
    const [from,to]=assignmentParties(board,task);
    const row=boardButton(undefined,"task-"+task.id,()=>selectTask(task.id));
    row.className="assignment-row";
    row.style.setProperty("--assignment-depth",String(Math.min(depth,3)));
    const route=el("span",undefined,"assignment-route");
    route.append(el("span",from),el("span","→","assignment-arrow"),el("strong",to));
    const status=el("span",taskStep(task),"assignment-status");status.dataset.state=task.status;
    row.append(route,el("span",taskTitle(task),"assignment-title"),status);
    return row;
  }
  function assignmentMapNode(board, task, depth) {
    const row=assignmentRow(board,task,depth);
    row.classList.add("assignment-node");
    row.dataset.state=task.status;
    const route=row.querySelector(".assignment-route");
    const [from,to]=assignmentParties(board,task);
    route.replaceChildren(workbenchIcon(task.role_id==="coding"?"code":"agent"),el("strong",to));
    const sender=el("small","From "+from,"assignment-from");
    row.insertBefore(sender,row.lastElementChild);
    return row;
  }
  function assignments(board, map) {
    const list=el("div",undefined,map?"team-assignment-map":"assignment-list");
    if(!board.tasks.length) {
      list.append(el("p","No assignments yet.","muted"));
      return list;
    }
    const children=new Map(), taskIds=new Set(board.tasks.map(task=>task.id));
    for(const task of board.tasks) {
      const parent=taskIds.has(task.parent_task_id)?task.parent_task_id:null;
      if(!children.has(parent)) children.set(parent,[]);
      children.get(parent).push(task);
    }
    const seen=new Set();
    function append(task,depth,container) {
      if(seen.has(task.id))return;
      seen.add(task.id);
      if(map) {
        const branch=el("li",undefined,"assignment-branch");
        branch.append(assignmentMapNode(board,task,depth));
        container.append(branch);
        const descendants=el("ul",undefined,"assignment-children");
        for(const child of children.get(task.id)||[])append(child,depth+1,descendants);
        if(descendants.childElementCount)branch.append(descendants);
      } else {
        container.append(assignmentRow(board,task,depth));
        for(const child of children.get(task.id)||[])append(child,depth+1,container);
      }
    }
    const roots=new Map();
    const forest=map?el("div",undefined,"assignment-forest"):null;
    if(forest)list.append(forest);
    function appendRoot(task) {
      if(seen.has(task.id))return;
      if(!map){append(task,0,list);return;}
      const source=task.to_session && task.from_session===task.to_session?"direct-chat":task.from_session;
      if(!roots.has(source)) {
        const from=assignmentParties(board,task)[0];
        const sender=el("div",undefined,"assignment-source");
        sender.append(workbenchIcon("branch"),el("strong",from));
        const group=el("div",undefined,"assignment-tree");
        const branches=el("ul",undefined,"assignment-children");
        group.append(sender,branches);forest.append(group);
        roots.set(source,branches);
      }
      append(task,0,roots.get(source));
    }
    for(const task of children.get(null)||[])appendRoot(task);
    for(const task of board.tasks)appendRoot(task);
    return list;
  }
  function originalHandoff(task,message) {
    return task && message.kind!=="operator_answer" && message.run_id && message.task_id===task.id &&
      message.from_session===task.from_session && message.to_session===task.to_session && message.content===task.prompt;
  }
  function coordination(board, preview=false) {
    const activity=el("section",undefined,"coordination-records");
    const header=el("div",undefined,"team-section-heading");
    header.append(el("h2",preview?"Recent activity":"Team activity"));
    if(preview)header.append(boardButton("View all","all-activity",()=>open(board.id,null,"coordination")));
    activity.append(header);
    const byTask=new Map(board.tasks.map(task=>[task.id,task]));
    const pendingByRun=new Map((board.pending_questions||[]).map(question=>[question.run_id,question]));
    const handoffTimes=new Map();
    const messages=board.messages.filter(message=>{
      const task=byTask.get(message.task_id);
      if(originalHandoff(task,message) && !handoffTimes.has(task.id)) {
        handoffTimes.set(task.id,message.created);
        return false;
      }
      const pending=pendingByRun.get(message.run_id);
      const questionReport=pending && task && pending.task_id===task.id && message.from_session===pending.session_id &&
        message.content===task.result;
      return !(questionReport && (message.content.trim()===pending.question || preview && message.content.includes(pending.question)));
    });
    const records=[
      ...board.tasks.map(task=>({task,time:handoffTimes.get(task.id)??task.created})),
      ...messages.map(message=>({message,time:message.created})),
      ...(board.pending_questions||[]).map(question=>({question,time:question.created}))
    ].sort((a,b)=>b.time-a.time);
    for(const {task,message,question,time} of (preview?records.slice(0,3):records)) {
      if(question) {
        const row=boardButton(undefined,"activity-question-"+question.run_id,()=>answerInChat(question));
        row.className="coordination-row";
        const label=el("span",undefined,"coordination-label");
        label.append(el("strong",memberLabel(question)), " asked for your input",el("span",question.question,"coordination-content"));
        row.append(el("time",timeLabel(time)),label);activity.append(row);
        continue;
      }
      const key=task?"activity-task-"+task.id:"message-"+message.id;
      const actors=task?assignmentParties(board,task):
        [who(board,message.from_session,"Former member"),who(board,message.to_session,message.to_session?"Former member":"Whole team")];
      const recipient=message && [message.to_session,message.from_session].find(id=>board.members.some(member=>member.id===id));
      const linked=task?.id||message?.task_id;
      const related=message && byTask.get(linked);
      const answer=message?.kind==="operator_answer";
      const report=!answer && related && message.run_id && message.from_session===related.to_session;
      const action=linked?()=>selectTask(linked):recipient?()=>visitMember(recipient):null;
      const row=action?boardButton(undefined,key,action):el("div");
      row.className="coordination-row";
      const label=el("span",undefined,"coordination-label");
      if(answer)label.append(el("strong","You")," answered ",el("strong",actors[0]));
      else if(task && task.to_session && task.from_session===task.to_session)label.append(el("strong",actors[1])," received a direct request");
      else if(report && message.from_session===message.to_session)label.append(el("strong",actors[0])," reported back");
      else label.append(el("strong",actors[0]),task?" assigned to ":report?" reported to ":" messaged ",el("strong",actors[1]));
      label.append(el("span",task?taskTitle(task):message.content,"coordination-content"));
      const reportStatus=report && message.run_id===related.run_id?taskStatus(related.status):"Status reported";
      const status=el("span",task?taskStep(task):answer?"Answer recorded":report?reportStatus:"Message sent","assignment-status");
      status.dataset.state=(task || (report && related))?.status || "message";
      row.append(el("time",timeLabel(time)),label,status);
      activity.append(row);
    }
    if(!records.length)activity.append(el("p","No handoffs or team messages yet.","muted"));
    return activity;
  }
  function teamOverview(board, team) {
    const overview=el("section",undefined,"team-overview");
    overview.setAttribute("aria-label","Team overview");
    const grid=el("div",undefined,"team-overview-grid");
    const card=el("section",undefined,"team-assignments-card");
    const header=el("div",undefined,"team-section-heading"), modes=el("div",undefined,"assignment-mode");
    modes.setAttribute("role","group");modes.setAttribute("aria-label","Assignment view");
    const drawing=el("div",undefined,"assignment-drawing");
    function showMode(mode) {
      assignmentMode=mode;
      for(const button of modes.children)button.setAttribute("aria-pressed",String(button.dataset.mode===mode));
      drawing.replaceChildren(assignments(board,mode==="map"));
    }
    for(const [mode,label] of [["map","Map"],["list","List"]]) {
      const choice=boardButton(label,"view-"+mode,()=>showMode(mode));
      choice.dataset.mode=mode;modes.append(choice);
    }
    showMode(assignmentMode);
    header.append(el("h2","Assignments"),modes);
    card.append(header,drawing,progress);grid.append(card);

    const attention=el("aside",undefined,"team-pending");
    attention.setAttribute("aria-label","Pending questions and approvals");
    function pendingCard(kind,title,byline,actionLabel,key,action) {
      const item=el("article",undefined,"team-input-card");
      const kindLabel=el("span",undefined,"team-input-kind");
      kindLabel.append(workbenchIcon("issue"),kind);
      item.append(kindLabel,el("h3",title),el("p",byline));
      const button=boardButton(actionLabel,key,action);button.classList.add("primary");button.classList.remove("secondary");
      item.append(button);attention.append(item);
    }
    for(const q of board.pending_questions||[]) {
      pendingCard("Needs your input",q.question,"Asked by "+memberLabel(q),"Answer in chat","answer-"+q.run_id,
        ()=>answerInChat(q));
    }
    if(board.plan?.status==="awaiting_user") {
      pendingCard("Plan approval","Review the proposed plan",board.plan.scope||board.plan.content,
        "Review plan","review-plan",()=>manage(board.id,null,board.plan.id));
    }
    for(const actor of team?.active||[]) {
      if(actor.status!=="awaiting_approval")continue;
      pendingCard("Approval needed","Review a requested action","Requested by "+memberLabel(actor),
        "Review approval","review-"+actor.run_id,()=>visitMember(actor.session_id));
    }
    if(attention.childElementCount)grid.append(attention);
    overview.append(grid,coordination(board,true));
    return overview;
  }
  function taskDetail(board, task) {
    const detail=el("section",undefined,"assignment-detail"), header=el("div",undefined,"assignment-detail-heading");
    const [from,to]=assignmentParties(board,task);
    const title=el("h2",taskTitle(task));title.tabIndex=-1;
    const status=el("p",taskStep(task),"assignment-status");status.dataset.state=task.status;
    header.append(title,el("p",from+" → "+to,"muted"),status);
    if(task.to_session && board.members.some(member=>member.id===task.to_session)) {
      header.append(boardButton("Open member chat","open-member",()=>visitMember(task.to_session)));
    }
    detail.append(boardButton("← Back to team queue","back-queue",backToQueue),header);
    if(task.parent_task_id)detail.append(boardButton("Open parent assignment","parent-task",()=>selectTask(task.parent_task_id)));
    if(task.result) {
      const result=el("details",undefined,"team-record");
      result.append(el("summary","Result"),el("pre",task.result));detail.append(result);
    }
    const timeline=el("div",undefined,"assignment-timeline");
    const sequence=el("ol");sequence.dataset.taskId=task.id;sequence.dataset.runId=task.run_id||"";
    sequence.dataset.assigned=board.messages.find(msg=>originalHandoff(task,msg))?.created??task.created;
    timeline.append(el("h3","Task timeline"),sequence);
    detail.append(timeline);
    if(task.issue && window.issueHandoff)window.issueHandoff.decorateTask(detail,task,board,$("teamsDialog"),refreshWorkspace);
    return detail;
  }
  function timelineLabel(event) {
    const data=event.data, tool=toolLabels[data.name]||data.name;
    if (event.type==="team_delegated") return ["Handoff assigned",roleName(data.role_id)];
    if (event.type==="team_approval_required") return ["Member requested approval",roleName(data.role_id)];
    if (event.type==="approval_required") return ["Approval requested",tool];
    if (event.type==="approval_resolved") return [data.superseded?"Approval superseded":data.approved?"Approval granted":"Approval declined"];
    if (event.type==="tool_started") return ["Tool started",tool];
    if (event.type==="tool_result") return [data.ok && data.result?.ok!==false && !data.result?.timed_out &&
      (!Number.isInteger(data.result?.exit_code)||data.result.exit_code===0)?"Tool completed":"Tool failed",tool];
    if (event.type==="run_started") return ["Started"];
    if (event.type==="completed") return ["Completed"];
    if (event.type==="needs_input"||event.type==="blocked") return [taskStatus(event.type), data.message];
    if (event.type==="cancelled") return ["Stopped"];
    if (event.type==="error") return ["Failed",data.message];
  }
  async function updateTimeline(task, mine) {
    const host=content.querySelector(".assignment-timeline ol");
    if(!host)return;
    let run, after=Number(host.dataset.after||0);
    if(!host.childElementCount) {
      const created=el("li");
      created.append(el("time",timeLabel(Number(host.dataset.assigned))),el("strong",task.to_session?"Task assigned":"Issue added"));
      host.append(created);
    }
    if(!task.run_id)return;
    do {
      run=await api("/runs/"+encodeURIComponent(task.run_id)+"?after="+after);
      if(mine!==boardRequest || !host.isConnected)return;
      host.querySelector(".assignment-run-state")?.remove();
      for(const event of run.events) {
        const label=timelineLabel(event);
        if(label){
          const row=el("li");row.append(el("time",timeLabel(event.time)),el("strong",label[0]));
          if(label[1])row.append(el("span",label[1],"muted"));
          host.append(row);
        }
        if(["error","cancelled","completed","needs_input","blocked"].includes(event.type))host.dataset.terminalEvent=event.type;
        after=event.seq;
      }
      host.dataset.after=String(after);
      if(["interrupted","failed","cancelled","needs_input","blocked"].includes(run.status) && !host.dataset.terminalEvent) {
        host.append(el("li",taskStatus(run.status),"assignment-run-state"));
      }
    } while (run.events.length===200);
  }
  async function refreshWorkspace() {
    clearTimeout(boardTimer);
    if(!visible() || !state)return;
    const mine=++boardRequest, {id,task,view}=state;
    try {
      const board=await api(teamPath(id)+(task?"?task_id="+encodeURIComponent(task):""));
      if(mine!==boardRequest)return;
      heading.textContent=board.name;
      teamName.textContent=countLabel(board.members.length,"member");
      const teamOptions=JSON.stringify(sidebarTeams.map(item=>[item.id,item.name]));
      if(teamChooser.dataset.options!==teamOptions) {
        teamChooser.replaceChildren(...sidebarTeams.map(item=>new Option(item.name,item.id)));
        teamChooser.dataset.options=teamOptions;
      }
      teamChooser.value=id;
      teamChooser.hidden=teamChooser.options.length<2;
      state.pendingQuestions=board.pending_questions;
      updateWorkspaceProgress();
      for(const [id,tab] of tabs)tab.setAttribute("aria-pressed",String(view===id));
      const selected=board.tasks.find(item=>item.id===task);
      const team=summary.find(item=>item.id===id);
      const stamp=JSON.stringify([id,task,view,board.members,board.participants,board.tasks,board.messages,board.plan,
        board.pending_questions,team?.active]);
      if(stamp!==previousBoard){
        const key=document.activeElement?.dataset.boardKey, scroll=content.scrollTop;
        const map=content.querySelector(".team-assignment-map");
        const mapScroll=[map?.scrollLeft||0,map?.scrollTop||0];
        const sequence=content.querySelector(".assignment-timeline ol");
        if(!selected && view==="assignments")content.replaceChildren(teamOverview(board,team));
        else content.replaceChildren(progress, selected?taskDetail(board,selected):coordination(board));
        content.querySelector(".team-assignment-map")?.scrollTo(...mapScroll);
        if (selected && sequence?.dataset.taskId===selected.id && sequence.dataset.runId===(selected.run_id||""))
          content.querySelector(".assignment-timeline ol").replaceWith(sequence);
        content.scrollTop=scroll;
        if(key)[...content.querySelectorAll("[data-board-key]")].find(node=>node.dataset.boardKey===key)?.focus({preventScroll:true});
        previousBoard=stamp;
      }
      boardStatus.textContent="";
      if(selected)await updateTimeline(selected,mine);
    } catch(err) {
      if(mine===boardRequest)boardStatus.textContent=err.message;
    } finally {
      if(mine===boardRequest && visible())boardTimer=setTimeout(refreshWorkspace,3500);
    }
  }
  async function open(preferredId, preferredTask, view) {
    const key=workspace;
    const current=sessionRecords.find(s=>s.id===sessionId)||openedSession;
    let id=preferredId||state?.id||current?.team_id||preferredTeam||lastTeam;
    if(!id)id=(await api("/teams"))[0]?.id;
    if(key!==workspace)return;
    if(!id)return manage();
    if(!origin)origin=recordOrigin();
    const next={id,task:preferredTask||null,view:view||(preferredTask?"assignments":"coordination")};
    if(state?.id!==next.id){
      returnView="assignments";returnFocus="";returnScroll=0;
      heading.textContent=sidebarTeams.find(team=>team.id===id)?.name || "Team workspace";
      teamName.textContent="";
      boardStatus.textContent="";
    }
    if(state?.id!==next.id || state?.task!==next.task || state?.view!==next.view) {
      content.replaceChildren();
      previousBoard="";
      content.scrollTop=0;
    }
    state=next;
    updateWorkspaceProgress();
    panel.hidden=false;backToTask.hidden=true;
    $("workArea").classList.remove("history-open");
    $("chatPanel").classList.add("showing-team");
    $("chatPanel").setAttribute("aria-label","Team workspace");
    lastTeam=id;
    renderSessions();
    await refreshWorkspace();
    if(state===next && (preferredTask || !view)) {
      (content.querySelector(".assignment-detail h2") || heading).focus({preventScroll:true});
    }
  }

  function init() {
    const chat=$("chatPanel"), badge=$("teamActivityButton");
    badge.removeAttribute("aria-haspopup");badge.setAttribute("aria-controls","teamWorkspace");
    badge.replaceChildren(workbenchIcon("team"),el("span","Team queue"),el("span","","team-badge-activity"));
    backToTask=workbenchButton("Back to team",()=>state && open(state.id,state.task,state.view));
    backToTask.hidden=true;
    chat.querySelector(".hub-heading-actions").prepend(backToTask);
    $("conversationTitle").tabIndex=-1;
    panel=el("section",undefined,"team-workspace");panel.id="teamWorkspace";panel.hidden=true;
    panel.setAttribute("aria-labelledby","teamWorkspaceTitle");
    const nav=el("div",undefined,"team-workspace-nav");
    teamChooser=el("select");teamChooser.hidden=true;
    teamChooser.setAttribute("aria-label","Current team");
    teamChooser.onchange=()=>open(teamChooser.value,null,"assignments").catch(err=>{boardStatus.textContent=err.message;});
    const teamActions=el("div",undefined,"team-nav-actions");
    teamActions.append(teamChooser,boardButton("Manage team","manage-team",()=>manage(state.id,state.task)));
    nav.append(boardButton("← Back to conversation","back-conversation",restoreOrigin),teamActions);
    const overview=el("div",undefined,"team-workspace-overview");
    heading=el("h1");heading.id="teamWorkspaceTitle";heading.tabIndex=-1;
    teamName=boardButton("Members","team-members",async()=>{
      await manage(state.id);
      const chatList=$("teamBoard")?.querySelector(".team-chats");
      chatList?.scrollIntoView({block:"center"});
      chatList?.querySelector("button")?.focus({preventScroll:true});
    });
    teamName.title="View team members";
    teamName.classList.add("team-member-count");
    const titleRow=el("div",undefined,"team-title-row"), emblem=el("span",undefined,"team-emblem");
    emblem.append(workbenchIcon("branch"));
    titleRow.append(emblem,heading,teamName);
    progress=el("section",undefined,"team-progress");
    const tabBar=el("div",undefined,"team-workspace-tabs");
    tabBar.setAttribute("role","group");tabBar.setAttribute("aria-label","Team views");
    tabs=new Map([["assignments","Assignments"],["coordination","Coordination"]].map(([id,label])=>
      [id,workbenchButton(label,()=>open(state.id,null,id))]));
    tabBar.append(...tabs.values());
    boardStatus=el("div",undefined,"team-workspace-error");boardStatus.setAttribute("role","status");
    overview.append(titleRow,tabBar,boardStatus);
    content=el("div",undefined,"team-workspace-content");
    panel.append(nav,overview,content);chat.append(panel);
    $("teamsButton").onclick = () => open(undefined,null,"assignments").catch(e => error(e.message));
    badge.onclick = () => {
      const current=openedSession||sessionRecords.find(item=>item.id===sessionId);
      const currentTeam=visibleTeam()||current?.team_id;
      const waiting=summary.filter(needsAttention);
      const target=waiting.length && !waiting.some(team=>team.id===currentTeam)?waiting[0].id:currentTeam||preferredTeam;
      open(target||undefined,null,"assignments").catch(e => error(e.message));
    };
    document.addEventListener("visibilitychange", () => {pollActivity();if(!document.hidden && visible())refreshWorkspace();});
  }
  function showHandoff(type, data) {
    const pending = type === "team_approval_required";
    const item = el("div", undefined, "tool-card");
    item.append(el("p", pending ? data.role_id + " needs approval for " + data.name
                                : "Assigned to " + data.role_id));
    item.append(workbenchButton("Open " + data.role_id + " chat", () => loadSession(data.session_id)),
      workbenchButton("Open team board", () => open(data.team_id,data.task_id)));
    $("messages").append(item); $("welcome").classList.add("hidden"); scrollChat();
  }
  return {init, open, showHandoff, workspaceChanged, beforeConversation, visible, visibleTeam, memberLabel,
    memberSubtitle, syncSidebarAttention};
})();
