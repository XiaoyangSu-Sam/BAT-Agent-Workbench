"use strict";
let boardInitialized=false,submitting=false;
let pendingRunMessage=null;
async function enterWorkbench(){
 const entryGeneration = generation, entryRole = $("rolePicker").value;
 $("workbench").classList.remove("hidden");showConfig();await refreshFiles();await loadSkills();await agentWorkbench.refresh();
 if(!boardInitialized){
  boardInitialized=true;
  const sessions = await listSessions();
  const saved = sessionStorage.getItem("bat.session." + config.workspace) ?? localStorage.getItem("bat.session");
  if (generation === entryGeneration && $("rolePicker").value === entryRole && !$("prompt").value.trim() &&
      !teamWorkbench.visible() && !$("teamsDialog").open) {
   if(sessionRecords.some(s=>s.id===saved))await loadSession(saved);
   else if(saved !== "" && sessions.length)await loadSession(sessions[0].id);
   else await loadSession(null,sessionStorage.getItem(newChatRoleKey()) || entryRole || "general");
  }
 }
 editor.readOnly(busy);
 checkSelectedModel();
}
async function send(event){
 event?.preventDefault();const prompt=$("prompt").value.trim();if(!prompt)return;
 if (await slashCommands.consumeAgentCommand()) return;
 const goalAction=goalUI.control(prompt);
 if(goalAction){await goalUI.command(goalAction,true);return;}
 const question=questionCards.current();
 if(question && !prompt.startsWith("/")){await sendQuestionAnswer(question,prompt,true);return;}
 if(busy&&runId){
  if(!submitting && window.operationalBrowser?.acceptsTypedApproval(prompt)){
   if(await decide(true) && $("prompt").value.trim()===prompt){
    $("prompt").value="";
    $("prompt").dispatchEvent(new Event("input",{bubbles:true}));
   }
  }else await sendRunMessage(prompt);
  return;
 }
 if(busy||submitting||savingApprovalMode)return;
 const modelId=agentWorkbench.current()?.model_id||$("model").value;
 if(!modelId){showConnection(false);return;}
 const readOnly=textOnlyModel(modelId)||/^\/(?:plan|review)(?:\s|$)/i.test(prompt);
 if(hasDirty()&&!readOnly){error("Save your open files so the agent can work with your latest changes.");return;}
 const context=[], file=attachedFile(), currentSkills=skillsScope===chatScopeKey();
 const chosenSkills=currentSkills?[...selectedSkills]:[];
 if(file)context.push("Current file: "+file);
 const full=prompt+(context.length&&!/^\/goal(?:\s|$)/i.test(prompt)?"\n\n[Workspace context]\n"+context.join("\n"):"");
 const aboutSelection=/\b(?:this|that|selected|current)\s+(?:GitHub\s+)?issue\b|(?:这个|这条|当前|刚打开的|所选的)\s*(?:GitHub\s*)?(?:issue|工单|问题)/i.test(prompt);
 const issueReference=aboutSelection?window.sourceControl?.issueReference?.():null;
 let submittedGeneration;
 error("");submitting=true;setBusy(true);setRunStatus("submitting");communication("sending","Submitting your message…");
 try{if(!sessionId){const created=await createDraftSession(prompt.slice(0,60));adoptDraftSession(created);loadSkills(currentSkills).catch(e=>error(e.message));}
 const data=await api("/sessions/"+sessionId+"/runs",{prompt:full,model_id:modelId,expected_role_id:$("rolePicker").value,selected_skills:chosenSkills,issue_reference:issueReference||null});
 if(chosenSkills.length){selectedSkills.clear();updateContext();loadSkills().catch(e=>error(e.message));}
 if("goal" in data)goalUI.render(data.goal);
 addMessage("user",prompt);if($("prompt").value.trim()===prompt)$("prompt").value="";window.refreshComposer?.();saveComposerDraft();resetRun();setRunStatus("running");runId=data.run_id;submittedGeneration=++generation;await listSessions();
 }catch(e){error(e.message);setBusy(false);setRunStatus("failed");communication("failed","Request failed · "+e.message);}
 finally{submitting=false;}
 if(submittedGeneration!==undefined)await poll(submittedGeneration);
}
async function sendQuestionAnswer(request, content, fromComposer=false){
 if(submitting || !content || questionCards.current()?.run_id!==request.run_id)return;
 if(hasDirty()&&!textOnlyModel(questionCards.modelId())){
  error("Save your open files so the agent can work with your latest changes.");return;
 }
 const owner=sessionId, mine=generation, workspace=config.workspace_revision;
 const current=()=>owner===sessionId && mine===generation && workspace===config.workspace_revision;
 let resumed, stale;
 submitting=true;
 questionCards.sending(request,true);
 error("");
 try{
  const result=await api("/sessions/"+encodeURIComponent(owner)+"/input",{
   run_id:request.run_id,message_id:questionCards.requestId(request,content),content
  });
  if(!current())return;
  if(result.delivery!=="answer" || !result.run_id)throw new Error("The question could not be confirmed. Reload this conversation to check its status.");
  if(fromComposer && $("prompt").value.trim()===content){
   $("prompt").value="";$("prompt").dispatchEvent(new Event("input",{bubbles:true}));
  }
  questionCards.record(request,content);
  resetRun();earlierActivity(request);runId=result.run_id;resumed=++generation;setBusy(true);setRunStatus("running");
  scrollChat();
 }catch(err){
  if(current()){
   questionCards.sending(request,false);
   if(err.code==="run_input_closed" || err.status===404)stale=err.message;
   else error(err.message);
  }
 }finally{submitting=false;goalUI.updateSend();}
 if(stale && current()){
  try{await loadSession(owner,undefined,false,false,true);}
  catch(err){if(sessionId===owner)error(err.message);return;}
  if(sessionId===owner && workspace===config.workspace_revision)error(stale);
 }else if(resumed!==undefined){
  listSessions().catch(err=>{if(resumed===generation)error(err.message);});
  await poll(resumed);
 }
}
async function sendRunMessage(content){
 if(submitting)return;
 const target=runId, mine=generation, delivery=$("runMessageTiming").value;
 if(!pendingRunMessage||pendingRunMessage.target!==target||pendingRunMessage.content!==content||pendingRunMessage.delivery!==delivery)
  pendingRunMessage={target,content,delivery,message_id:crypto.randomUUID()};
 const {message_id}=pendingRunMessage;
 submitting=true;goalUI.updateSend();
 try{
  await api("/runs/"+target+"/messages",{message_id,content,delivery});
  pendingRunMessage=null;
  if(mine!==generation)return;
  if($("prompt").value.trim()===content){$("prompt").value="";window.refreshComposer?.();saveComposerDraft();}
  communication("sending",queuedMessageLabel(delivery));
 }catch(err){if(mine===generation)error(err.message);}
 finally{submitting=false;goalUI.updateSend();}
}
async function decide(approved,allowAll=false){
 const mine=generation, selectedRun=runId, selectedApproval=approvalId;
 for(const id of ["approve","deny","allowAll"])$(id).disabled=true;
 try{await api("/runs/"+selectedRun+"/approval",{approval_id:selectedApproval,approved,allow_all_execution:allowAll});
 if(mine===generation&&selectedApproval===approvalId)$("approval").classList.add("hidden");await listSessions();return true;}
 catch(e){if(mine===generation)error(e.message);}finally{for(const id of ["approve","deny","allowAll"])$(id).disabled=false;}
}
function toggleSkills(value) {
 const panel = $("skillsPanel"), button = $("skillsToggle");
 const open = value ?? panel.classList.contains("hidden");
 const returnFocus = panel.contains(document.activeElement);
 panel.classList.toggle("hidden", !open);
 button.classList.toggle("active", open);
 button.setAttribute("aria-expanded", String(open));
 $("skillPanelStatus").textContent = "";
 if (open) {
  $("workArea").classList.remove("history-open");
  $("closeSkills").focus();
 } else if (returnFocus) {
  (button.getClientRects().length ? button : $("chatActivity")).focus();
 }
}
function initAppEvents(){
 $("prompt").addEventListener("input", () => {
  if (!composerDraftKey && config) {
   const role = $("rolePicker").value || "general";
   composerDraftKey = draftKey(sessionId);
   if (!sessionId) { rememberSession(null); sessionStorage.setItem(newChatRoleKey(), role); }
  }
  saveComposerDraft();
 });
 window.addEventListener("pagehide", saveComposerDraft);
 $("showReasoning").checked=localStorage.getItem("bat.reasoning")==="true";updateReasoning();
 $("showReasoning").onchange=()=>{localStorage.setItem("bat.reasoning",$("showReasoning").checked);updateReasoning();};
 $("contextGauge").onclick=()=>{
  const closed = $("contextDetails").classList.toggle("hidden");
  $("contextGauge").setAttribute("aria-expanded", String(!closed));
 };
 slashCommands.init();goalUI.init();chatProjects.init();
 initPolicyHelp();
 $("composer").onsubmit=send;$("prompt").onkeydown=e=>{if(!e.isComposing&&e.keyCode!==229&&(e.ctrlKey||e.metaKey)&&e.key==="Enter")send(e);};
 $("newSession").onclick=()=>loadSession(null,undefined,true).catch(e=>error(e.message));
 $("model").onchange=()=>{activateModel($("model").value);loadSkills().catch(e=>error(e.message));};
 $("policy").onchange=changeApprovalMode;
 $("providerBadge").onclick=()=>checkSelectedModel(true);
 document.addEventListener("visibilitychange",()=>{if(!document.hidden)checkSelectedModel();});
 setInterval(()=>checkSelectedModel(), 15_000);
 $("cancel").onclick=async()=>{try{$("cancel").disabled=true;await api("/runs/"+runId+"/cancel",{});}catch(e){error(e.message);}finally{$("cancel").disabled=false;}};
 $("approve").onclick=()=>decide(true);$("allowAll").onclick=()=>decide(true,true);$("deny").onclick=()=>decide(false);
 $("skillsToggle").onclick=()=>toggleSkills();$("closeSkills").onclick=()=>toggleSkills(false);$("closeSkill").onclick=()=>$("skillDialog").close();
 $("refreshSkills").onclick=async()=>{try{await api("/skills/refresh",{});await loadSkills();}catch(e){error(e.message);}};
 for(const button of document.querySelectorAll("[data-prompt]"))button.onclick=()=>{$("prompt").value=button.dataset.prompt;window.refreshComposer?.();$("prompt").focus();};
 for(const button of document.querySelectorAll("[data-panel]"))button.onclick=()=>{
 for(const other of document.querySelectorAll("[data-panel]"))other.classList.toggle("active",other===button);
 for(const id of ["output","changes","events"])$(id).classList.toggle("hidden",id!==button.dataset.panel);};
 let diagnosticCheck=null;
 $("diagnose").onclick=()=>{
  if(!$("model").value)return;
  $("diagnosticStatus").textContent="";$("diagnosticResult").textContent="";
  $("runDiagnostic").disabled=false;$("diagnosticDialog").showModal();
 };
 $("runDiagnostic").onclick=async()=>{
  if(diagnosticCheck || busy)return;
  const check=new AbortController();
  diagnosticCheck=check;$("runDiagnostic").disabled=true;
  $("diagnosticStatus").textContent="Testing chat and tool calls…";$("diagnosticResult").textContent="";
  try{
   const data=await api("/diagnostics/"+encodeURIComponent($("model").value),{},"POST",check.signal);
   if(check.signal.aborted)return;
   let message="Chat works. The tool round trip was not confirmed.";
   if(data.mode==="offline")message="Offline demo · No real model was tested";
   else if(data.tools==="passed")message="Verified · Chat and tool round trip passed.";
   else if(data.tools==="disabled")message="Chat works. Tools are disabled for this connection.";
   else if(data.message)message+=" "+data.message;
   $("diagnosticStatus").textContent=message;$("diagnosticResult").textContent=JSON.stringify(data,null,2);
  }catch(e){
   if(!check.signal.aborted){$("diagnosticStatus").textContent="Check failed";$("diagnosticResult").textContent=[e.message,...(e.details?.suggestions||[])].join("\n");}
  }finally{
   if(diagnosticCheck===check){diagnosticCheck=null;$("runDiagnostic").disabled=false;}
  }
 };
 $("diagnosticDialog").addEventListener("close",()=>{diagnosticCheck?.abort();diagnosticCheck=null;});
 $("closeDiagnostic").onclick=()=>$("diagnosticDialog").close();
 $("export").onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify({run_id:runId,events},null,2)],{type:"application/json"}));const a=el("a");a.href=url;a.download="Agentlab-run-"+(runId||"empty")+".json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
}
(async()=>{try{initEditor();agentWorkbench.init();teamWorkbench.init();initWorkspaceEvents();initConnectionEvents();initAppEvents();initLayoutEvents();config=await api("/config");$("boot").classList.add("hidden");showConfig();
 if(config.setup_required&&sessionStorage.getItem("bat.preview")!=="true")showConnection(true);else await enterWorkbench();
 }catch(e){$("boot").classList.remove("hidden");$("boot").textContent="Unable to open workspace: "+e.message;}})();
