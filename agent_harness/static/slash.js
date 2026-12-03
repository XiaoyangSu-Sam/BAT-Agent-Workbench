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
  const agentCommand = {command: "/agent", kind: "picker", description: "Choose a built-in or workspace agent."};
  const priority = {picker: 0, create: 1, mode: 2, goal: 2, skill: 3, agent: 4};
  let catalog = [], scope = "", revision = 0, loadMessage = "";
  let matches = [], selected = 0, dismissed = false, browsingAgents = false;

  function spellings(item) { return [item.command, ...(item.aliases || [])]; }
  function normalized(text) { return text.toLowerCase().replace(/[ \t]+/g, " "); }

  function close() {
    if (palette.matches(":popover-open")) palette.hidePopover();
    palette.hidden = true;
    $("rolePicker").setAttribute("aria-expanded", "false");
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

  function positionPalette() {
    if (palette.hidden) return;
    const anchor = $("composer").getBoundingClientRect(), viewport = window.visualViewport;
    const left = viewport?.offsetLeft || 0, top = viewport?.offsetTop || 0;
    const width = viewport?.width || innerWidth, height = viewport?.height || innerHeight;
    const above = anchor.top - top - 12, below = top + height - anchor.bottom - 12;
    palette.style.width = Math.min(anchor.width, width - 16) + "px";
    palette.style.maxHeight = Math.max(44, above, below) + "px";
    const h = palette.offsetHeight;
    const y = above >= h || above >= below ? anchor.top - h - 4 : anchor.bottom + 4;
    palette.style.top = Math.max(top + 4, Math.min(y, top + height - h - 4)) + "px";
    palette.style.left = Math.max(left + 4, Math.min(anchor.left, left + width - palette.offsetWidth - 4)) + "px";
  }

  function openPalette(hasOptions) {
    list.hidden = !hasOptions;
    $("slashHeading").parentElement.hidden = !hasOptions;
    palette.hidden = false;
    if (!palette.matches(":popover-open")) palette.showPopover();
    positionPalette();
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
    if (scope !== chatScopeKey() || busy || submitting || savingApprovalMode) { refresh(); return; }
    if (item.kind === "agent-choice") {
      if (agentWorkbench.pickerLocked()) return;
      const tail = browsingAgents ? null : input.value.slice(input.selectionStart).replace(/^\S*[ \t]*/, "");
      chooseAgent(item.id, tail);
      return;
    }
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

  async function chooseAgent(id, tail) {
    if (busy || submitting) return;
    if (tail !== null) input.value = "";
    browsingAgents = false; dismissed = true; close();
    try { await agentWorkbench.choose(id); }
    catch (err) { error(err.message); return; }
    if (tail) input.value = input.value ? input.value + "\n" + tail : tail;
    saveComposerDraft();
    input.focus();
    dismissed = !input.value.startsWith("/");
    if (!dismissed) update();
  }

  function browseAgents() {
    input.focus();
    browsingAgents = true; dismissed = false;
    update();
  }

  async function consumeAgentCommand() {
    const text = input.value.trim();
    if (!/^\/agent(?:\s|$)/i.test(text)) return false;
    if (/^\/agent$/i.test(text)) {
      if (busy || submitting || savingApprovalMode) return true;
      input.value = "/agent ";
      input.focus(); input.setSelectionRange(input.value.length, input.value.length);
      browsingAgents = false; dismissed = false; update();
    } else await agentWorkbench.command(text, true);
    return true;
  }

  async function addToDraft(id) {
    const key = chatScopeKey(), draft = input.value, notice = $("skillPanelStatus");
    const {commands} = await api("/commands?" + chatScopeQuery());
    if (key !== chatScopeKey() || $("skillsPanel").classList.contains("hidden")) return;
    if (busy || draft !== input.value) { notice.textContent = "Choose the Skill again when the draft is ready."; return; }
    const entry = commands.find(item => item.skill_id === id && item.kind === "skill");
    if (!entry) { notice.textContent = "This Skill is unavailable in the current chat."; return; }
    const text = normalized(draft.trimStart());
    if (text.startsWith("/") && [agentCommand, ...commands].some(item => spellings(item).some(spelling => {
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
      catalog = [...data.commands, agentCommand].filter(item => !["create", "goal"].includes(item.kind) || !textOnlyModel())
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
    if (busy || dismissed || document.activeElement !== input || (!browsingAgents &&
        (caret !== input.selectionEnd || !prefix.startsWith("/") || /[\r\n]/.test(prefix) || path))) { close(); return; }
    const key = chatScopeKey();
    if (scope !== key) load(key);
    const bare = normalized(value.trimEnd());
    const creator = catalog.find(item => examples[item.command] && spellings(item).some(s => normalized(s) === bare));
    const example = examples[creator?.command];
    const action = catalog.find(item => item.kind === "agent" && !item.agent_id &&
      (prefix === item.command || prefix.startsWith(item.command + " ")));
    const picking = browsingAgents || (prefix.startsWith("/agent ") && !action);
    const query = browsingAgents ? "" : prefix.slice(7).trim();
    let found;
    if (picking) {
      found = agentWorkbench.all().filter(agent => [agent.id, agent.name].some(name => normalized(name).includes(query)))
        .map(agent => ({id: agent.id, kind: "agent-choice", command: agent.name, description: agent.description}));
      if (query) found.push(...catalog.filter(item => item.kind === "agent" && !item.agent_id && item.command.startsWith(prefix)));
    } else if (action?.command === "/agent use" && prefix.startsWith("/agent use ")) {
      found = catalog.filter(item => item.agent_id).map(item => ({...item, command: "/agent use " + item.agent_id}))
        .filter(item => item.command.startsWith(prefix));
    } else {
      found = catalog.filter(item => !item.agent_id && spellings(item).some(s => normalized(s).startsWith(prefix)));
    }
    if (!found.length) {
      close();
      const emptyRoles = $("rolePicker").dataset.ready === "true" ? "No matching agents in this workspace." : "Loading agents…";
      showHelp(picking ? emptyRoles : example ? "Try " + creator.command + " " + example :
        prefix === "/" ? loadMessage || "No commands are available for this agent." : "");
      if (!help.hidden) openPalette(false);
      return;
    }
    showHelp(example ? "Try " + creator.command + " " + example : "");
    matches = found;
    const roleMenu = found.some(item => item.kind === "agent-choice");
    $("slashHeading").textContent = roleMenu ? "Choose an agent" : "Commands";
    $("slashHint").textContent = roleMenu && sessionId ? "Choosing another agent opens a new conversation" : "↑ ↓ to browse · Enter to choose · Esc to close";
    list.setAttribute("aria-label", roleMenu ? "Conversation agents" : "Chat commands");
    $("rolePicker").setAttribute("aria-expanded", String(roleMenu));
    list.replaceChildren(...matches.map((item, i) => {
      const row = el("li");
      row.id = "slashOption" + i;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      row.title = item.description;
      if (item.kind === "agent-choice") row.dataset.agentId = item.id;
      row.append(el("code", item.command), el("span", item.description));
      row.onclick = () => insert(item);
      return row;
    }));
    openPalette(true);
    highlight(0);
    const message = matches.length + (roleMenu ? " option" : " command") + (matches.length === 1 ? "" : "s") +
      " available. Use Up and Down to browse, Tab or Enter to insert, or Escape to close.";
    if (status.textContent !== message) status.textContent = message;
  }

  function refresh() { revision++; scope = ""; update(); }

  function init() {
    list.addEventListener("mousedown", event => event.preventDefault());
    // Keep the draft focused when opening the agent picker or sending a command.
    for (const button of [$("rolePicker"), $("send")]) button.addEventListener("pointerdown", event => {
      if (event.button === 0 && document.activeElement === input && !palette.hidden) event.preventDefault();
    });
    new ResizeObserver(positionPalette).observe($("composer"));
    window.addEventListener("resize", positionPalette);
    window.visualViewport?.addEventListener("resize", positionPalette);
    document.addEventListener("scroll", event => { if (!palette.contains(event.target)) positionPalette(); }, true);
    input.addEventListener("focus", () => { dismissed = false; refresh(); });
    input.addEventListener("blur", () => { browsingAgents = false; close(); });
    input.addEventListener("input", event => { dismissed = false; browsingAgents = false; event.isComposing ? close() : update(); });
    input.addEventListener("compositionend", update);
    input.addEventListener("click", update);
    input.addEventListener("keyup", event => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) update();
    });
    input.addEventListener("keydown", event => {
      if (event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (input.selectionStart !== input.selectionEnd) { close(); return; }
      if (event.key === "Escape" && (!palette.hidden || !help.hidden)) {
        event.preventDefault(); browsingAgents = false; dismissed = true; close(); return;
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
  return {init, update, refresh, addToDraft, browseAgents, consumeAgentCommand};
})();
