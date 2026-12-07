"use strict";

const goalUI = (() => {
  let goal = null, request = 0, pending = false;
  const panel = $("goalPanel");

  function control(text) {
    const match = /^\/goal(?:\s+(status|pause|resume|clear))?$/i.exec(text.trim());
    return match ? (match[1] || "status").toLowerCase() : null;
  }

  function render(value, notice = "") {
    goal = value;
    questionCards.goalChanged(value);
    panel.hidden = !value && !notice;
    $("goalObjective").textContent = value?.objective || notice;
    $("goalState").textContent = value ? [value.status, value.phase !== value.status ? value.phase : "", value.rounds > 0 ? "round " + value.rounds : ""].filter(Boolean).join(" · ") : "";
    $("goalProgress").textContent = value?.reason || value?.next_step || "";
    $("goalPause").hidden = value?.status !== "active";
    $("goalResume").hidden = !["paused", "blocked"].includes(value?.status);
    $("goalClear").hidden = !value || value.status === "active";
    for (const id of ["goalPause", "goalResume", "goalClear"]) $(id).disabled = pending;
  }

  function reset() { ++request; pending = false; render(null); }

  async function load(id) {
    if (!id) { reset(); return; }
    const mine = ++request;
    try {
      const data = await api("/sessions/" + id + "/goal");
      if (mine === request && id === sessionId) render(data.goal);
    } catch (err) {
      if (mine === request && id === sessionId) render(null, err.message);
    }
  }

  async function command(action, fromComposer = false) {
    if (pending) return;
    const id = sessionId, draft = $("prompt").value;
    if (!id) {
      render(null, "No goal in this conversation. Type /goal followed by the outcome you want.");
      if (fromComposer) { $("prompt").value = ""; saveComposerDraft(); }
      return;
    }
    if (action === "resume" && hasDirty()) { error("Save your open files before resuming this goal."); return; }
    pending = true; ++request; render(goal);
    try {
      const data = await api("/sessions/" + id + "/runs", {prompt: "/goal " + action});
      if (id !== sessionId) return;
      ++request;
      if (fromComposer && $("prompt").value === draft) { $("prompt").value = ""; saveComposerDraft(); }
      render(data.goal, data.goal ? "" : "No goal in this conversation. Type /goal followed by the outcome you want.");
      error("");
      if (data.run_id) {
        resetRun(); runId = data.run_id; setBusy(true);
        await poll(++generation);
      }
    } catch (err) { if (id === sessionId) error(err.message); }
    finally {
      if (id === sessionId) {
        pending = false;
        for (const button of panel.querySelectorAll("button")) button.disabled = false;
        updateSend();
      }
    }
  }

  function updateSend() {
    if (busy) $("send").disabled = pending || submitting || !$("prompt").value.trim()
      || (!runId && !["status", "pause", "clear"].includes(control($("prompt").value)));
  }

  function init() {
    for (const action of ["Pause", "Resume", "Clear"]) {
      $("goal" + action).onclick = () => command(action.toLowerCase());
    }
    $("prompt").addEventListener("input", updateSend);
  }

  return {control, render, reset, load, command, updateSend, init};
})();
