"use strict";
let testedConnection=null, connectionVersion=0, discoveredModels=[];
let capabilityCheckId=null, activeCheck=null;
const modelHealth = new Map();
const modelChecks = new Set();
const healthMaxAge = 120_000;

function showProvider() {
 const model = config.models.find(m => m.id === $("model").value);
 const badge = $("providerBadge");
 const result = modelHealth.get(model?.id);
 const state = model?.provider === "fake" ? "demo"
  : !model ? "unconfigured"
  : modelChecks.has(model.id) ? "checking"
  : result?.state || "unknown";
 const labels = {
  demo: "Offline demo", unconfigured: "Not connected", checking: "Checking",
  unknown: "Not checked", online: "Connected", offline: "Connection failed"
 };
 const label = labels[state];
 $("providerText").textContent = label;
 badge.dataset.state = state;
 badge.disabled = !model || model.provider === "fake";
 const lines = [model ? model.model + " · " + label : label];
 if (result) lines.push(result.detail, "Checked " + new Date(result.time).toLocaleTimeString());
 if (!badge.disabled) lines.push("Click to check again");
 badge.title = lines.join("\n");
 badge.setAttribute("aria-label", lines.join(". "));
}

function recordModelHealth(id, connected, detail, time = Date.now()) {
 const model = config.models.find(m => m.id === id);
 if (!model || model.provider === "fake" || (modelHealth.get(id)?.time ?? 0) > time) return;
 modelHealth.set(id, {state: connected ? "online" : "offline", detail, time});
 showProvider();
}

async function checkSelectedModel(force = false) {
 if (busy || document.hidden || !$("connectionScreen").classList.contains("hidden")) return;
 const id = $("model").value;
 const model = config?.models.find(m => m.id === id);
 if (!model?.ready || model.provider === "fake" || modelChecks.has(id)) return;
 if (!force && Date.now() - (modelHealth.get(id)?.time ?? 0) < healthMaxAge) return;
 const started = Date.now();
 modelChecks.add(id);
 showProvider();
 const isCurrentConfig = () => config.models.find(m => m.id === id) === model;
 try {
  const result = await api("/models/" + encodeURIComponent(id) + "/check", {});
  if (isCurrentConfig()) recordModelHealth(id, result.connected, result.message, started);
 } catch (e) {
  if (e.code !== "workspace_busy" && isCurrentConfig()) recordModelHealth(id, false, e.message, started);
 } finally {
  modelChecks.delete(id);
  showProvider();
  if (!isCurrentConfig() && $("model").value === id) checkSelectedModel();
 }
}

function activateModel(id) {
 $("model").value = id;
 localStorage.setItem("bat.model", id);
 $("diagnose").disabled = busy || !id;
 contextUsage = {};
 renderContext();
 communication("idle", "Ready · No request in progress");
 showProvider();
 checkSelectedModel();
}

function connectionValue(){
 const secret=$("apiKey").value,env=$("keyEnv").value.trim(),existing=config.models.find(m=>m.id===$("savedConnection").value);
 const budget=$("completionBudget").value;
 return {id:$("connectionId").value.trim(),endpoint:$("endpoint").value.trim(),model:$("modelName").value.trim(),
 create_only:!existing,
 endpoint_mode:$("endpointMode").value,
 auth_mode:secret?"session":env?"env":$("reuseKey").checked?"saved":"none",session_api_key:secret,api_key_env:env||"LLM_API_KEY",
 tool_mode:$("toolMode").value,temperature:existing?.temperature??0.2,timeout:existing?.timeout??180,
 connect_timeout:existing?.connect_timeout??10,max_retries:existing?.max_retries??2,
 auto_output:budget==="",max_tokens:budget===""?4096:Number(budget),
 preserve_tool_reasoning:existing?.preserve_tool_reasoning??null,trust_env:existing?.trust_env??true,context_window:$("contextWindow").value?Number($("contextWindow").value):null};
}
function setActiveCheck(check, status) {
 activeCheck = check;
 $("cancelCheck").classList.toggle("hidden", !check);
 $("cancelCheck").onclick = check && (() => {
  stopCheck();
  if(status)status.textContent="Check cancelled.";
  else connectionResult("Check cancelled.","pending");
 });
 $("testConnection").disabled = !!check;
 $("testVision").disabled = !!check;
 $("runProbe").disabled = !!check || !capabilityCheckId;
 $("probeBudget").disabled = !!check || !capabilityCheckId;
 $("enterWorkspace").disabled = !!check || !testedConnection;
}
function stopCheck() {
 activeCheck?.abort();
 setActiveCheck(null);
}
function invalidateConnection(){
 connectionVersion++;testedConnection=null;capabilityCheckId=null;stopCheck();
 $("connectionResult").classList.add("hidden");$("useSavedModel").disabled=true;
 $("capabilityPanel").classList.add("hidden");$("probeControls").open=false;
 $("probeStatus").textContent="";
 $("visionDiagnostic").classList.add("hidden");
}
function fillConnection(current){
 invalidateConnection();const real=current?.provider!=="fake";
 $("endpoint").value=real?current?.endpoint||"":"";
 $("endpointMode").value=real?current?.endpoint_mode||"auto":"auto";
 $("modelName").value=real?current?.model||"":"";
 let availableId = "default";
 for (let n = 2; config.models.some(m => m.id === availableId); n++) availableId = "connection-" + n;
 $("connectionId").value=real?current?.id||availableId:availableId;
 $("connectionId").readOnly=!!current && real;
 $("apiKey").value="";$("keyEnv").value=current?.credential_env||"";$("toolMode").value=current?.tool_mode||"native";
 $("contextWindow").value=current?.context_window||"";
 $("completionBudget").value=current && real && !current.auto_output ? current.max_tokens??4096 : "";
 $("reuseKey").checked=!!current?.ready&&!!current?.credential_configured&&!current?.credential_env;
 $("reuseKeyLabel").classList.toggle("hidden",!$("reuseKey").checked);
 $("savedConnection").value=real?current?.id||"":"";
 $("useSavedModel").classList.toggle("hidden", !current?.ready || !real);
 $("useSavedModel").disabled = !current?.ready || !real;
 $("visionDiagnostic").classList.toggle("hidden", !current?.ready || !real);
 $("testVision").disabled = false;
 $("visionStatus").textContent = "";
 $("enterWorkspace").firstChild.textContent = current && real ? "Save changes & use " : "Save & use model ";
 discoveredModels=[];$("discoveredModels").replaceChildren();$("discoveredModels").classList.add("hidden");
 $("discoveryHelp").textContent="Find models fills a dropdown from your service. You can also enter a name.";
 if (current?.capabilities && real) renderCapabilities(current.capabilities);
}
async function showConnection(required=false){
 if (!required) {
  try {config = await api("/config");}
  catch (e) {error(e.message); return;}
 }
 const current=config.models.find(m=>m.id===$("model").value)||config.models.find(m=>m.id===config.default_model);
 $("savedConnection").replaceChildren(el("option","New connection…"));$("savedConnection").firstChild.value="";
 for(const m of config.models.filter(m=>m.provider!=="fake")){const option=el("option",m.model+" · "+m.id);option.value=m.id;$("savedConnection").append(option);}
 $("previewWorkspace").classList.toggle("hidden",!config.setup_required);document.querySelector(".preview-note").classList.toggle("hidden",!config.setup_required);
 fillConnection(current);$("connectionTitle").textContent=required?"Connect your model":"Model connection settings";
 $("connectionClose").classList.toggle("hidden",required);$("connectionScreen").classList.remove("hidden");
 if(required)$("workbench").classList.add("hidden");$("endpoint").focus({preventScroll:true});
}
function connectionResult(text,kind){$("connectionResult").textContent=text;$("connectionResult").className="connection-result "+kind;}
function renderCapabilities(report) {
 const tokens = n => n.toLocaleString("en-US") + " tokens";
 const manual = connectionValue();
 const values = $("capabilityValues");
 values.replaceChildren();
 function row(label, value, source) {
  const entry = el("div"), detail = el("dd", value ?? "Not reported");
  if (source && value != null) detail.append(el("small", source));
  entry.append(el("dt", label), detail); values.append(entry);
 }
 const parameters = list => list == null ? null : list.join(", ") || "None listed";
 const count = n => n == null ? null : tokens(n);
 const reported = "Reported by service";
 row("Context window", count(report.context_window), reported);
 row("Maximum output per request", count(report.max_output_tokens), reported);
 row("Supported request parameters", parameters(report.supported_parameters), reported);
 if (report.output_token_parameter) row("Output field used in test", report.output_token_parameter, "Request accepted");
 if (report.rejected_parameters?.length) row("Rejected parameters", parameters(report.rejected_parameters), "Rejected by service");
 if (report.supported_parameters && !report.supported_parameters.includes("tools"))
  row("Native tool calling", "Unavailable for this deployment", reported);
 if (report.enforced_output_limit) row("Enforced output limit", tokens(report.enforced_output_limit),
  "Observed for this deployment" + (report.enforced_at ? " · " + new Date(report.enforced_at).toLocaleString() : ""));
 if (report.catalog_context_window) row("Catalog context window", tokens(report.catalog_context_window), "Model catalog · deployment unconfirmed");
 if (report.catalog_max_output_tokens) row("Catalog maximum output", tokens(report.catalog_max_output_tokens), "Model catalog · deployment unconfirmed");
 if (report.catalog_supported_parameters != null) row("Catalog request parameters", parameters(report.catalog_supported_parameters), "Model catalog · deployment unconfirmed");
 if (manual.context_window) row("Manual context window", tokens(manual.context_window), "Entered manually");
 if (!manual.auto_output) row("Your output budget", tokens(manual.max_tokens), "Entered manually");

 const limits = [report.max_output_tokens, report.enforced_output_limit].filter(n => n > 0);
 if (!manual.auto_output) limits.push(manual.max_tokens);
 const ceiling = limits.length ? Math.min(...limits) : 4096;
 const detail = [];
 if (manual.tool_mode==="native" && report.supported_parameters && !report.supported_parameters.includes("tools"))
  detail.push("Chat will run without native tools. Select JSON protocol to use text-based tool calls.");
 if (report.supported_parameters != null && !report.output_token_parameter && !report.supported_parameters.some(p => ["max_tokens","max_completion_tokens"].includes(p)))
  detail.push("The service lists no compatible field for applying an output allowance.");
 if (report.max_output_tokens && report.enforced_output_limit && report.max_output_tokens !== report.enforced_output_limit)
  detail.push("The reported and enforced limits differ. Agent Lab uses the lower limit.");
 if (manual.context_window && report.context_window && manual.context_window !== report.context_window)
  detail.push("Effective context window: " + tokens(Math.min(manual.context_window, report.context_window)) + ".");
 if(report.supported_parameters && !report.supported_parameters.some(p => ["max_tokens","max_completion_tokens"].includes(p)) && !report.output_token_parameter)
  detail.push("The deployment lists no compatible output allowance field. Bounded chat is unavailable.");
 else detail.push((manual.auto_output ? "Automatic working budget: " : "Effective output budget: ") + tokens(ceiling) + ". The remaining context can reduce the allowance for a request.");
 $("effectiveBudget").textContent = detail.join(" ");
 $("capabilityScope").textContent = [report.model, report.endpoint, report.checked_at && "Checked " + new Date(report.checked_at).toLocaleString()].filter(Boolean).join(" · ");
 const results = $("probeResults");
 results.replaceChildren();
 function probeResult(label, probe) {
  if (!probe) return;
  const status = {accepted:"Request accepted", rejected:"Request rejected", unsupported:"Parameter unsupported", timeout:"Timed out",
   inconclusive:"Inconclusive", truncated:"Output truncated", cancelled:"Cancelled", skipped:"Skipped"}[probe.status] || "Inconclusive";
  const item = el("p");
  item.append(el("strong", label + " · " + status));
  const usage = [];
  if(probe.requested != null)usage.push(tokens(probe.requested) + " requested");
  if(probe.requested != null || probe.generated != null)
   usage.push(probe.generated == null ? "usage not reported" : probe.generated.toLocaleString("en-US") + " tokens generated");
  if(probe.checked_at && label === "Allowance check")usage.push(new Date(probe.checked_at).toLocaleString());
  if(usage.length)item.append(el("br"), document.createTextNode(usage.join(" · ")));
  if (probe.message) item.append(el("br"), document.createTextNode(probe.message));
  results.append(item);
 }
 probeResult("Quick check", report.quick_probe);
 probeResult("Allowance check", report.last_probe);
 $("probeControls").classList.remove("hidden");
 if (!capabilityCheckId) $("probeStatus").textContent="Test connection to check a new allowance.";
 $("capabilityPanel").classList.remove("hidden");
}
function renderConnectionReport(result,failed=false){
 const host=$("connectionResult");host.replaceChildren();host.className="connection-result "+(failed?"failure":"success");
 const heading = result.reply_status==="output_truncated" ? "Reached " : "Connected to ";
 host.append(el("strong",failed?"Connection failed — "+result.message:heading+result.model+" · "+result.elapsed_ms+" ms"));
 if(result.http_status)host.append(el("div","HTTP "+result.http_status));
 if(!failed && result.message)host.append(el("div",(result.reply_status==="complete"?"Verified · ":"")+result.message));
 if(failed){const actions=result.suggestions||["Check the endpoint and model name, then try again."];
 const list=el("ul");for(const action of actions)list.append(el("li",action));host.append(list);}
 const {capability_check_id, capabilities, ...diagnostic}=result;
 const detail=el("details");detail.append(el("summary","Technical details"),
 el("pre",JSON.stringify(diagnostic,null,2)));host.append(detail);
}
function initConnectionEvents(){
 $("previewWorkspace").onclick=async()=>{
 invalidateConnection();$("apiKey").value="";sessionStorage.setItem("bat.preview","true");
 $("connectionScreen").classList.add("hidden");
 try{await enterWorkbench();}catch(e){error(e.message);}
 };
 $("connectFromWorkspace").onclick=()=>showConnection(false);
 const draftEdited = e => {
  if (["savedConnection","probeBudget","discoveredModels"].includes(e.target.id)) return;
  invalidateConnection();
  if(e.target.id==="modelName")$("discoveredModels").value="";
  if (["endpoint","endpointMode","connectionId","apiKey","keyEnv","reuseKey"].includes(e.target.id)) {
   discoveredModels=[];$("discoveredModels").classList.add("hidden");
   $("discoveryHelp").textContent="Find models again to refresh the list for this connection.";
  }
 };
 $("connectionForm").oninput=draftEdited;
 $("connectionForm").onchange=draftEdited;
 $("connectionForm").addEventListener("invalid", e => {const details=e.target.closest("details");if(details)details.open=true;}, true);
 $("endpoint").addEventListener("input",()=>{$("reuseKey").checked=false;$("reuseKeyLabel").classList.add("hidden");});
 $("connectionId").addEventListener("input",()=>{$("reuseKey").checked=false;$("reuseKeyLabel").classList.add("hidden");});
 $("savedConnection").onchange=()=>fillConnection(config.models.find(m=>m.id===$("savedConnection").value));
 $("testVision").onclick=async()=>{
  const id = $("savedConnection").value;
  if (!id || $("testVision").disabled) return;
  const check = new AbortController();
  setActiveCheck(check, $("visionStatus"));
  $("visionStatus").textContent = "Testing image input and native tool calling…";
  try {
   const result = await api("/diagnostics/" + encodeURIComponent(id) + "/vision", {}, "POST", check.signal);
   if (!check.signal.aborted) $("visionStatus").textContent = (result.vision_tools === "passed" ? "Verified · " : "") + result.message;
  } catch (e) {
   if (!check.signal.aborted) $("visionStatus").textContent = [e.message, ...(e.details?.suggestions || [])].join(" ");
  } finally {
   if (activeCheck === check) setActiveCheck(null);
  }
 };
 $("addModel").onclick=()=>{fillConnection();$("connectionId").focus();};
 $("useSavedModel").onclick=async()=>{
  const id = $("savedConnection").value;
  if (!config.models.some(m => m.id === id && m.ready)) return;
  invalidateConnection();
  $("connectionScreen").classList.add("hidden");
  activateModel(id);
  try { await enterWorkbench(); } catch (e) { error(e.message); }
 };
 $("discoveredModels").onchange=()=>{const item=discoveredModels.find(m=>m.id===$("discoveredModels").value);if(item)$("modelName").value=item.id;invalidateConnection();};
 $("findModels").onclick=async()=>{
 if(!$("endpoint").reportValidity())return;
 const value=connectionValue();value.model=value.model||"discovery";
 const version=connectionVersion;$("findModels").disabled=true;$("discoveryHelp").textContent="Requesting available models…";
 try{const result=await api("/models/discover",value);if(version!==connectionVersion)return;
 discoveredModels=result.models;$("discoveredModels").replaceChildren();const option=el("option","Choose an available model…");option.value="";$("discoveredModels").append(option);
 for(const m of discoveredModels){const option=el("option",m.id);option.value=m.id;$("discoveredModels").append(option);}
 $("discoveredModels").classList.toggle("hidden",!discoveredModels.length);
 $("discoveryHelp").textContent=discoveredModels.length?"Select a model below. The service supplied this list.":"No models were listed. Enter the model name from your service owner.";
 }catch(e){if(version===connectionVersion)$("discoveryHelp").textContent=e.message+" You can still enter a model name and test it.";}
 finally{$("findModels").disabled=false;}
 };
 $("connectionClose").onclick=()=>{invalidateConnection();$("apiKey").value="";$("connectionScreen").classList.add("hidden");checkSelectedModel();};
 $("testConnection").onclick=async()=>{
 if(activeCheck||!$("connectionForm").reportValidity())return;
 const value=connectionValue(),fingerprint=JSON.stringify(value);
 if (value.create_only && config.models.some(m => m.id === value.id)) {
  connectionResult("Choose a unique connection name.", "failure");
  return;
 }
 const check=new AbortController();
 testedConnection=null;capabilityCheckId=null;setActiveCheck(check);
 $("capabilityPanel").classList.add("hidden");$("probeStatus").textContent="";
 connectionResult("Testing your endpoint… This may take up to 30 seconds.","pending");
 try{const result=await api("/models/test",value,"POST",check.signal);if(check.signal.aborted||fingerprint!==JSON.stringify(connectionValue()))return;
 testedConnection={fingerprint,message:result.message};capabilityCheckId=result.capability_check_id;renderConnectionReport(result);
 if(result.capabilities)renderCapabilities(result.capabilities);
 }catch(e){
  if(!check.signal.aborted && fingerprint===JSON.stringify(connectionValue())){
   renderConnectionReport(e.details||{message:e.message},true);
   if(e.details?.capabilities)renderCapabilities(e.details.capabilities);
  }
 }
 finally{if(activeCheck===check)setActiveCheck(null);}
 };
 $("runProbe").onclick=async()=>{
  const draft=connectionValue();
  if(activeCheck || !capabilityCheckId || testedConnection?.fingerprint!==JSON.stringify(draft))return;
  const check=new AbortController(), maxTokens=Number($("probeBudget").value);
  setActiveCheck(check, $("probeStatus"));
  $("probeStatus").textContent="Checking allowance…";
  try {
   const result=await api("/models/probe",{connection:draft,max_tokens:maxTokens,capability_check_id:capabilityCheckId},"POST",check.signal);
   if(check.signal.aborted || testedConnection?.fingerprint!==JSON.stringify(connectionValue()))return;
   capabilityCheckId=result.capability_check_id;
   renderCapabilities({...result.capabilities,last_probe:result.probe});
   $("probeStatus").textContent="";
  } catch(e) {
   if(!check.signal.aborted)$("probeStatus").textContent=e.message;
  } finally {
   if(activeCheck===check)setActiveCheck(null);
  }
 };
 $("connectionForm").onsubmit=async e=>{
 e.preventDefault();const value=connectionValue();if($("enterWorkspace").disabled||testedConnection?.fingerprint!==JSON.stringify(value))return;
 const healthMessage=testedConnection.message;
 $("enterWorkspace").disabled=true;
 try {
  config = await api("/models", {...value, capability_check_id:capabilityCheckId});
  $("apiKey").value = "";
  testedConnection = null;
  showConfig();
  recordModelHealth(value.id, true, healthMessage);
  $("connectionScreen").classList.add("hidden");
  activateModel(value.id);
  await enterWorkbench();
 }
 catch(err){connectionResult(err.message,"failure");$("enterWorkspace").disabled=!testedConnection;}
 };
 $("settingsButton").onclick=()=>showConnection(false);
}
