"use strict";
let activePath=null,editor,dialogAction=null;
const documents=new Map(),workspaceDrafts=new Map();
let fileRequest=0,workspaceCheck=0;
let currentDirectory=".",directoryHistory=[],expandedFolders=new Set(),directories=new Map(),directoryRequest=0;
let searchResults=null,searchRequest=0,picker=null,pickerRequest=0;
function rememberSession(id){
 sessionStorage.setItem("bat.session."+config.workspace,id||"");
 localStorage.setItem("bat.session",id||"");
}
function normalize(text){return text.replace(/\r\n/g,"\n");}
function extensionLabel(path){return ({py:"Python",js:"JavaScript",ts:"TypeScript",json:"JSON",yaml:"YAML",yml:"YAML",md:"Markdown",html:"HTML",css:"CSS",toml:"TOML"})[path?.split(".").pop()]||"Plain Text";}
function fileIcon(path){return ({py:"py",js:"JS",ts:"TS",json:"{}",md:"M↓",yaml:"Y",yml:"Y",html:"<>",css:"#",toml:"⚙"})[path.split(".").pop()]||"≡";}
function initEditor(){editor=BATEditor.create($("editorHost"),text=>{const doc=documents.get(activePath);if(doc){const wasDirty=doc.dirty;doc.content=text;doc.dirty=text!==doc.base;if(wasDirty!==doc.dirty)updateContext();renderTabs();updateEditorStatus();}},
 (line,col)=>{$("cursorStatus").textContent="Ln "+line+", Col "+col;},()=>saveActive().catch(e=>error(e.message)));window.editorReady=true;}
function hasDirty(){return [...documents.values()].some(d=>d.dirty);}
function updateEditorStatus(){const doc=documents.get(activePath);$("saveFile").disabled=!doc||!doc.dirty||busy;$("editorHint").textContent=doc?(doc.dirty?"Unsaved":busy?"Agent is working · Read only":"Saved"):"";$("fileConflict").classList.toggle("hidden",!doc?.conflict);$("languageStatus").textContent=extensionLabel(activePath);$("encodingStatus").textContent=doc?"UTF-8 · "+doc.line_ending:"UTF-8";}
function renderTabs(){
 $("editorTabs").replaceChildren();for(const [name,doc] of documents){
 const tab=el("div",undefined,"editor-tab"+(name===activePath?" active":""));tab.setAttribute("role","tab");tab.setAttribute("aria-selected",String(name===activePath));tab.tabIndex=0;tab.title=name;
 tab.append(el("span",fileIcon(name),"file-icon"),el("span",name.split("/").pop()),el("span",doc.dirty?"●":"","dirty"));const close=el("button","×","tab-close");close.setAttribute("aria-label","Close "+name);close.onclick=e=>{e.stopPropagation();closeFile(name);};tab.append(close);
 tab.onclick=()=>activate(name);tab.onkeydown=e=>{if(e.key==="Enter")activate(name);};$("editorTabs").append(tab);
 }if(!documents.size)$("editorTabs").append(el("span","Welcome","empty-tab"));updateEditorStatus();
}
function activate(name){activePath=name;const doc=documents.get(name);$("editorEmpty").classList.toggle("hidden",!!doc);$("editorHost").classList.toggle("hidden",!doc);
 if(doc){showEditor(true);editor.load(doc.content,name,busy);$("breadcrumbs").textContent=name.replaceAll("/","  ›  ");}else{editor.load("","",true);$("breadcrumbs").textContent=config.workspace;}
 renderTabs();renderFileTree();updateContext();
}
async function openFile(name){
 const request=++fileRequest;
 if (/\.(docx?|pdf|xlsx?)$/i.test(name)) { await requestWorkbench.openSource(name); return; }
 if(!documents.has(name)){
  let data;
  try{data=await api("/workspace/file?path="+encodeURIComponent(name));}
  catch(err){if(request===fileRequest)throw err;return;}
  if(request!==fileRequest)return;
  const text=normalize(data.content);documents.set(name,{...data,base:text,content:text,dirty:false,conflict:false});
 }
 activate(name);
}
function closeFile(name){const doc=documents.get(name);if(doc?.dirty&&!confirm("“"+name+"” has unsaved changes. Close and discard them?"))return;documents.delete(name);if(activePath===name)activate(documents.keys().next().value||null);else renderTabs();}
async function saveActive(){
 const name=activePath,doc=documents.get(name);if(!doc||!doc.dirty||busy)return;error("");let content=doc.content;
 if(doc.line_ending==="CRLF")content=content.replace(/\n/g,"\r\n");if(doc.bom)content="\ufeff"+content;
 const savedText=doc.content;
 try{const result=await api("/workspace/file",{path:name,content,expected_sha256:doc.sha256});Object.assign(doc,{sha256:result.sha256,base:savedText,dirty:doc.content!==savedText,conflict:false});renderTabs();updateContext();await refreshFiles();}
 catch(e){if(e.code==="file_conflict"){doc.conflict=true;updateEditorStatus();}throw e;}
}
async function reloadActive(){const doc=documents.get(activePath);if(!doc)return;if(doc.dirty&&!confirm("Reloading will discard unsaved changes in this file. Continue?"))return;
 const name=activePath,data=await api("/workspace/file?path="+encodeURIComponent(name));if(documents.get(name)!==doc)return;const text=normalize(data.content);documents.set(name,{...data,base:text,content:text,dirty:false,conflict:false});if(activePath===name)activate(name);error("");}
async function syncOpenFiles(){
 const revision=config.workspace_revision;
 for(const [name,doc] of [...documents]){
  if(config.workspace_revision!==revision)break;
  const hash=doc.sha256;
  const current=()=>revision===config.workspace_revision&&documents.get(name)===doc&&doc.sha256===hash;
  try{
   const data=await api("/workspace/file?path="+encodeURIComponent(name));
   if(!current())continue;
   doc.conflict=false;
   if(data.sha256===hash)continue;
   if(doc.dirty){doc.conflict=true;continue;}
   const text=normalize(data.content);Object.assign(doc,data,{base:text,content:text});
   if(activePath===name)editor.load(text,name,busy);
  }catch(err){if(current()&&err.code!=="workspace_changed")doc.conflict=true;}
 }
 renderTabs();
}
async function syncChangedFile(name){await refreshFiles();if(documents.has(name))await syncOpenFiles();}
function fileButton(name, path) {
 const button=el("button",undefined,"file-row"+(path===activePath?" selected":""));
 button.type="button";button.title=path;button.setAttribute("aria-label",name);
 const icon=el("span",fileIcon(name),"file-icon");icon.setAttribute("aria-hidden","true");
 button.append(icon,el("span",name));button.onclick=()=>openFile(path).catch(e=>error(e.message));
 return button;
}
function actionButton(label, title, action, cls) {
 const button=el("button",label,cls);
 button.type="button";button.title=title;button.setAttribute("aria-label",title);
 button.onclick=()=>Promise.resolve(action()).catch(e=>error(e.message));
 return button;
}
function fileNavigation(){
 $("fileBack").disabled=!directoryHistory.length;$("fileUp").disabled=currentDirectory===".";
 const location=$("fileLocation");location.replaceChildren();
 const parts=currentDirectory==="."?[]:currentDirectory.split("/");
 const root=actionButton(config.workspace.split(/[\\/]/).filter(Boolean).pop()||config.workspace,"Workspace root",()=>navigateDirectory("."),"text-btn");
 root.title=config.workspace;location.append(root);
 let path="";
 for(const part of parts){
  path=path?path+"/"+part:part;
  const target=path;
  location.append(el("span","/"),actionButton(part,"Open "+target,()=>navigateDirectory(target),"text-btn"));
 }
}
async function navigateDirectory(path, back=false){
 if(path===currentDirectory)return;
 if(!back)directoryHistory.push(currentDirectory);
 currentDirectory=path;expandedFolders.clear();directories.clear();
 $("fileFilter").value="";searchResults=null;++searchRequest;
 renderFileTree();await refreshFiles();
}
function loadDirectory(path,offset=0){
 return api("/workspace/directory?"+new URLSearchParams({path,offset}));
}
async function refreshFiles(){
 const mine=++directoryRequest,paths=[currentDirectory,...expandedFolders];
 const pages=await Promise.all(paths.map(async path=>{
  try{return [path,await loadDirectory(path)];}
  catch(err){
   if(path!==currentDirectory&&(err.code==="file_not_found"||err.code==="not_directory"))return [path,null];
   throw err;
  }
 })).catch(err=>{
  if(mine===directoryRequest&&currentDirectory!=="."&&["file_not_found","not_directory"].includes(err.code)){
   currentDirectory=".";directoryHistory=[];expandedFolders.clear();directories.clear();
   return null;
  }
  throw err;
 });
 if(mine!==directoryRequest)return;
 if(!pages)return refreshFiles();
 directories=new Map(pages.filter(([path,page])=>{if(!page)expandedFolders.delete(path);return page;}));
 if($("fileFilter").value.trim())await findFiles();
 else renderFileTree();
}
async function moreEntries(path){
 const page=directories.get(path);
 if(page?.next_offset==null)return;
 const next=await loadDirectory(path,page.next_offset);
 if(page!==directories.get(path))return;
 directories.set(path,{...next,entries:page.entries.concat(next.entries)});renderFileTree();
}
async function toggleFolder(path){
 if(expandedFolders.delete(path)){renderFileTree();return;}
 expandedFolders.add(path);
 if(!directories.has(path)){
  const mine=directoryRequest;
  try{
   const data=await loadDirectory(path);
   if(mine!==directoryRequest)return;
   directories.set(path,data);
  }catch(err){expandedFolders.delete(path);throw err;}
 }
 renderFileTree();
}
async function findFiles(){
 const mine=++searchRequest,query=$("fileFilter").value.trim();
 if(!query){searchResults=null;renderFileTree();return;}
 const data=await api("/workspace/tree?"+new URLSearchParams({path:currentDirectory}));
 if(mine!==searchRequest)return;
 searchResults={paths:data.files.filter(path=>path.toLowerCase().includes(query.toLowerCase())),limited:data.possibly_truncated};
 renderFileTree();
}
function renderFileTree(){
 fileNavigation();
 const host=$("fileTree");host.replaceChildren();$("fileLimit").classList.add("hidden");
 if($("fileFilter").value.trim()){
  if(!searchResults)return;
  for(const path of searchResults.paths)host.append(fileButton(path,path));
  if(!searchResults.paths.length)host.append(el("p","No matching files.","folder-note"));
  $("fileLimit").classList.toggle("hidden",!searchResults.limited);return;
 }
 function draw(path,parent,depth){
  const contents=directories.get(path);
  if(!contents)return;
  for(const item of contents.entries){
   if(item.kind==="file"){
    const button=fileButton(item.name,item.path);button.style.paddingLeft=(14+depth*12)+"px";parent.append(button);continue;
   }
   const row=el("div",undefined,"directory-row");row.style.paddingLeft=(depth*12)+"px";
   const open=expandedFolders.has(item.path);
   const expand=actionButton(open?"⌄":"›",(open?"Collapse ":"Expand ")+item.name,()=>toggleFolder(item.path),"folder-toggle");
   expand.setAttribute("aria-expanded",String(open));
   const folder=actionButton(item.name,"Open folder "+item.name,()=>navigateDirectory(item.path),"file-row");
   row.append(expand,folder);parent.append(row);
   if(open)draw(item.path,parent,depth+1);
  }
  if(contents.next_offset!=null)parent.append(actionButton("Show more","Show more entries in "+path,()=>moreEntries(path),"folder-more"));
  if(!contents.entries.length){
   const note=el("p","This folder is empty.","folder-note");note.style.paddingLeft=(14+depth*12)+"px";parent.append(note);
  }
 }
 draw(currentDirectory,host,0);
}
function attachedFile(){
 if(!activePath||!$("attachFile").checked)return "";
 return activePath+(documents.get(activePath)?.dirty?" (last saved version on disk)":"");
}
function updateContext(){const host=$("contextChips"),file=attachedFile();host.replaceChildren();if(file)host.append(el("span",fileIcon(activePath)+" "+file,"context-chip"));for(const id of selectedSkills){const chip=el("button","✧ "+id+" ×","context-chip");chip.type="button";chip.onclick=()=>{selectedSkills.delete(id);updateContext();loadSkills().catch(e=>error(e.message));};host.append(chip);}}
function dialogError(message){
 $("textDialogError").textContent=message;$("textDialogError").classList.toggle("hidden",!message);
}
function openTextDialog(title,hint,value,action){
 picker=null;++pickerRequest;$("folderPicker").hidden=true;
 dialogAction=action;$("textDialogTitle").textContent=title;$("textDialogHint").textContent=hint;
 $("textDialogInput").value=value;dialogError("");$("textDialog").showModal();$("textDialogInput").focus();
}
async function browsePicker(path,options={}){
 const mine=++pickerRequest,previous=picker,typed=$("textDialogInput").value;
 const offset=options.more?previous.next_offset:0;
 const data=await api("/workspace/folders?"+new URLSearchParams({path,offset}));
 if(mine!==pickerRequest||!$("textDialog").open||$("folderPicker").hidden||typed!==$("textDialogInput").value)return;
 const history=previous?.history.slice()||[];
 if(options.back)history.pop();
 else if(previous&&!options.more&&previous.path!==data.path)history.push(previous.path);
 picker={...data,history,entries:options.more?previous.entries.concat(data.entries):data.entries};
 $("textDialogInput").value=picker.path;$("pickerLocation").textContent=picker.path;dialogError("");
 $("pickerBack").disabled=!history.length;$("pickerUp").disabled=!picker.parent;
 const drive=$("pickerDrive");
 drive.replaceChildren(...picker.drives.map(path=>new Option(path,path)));
 drive.hidden=!picker.drives.length;
 drive.value=picker.drives.find(path=>picker.path.toLowerCase().startsWith(path.toLowerCase()))||"";
 const list=$("pickerList");list.replaceChildren();
 const go=(path,options)=>browsePicker(path,options).catch(err=>dialogError(err.message));
 for(const folder of picker.entries)list.append(actionButton(folder.name,folder.name,()=>go(folder.path)));
 if(picker.next_offset!=null)list.append(actionButton("Show more folders","Show more folders",()=>go(picker.path,{more:true})));
 if(!picker.entries.length)list.append(el("p","No subfolders."));
 if(!options.more)list.scrollTop=0;
}
async function adoptWorkspace(next, ownDialog=false){
 if(next.workspace_revision===config.workspace_revision)return;
 ++workspaceCheck;++fileRequest;++directoryRequest;++searchRequest;++pickerRequest;
 // Keep unsaved work only in this tab and only for its original directory.
 const dirty=[...documents].filter(([,doc])=>doc.dirty);
 const prompt=$("prompt").value;
 if(dirty.length||prompt)workspaceDrafts.set(config.workspace,{dirty,activePath,prompt});
 else workspaceDrafts.delete(config.workspace);
 for(const dialog of document.querySelectorAll("dialog[open]")){
  if(!ownDialog||dialog!==$("textDialog"))dialog.close();
 }
 config=next;
 const restored=workspaceDrafts.get(next.workspace);
 workspaceDrafts.delete(next.workspace);
 directories.clear();expandedFolders.clear();directoryHistory=[];currentDirectory=".";
 $("fileFilter").value="";searchResults=null;
 documents.clear();for(const [path,doc] of restored?.dirty||[])documents.set(path,doc);
 $("sessionFilter").value="";sessionListWorkspace="";sessionRecords=[];++sessionListRequest;
 $("sessions").replaceChildren();$("chatProjectFilter").replaceChildren();$("prompt").value=restored?.prompt||"";
 $("skills").replaceChildren();$("skillCount").textContent="…";
 const reset=loadSession(null,"general",true,true);
 activate(documents.has(restored?.activePath)?restored.activePath:documents.keys().next().value||null);
 showConfig();
 await Promise.all([reset,refreshFiles(),syncOpenFiles()]);
 if(next.hub_cleanup_warning)error(next.hub_cleanup_warning);
}
async function checkWorkspace(){
 if(!config)return;
 const mine=++workspaceCheck,revision=config.workspace_revision;
 const state=await api("/workspace/state");
 if(mine!==workspaceCheck||revision!==config.workspace_revision||state.workspace_revision===revision)return;
 const latest=await api("/config");
 if(mine===workspaceCheck&&revision===config.workspace_revision)await adoptWorkspace(latest);
}
function chooseFolder(){
 if(busy)return;
 openTextDialog("Change working directory","Select a folder on the computer running Agentlab or enter its full path. Confirm to use it for files and new chats.",config.workspace,async value=>{
  const selected=await api("/workspace/open",{path:value});
  if(selected.workspace_revision!==config.workspace_revision){
   // Wake other tabs even when their file panes are closed.
   localStorage.setItem("bat.workspace.selection",selected.workspace_revision);
   await adoptWorkspace(selected,true);
  }
 });
 $("folderPicker").hidden=false;$("pickerList").replaceChildren();$("pickerLocation").textContent="";
 $("pickerBack").disabled=true;$("pickerUp").disabled=true;$("pickerDrive").hidden=true;
 browsePicker(config.workspace).catch(err=>dialogError(err.message));
}
function createFile(){
 if(busy)return;
 const prefix=currentDirectory==="."?"":currentDirectory+"/";
 openTextDialog("New file","Enter a path relative to the workspace, such as src/main.py.",prefix,async value=>{
  if(documents.has(value))throw new Error("This file is already open.");
  await api("/workspace/file",{path:value,content:"",expected_sha256:""});await refreshFiles();await openFile(value);editor.focus();
 });
}
function initWorkspaceEvents(){
 $("saveFile").onclick=()=>saveActive().catch(e=>error(e.message));$("reloadFile").onclick=()=>reloadActive().catch(e=>error(e.message));
 $("refreshFiles").onclick=async()=>{try{await refreshFiles();await syncOpenFiles();}catch(e){error(e.message);}};
 $("fileFilter").oninput=()=>findFiles().catch(e=>error(e.message));$("attachFile").onchange=updateContext;$("newFile").onclick=createFile;
 $("fileBack").onclick=()=>{if(directoryHistory.length)navigateDirectory(directoryHistory.pop(),true).catch(e=>error(e.message));};
 $("fileUp").onclick=()=>navigateDirectory(currentDirectory.split("/").slice(0,-1).join("/")||".").catch(e=>error(e.message));
 for(const id of ["openFolder","folderActivity","emptyOpenFolder"])$(id).onclick=chooseFolder;
 $("pickerBack").onclick=()=>browsePicker(picker.history.at(-1),{back:true}).catch(err=>dialogError(err.message));
 $("pickerUp").onclick=()=>browsePicker(picker.parent).catch(err=>dialogError(err.message));
 $("pickerGo").onclick=()=>browsePicker($("textDialogInput").value.trim()).catch(err=>dialogError(err.message));
 $("pickerDrive").onchange=event=>browsePicker(event.target.value).catch(err=>dialogError(err.message));
 $("textDialogClose").onclick=()=>$("textDialog").close();
 $("textDialogForm").onsubmit=async e=>{
  e.preventDefault();const button=e.target.querySelector(".primary"),action=dialogAction;
  button.disabled=true;
  try{await action($("textDialogInput").value.trim());if(action===dialogAction)$("textDialog").close();}
  catch(err){if(action===dialogAction)dialogError(err.message);}finally{button.disabled=false;}
 };
 window.addEventListener("beforeunload",e=>{
  if(hasDirty()||[...workspaceDrafts.values()].some(draft=>draft.dirty.length)){e.preventDefault();e.returnValue="";}
 });
 window.addEventListener("storage",e=>{if(e.key==="bat.workspace.selection")checkWorkspace().catch(err=>error(err.message));});
 window.addEventListener("focus",async()=>{
  if(!config||$("workbench").classList.contains("hidden"))return;
  try{await checkWorkspace();if(!busy)await syncOpenFiles();}catch(err){error(err.message);}
 });
 setInterval(()=>{if(!document.hidden&&config&&!$("workbench").classList.contains("hidden"))checkWorkspace().catch(()=>{});},5000);
 document.addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){e.preventDefault();saveActive().catch(err=>error(err.message));}});
}
