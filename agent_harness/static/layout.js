"use strict";
// Restore the palette before the stylesheets paint either screen.
const themeKey = "bat.theme";
try {
 document.documentElement.dataset.theme = localStorage.getItem(themeKey) === "dark" ? "dark" : "light";
} catch { /* The light palette also works without browser storage. */ }

function applyTheme(theme) {
 document.documentElement.dataset.theme = theme;
 const dark = theme === "dark";
 const button = $("themeToggle");
 const action = dark ? "Light mode" : "Dark mode";
 button.querySelector("span").textContent = action;
 button.querySelector("use").setAttribute("href", dark ? "#i-sun" : "#i-moon");
 button.title = "Switch to " + action.toLowerCase();
 button.setAttribute("aria-label", button.title);
 if (window.editorReady) editor.setTheme(theme);
}

function initPanelResizing() {
 const root = document.documentElement, chat = $("chatPanel"), sidebar = $("sidebar"), editorPanel = $("editorPanel");
 const drawer = () => getComputedStyle(sidebar).position === "absolute";
 const splitHistory = () => drawer() ? 0 : sidebar.offsetWidth;
 const centered = () => !$("welcome").classList.contains("hidden");
 const profiles = [
  ["historyResize", "history-choice", sidebar, "width", () => 1, () => [156, Math.min(520, innerWidth * (drawer() ? .88 : .46))]],
  ["editorResize", "editor-width", editorPanel, "width", () => -1, () => [310, Math.min(innerWidth * .68, innerWidth - splitHistory() - 320)]],
  ["explorerResize", "explorer-height", $("fileExplorer"), "height", () => 1, () => [75, editorPanel.clientHeight - 215]],
  ["composerWidthResize", "conversation-width", $("chatControls"), "width", () => 2, () => [Math.min(350, chat.clientWidth), chat.clientWidth]],
  ["composerHeightResize", "writing-height", $("prompt"), "height", () => centered() ? -2 : -1, () => [32, Math.max(48, chat.clientHeight * .54)]]
 ];
 for (const [id, variable, target, dimension, factor, bounds] of profiles) {
  const grip = $(id), key = "bat.layout." + variable, css = "--" + variable;
  const measure = () => target.getBoundingClientRect()[dimension];
  const horizontal = dimension === "width", coordinate = event => horizontal ? event.clientX : event.clientY;
  let drag;
  try {
   const saved = Number(localStorage.getItem(key));
   if (Number.isFinite(saved) && saved > 0) root.style.setProperty(css, saved + "px");
  } catch { /* Sizing also works for this tab without storage. */ }
  function sync() {
   const actual = Math.round(measure());
   if (!actual) return;
   const [min, max] = bounds();
   grip.setAttribute("aria-valuemin", Math.round(Math.min(min, actual)));
   grip.setAttribute("aria-valuemax", Math.round(Math.max(max, actual)));
   grip.setAttribute("aria-valuenow", actual);
   grip.setAttribute("aria-valuetext", actual + " pixels");
  }
  function resize(value) {
   const [min, max] = bounds();
   if (id === "composerHeightResize") target.style.removeProperty("height");
   root.style.setProperty(css, Math.round(Math.min(Math.max(min, max), Math.max(min, value))) + "px");
  }
  function save() {
   try { localStorage.setItem(key, parseFloat(root.style.getPropertyValue(css))); } catch {}
   sync();
  }
  function reset() {
   root.style.removeProperty(css);
   if (id === "composerHeightResize") target.style.removeProperty("height");
   try { localStorage.removeItem(key); } catch {}
   sync();
  }
  grip.onpointerdown = event => {
   if (event.button !== 0 || drag) return;
   drag = {pointer: event.pointerId, from: coordinate(event), size: measure(), scale: factor()};
   grip.setPointerCapture(event.pointerId); grip.focus({preventScroll: true}); event.preventDefault();
  };
  grip.onpointermove = event => {
   if (drag?.pointer === event.pointerId) resize(drag.size + (coordinate(event) - drag.from) * drag.scale);
  };
  grip.onlostpointercapture = () => { if (drag && root.style.getPropertyValue(css)) save(); drag = null; };
  grip.ondblclick = reset;
  grip.onkeydown = event => {
   const forwards = horizontal ? "ArrowRight" : "ArrowDown", backwards = horizontal ? "ArrowLeft" : "ArrowUp";
   if (!["Home", "End", "Enter", forwards, backwards].includes(event.key)) return;
   event.preventDefault();
   if (event.key === "Enter") { reset(); return; }
   const [min, max] = bounds();
   resize(event.key === "Home" ? min : event.key === "End" ? max :
    measure() + (event.key === forwards ? 1 : -1) * Math.sign(factor()) * (event.shiftKey ? 48 : 16));
   save();
  };
  new ResizeObserver(sync).observe(target);
 }
}

function showEditor(open=true){
 $("editorPanel").classList.toggle("hidden",!open);$("editorResize").classList.toggle("hidden",!open);
 $("filesActivity").setAttribute("aria-expanded",String(open));
 if(!open){$("workArea").classList.remove("editor-maximized");$("expandEditor").textContent="Expand";$("expandEditor").setAttribute("aria-pressed","false");$("prompt").focus();}
 requestAnimationFrame(()=>window.dispatchEvent(new Event("resize")));
}
function initLayoutEvents(){
 applyTheme(document.documentElement.dataset.theme);
 $("themeToggle").onclick = () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem(themeKey, theme); } catch { /* Keep the choice for this page. */ }
 };
 window.addEventListener("storage", event => {
  if (event.key === themeKey || event.key === null) applyTheme(event.newValue === "dark" ? "dark" : "light");
 });
 $("filesActivity").onclick=()=>{showEditor($("editorPanel").classList.contains("hidden"));if(!$("editorPanel").classList.contains("hidden"))$("fileFilter").focus();};
 $("closeEditor").onclick=()=>showEditor(false);
 $("expandEditor").onclick=()=>{const expanded=$("workArea").classList.toggle("editor-maximized");$("expandEditor").textContent=expanded?"Split view":"Expand";$("expandEditor").setAttribute("aria-pressed",String(expanded));requestAnimationFrame(()=>window.dispatchEvent(new Event("resize")));};
 const area = $("workArea"), historyButton = $("chatActivity");
 new ResizeObserver(() => {
  historyButton.setAttribute("aria-expanded", String($("sidebar").getClientRects().length > 0));
 }).observe($("sidebar"));
 historyButton.onclick = () => {
  const drawer = window.innerWidth <= 760 || (window.innerWidth <= 1150 && !$("editorPanel").classList.contains("hidden"));
  area.classList.toggle(drawer ? "history-open" : "history-hidden");
 };
 document.addEventListener("keydown", event => {
  if (event.key === "Escape" && area.classList.contains("history-open") && !document.querySelector("dialog[open]")) {
   area.classList.remove("history-open");
   historyButton.focus();
  }
 });
 $("sessionFilter").oninput=()=>{renderSessions();listSessions().catch(e=>error(e.message));};
 initPanelResizing();
 $("resetExecution").onclick=async()=>{if(!sessionId)return;$("resetExecution").disabled=true;try{await api("/sessions/"+sessionId+"/execution-approval",{allow_all:false});await listSessions();}catch(e){error(e.message);}finally{$("resetExecution").disabled=false;}};
}
