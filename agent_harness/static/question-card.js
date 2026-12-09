"use strict";
const questionCards = (() => {
  const cards = new Map();
  const prompt = $("prompt");
  const defaultPlaceholder = prompt.placeholder, defaultLabel = prompt.getAttribute("aria-label");
  let pending = null, legacyMessage = null, pendingModel = null, pausedGoalRun = null;

  function reset() {
    cards.clear();
    pausedGoalRun = null;
    activate(null);
  }
  function goalNote(card) {
    if (card && card.request.run_id === pausedGoalRun && !card.node.querySelector(".question-goal-note"))
      card.node.append(el("p", "To continue the paused goal after answering, select Resume in the goal panel.", "question-goal-note"));
  }
  function goalChanged(goal) {
    const next = goal?.status === "paused" ? goal.run_id : null;
    if (next === pausedGoalRun) return;
    cards.get(pausedGoalRun)?.node.querySelector(".question-goal-note")?.remove();
    pausedGoalRun = next;
    goalNote(cards.get(next));
  }
  function activate(value, lastMessage, modelId) {
    const previous = pending;
    pending = value || null;
    pendingModel = modelId;
    legacyMessage = lastMessage?._pending_read ? lastMessage : null;
    prompt.placeholder = pending ? "Reply to the open question…" : defaultPlaceholder;
    prompt.setAttribute("aria-label", pending ? "Answer to the open question" : defaultLabel);
    $("messages").classList.toggle("has-open-question", Boolean(pending));
    if (previous && previous.run_id !== pending?.run_id) {
      const card = cards.get(previous.run_id);
      if (card && !card.answered) paint(card);
    }
    const next = cards.get(pending?.run_id);
    if (next && !next.answered && previous?.run_id !== pending.run_id) paint(next);
  }
  function details(message) {
    return message._pending_input || message.pending_input || (message === legacyMessage ? pending : null);
  }
  function context(content, question) {
    const text = (content || "").trimEnd();
    return text.endsWith(question) ? text.slice(0, -question.length).trimEnd() : text;
  }
  function button(label, cls, action) {
    const node = el("button", label, cls);
    node.type = "button";
    node.onclick = action;
    return node;
  }
  function addDraft(text) {
    prompt.value = [prompt.value.trimEnd(), text].filter(Boolean).join("\n\n");
    prompt.dispatchEvent(new Event("input", {bubbles: true}));
    prompt.focus();
    prompt.setSelectionRange(prompt.value.length, prompt.value.length);
  }
  function suggestions(values, host = $("messages")) {
    if (!Array.isArray(values)) return;
    const items = [...new Set(values.filter(value => typeof value === "string" && value.trim()))];
    if (!items.length) return;
    const group = el("div", undefined, "question-suggestions");
    group.setAttribute("aria-label", "Suggested follow-up questions");
    for (const item of items) group.append(button(item, "question-chip", () => addDraft(item)));
    host.append(group);
  }
  function cardFor(request) {
    let card = cards.get(request.run_id);
    if (card) return card;
    const key = "bat.question." + JSON.stringify([config.workspace, sessionId, request.run_id]);
    let draft;
    try { draft = JSON.parse(sessionStorage.getItem(key)); } catch { /* Start a fresh draft. */ }
    card = {request, key, draft: draft || {}, node: el("section", undefined, "question-card")};
    cards.set(request.run_id, card);
    $("messages").append(card.node);
    $("welcome").classList.add("hidden");
    return card;
  }
  function remember(card) {
    sessionStorage.setItem(card.key, JSON.stringify(card.draft));
  }
  function requestId(request, content) {
    const card = cardFor(request);
    if (card.draft.sentContent !== content || !card.draft.messageId) {
      card.draft.sentContent = content;
      card.draft.messageId = crypto.randomUUID();
      remember(card);
    }
    return card.draft.messageId;
  }
  function show(request, author) {
    const card = cardFor(request);
    card.author = author;
    paint(card);
  }
  function record(request, value) {
    const card = cardFor(request);
    card.answered = true;
    if (pending?.run_id === request.run_id) activate(null);
    sessionStorage.removeItem(card.key);
    const heading = el("strong", request.question, "question-title");
    const answer = el("p", value, "question-answer-value");
    const correction = button("Send a correction", "text-btn question-correction", () => {
      addDraft("Correction to my answer to “" + request.question + "”\n");
    });
    card.node.className = "question-card answered";
    card.node.setAttribute("aria-label", "Answered question");
    const activity = button("View earlier activity", "text-btn question-activity", () => earlierActivity(request, true));
    card.node.replaceChildren(el("span", "Answered", "question-state"), heading, answer, correction, activity);
    suggestions(request.follow_up_suggestions, card.node);
    goalNote(card);
  }
  function focus(run = pending?.run_id) {
    const card = cards.get(run);
    if (!card || card.answered || card.sending || run !== pending?.run_id) return;
    if (card.draft.deferred) {
      card.draft.deferred = false;
      remember(card);
      paint(card);
    }
    const control = card.node.querySelector("textarea, input:checked") || card.node.querySelector("input");
    control?.focus({preventScroll: true});
    card.node.scrollIntoView({block: "nearest"});
  }
  function paint(card) {
    const {node, request, draft} = card;
    node.replaceChildren();
    node.setAttribute("aria-label", "Question from " + (card.author || "the agent"));
    const title = el("h2", request.question, "question-title");
    if (pending?.run_id !== request.run_id || draft.deferred) {
      const open = pending?.run_id === request.run_id;
      node.className = "question-card compact";
      node.append(el("span", open ? "Open question" : "Question", "question-state"), title);
      if (open) node.append(button("Answer now", "text-btn", () => focus(request.run_id)));
      goalNote(card);
      return;
    }
    node.className = "question-card waiting";
    node.append(el("div", (card.author || "The agent") + " needs your input", "question-by"), title);
    const options = Array.isArray(request.options) ? request.options : [];
    const custom = !options.length || draft.custom === true;
    const form = el("form"), choices = el("fieldset", undefined, "question-choices");
    const answer = el("textarea", undefined, "question-text");
    const submit = el("button", "Send answer", "primary");
    const content = () => custom ? answer.value.trim() : draft.choice || "";
    const update = () => { submit.disabled = !content() || Boolean(card.sending); };
    if (options.length) {
      choices.append(el("legend", "Choose an answer", "sr-only"));
      for (const option of options) {
        const label = el("label", undefined, "question-choice"), radio = el("input");
        radio.type = "radio";
        radio.name = "answer";
        radio.value = option;
        radio.checked = !custom && draft.choice === option;
        radio.onchange = () => {
          draft.custom = false;
          draft.choice = option;
          remember(card);
          if (custom) {
            paint(card);
            node.querySelector("input:checked")?.focus();
          } else update();
        };
        label.append(radio, el("span", option));
        choices.append(label);
      }
      form.append(choices);
    }
    if (custom) {
      const label = el("label", "Your answer", "question-custom");
      answer.rows = 2;
      answer.maxLength = 50000;
      answer.value = draft.text || "";
      answer.oninput = () => { draft.text = answer.value; remember(card); update(); };
      answer.onkeydown = event => {
        if (!event.isComposing && (event.ctrlKey || event.metaKey) && event.key === "Enter") {
          event.preventDefault();
          if (!submit.disabled) form.requestSubmit();
        }
      };
      label.append(answer);
      form.append(label);
    }
    const actions = el("div", undefined, "question-actions");
    if (options.length && !custom) actions.append(button("Write my own answer", "text-btn question-other", () => {
      draft.custom = true;
      remember(card);
      paint(card);
      node.querySelector("textarea").focus();
    }));
    actions.append(button("Decide later", "text-btn", () => {
      draft.deferred = true;
      remember(card);
      paint(card);
      node.querySelector("button").focus();
    }), submit);
    form.append(actions);
    if (request.browser_read) node.append(window.operationalBrowser.questionActions(request));
    node.append(form);
    goalNote(card);
    update();
    form.onsubmit = async event => {
      event.preventDefault();
      if (!submit.disabled) await sendQuestionAnswer(request, content());
    };
  }
  function sending(request, value) {
    const card = cards.get(request.run_id);
    if (!card) return;
    card.sending = value;
    const form = card.node.querySelector("form");
    if (!form) return;
    if (value) {
      for (const control of form.elements) control.disabled = true;
    } else paint(card);
  }
  function browserStatus(state) {
    const status = cards.get(pending?.run_id)?.node.querySelector("[data-browser-question-status]");
    if (!status || pending.browser_read.action !== "sign_in") return;
    const text = state.sign_in_ready ? "Edge is back on the approved site. Return to Agent to verify the requested page." :
      state.state === "closed" ? "The previous Edge window is closed. Return to Agent to open the requested page again." : "";
    if (status.textContent !== text) status.textContent = text;
  }
  return {reset, activate, details, context, show, record, suggestions, requestId, sending, focus, goalChanged, browserStatus,
    current: () => pending, modelId: () => pendingModel, forRun: id => cards.get(id)?.request};
})();
