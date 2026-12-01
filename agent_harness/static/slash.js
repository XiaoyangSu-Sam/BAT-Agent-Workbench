"use strict";

const slashCommands = (() => {
  const input = $("prompt"), list = $("slashList"), palette = $("slashPalette");
  const status = $("slashStatus"), help = $("slashHelp");
  const examples = {
    "/create agent": "a reviewer who checks release notes against the changes",
    "/create skill": "a workflow that turns meeting notes into a checklist",
    "/agent bind": "code-review",
    "/agent unbind": "code-review"
  };
  const priority = {create: 0, mode: 1, goal: 1, skill: 2};
  let catalog = [], scope = "", revision = 0, loadMessage = "";
  let matches = [], selected = 0, dismissed = false;

  function spellings(item) { return [item.command, ...(item.aliases || [])]; }
  function normalized(text) { return text.toLowerCase().replace(/[ \t]+/g, " "); }

  function close() {
    palette.hidden = true;
    input.removeAttribute("aria-activedescendant");
    matches = [];
    list.replaceChildren();
    if (status.textContent) status.textContent = "";
    if (!help.hidden) { help.hidden = true; help.textContent = ""; }
  }

  function showHelp(message) {
    help.hidden = !message;
    if (help.textContent !== message) help.textContent = message;
  }

  function highlight(index) {
    list.children[selected]?.setAttribute("aria-selected", "false");
    selected = index;
    const item = list.children[index];
    item.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", item.id);
    const row = item.getBoundingClientRect(), bounds = list.getBoundingClientRect();
    if (row.top < bounds.top) list.scrollTop -= bounds.top - row.top;
    else if (row.bottom > bounds.bottom) list.scrollTop += row.bottom - bounds.bottom;
  }

  function insert(item) {
    if (scope !== chatScopeKey() || busy) { refresh(); return; }
    const value = input.value, caret = input.selectionStart;
    // Complete the word at the caret. Retain any request that follows an existing command.
    let end = caret + value.slice(caret).match(/^\S*/)[0].length;
    const lower = value.toLowerCase();
    for (const entry of catalog) {
      for (const spelling of spellings(entry)) {
        if (caret <= spelling.length && lower.startsWith(spelling.toLowerCase()) && !/\S/.test(value[spelling.length] || "")) {
          end = Math.max(end, spelling.length);
        }
      }
    }
    const suffix = value.slice(end);
    input.setRangeText(item.command + (suffix ? "" : " "), 0, end, "end");
    if (/^[ \t]/.test(suffix)) input.setSelectionRange(input.selectionEnd + 1, input.selectionEnd + 1);
    input.focus();
    update();
  }

  async function addToDraft(id) {
    const key = chatScopeKey(), draft = input.value, notice = $("skillPanelStatus");
    const {commands} = await api("/commands?" + chatScopeQuery());
    if (key !== chatScopeKey() || $("skillsPanel").classList.contains("hidden")) return;
    if (busy || draft !== input.value) { notice.textContent = "Choose the Skill again when the draft is ready."; return; }
    const entry = commands.find(item => item.skill_id === id && item.kind === "skill");
    if (!entry) { notice.textContent = "This Skill is unavailable in the current chat."; return; }
    const text = normalized(draft.trimStart());
    if (text.startsWith("/") && commands.some(item => spellings(item).some(spelling => {
      const name = normalized(spelling);
      return name.startsWith(text) || (text.startsWith(name) && /\s/.test(text[name.length] || ""));
    }))) {
      notice.textContent = "A slash command is already in the draft. Finish or clear it before adding another.";
      return;
    }
    toggleSkills(false);
    input.value = entry.command + " " + draft;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    update();
  }

  async function load(key) {
    const mine = ++revision;
    scope = key;
    catalog = [];
    loadMessage = "Loading commands…";
    try {
      const data = await api("/commands?" + chatScopeQuery());
      if (mine !== revision || key !== chatScopeKey()) return;
      catalog = data.commands.filter(item => !["create", "goal"].includes(item.kind) || !textOnlyModel())
        .sort((a, b) => (priority[a.kind] ?? 2) - (priority[b.kind] ?? 2));
      loadMessage = "";
    } catch (err) {
      if (mine !== revision || key !== chatScopeKey()) return;
      loadMessage = "Could not load commands. " + err.message;
    }
    update();
  }

  function update() {
    const value = input.value, caret = input.selectionStart;
    const prefix = normalized(value.slice(0, caret));
    const path = !prefix.startsWith("/skill ") && /[\/\\]/.test(prefix.slice(1));
    if (busy || dismissed || document.activeElement !== input || caret !== input.selectionEnd ||
        !prefix.startsWith("/") || /[\r\n]/.test(prefix) || path) { close(); return; }
    const key = chatScopeKey();
    if (scope !== key) load(key);
    const bare = normalized(value.trimEnd());
    const creator = catalog.find(item => examples[item.command] && spellings(item).some(s => normalized(s) === bare));
    const example = examples[creator?.command];
    const found = catalog.filter(item => spellings(item).some(s => normalized(s).startsWith(prefix)));
    if (!found.length) {
      close();
      showHelp(example ? "Try " + creator.command + " " + example :
        prefix === "/" ? loadMessage || "No commands are available for this agent." : "");
      return;
    }
    showHelp(example ? "Try " + creator.command + " " + example : "");
    matches = found;
    list.replaceChildren(...matches.map((item, i) => {
      const row = el("li");
      row.id = "slashOption" + i;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      row.title = item.description;
      row.append(el("code", item.command), el("span", item.description));
      row.onclick = () => insert(item);
      return row;
    }));
    palette.hidden = false;
    highlight(0);
    const message = matches.length + (matches.length === 1 ? " command" : " commands") +
      " available. Use Up and Down to browse, Tab or Enter to insert, or Escape to close.";
    if (status.textContent !== message) status.textContent = message;
  }

  function refresh() { revision++; scope = ""; update(); }

  function init() {
    list.addEventListener("mousedown", event => event.preventDefault());
    input.addEventListener("focus", () => { dismissed = false; refresh(); });
    input.addEventListener("blur", close);
    input.addEventListener("input", event => { dismissed = false; event.isComposing ? close() : update(); });
    input.addEventListener("compositionend", update);
    input.addEventListener("click", update);
    input.addEventListener("keyup", event => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) update();
    });
    input.addEventListener("keydown", event => {
      if (event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (input.selectionStart !== input.selectionEnd) { close(); return; }
      if (event.key === "Escape" && (!palette.hidden || !help.hidden)) {
        event.preventDefault(); dismissed = true; close(); return;
      }
      if (!matches.length) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        highlight((selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length);
      } else if (event.key === "Tab" || event.key === "Enter") {
        event.preventDefault();
        insert(matches[selected]);
      }
    });
  }
  return {init, update, refresh, addToDraft};
})();
