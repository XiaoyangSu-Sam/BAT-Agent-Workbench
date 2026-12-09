"use strict";
const $=id=>document.getElementById(id), token=document.querySelector('meta[name="harness-token"]').content;
let config,sessionId=null,runId=null,after=0,generation=0,approvalId,events=[],busy=false,selectedSkills=new Set();
let skillsScope = "", skillsRequest = 0;
let sessionRecords=[], sidebarTeams=[];
let sessionListRequest=0, sessionListWorkspace="";
let historyStamp="";
const expandedTeams = new Set();
let openedSession=null;
let draftApprovalMode = null;
let composerDraftKey = "";
const draftSelections = new Map();
function newChatRoleKey() {
 return "bat.newChatRole." + JSON.stringify([config.workspace, chatProjects.draftProject()]);
}
function draftKey(id) {
 const owner = id ? [config.workspace, id] : [config.workspace, null, chatProjects.draftProject()];
 return "bat.composer." + JSON.stringify(owner);
}
function saveComposerDraft() {
 if (!composerDraftKey) return;
 const value = $("prompt").value;
 if (value) sessionStorage.setItem(composerDraftKey, value);
 else sessionStorage.removeItem(composerDraftKey);
}
function saveComposerSelection() {
 if (!composerDraftKey) return;
 const {selectionStart, selectionEnd, selectionDirection, scrollTop} = $("prompt");
 draftSelections.set(composerDraftKey, {selectionStart, selectionEnd, selectionDirection, scrollTop});
}
function restoreComposerSelection() {
 const selection = draftSelections.get(composerDraftKey);
 if (!selection) return;
 $("prompt").setSelectionRange(selection.selectionStart, selection.selectionEnd, selection.selectionDirection);
 $("prompt").scrollTop = selection.scrollTop;
}
function openComposerDraft(id, role) {
 const key = draftKey(id);
 if (key !== composerDraftKey) {
  saveComposerDraft();
  saveComposerSelection();
  composerDraftKey = key;
  $("prompt").value = sessionStorage.getItem(key) || "";
  refreshComposer();
  restoreComposerSelection();
 }
 if (!id) sessionStorage.setItem(newChatRoleKey(), role);
}
function adoptDraftSession(created) {
 if (composerDraftKey) sessionStorage.removeItem(composerDraftKey);
 sessionId = created.id;
 openedSession = created;
 draftApprovalMode = null;
 composerDraftKey = draftKey(sessionId);
 saveComposerDraft();
 rememberSession(sessionId);
}
let savingApprovalMode = false;
const approvalDescriptions = {
 all: "Ask before editing files or running code",
 execution: "Allow workspace edits and ask before running code",
 trusted: "Allow workspace edits and execution in this conversation"
};
const toolCards=new Map(),changedPaths=new Set();
const statuses={ready:"Ready",running:"Running",submitting:"Sending",awaiting_approval:"Awaiting approval",needs_input:"Needs your input",blocked:"Blocked",completed:"Completed",failed:"Failed",cancelled:"Stopped",interrupted:"Previous task interrupted",cancelling:"Stopping"};
function setRunStatus(state) {
 const badge = $("runStatus"), label = statuses[state] || state;
 badge.dataset.state = state;
 if (badge.textContent !== label) badge.textContent = label;
 badge.title = $("agentName").textContent + " · " + label;
 badge.setAttribute("aria-label", badge.title);
}
const toolLabels={list_available_skills:"List importable Skills",install_skills:"Install Skills",write_skill_file:"Write Skill file",list_files:"Explore files",read_file:"Read file",search_files:"Search code",web_search:"Search the web",write_file:"Write file",edit_file:"Edit code",run_command:"Run command",run_python_script:"Run Python",run_notebook:"Run notebook",list_skills:"List Skills",read_skill:"Read Skill",read_skill_resource:"Read Skill resource",draft_product_feedback:"Product feedback draft",save_request_checklist:"Save request checklist"};
Object.assign(toolLabels, {git_status:"Inspect Git", git_preview:"Prepare Git review", git_apply:"Apply reviewed Git operation",
 read_github_issue:"Read GitHub issue", computer_open:"Open browser", computer_observe:"Observe browser", computer_act:"Use browser control",
 computer_wait:"Wait for browser result", computer_download:"Save browser download", assemble_team:"Assemble team"});
const searchProviderNames = {searxng: "SearXNG", brave: "Brave Search"};
async function api(path,body,method=body===undefined?"GET":"POST",signal){
 const upload=body instanceof File;
 const revision=path==="/config"||path==="/workspace/state"?null:config?.workspace_revision;
 const headers={"Content-Type":upload?"application/zip":"application/json","X-Harness-Token":token};
 if(revision)headers["X-BAT-Workspace-Revision"]=revision;
 const r=await fetch("/api"+path,{method,headers,body:upload?body:JSON.stringify(body),signal});
 const data=await r.json();
 if(revision&&revision!==config?.workspace_revision)throw new Error("The working directory changed while this request was in progress.");
 if(!r.ok){
  const e=new Error(data.error?.message||JSON.stringify(data.detail||data));e.details=data.error;e.code=data.error?.code;e.status=r.status;
  if(e.code==="workspace_changed")checkWorkspace().catch(err=>error(err.message));
  throw e;
 }
 return data;
}
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function workbenchIcon(name) {
 const ns = "http://www.w3.org/2000/svg";
 const icon = document.createElementNS(ns, "svg");
 icon.setAttribute("class", "icon");
 icon.setAttribute("viewBox", "0 0 24 24");
 icon.setAttribute("aria-hidden", "true");
 const outlines = {conversation:"M4 5h16v11H9l-5 4V5Z", terminal:"M4 6h16v12H4zM7 9l3 3-3 3m6 0h4",
  issue:"M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 5v5m0 3h.01", chevron:"m9 5 7 7-7 7"};
 const mark = document.createElementNS(ns, outlines[name] ? "path" : "use");
 if (outlines[name]) mark.setAttribute("d", outlines[name]);
 else mark.setAttribute("href", "#i-" + name);
 icon.append(mark);
 return icon;
}
function error(message){$("error").textContent=message;$("error").classList.toggle("hidden",!message);}
function positionPopover(anchor, popup) {
 const rect = anchor.getBoundingClientRect(), scale = workbenchScale(), gap = 5, margin = 8;
 const top = rect.bottom / scale + gap;
 popup.style.left = Math.max(margin, Math.min(rect.right / scale - popup.offsetWidth, innerWidth / scale - popup.offsetWidth - margin)) + "px";
 popup.style.top = (top + popup.offsetHeight < innerHeight / scale - margin ? top : Math.max(margin, rect.top / scale - gap - popup.offsetHeight)) + "px";
}
function initPolicyHelp() {
 const button = $("policyHelp"), tip = $("executionPolicyLabel");
 function show() { tip.showPopover(); positionPopover(button, tip); }
 button.onpointerenter = button.onfocus = button.onclick = show;
 button.onblur = () => tip.hidePopover();
 button.onpointerleave = () => { if (document.activeElement !== button) tip.hidePopover(); };
 window.addEventListener("resize", () => { if (tip.matches(":popover-open")) positionPopover(button, tip); });
}
function authorName(name, id) {
 return name || (id && (agentWorkbench.all().find(agent => agent.id === id)?.name || id)) || "Assistant";
}
function addMessage(role,content,reasoning,elapsedMs,author,downloads,metadata={}){
 if(role==="user" && metadata._input_answer){
  questionCards.record(metadata._input_answer,(content||"").split("\n\n[Workspace context]\n")[0]);
  scrollChat();return;
 }
 const question=role==="assistant" && questionCards.details(metadata);
 if(question)content=questionCards.context(content,question.question);
 if(content||reasoning||Number.isFinite(elapsedMs)){
  const box=el("article",undefined,"message "+role);
  box.append(el("div",role==="user"?"You":author || "Assistant","message-label"));const body=el("div",undefined,"message-body");
  content=(content||"").split("\n\n[Workspace context]\n")[0];
  if(role==="user")body.textContent=content;
  else {
   BATMarkdown.render(body,content);
   if(downloads?.length)requestWorkbench.bindDownloads(body,downloads,config.workspace);
  }
  if(role==="assistant"&&Number.isFinite(elapsedMs))box.append(modelTimeElement(elapsedMs));
  if(reasoning)box.append(reasoningElement(reasoning));
  box.append(body);$("messages").append(box);$("welcome").classList.add("hidden");
 }
 if(question)questionCards.show(question,author);
 if(role==="assistant")questionCards.suggestions(metadata._suggestions||metadata.suggestions);
 scrollChat();
}
let followChatEnd = true;
function scrollChat(){
 const chat = $("messages");
 if (followChatEnd && chat.clientHeight) chat.scrollTop = chat.scrollHeight;
}
function rememberChatScroll() {
 const chat = $("messages");
 if (chat.clientHeight) followChatEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight <= 28;
}
function setBusy(value){
 const changed = busy !== value;
 if (changed) hub.runChanged(value);
 busy=value;if(!value&&modelTimer){modelTimer.node.textContent="Model request ended · timing unavailable";stopModelTimer();}for(const id of ["send","model","settingsButton","newFile","openFolder","folderActivity","emptyOpenFolder","refreshSkills","diagnose"])$(id).disabled=value;
 $("rolePicker").disabled = agentWorkbench.pickerLocked();
 if ($("model").dataset.bound) $("model").disabled = true;
 $("policy").disabled = value || savingApprovalMode;
 if (savingApprovalMode) $("send").disabled = true;
 $("cancel").classList.toggle("hidden",!value);$("thinking").classList.toggle("hidden",!value);if(window.editorReady)editor.readOnly(value);$("diagnose").disabled=value||!$("model").value;$("connectFromWorkspace").disabled=value;updateEditorStatus();
 goalUI.updateSend();
 if (changed) slashCommands.update();
}
function showConfig(){
 const searchProvider = searchProviderNames[config.web_search_provider];
 const alternateSearch = searchProviderNames[config.web_search_fallback_provider];
 $("webSearchStatus").textContent = searchProvider
   ? searchProvider + " is configured." + (alternateSearch ? " " + alternateSearch + " is available as the alternate." : "")
   : "Off. Set BAT_SEARXNG_URL to a SearXNG search endpoint, or set BRAVE_SEARCH_API_KEY, then restart Agent Lab.";
 const selected=$("model").value || localStorage.getItem("bat.model");$("model").replaceChildren();
 for(const m of config.models){const o=el("option",m.model+(m.id!=="default"?" · "+m.id:""));o.value=m.id;o.disabled=!m.ready;$("model").append(o);}
 const wanted=config.models.find(m=>m.id===selected&&m.ready)||config.models.find(m=>m.id===config.default_model&&m.ready)||config.models.find(m=>m.ready);
 $("modelControls").classList.toggle("hidden",!wanted);
 if(!wanted){const option=el("option","No model connected");option.value="";$("model").prepend(option);}
 $("model").value=wanted?.id||"";$("modelNotice").classList.toggle("hidden",!!wanted);$("diagnose").disabled=busy||!wanted;
 const project=config.workspace.split(/[\\/]/).filter(Boolean).pop()||"workspace";
 $("projectName").textContent=project;$("workspaceLabel").textContent=project;$("workspaceLabel").title=config.workspace;
 $("workspacePath").textContent=config.workspace;$("folderActivity").title="Change workspace folder · "+config.workspace;$("projectName").title=config.workspace;
 renderApprovalMode();
 showProvider();
 teamWorkbench.workspaceChanged();
}
function chatScopeQuery() {
 return sessionId ? "session_id=" + encodeURIComponent(sessionId)
  : "role_id=" + encodeURIComponent($("rolePicker").value || "general");
}
function textOnlyModel(id = $("model").value) { return config?.models.some(m => m.id === id && m.tool_mode === "disabled"); }
function chatScopeKey() { return JSON.stringify([config?.workspace_revision, chatScopeQuery(), $("rolePicker").value, textOnlyModel()]); }
async function loadSkills(keepDraftSelection = false){
 const scope = chatScopeKey(), mine = ++skillsRequest;
 if (skillsScope !== scope) {
  skillsScope = scope;
  if (!keepDraftSelection) selectedSkills.clear();
  updateContext();
  $("skills").replaceChildren();
  $("skillCount").textContent = "…";
  $("skillPanelStatus").textContent = "";
 }
 slashCommands.refresh();
 let data;
 try { data = await api("/skills?" + chatScopeQuery()); }
 catch (err) {
  if (mine !== skillsRequest || scope !== chatScopeKey()) return;
  $("skillCount").textContent = "—";
  throw err;
 }
 if (mine !== skillsRequest || scope !== chatScopeKey()) return;
 $("skillCount").textContent=data.skills.length;$("skills").replaceChildren();
 const ids=new Set(data.skills.filter(s=>s.can_invoke!==false).map(s=>s.id));selectedSkills=new Set([...selectedSkills].filter(id=>ids.has(id)));updateContext();
 for(const s of data.skills){const card=el("article",undefined,"skill-card");card.append(el("h4",s.name),el("div",(s.source==="bundled"?"● Bundled · ":"● Registered · ")+s.id+(s.legacy_metadata?" · Legacy metadata":""),"registered"),el("p",s.description));
 const actions=el("div");const view=el("button","View instructions","secondary");view.onclick=()=>showSkill(s.id);const use=el("button",selectedSkills.has(s.id)?"Added to chat":"Add to chat","secondary"+(selectedSkills.has(s.id)?" selected":""));
 const textOnly = textOnlyModel();
 use.disabled = s.can_invoke === false || (textOnly && ["create-agent", "create-skill"].includes(s.id.toLowerCase()));
 use.setAttribute("aria-pressed", String(selectedSkills.has(s.id)));
 if (use.disabled) use.title = "This agent can read the instructions. The required tools are unavailable in this chat.";
 use.onclick=()=>{selectedSkills.has(s.id)?selectedSkills.delete(s.id):selectedSkills.add(s.id);loadSkills().catch(e=>error(e.message));$("prompt").focus();};
 actions.append(view,use);card.append(actions);$("skills").append(card);}
 if(!data.skills.length)$("skills").append(el("p","No Skills are available for this agent.","skills-intro"));
 for(const w of data.warnings)$("skills").append(el("p",(w.id||"")+": "+w.error,"inline-error"));
}
async function showSkill(id) {
 const scope = chatScopeKey();
 const route = "/skills/" + encodeURIComponent(id) + "?" + chatScopeQuery();
 const instructions = $("skillInstructions"), more = $("skillMore");
 try {
  let page = await api(route);
  if (scope !== chatScopeKey()) return;
  $("skillTitle").textContent = id;
  instructions.textContent = page.instructions;
  more.hidden = page.next_offset == null;
  more.onclick = async () => {
   more.disabled = true;
   try {
    page = await api(route + "&" + new URLSearchParams({offset: page.next_offset, expected_sha256: page.sha256}));
    if (scope !== chatScopeKey() || $("skillTitle").textContent !== id || !$("skillDialog").open) return;
    instructions.append(document.createTextNode(page.instructions));
    more.hidden = page.next_offset == null;
   } catch (err) { error(err.message); }
   finally { more.disabled = false; }
  };
  $("skillDialog").showModal();
 } catch (err) { if (scope === chatScopeKey()) error(err.message); }
}
function renderSessions(){
 const host=$("sessions"),query=$("sessionFilter").value.trim().toLowerCase();
 const current=sessionRecords.find(s=>s.id===sessionId)||openedSession;
 const project=chatProjects.filter(), inScope=s=>project==="all"||(s.project_id||"")===project;
 const matches=value=>value?.toLowerCase().includes(query);
 const draftGroup=chatProjects.name(chatProjects.draftProject());
 $("conversationTitle").textContent=current?.title||(draftGroup ? "New conversation in "+draftGroup : "New conversation");
 agentWorkbench.showRole(current);
 renderApprovalMode();
 const ordinary=sessionListWorkspace===config.workspace ?
  sessionRecords.filter(s=>!s.team_id && inScope(s) && matches(s.title)) : [];
 const groups=sessionListWorkspace===config.workspace ? sidebarTeams.flatMap(team=>{
  const eligible=team.members.filter(inScope);
  const children=matches(team.name)?eligible:eligible.filter(member=>
   [member.title,member.assignment,teamWorkbench.memberLabel(member)].some(matches));
  return children.length || project==="all" && matches(team.name) && !team.members.length ? [{team,children}] : [];
 }) : [];
 const stamp=JSON.stringify([query,project,sessionId,teamWorkbench.visibleTeam(),
  groups.map(({team,children})=>[team.id,team.name,expandedTeams.has(team.id),
   children.map(member=>[member.id,member.title,member.project_id,teamWorkbench.memberLabel(member),teamWorkbench.memberSubtitle(member)])]),
  ordinary.map(s=>[s.id,s.title,s.project_id,s.updated||s.created,chatProjects.name(s.project_id)])]);
 if(stamp===historyStamp || host.querySelector(".session-menu:popover-open"))return;
 historyStamp=stamp;
 const focused=document.activeElement?.dataset.historyKey, scroll=host.scrollTop;
 const fragment=document.createDocumentFragment();
 function sessionRow(s, member=false) {
  const row=el("div",undefined,"session-row");
  const button=el("button",undefined,"session-item"+(s.id===sessionId?" active":""));
  button.dataset.historyKey=button.dataset.sessionId=s.id;button.title=s.title;
  const active=s.id===sessionId&&!teamWorkbench.visible();
  button.classList.toggle("active",active);
  button.setAttribute("aria-current",active?"true":"false");
  const date=new Date((s.updated||s.created)*1000).toLocaleDateString(undefined,{month:"short",day:"numeric"});
  const group=project==="all" && chatProjects.name(s.project_id);
  const title=member ? teamWorkbench.memberLabel(s) : s.title;
  const name=el("span",title,"session-title");
  const subtitle=member ? teamWorkbench.memberSubtitle(s) : group ? group+" · "+date : date;
  if (!member) button.append(workbenchIcon("conversation"));
  button.append(name);
  if (subtitle) button.append(el("span",subtitle,"session-date"));
  if (!member) button.classList.add("conversation-leaf");
  button.onclick=()=>loadSession(s.id).catch(e=>error(e.message));
  const remove=el("button",s.team_id?"Clear":"Delete","session-remove");
  remove.title=(s.team_id?"Clear chat history":"Delete conversation")+' “'+s.title+'”';
  remove.setAttribute("aria-label",remove.title);
  remove.onclick=()=>deleteConversation(s,remove).catch(e=>error(e.message));
  row.append(button, ...chatProjects.actionMenu(s, remove));return row;
 }
 fragment.append(el("h2","Team chats","section-label history-group-heading"));
 for (const {team,children} of groups) {
  const group=el("div",undefined,"team-folder");
  const header=el("div",undefined,"team-folder-header");
  const disclosure=el("button",undefined,"team-disclosure");
  disclosure.type="button";disclosure.append(workbenchIcon("chevron"));
  const label=el("button",undefined,"team-folder-name");
  label.type="button";label.title=team.name;label.dataset.historyKey="team-"+team.id;
  label.setAttribute("aria-current",teamWorkbench.visibleTeam()===team.id?"true":"false");
  const attention=el("span",undefined,"team-folder-attention");
  attention.dataset.teamAttention=team.id;
  label.append(workbenchIcon("team"),el("span",team.name,"session-title"),attention);
  const childList=el("div",undefined,"team-folder-children");
  childList.id="team-members-"+team.id;
  disclosure.dataset.historyKey=childList.id;
  disclosure.setAttribute("aria-controls",childList.id);
  function reveal(expanded) {
   disclosure.setAttribute("aria-expanded",String(expanded));
   disclosure.setAttribute("aria-label",(expanded?"Collapse ":"Expand ")+team.name);
   childList.hidden=!expanded;
  }
  reveal(Boolean(query)||expandedTeams.has(team.id));
  disclosure.onclick=()=>{
   const expanded=childList.hidden;
   if (!query) {
    if (expanded) expandedTeams.add(team.id); else expandedTeams.delete(team.id);
    renderSessions();
    return;
   }
   reveal(expanded);
  };
  label.onclick=()=>teamWorkbench.open(team.id).catch(e=>error(e.message));
  header.append(disclosure,label);group.append(header,childList);
  children.forEach(member=>childList.append(sessionRow(member,true)));
  fragment.append(group);
 }
 if (!groups.length) fragment.append(el("p",query?"No matching teams.":"No team chats here.","session-empty"));
 fragment.append(el("h2","Conversations","section-label history-group-heading"));
 ordinary.forEach(s=>fragment.append(sessionRow(s)));
 if(!ordinary.length){
  const empty=project==="all"?"Your conversations will appear here.":"No conversations in this group.";
  fragment.append(el("p",query?"No matching conversations.":empty,"session-empty"));
 }
 host.replaceChildren(fragment);
 host.scrollTop=scroll;
 if (focused) [...host.querySelectorAll("[data-history-key]")].find(n=>n.dataset.historyKey===focused)?.focus({preventScroll:true});
 teamWorkbench.syncSidebarAttention();
}
async function deleteConversation(session, button) {
 if (session.id===sessionId && (busy || submitting)) {
  error("Stop the current task before deleting its chat history.");
  return;
 }
 const question=session.team_id
  ? 'Clear the history of “'+session.title+'”? Shared tasks and reviews will stay on the team board.'
  : 'Permanently delete “'+session.title+'” and its saved chat history?';
 if (!window.confirm(question)) return;
 button.disabled=true;
 try {
  await api("/sessions/"+encodeURIComponent(session.id),undefined,"DELETE");
  sessionStorage.removeItem(draftKey(session.id));
  if (sessionId===session.id) {
   $("prompt").value="";
   await loadSession(null);
   $("prompt").focus();
  } else {
   await listSessions();
  }
 } finally { button.disabled=false; }
}
function renderApprovalMode() {
 const current = sessionRecords.find(s => s.id === sessionId) || openedSession;
 const mode = current?.approval_mode || draftApprovalMode || config.execution.approval_mode;
 const automatic = !!current?.allow_all_execution && mode !== "trusted";
 $("policy").value = mode;
 const description = automatic
  ? (mode === "all" ? "Ask before file edits. " : "Allow workspace edits. ") + "You have allowed execution in this conversation."
  : approvalDescriptions[mode];
 $("policy").title = $("executionPolicyLabel").textContent = description;
 $("resetExecution").classList.toggle("hidden", !automatic);
}

async function changeApprovalMode() {
 const mode = $("policy").value;
 if (!sessionId) {
  draftApprovalMode = mode;
  renderApprovalMode();
  return;
 }
 const id = sessionId;
 savingApprovalMode = true;
 $("policy").disabled = true;
 $("send").disabled = true;
 try {
  const result = await api("/sessions/" + id + "/approval-mode", {approval_mode: mode});
  const current = sessionRecords.find(s => s.id === id);
  if (current) Object.assign(current, result);
  if (openedSession?.id === id) Object.assign(openedSession, result);
  // Invalidate history queries that captured the old policy before this save.
  await listSessions();
 } catch (e) {
  error(e.message);
 } finally {
  savingApprovalMode = false;
  $("policy").disabled = busy;
  $("send").disabled = busy;
  renderApprovalMode();
 }
}
async function listSessions(){
 const mine=++sessionListRequest, workspace=config.workspace;
 const [projects,recent,teams]=await Promise.all([api("/projects"),api("/sessions"),api("/teams?roster=true")]);
 if(mine!==sessionListRequest||workspace!==config.workspace)return sessionRecords;
 const project=chatProjects.showProjects(projects), search=$("sessionFilter").value.trim();
 const params=new URLSearchParams();
 if(project!=="all")params.set("project_id",project);
 if(search)params.set("q",search);
 const matches=params.size?await api("/sessions?"+params):recent;
 if(mine===sessionListRequest&&workspace===config.workspace){
  const recentIds=new Set(recent.map(s=>s.id));
  sessionRecords=recent.concat(matches.filter(s=>!recentIds.has(s.id)));
  const known=new Map(sessionRecords.map(s=>[s.id,s]));
  sidebarTeams=teams;
  for (const team of sidebarTeams) for(const member of team.members){
   const session=known.get(member.id);
   if (session) Object.assign(member,session);
   else sessionRecords.push(member);
  }
  if(sessionListWorkspace!==workspace) expandedTeams.clear();
  const selected=known.get(sessionId)||openedSession;
  if(selected?.team_id&&sessionListWorkspace!==workspace)expandedTeams.add(selected.team_id);
  sessionListWorkspace=workspace;
  renderSessions();
 }
 return matches;
}
function createDraftSession(title){
 return api("/sessions",{title,approval_mode:draftApprovalMode,role_id:$("rolePicker").value||"general",project_id:chatProjects.draftProject(),workspace:config.workspace});
}
function showConversationTeam(team) {
 const button = $("conversationTeam");
 button.hidden = !team?.id;
 button.title = team?.name || "";
 button.onclick = team?.id ? () => teamWorkbench.open(team.id).catch(err => error(err.message)) : null;
}
function resetRun(){
 if(questionCards.current())questionCards.activate(null);
 $("activityCount").textContent="";stopModelTimer();events=[];after=0;runId=null;toolCards.clear();window.operationalBrowser?.reset();changedPaths.clear();$("changeCount").textContent="0";$("events").replaceChildren();$("changes").replaceChildren();$("output").textContent="Process output will appear here.";$("approval").classList.add("hidden");$("runMessageTiming").classList.add("hidden");$("runMessageTiming").value="steer";$("unsentRunMessages").classList.add("hidden");$("unsentRunMessages").replaceChildren();setRunStatus("ready");contextUsage={};lastCompaction=null;renderContext();communication("idle","Ready · No request in progress");}
function clearMessages(){followChatEnd=true;questionCards.reset();$("messages").replaceChildren();$("welcome").classList.remove("hidden");}
async function loadSession(id, draftRoleId, refreshRoles=false, workspaceChanged=false, keepTeam=false){if(submitting&&!workspaceChanged)return;$("workArea").classList.remove("history-open");const mine=++generation;
 if(!keepTeam)teamWorkbench.beforeConversation();
 openComposerDraft(id, draftRoleId || $("rolePicker").value || "general");
 sessionId=id;openedSession=null;rememberSession(id);clearMessages();resetRun();setBusy(false);error("");
 showConversationTeam(null);
 window.issueHandoff?.clearOrigin();
 hub.sessionChanged();goalUI.reset();if(id)goalUI.load(id);
 draftApprovalMode=null;
 selectedSkills.clear();$("attachFile").checked=false;updateContext();
 if(!id && draftRoleId)agentWorkbench.showRole({role_id:draftRoleId});
 if(refreshRoles){await agentWorkbench.refresh();if(mine!==generation)return;}
 renderSessions();loadSkills().catch(e=>error(e.message));if(!id){await listSessions();return;}
 const {messages,runs,...session}=await api("/sessions/"+id);
 if(mine!==generation)return;
 openedSession=session;agentWorkbench.showRole(session);
 showConversationTeam(session.delegation_team);
 if(session.team_id)expandedTeams.add(session.team_id);
 questionCards.activate(session.pending_input,messages.at(-1),runs[0]?.model_id);
 renderTranscriptWithChanges(messages, runs);
 window.issueHandoff?.showOrigin(id);
 window.gitWorkflow?.showReceipts(session.git_receipts);
 await listSessions();
 if(mine===generation&&runs.length){runId=runs[0].id;await poll(mine,true);}
 scrollChat();}
function searchSources(results) {
 const list = el("ol", undefined, "search-sources");
 for (const hit of results) {
  let url;
  try { url = new URL(hit.url); } catch { continue; }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) continue;
  const link = el("a", hit.title || url.hostname);
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const item = el("li");
  item.append(link);
  if (hit.snippet) item.append(el("p", hit.snippet));
  list.append(item);
 }
 return list.childElementCount ? list : el("p", "No results found.");
}
function commandCapability(executable) {
 const basename = String(executable || "").split(/[\\/]/).pop().toLowerCase().replace(/\.exe$/, "");
 if (basename === "git") return {label:"Git",icon:"branch"};
 if (["powershell","pwsh"].includes(basename)) return {label:"PowerShell",icon:"terminal"};
 if (basename === "shell") return {label:"Shell",icon:"terminal"};
 if (["bash","sh","zsh","fish"].includes(basename)) return {label:basename==="bash"?"Bash":basename,icon:"terminal"};
 return {label:basename || "Command",icon:"terminal"};
}
function toolCapability(name, args) {
 if (name === "run_command") return commandCapability(args?.argv?.[0]);
 if (["git_status", "git_preview", "git_apply"].includes(name)) return {label:"Git",icon:"branch"};
 if (name === "read_github_issue") return {label:"GitHub Issues",icon:"issue"};
 return null;
}
function capabilityLabel(host, capability, state) {
 host.replaceChildren(workbenchIcon(capability.icon), el("span", capability.label + " · " + state));
}
function updateToolCard(card, state) {
 if (!card?.capability || card.dataset.finished) return;
 capabilityLabel(card.querySelector("summary"), card.capability, state);
}
function addToolCard(id, name, args) {
 if (!id || toolCards.has(id)) return;
 const card = el("details", undefined, "tool-card");
 card.dataset.tool = name;
 card.capability = toolCapability(name, args);
 const label = toolLabels[name] || name;
 const summary = el("summary", label + (args?.path ? " · " + args.path : ""));
 if (card.capability) summary.classList.add("tool-capability");
 card.append(summary, el("pre", typeof args === "string" ? args : JSON.stringify(args, null, 2)));
 updateToolCard(card, "Requested");
 toolCards.set(id, card);
 $("messages").append(card);
}
function toolResultState(name, output) {
 const result = output.result, code = output.error?.code;
 const passed = output.ok && result?.ok !== false && !result?.timed_out &&
  (result?.exit_code == null || result.exit_code === 0) &&
  (name !== "git_apply" || result?.outcome === "applied");
 let state = passed ? "Completed" : "Failed";
 if (code === "approval_denied") state = "Declined";
 else if (code === "run_steered") state = "Skipped after correction";
 else if (result?.timed_out) state = "Timed out";
 else if (name === "read_github_issue" && passed) state = result?.number ? "Loaded #" + result.number : "Loaded";
 else if (name === "git_status" && passed) state = result?.available === false ? "Repository unavailable" : "Status read";
 else if (name === "git_preview" && passed) state = "Review prepared";
 else if (name === "git_apply") {
  state = {rejected:"Rejected", cancelled:"Cancelled", uncertain:"Verification needed"}[result?.outcome] || state;
  if (result?.outcome === "applied") state = result.action === "push" && result.remote_sha ? "Push verified" :
   result.action === "commit" ? "Commit applied" : "Change applied";
 }
 return {state, passed};
}
function showToolResult(id, output) {
 const card = toolCards.get(id);
 if (!card || card.dataset.finished) return;
 const {state, passed} = toolResultState(card.dataset.tool, output);
 updateToolCard(card, state);
 card.dataset.finished = "true";
 card.classList.add(passed ? "done" : "failed");
 if (!card.capability) card.querySelector("summary").prepend(passed ? "✓ " : "× ");
 const attempts = (output.ok ? output.result : output.error)?.attempts;
 if (card.dataset.tool === "web_search" && attempts?.length) {
  const routes = el("ul");
  for (const attempt of attempts) {
   const outcome = attempt.message || (attempt.outcome === "results" ? "Sources received" : "No usable results");
   routes.append(el("li", searchProviderNames[attempt.provider] + " · " + outcome));
  }
  card.append(routes);
 }
 if (output.ok && card.dataset.tool === "web_search" && Array.isArray(output.result?.results)) {
  card.append(searchSources(output.result.results));
 } else if (output.ok && card.dataset.tool === "draft_product_feedback") {
  const result = output.result, download = el("button", "Download issue draft", "secondary");
  const retry = el("button", "Use retry prompt", "secondary");
  download.type = retry.type = "button";
  download.onclick = () => requestWorkbench.download(result.download_url, config.workspace).catch(err => error(err.message));
  retry.onclick = () => {
   if (agentWorkbench.current()?.id !== result.role_id) {
    error("Switch back to the " + result.role_id + " agent to retry from this chat.");
    return;
   }
   const input = $("prompt");
   if (input.value.trim() && !window.confirm("Replace the unsent draft with the retry prompt?")) return;
   input.value = result.retry_prompt;
   input.dispatchEvent(new Event("input"));
   input.focus();
  };
  card.querySelector("summary").append(" · " + result.title);
  card.append(download, retry);
  card.open = true;
 } else {
  card.append(el("pre", JSON.stringify(output.ok ? output.result : output.error, null, 2)));
 }
 if (output.ok && card.dataset.tool === "save_request_checklist")
  requestWorkbench.addAuditActions(card, output.result, sessionId, config.workspace);
}
function queuedMessageLabel(delivery){
 return {supplement:"Additional information queued for this task",steer:"Correction queued",after_success:"Message queued for after success"}[delivery] || "Message queued";
}
function toolActivityTitle(type, data) {
 const label = toolLabels[data.name] || data.name;
 if (type === "tool_requested") return label + " · Requested";
 if (type === "tool_started") return label + " · Started";
 const {state, passed} = toolResultState(data.name, data);
 const result = data.result || {};
 let evidence = data.error?.message;
 if (passed) {
  if (Array.isArray(result.files)) evidence = result.files.length + " files listed";
  else if (Array.isArray(result.matches)) evidence = result.matches.length + " matches returned";
  else evidence = result.path || result.title || result.name;
 } else if (!evidence && Number.isInteger(result.exit_code)) {
  evidence = "Exit code " + result.exit_code;
 }
 return [label, state === "Completed" ? "Returned" : state, typeof evidence === "string" && evidence.slice(0, 180)]
  .filter(Boolean).join(" · ");
}
function activityEntry(event, history){
 const d=event.data;
 const detail=el("details",undefined,"event");
 let title=window.operationalBrowser?.publicToolName(d.name)||d.name||event.type;
 if (["tool_requested","tool_started","tool_result"].includes(event.type)) title=toolActivityTitle(event.type,d);
 if(event.type==="skill_model_input"){
  title="Skills in model input · Step "+d.step;
  if(d.provider_attempt)title+=" · Request "+d.provider_attempt;
 }
 if(event.type==="skill_execution")title="Skill tool · "+d.skill_id+(d.ok?"":" · Failed");
 if(event.type==="tool_result"&&["read_skill","read_skill_resource"].includes(d.name))
  title=d.ok?"Skill read · "+d.result.skill_id:"Skill read failed";
 if(event.type==="skill_catalog")title="Skill catalog metadata · "+d.count+" entries";
 if(event.type==="run_message_queued")
  title=queuedMessageLabel(d.delivery);
 if(event.type==="run_message_applied"){
  const delivery=d.delivery || history.find(item=>item.type==="run_message_queued" && item.data.message_id===d.message_id)?.data.delivery;
  title={supplement:"Additional information applied",steer:"Correction applied"}[delivery] || "Message applied";
 }
 if(event.type==="search_recovery")title="Web search follow-up";
 if(event.type==="read_recovery")title="Next lookup · " + d.request_kind;
 if(["task_recovery","task_recovery_result","task_recovery_blocked"].includes(event.type))title=d.message || "Task recovery";
 if(event.type==="task_outcome")title={working:"Task outcome recorded",completed:"Task evidence verified",blocked:"Task blocker reported"}[d.status] || "Task outcome";
 if(event.type==="task_outcome_review")title=d.message || "Task outcome still needs evidence";
 if(event.type==="read_evidence")title=(d.confirmed ? "Verified " : "Unverified ") + d.request_kind;
 if(event.type==="input_requested")title="Waiting for your reply · " + d.question;
 if(event.type==="approval_required")title="Awaiting approval · " + (toolLabels[d.name] || d.name);
 if(event.type==="team_delegated")title="Assignment sent · " + d.role_id;
 if(event.type==="team_result")title="Assignment returned · " + (statuses[d.status] || d.status);
 if(event.type==="request_audit_handoff")title="Independent audit · Draft revision "+d.revision;
 if(["browser_report","browser_report_returned"].includes(event.type))title="Browser test · "+d.verdict.replaceAll("_", " ");
 detail.append(el("summary",title+" · "+new Date(event.time*1000).toLocaleTimeString()));
 if(event.type==="skill_model_input"){
  const included=el("ul"), sources={user_selection:"selected for this turn",preload:"always loaded",tool_read:"retained tool result"};
  for(const item of d.skills){
   const label=[item.id,item.path,sources[item.source],item.characters+" characters",item.truncated?"truncated":""].filter(Boolean);
   included.append(el("li",label.join(" · ")));
  }
  detail.append(included);
 }
 if(["browser_report","browser_report_returned"].includes(event.type)){
  const report=el("button","Download test report","secondary");report.type="button";
  report.onclick=()=>requestWorkbench.download(d.download_url, config.workspace).catch(err=>error(err.message));
  detail.append(report);
 }
 if(event.type==="request_audit_handoff"){
  const original=el("button","Return to authoring chat","secondary");original.type="button";
  original.onclick=()=>loadSession(d.origin_session_id).catch(err=>error(err.message));
  detail.append(original);
 }
 detail.append(el("pre",JSON.stringify(d,null,2)));
 return detail;
}
function earlierActivity(request, reveal=false){
 const owner=sessionId, panel=$("events"), key="earlier-activity-"+request.run_id;
 let section=document.getElementById(key);
 if(!section){
  section=el("details",undefined,"event earlier-activity");
  section.id=key;
  const summary=el("summary","Before your reply · "+request.question), list=el("div");
  section.append(summary,list);
  panel.prepend(section);
  let loaded=false, loading=false;
  section.ontoggle=async()=>{
   if(!section.open || loaded || loading)return;
   loading=true;list.textContent="Loading earlier activity…";
   try {
    const history=[];
    let cursor=0;
    while(section.isConnected && owner===sessionId){
     const page=await api("/runs/"+encodeURIComponent(request.run_id)+"?after="+cursor);
     if(!section.isConnected || owner!==sessionId || page.session_id!==owner)return;
     history.push(...page.events);
     if(page.events.length<200)break;
     cursor=page.events.at(-1).seq;
    }
    if(!section.isConnected)return;
    list.replaceChildren(...history.map(event=>activityEntry(event,history)));
    if(!history.length)list.textContent="No activity was recorded for this run.";
    loaded=true;
   }catch(err){
    list.textContent="Could not load earlier activity. "+err.message+" Reopen to retry.";
   }finally{loading=false;}
  };
  const parent=request.parent_run_id && questionCards.forRun(request.parent_run_id);
  if(parent)earlierActivity(parent);
 }
 if(reveal){
  $("activityPanel").open=true;
  document.querySelector('[data-panel="events"]').click();
  section.open=true;section.querySelector("summary").focus();
 }
}
function renderEvent(event,initial,modelId){
 events.push(event);$("activityCount").textContent=events.length+" events";after=Math.max(after,event.seq);
 const d=event.data, detail=activityEntry(event,events);
 $("events").append(detail);
 if(event.type==="context_compacted"){lastCompaction=d;renderContext();}
 if(event.type==="team_delegated"||event.type==="team_approval_required"){
  teamWorkbench.showHandoff(event.type,d);
  if(!openedSession?.team_id && d.team_id)showConversationTeam({id:d.team_id, name:openedSession?.delegation_team?.name});
 }
 if(event.type==="model_wait_started")beginModelTimer(d,initial);
 if(event.type==="model_wait_finished")finishModelTimer(d,initial);
 if(event.type==="model_request")communication("sending","Sending request · "+d.model);
 if(event.type==="communication")communication(d.phase,d.message);
 if(event.type==="model_response"){
  communication("received","Response received");
  if (!initial) recordModelHealth(modelId, true, "Valid model reply received", event.time * 1000);
 }
 if(modelId === $("model").value && event.type==="context_usage"){contextUsage={...d};renderContext();}
 if(modelId === $("model").value && event.type==="token_usage"){contextUsage={...contextUsage,...d};renderContext();}
 if(event.type==="reasoning"){
  if (!d.available) reasoningUnavailable();
  else if (initial) $("messages").querySelector(".reasoning-unavailable")?.remove();
  else {$("messages").append(reasoningElement(d.content));scrollChat();}
 }
 if(event.type==="run_started"){communication("sending","Starting · "+d.model);}
 if(event.type==="error"){
  communication("failed","Request failed · "+d.message);
  const connectionFailure = ["http", "network", "tls", "response"].includes(d.stage)
   || ["invalid_model_response", "invalid_json_response"].includes(d.code);
  if (!initial && connectionFailure) {
   recordModelHealth(modelId, false, d.message, event.time * 1000);
  }
 }
 if(event.type==="completed")communication("idle","Ready · Last task completed");
 if(event.type==="needs_input")communication("idle","Reply in this chat to continue");
 if(event.type==="blocked")communication("idle","Task blocked · See the last reply");
 if(event.type==="cancelled")communication("idle","Stopped · No request in progress");
 if(event.type==="run_message_applied"&&!initial){addMessage("user",d.content);scrollChat();}
 if(event.type==="model_retry")communication("retrying","Retrying connection…");
 if(event.type==="tool_requested"){addToolCard(d.call_id,d.name,d.arguments);$("thinkingText").textContent=toolLabels[d.name]||d.name;scrollChat();}
 if(event.type==="tool_started")updateToolCard(toolCards.get(d.call_id),"Running");
 if(event.type==="tool_result"){
 showToolResult(d.call_id,d);
 if(d.name==="assemble_team" && d.ok && d.result?.id && openedSession && !openedSession.team_id) {
  openedSession.delegation_team = {id:d.result.id, name:d.result.name};
  showConversationTeam(openedSession.delegation_team);
 }
 const result=d.result||{};if("stdout" in result||"stderr" in result){
 const report=d.name.startsWith("run_jupyter_")&&Array.isArray(result.outputs) ? hub.cellOutput(result)
 : (result.stdout||"")+(result.stderr?"\n[stderr]\n"+result.stderr:"")+"\nExit code: "+result.exit_code+(result.timed_out?" · Timed out":"");
 if($("output").textContent==="Process output will appear here.")$("output").textContent="";
 $("output").textContent+="> "+d.name+"\n"+report+"\n\n";$("output").scrollTop=$("output").scrollHeight;}
 if(d.ok&&["create_agent","save_agent","save_agent_profile"].includes(d.name))agentWorkbench.refresh().catch(e=>error(e.message));
 if(result.scope==="skill"||(d.ok&&d.name==="install_skills")){loadSkills().catch(e=>error(e.message));}
 if(typeof result.path==="string"&&result.diff!==undefined){const displayPath=result.scope==="skill"?"skills/"+result.skill_id+"/"+result.path:result.path;changedPaths.add(displayPath);$("changeCount").textContent=changedPaths.size;const change=el("details",undefined,"change");change.open=true;const summary=el("summary",displayPath);summary.onclick=()=>{if(result.scope==="skill")showSkill(result.skill_id);else openFile(result.path).catch(e=>error(e.message));};change.append(summary,el("pre",result.diff||"No text changes"));$("changes").append(change);if(result.scope!=="skill")syncChangedFile(result.path).catch(e=>error(e.message));}
 }
 if(event.type==="approval_required"){
  const card=toolCards.get(d.call_id);
  if(card&&!card.dataset.finished){card.dataset.approvalId=d.approval_id;updateToolCard(card,"Approval needed");}
  $("allowAll").classList.toggle("hidden",!(d.can_allow_all ?? (d.kind==="execute")));
  communication("approval","Waiting for your approval");approvalId=d.approval_id;
  $("approvalText").textContent=d.delivery_target
   ? [d.delivery_stage+" · "+d.delivery_target,"Revision "+d.delivery_revision].join("\n")
   : hub.approvalTarget(d)+d.name+"\n"+JSON.stringify(d.arguments,null,2);
  if (d.operation_preview) {
   $("approvalText").textContent = (toolLabels[d.name] || d.name) + "\n" + JSON.stringify(d.operation_preview, null, 2);
  }
  const runtimeText = window.operationalBrowser?.runtimeApprovalText(d);
  if (runtimeText) $("approvalText").textContent = hub.approvalTarget(d) + runtimeText;
  if (d.name === "web_search") {
   const primary = searchProviderNames[config.web_search_provider], fallback = searchProviderNames[config.web_search_fallback_provider];
   const providers = d.arguments.alternate ? fallback : [primary, fallback && fallback + " if needed"].filter(Boolean).join(", ");
   if (providers) $("approvalText").textContent += "\nSearch providers · " + providers;
  }
  $("approvalCommand").hidden=true;$("approval").classList.remove("hidden");
 }
 if(event.type==="approval_policy_changed")listSessions().catch(e=>error(e.message));
 if(event.type==="approval_resolved"){
  const card=toolCards.get(d.call_id);
  if(card?.dataset.approvalId===d.approval_id)updateToolCard(card,d.superseded?"Superseded":d.approved?"Approved":"Declined");
  $("approval").classList.add("hidden");
 }
 window.operationalBrowser?.render(event,detail,toolCards.get(d.call_id),initial);
}
async function poll(mine,initial=false,waitingForInput=false){
 if(mine!==generation||!runId)return;
 if(waitingForInput && questionCards.current()?.run_id!==runId)return;
 try{const data=await api("/runs/"+runId+"?after="+after);if(mine!==generation)return;
 if(data.browser_state)questionCards.browserStatus(data.browser_state);
 if(waitingForInput && data.status==="needs_input" && !data.followup_run_id && !data.events.length){
  setTimeout(()=>poll(mine,false,true),1500);return;
 }
 let newQuestion;
 for(const event of data.events){
  renderEvent(event,initial,data.model_id);
  if(event.type==="assistant" && (!initial || event.data.pending_input && !questionCards.forRun(runId))){
   const actor = events.find(entry => entry.type === "run_started")?.data;
   if(event.data.pending_input)newQuestion=event.data.pending_input;
   addMessage("assistant",event.data.content,undefined,undefined,authorName(actor?.role_name, actor?.profile_id || actor?.role_id),event.data.request_downloads,event.data);
  }
 }
 if(!initial && sessionId && data.events.some(event=>event.type==="goal_round"||event.type==="goal_updated"))goalUI.load(sessionId);
 const proposal=data.pending_delivery_approval;
 if(proposal && proposal.approval_id===approvalId){
  $("approvalCommand").textContent="Working directory "+proposal.cwd+"\nArguments "+JSON.stringify(proposal.argv);
  $("approvalCommand").hidden=false;
 }else{
  $("approvalCommand").hidden=true;$("approvalCommand").textContent="";
 }
 const active=["running","awaiting_approval","cancelling"].includes(data.status);
 if(data.status==="needs_input" && !questionCards.current() && (newQuestion || !initial && questionCards.forRun(runId)))
  questionCards.activate(questionCards.forRun(runId),null,data.model_id);
 if(data.status==="cancelled" && questionCards.current()?.run_id===runId)questionCards.activate(null);
 const timing=$("runMessageTiming"), steering=Boolean(data.accepts_steering);
 timing.classList.toggle("hidden",!active);
 if(timing.options[0].disabled&&steering)timing.value="steer";
 timing.options[0].disabled=!steering;
 if(!steering)timing.value="after_success";
 setBusy(active);setRunStatus(data.status);
 const held=$("unsentRunMessages");
 held.classList.toggle("hidden",active||!data.queued_messages?.length);
 if(!active){
  for(const card of toolCards.values())if(!card.dataset.finished){
   const state={failed:"Failed",cancelled:"Stopped",interrupted:"Interrupted"}[data.status];
   if(state){updateToolCard(card,state);card.dataset.finished="true";card.classList.add("failed");}
  }
  held.replaceChildren(...(data.queued_messages||[]).map(item=>{
   const row=el("div"), use=el("button","Use as draft","secondary");use.type="button";
   use.onclick=()=>{const input=$("prompt");input.value=[input.value.trim(),item.content].filter(Boolean).join("\n\n");input.dispatchEvent(new Event("input"));input.focus();};
   row.append(el("span",item.content),use);return row;
  }));
  if(data.followup_run_id&&data.followup_run_id!==runId){await loadSession(sessionId,undefined,false,false,true);return;}
 }
 if(!active){$("approval").classList.add("hidden");if(data.events.length<200){showTurnChanges(data,true);scrollChat();}await refreshFiles();await syncOpenFiles();}
 if(data.error&&!["needs_input","blocked"].includes(data.status))error(data.error.message+(data.error.suggestions?" "+data.error.suggestions.join(" "):""));
 if(active||data.events.length===200)setTimeout(()=>poll(mine,initial&&data.events.length===200),data.events.length===200?20:700);
 else if(data.status==="needs_input" && (questionCards.current()?.team_question || questionCards.current()?.browser_read))
  setTimeout(()=>poll(mine,false,true),1500);
 }catch(e){if(mine===generation){error("Unable to read task status: "+e.message);setTimeout(()=>poll(mine,initial,waitingForInput),2200);}}
}

let contextUsage={},lastCompaction=null;
function communication(phase,message){
 $("communicationStatus").textContent=message;$("communicationStatus").title=message;
 $("communicationDot").className="phase-"+phase;$("thinkingText").textContent=message;
}
function reasoningElement(content){
 document.querySelector(".reasoning-unavailable")?.remove();
 const latest=$("messages").querySelector(".reasoning.latest");
 latest?.classList.remove("latest");
 const box=el("details",undefined,"reasoning latest");
 box.append(el("summary","Model reasoning"),el("p","Provided by the model service. This may be incomplete.","reasoning-caption"));
 const body=el("div",undefined,"message-body");BATMarkdown.render(body,content);box.append(body);box.classList.toggle("hidden",!$("showReasoning").checked);return box;
}
function reasoningUnavailable(){
 if(document.querySelector(".reasoning-unavailable"))return;
 const note=el("p","This response did not include separate model reasoning.","reasoning-unavailable");
 note.classList.toggle("hidden",!$("showReasoning").checked);$("messages").append(note);
 scrollChat();
}
function updateReasoning(){
 const enabled=$("showReasoning").checked;
 for(const box of $("messages").querySelectorAll(".reasoning,.reasoning-unavailable"))box.classList.toggle("hidden",!enabled);
 scrollChat();
}
function renderContext(){
 const {prompt_tokens, completion_tokens, model_context_window, characters, character_limit} = contextUsage;
 const tokensKnown = model_context_window > 0
  && Number.isFinite(prompt_tokens) && Number.isFinite(completion_tokens);
 const localKnown = character_limit > 0 && Number.isFinite(characters);
 const total = tokensKnown ? prompt_tokens + completion_tokens : characters;
 const limit = tokensKnown ? model_context_window : character_limit;
 const ratio = tokensKnown || localKnown ? Math.max(0, total / limit) : null;
 const percent = ratio === null ? null : Math.floor(Math.max(0, total * 100 / limit));
 const gauge = $("contextGauge");
 gauge.style.setProperty("--usage", ratio === null ? "0%" : Math.min(100, ratio * 100) + "%");
 gauge.dataset.level = ratio === null ? "unknown" : ratio >= 0.90 ? "critical" : ratio >= 0.70 ? "warning" : "normal";
 gauge.querySelector("span").textContent = percent === null ? "—" : percent + "%";
 $("contextBasis").classList.toggle("hidden", tokensKnown || !localKnown);
 const label = tokensKnown ? "Model context" : localKnown ? "Local input limit" : "Context usage";
 let detail;
 if (tokensKnown) {
  detail = `Last request used ${total.toLocaleString()} / ${limit.toLocaleString()} tokens (${percent}%). `
   + `Input ${prompt_tokens.toLocaleString()}, output ${completion_tokens.toLocaleString()}.`;
 } else if (localKnown) {
  detail = `Local input used ${characters.toLocaleString()} / ${character_limit.toLocaleString()} characters (${percent}%). `;
  detail += Number.isFinite(prompt_tokens) && Number.isFinite(completion_tokens)
   ? `Service usage: input ${prompt_tokens.toLocaleString()}, output ${completion_tokens.toLocaleString()} tokens. Context capacity is unknown.`
   : "Model token usage or context capacity is unavailable.";
 } else {
  detail = "Context usage appears after a request. Set the model's confirmed context window in connection settings if it is unavailable.";
 }
 if (contextUsage.reserved_output_tokens > 0) {
  detail += " Output allowance reserved: " + contextUsage.reserved_output_tokens.toLocaleString() + " tokens";
  detail += contextUsage.output_parameter ? " (" + contextUsage.output_parameter + ")." : ".";
 }
 gauge.title = detail;
 gauge.setAttribute("aria-label", label + (percent === null ? " unknown" : " " + percent + " percent"));
 $("contextDetails").textContent = detail + (lastCompaction ? " Working context compacted. Earlier messages covered: " + lastCompaction.archived_messages + ". The full conversation is saved." : "");
}

let modelTimer=null;
const modelTimeHelp="Elapsed model request time, including network and retries. Excludes tools and approval waits; not a measurement of internal reasoning alone.";
function formatModelTime(ms){const seconds=Math.max(0,ms)/1000;return seconds<60?seconds.toFixed(1)+" s":Math.floor(seconds/60)+" min "+Math.floor(seconds%60)+" s";}
function modelTimeElement(ms){const node=el("div","Model time · "+formatModelTime(ms),"model-time");node.title=modelTimeHelp;return node;}
function stopModelTimer(){if(modelTimer){clearInterval(modelTimer.interval);modelTimer.node.classList.remove("pending");modelTimer=null;}}
function beginModelTimer(data,initial){
 stopModelTimer();const node=modelTimeElement(0);node.classList.add("pending");$("messages").append(node);$("welcome").classList.add("hidden");
 const started=Number.isFinite(data.started_at)?data.started_at*1000:Date.now();
 const tick=()=>{node.textContent="Thinking · "+formatModelTime(Date.now()-started);};tick();
 modelTimer={node,step:data.step,interval:setInterval(tick,250)};if(!initial)scrollChat();
}
function finishModelTimer(data,initial){
 if(!modelTimer||modelTimer.step!==data.step)return;const node=modelTimer.node;stopModelTimer();
 if(initial&&data.outcome==="received"){node.remove();return;}
 const label=data.outcome==="received"?"Model time":data.outcome==="cancelled"?"Stopped after":"Request failed after";
 node.textContent=label+" · "+formatModelTime(data.elapsed_ms);
}
