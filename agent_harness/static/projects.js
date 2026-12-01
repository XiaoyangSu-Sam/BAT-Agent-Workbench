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
          if (openedSession?.id === session.id) Object.assign(openedSession, moved);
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
  }

  return {init, showProjects, filter, draftProject, name, moveButton};
})();
