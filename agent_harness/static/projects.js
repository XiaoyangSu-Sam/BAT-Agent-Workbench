"use strict";

const chatProjects = (() => {
  let projects = [], workspace = "";
  const storageKey = () => "bat.chatProject." + config.workspace;
  const filter = () => sessionStorage.getItem(storageKey()) ?? "all";
  function draftProject() {
    const selected = filter();
    return selected === "all" ? null : selected || null;
  }
  const name = id => workspace === config.workspace && projects.find(p => p.id === id)?.name;
  const options = () => projects.map(p => new Option(p.name, p.id));

  function showProjects(rows) {
    projects = rows;
    workspace = config.workspace;
    let selected = filter();
    if (selected !== "all" && selected !== "" && !name(selected)) {
      sessionStorage.removeItem(storageKey());
      selected = "all";
    }
    const picker = $("chatProjectFilter");
    picker.replaceChildren(new Option("All conversations", "all"), new Option("Ungrouped", ""), ...options());
    picker.value = selected;
    $("newSession").title = name(selected) ? "Start a conversation in " + name(selected) : "Start a new conversation";
    return selected;
  }

  function selectFilter(value) {
    sessionStorage.setItem(storageKey(), value);
    if (!sessionId) {
      const role = sessionStorage.getItem(newChatRoleKey()) || $("rolePicker").value || "general";
      openComposerDraft(null, role);
      agentWorkbench.showRole({role_id:role});
      loadSkills().catch(err => error(err.message));
    }
    renderSessions();
    return listSessions();
  }

  function moveButton(session) {
    const button = el("button", "Move", "session-move");
    button.type = "button";
    button.title = 'Move “' + session.title + '” to a project';
    button.setAttribute("aria-label", button.title);
    button.onclick = () => {
      const dialog = $("moveChatDialog"), picker = $("moveChatProject");
      picker.replaceChildren(new Option("Ungrouped", ""), ...options());
      picker.value = session.project_id || "";
      $("moveChatTitle").textContent = session.title;
      $("moveChatError").hidden = true;
      $("moveChatForm").onsubmit = async event => {
        event.preventDefault();
        const confirm = $("confirmMoveChat");
        confirm.disabled = true;
        try {
          const moved = await api("/sessions/" + encodeURIComponent(session.id) + "/project", {project_id: picker.value || null});
          Object.assign(session, moved);
          if (session.team_id) {
            const member = sidebarTeams.find(team => team.id === session.team_id)?.members.find(item => item.id === session.id);
            if (member) Object.assign(member, moved);
          }
          if (openedSession?.id === session.id) Object.assign(openedSession, moved);
          renderSessions();
          await listSessions();
          dialog.close();
        } catch (err) {
          $("moveChatError").textContent = err.message;
          $("moveChatError").hidden = false;
        } finally { confirm.disabled = false; }
      };
      dialog.showModal();
      picker.focus();
    };
    return button;
  }

  function init() {
    $("chatProjectFilter").onchange = event => selectFilter(event.target.value).catch(err => error(err.message));
    $("createChatProject").onclick = () => openTextDialog("Create project", "Enter a project name.", "", async name => {
      const project = await api("/projects", {name});
      await selectFilter(project.id);
    });
    $("closeMoveChat").onclick = () => $("moveChatDialog").close();
    const history = $("sessions");
    const openedMenu = () => history.querySelector(".session-menu:popover-open");
    history.addEventListener("scroll", () => {
      const menu = openedMenu();
      if (!menu) return;
      const trigger = menu.parentElement.querySelector(".session-menu-trigger");
      const sidebar = history.getBoundingClientRect(), anchor = trigger.getBoundingClientRect();
      if (anchor.bottom <= sidebar.top || anchor.top >= sidebar.bottom) menu.hidePopover();
      else positionPopover(trigger, menu);
    });
    window.addEventListener("resize", () => openedMenu()?.hidePopover());
  }

  function actionMenu(session, remove) {
    const button = el("button", "▾", "session-menu-trigger");
    const menu = el("div", undefined, "session-menu");
    button.type = "button";
    button.title = "Actions for “" + session.title + "”";
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    menu.id = "actions-" + session.id;
    menu.popover = "auto";
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", button.title);
    button.setAttribute("aria-controls", menu.id);
    button.popoverTargetElement = menu;
    const items = [moveButton(session), remove];
    for (const item of items) item.setAttribute("role", "menuitem");
    menu.append(...items);
    menu.addEventListener("toggle", event => {
      const open = event.newState === "open";
      button.setAttribute("aria-expanded", String(open));
      if (open) { positionPopover(button, menu); items[0].focus({preventScroll:true}); }
      else if (menu.isConnected) renderSessions();
    });
    menu.addEventListener("click", event => {
      if (event.target.closest("button")) { menu.hidePopover(); button.focus({preventScroll:true}); }
    }, true);
    menu.onkeydown = event => {
      const index = items.indexOf(document.activeElement);
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); menu.hidePopover(); button.focus(); }
      if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
        event.preventDefault();
        items[event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 :
          (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
      }
    };
    menu.onfocusout = event => { if (event.relatedTarget && event.relatedTarget !== button && !menu.contains(event.relatedTarget)) menu.hidePopover(); };
    return [button, menu];
  }

  return {init, showProjects, filter, selectFilter, draftProject, name, actionMenu};
})();
