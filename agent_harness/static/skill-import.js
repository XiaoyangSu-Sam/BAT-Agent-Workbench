"use strict";

(() => {
  const dialog = $("skillImportDialog");
  dialog.innerHTML = `
    <div class="dialog-head"><h3 id="skillImportHeading">Import Skills</h3>
      <button id="skillImportClose" type="button" class="icon-btn" aria-label="Close Skill import">×</button></div>
    <fieldset id="skillImportControls">
      <label>Source<select id="skillImportSource">
        <option value="zip">ZIP file</option><option value="folder">Extracted folder</option>
        <option value="github">GitHub link</option><option value="repository">Configured repository</option>
      </select></label>
      <div id="skillImportZipFields">
        <label>ZIP file<input id="skillImportZip" type="file" accept=".zip,application/zip"></label>
        <small>Choose a ZIP from Downloads or another folder. Maximum size is 64 MiB.</small>
      </div>
      <div id="skillImportFolderFields" hidden>
        <label>Folder path<input id="skillImportFolder" spellcheck="false" autocomplete="off"></label>
        <small>Enter the full path on the Agent Lab machine or a path relative to the current workspace.</small>
      </div>
      <div id="skillImportGitHubFields" hidden>
        <label>GitHub URL<input id="skillImportGitHub" type="url" spellcheck="false" autocomplete="off"></label>
      </div>
      <div id="skillImportRepoFields" hidden>
        <label>Repository URL<input id="skillImportUrl" spellcheck="false" autocomplete="off"></label>
        <label>Skills subfolder (optional)<input id="skillImportSubdir" spellcheck="false" autocomplete="off"></label>
        <small>Saved on this Agent Lab installation. Use an HTTPS or SSH clone address with your existing Git credentials.</small>
        <button id="skillImportSave" type="button" class="secondary">Save repository</button>
      </div>
      <button id="skillImportPreview" type="button" class="secondary">Preview Skills</button>
      <section id="skillImportSelection" aria-labelledby="skillImportSelectionHeading" hidden>
        <h4 id="skillImportSelectionHeading">Choose Skills</h4>
        <label>Search Skills<input id="skillImportSearch" type="search"></label>
        <label class="import-check"><input id="skillImportAll" type="checkbox">Select all</label>
        <div id="skillImportList"></div>
        <button id="skillImportInstall" type="button" class="primary" disabled>Install selected</button>
      </section>
    </fieldset>
    <p id="skillImportMessage" role="status"></p><ul id="skillImportResults" aria-label="Import results"></ul>`;

  const source = $("skillImportSource");
  const list = $("skillImportList");
  const selectAll = $("skillImportAll");
  const controls = $("skillImportControls");
  let saved = {url: "", subdir: ""};
  let ticket = null;

  function repositoryFields() {
    return {url: $("skillImportUrl").value.trim(), subdir: $("skillImportSubdir").value.trim()};
  }

  function message(text, failure = false) {
    $("skillImportMessage").setAttribute("role", failure ? "alert" : "status");
    $("skillImportMessage").textContent = text;
  }

  function updateSource() {
    const fields = repositoryFields();
    const changed = fields.url !== saved.url || fields.subdir !== saved.subdir;
    $("skillImportZipFields").hidden = source.value !== "zip";
    $("skillImportFolderFields").hidden = source.value !== "folder";
    $("skillImportGitHubFields").hidden = source.value !== "github";
    $("skillImportRepoFields").hidden = source.value !== "repository";
    $("skillImportSave").disabled = !changed;
    $("skillImportPreview").disabled = ({
      repository: !saved.url || changed,
      github: !$("skillImportGitHub").value.trim(),
      folder: !$("skillImportFolder").value.trim(),
      zip: !$("skillImportZip").files.length
    })[source.value];
  }

  function resetPreview() {
    ticket = null;
    list.replaceChildren();
    $("skillImportSearch").value = "";
    updateSelection();
    $("skillImportSelection").hidden = true;
    $("skillImportResults").replaceChildren();
    message("");
    updateSource();
  }

  function updateSelection() {
    const count = list.querySelectorAll("input:checked").length;
    const visible = [...list.querySelectorAll("label:not([hidden]) input")];
    selectAll.disabled = !visible.length;
    selectAll.checked = visible.length > 0 && visible.every(input => input.checked);
    selectAll.indeterminate = !selectAll.checked && visible.some(input => input.checked);
    $("skillImportInstall").disabled = !count;
    $("skillImportInstall").textContent = count ? "Install selected (" + count + ")" : "Install selected";
  }

  async function perform(action) {
    if (controls.disabled) return;
    controls.disabled = $("skillImportClose").disabled = true;
    try { await action(); }
    catch (err) { message(err.message, true); }
    finally { controls.disabled = $("skillImportClose").disabled = false; }
  }

  async function preview() {
    resetPreview();
    message("Looking for Skills…");
    let data;
    if (source.value === "zip") {
      const file = $("skillImportZip").files[0];
      if (file.size > 64 * 1024 * 1024) throw new Error("Choose a ZIP file of 64 MiB or less.");
      data = await api("/skill-import/upload?name=" + encodeURIComponent(file.name), file);
    } else {
      const body = {source: source.value};
      if (source.value === "folder") body.path = $("skillImportFolder").value.trim();
      if (source.value === "github") body.path = $("skillImportGitHub").value.trim();
      data = await api("/skill-import/preview", body);
    }
    if (!data.skills.length) { message("No folders containing SKILL.md were found."); return; }
    ticket = data.ticket;
    for (const skill of data.skills) {
      const row = el("label", undefined, "import-check");
      const checkbox = el("input");
      checkbox.type = "checkbox";
      checkbox.value = skill.path;
      checkbox.checked = data.skills.length === 1;
      const name = el("span", skill.id);
      name.append(el("small", skill.path));
      row.append(checkbox, name);
      list.append(row);
    }
    $("skillImportSelection").hidden = false;
    updateSelection();
    const found = data.skills.length === 1 ? "1 Skill found." : data.skills.length + " Skills found.";
    message(data.revision ? found + " Reviewed commit " + data.revision.slice(0, 12) + "." : found);
  }

  async function trySkill(id) {
    if (submitting || busy) throw new Error("Finish or stop the current task before trying a Skill.");
    dialog.close();
    await loadSession(null, "general");
    await loadSkills();
    selectedSkills.add(id);
    updateContext();
    const prompt = $("prompt");
    if (!prompt.value.trim()) prompt.value = "Show a small example using this Skill and fictional data.";
    prompt.dispatchEvent(new Event("input"));
    prompt.focus();
  }

  async function install() {
    const selected = Array.from(list.querySelectorAll("input:checked"), input => input.value);
    message("Installing selected Skills…");
    let data;
    try { data = await api("/skill-import/apply", {ticket, selected}); }
    catch (err) {
      if (err.code !== "skill_preview_expired") throw err;
      await preview();
      if (ticket) message("The previous preview expired. Review the refreshed selection before installing.");
      return;
    }
    resetPreview();
    const labels = {installed: "Installed", identical: "Already installed (identical)", conflict: "Conflict (existing folder kept)"};
    for (const item of data.results) {
      const row = el("li");
      row.append(el("strong", item.id), el("span", labels[item.status]), el("small", item.path));
      if (item.status !== "conflict") {
        const trial = el("button", "Try in General", "secondary");
        trial.type = "button";
        trial.onclick = () => trySkill(item.id).catch(err => error(err.message));
        row.append(trial);
      }
      row.dataset.status = item.status;
      $("skillImportResults").append(row);
    }
    message(data.revision ? "Import complete from " + data.revision.slice(0, 12) + "." : "Import complete.");
    try { await loadSkills(); }
    catch (err) { message("Import finished. Could not refresh the Skills panel. " + err.message, true); }
  }

  function showRepository(config) {
    saved = config;
    $("skillImportUrl").value = config.url;
    $("skillImportSubdir").value = config.subdir;
    updateSource();
  }

  $("openSkillImport").onclick = () => {
    source.value = "zip";
    $("skillImportZip").value = $("skillImportFolder").value = $("skillImportGitHub").value = "";
    showRepository({url: "", subdir: ""});
    resetPreview();
    dialog.showModal();
    perform(async () => {
      const config = await api("/skill-source");
      if (config.url) source.value = "repository";
      showRepository(config);
    });
  };
  $("skillImportClose").onclick = () => dialog.close();
  dialog.oncancel = event => { if (controls.disabled) event.preventDefault(); };
  source.onchange = $("skillImportZip").onchange = resetPreview;
  $("skillImportFolder").oninput = $("skillImportUrl").oninput = $("skillImportSubdir").oninput = resetPreview;
  $("skillImportGitHub").oninput = resetPreview;
  $("skillImportSearch").oninput = () => {
    const query = $("skillImportSearch").value.trim().toLowerCase();
    for (const row of list.children) {
      row.hidden = !row.textContent.toLowerCase().includes(query);
      row.classList.toggle("hidden", row.hidden);
    }
    updateSelection();
  };
  $("skillImportSave").onclick = () => perform(async () => {
    showRepository(await api("/skill-source", repositoryFields(), "PUT"));
    message(saved.url ? "Repository saved." : "Repository cleared.");
  });
  $("skillImportPreview").onclick = () => perform(preview);
  list.onchange = updateSelection;
  selectAll.onchange = () => {
    for (const input of list.querySelectorAll("label:not([hidden]) input")) input.checked = selectAll.checked;
    updateSelection();
  };
  $("skillImportInstall").onclick = () => perform(install);
})();
