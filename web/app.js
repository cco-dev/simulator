const personas = [];
const transcripts = [];
const selected = new Set();

let activePersona = null;

const $ = (selector) => document.querySelector(selector);

// Escape uploaded text before placing it in the page.
function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[character]);
}

function readable(value) {
  return typeof value === "object" && value !== null
    ? JSON.stringify(value, null, 2)
    : String(value ?? "");
}

function field(label, value) {
  return `
    <div class="profile-field">
      <strong>${escapeHTML(label)}</strong>
      <p>${escapeHTML(readable(value))}</p>
    </div>
  `;
}

function openPage(name) {
  document.querySelectorAll(".page").forEach((page) => {
    page.hidden = page.id !== name;
  });

  document.querySelectorAll(".nav-button").forEach((button) => {
    const active = button.dataset.page === name;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });

  if (name === "setup") renderSetup();
}

document.querySelectorAll(".nav-button").forEach((button) => {
  button.addEventListener("click", () => openPage(button.dataset.page));
});

// PERSONA UPLOADS

async function importPersonas(files) {
  let added = 0;

  for (const file of files) {
    const item = {
      key: crypto.randomUUID(),
      filename: file.name,
      data: null,
      error: ""
    };

    try {
      if (!file.name.toLowerCase().endsWith(".json")) {
        throw new Error("Please choose a .json file.");
      }

      const data = JSON.parse(await file.text());

      if (!data || typeof data !== "object" || Array.isArray(data)) {
        throw new Error("Expected one persona as a JSON object.");
      }

      item.data = data;
      added++;
    } catch (error) {
      item.error = error.message;
    }

    personas.push(item);
    if (!activePersona && item.data) activePersona = item.key;
  }

  $("#upload-status").textContent =
    `${added} readable persona file(s) added. Full schema validation is not connected.`;

  renderLibrary();
  renderSetup();
}

function personaLabel(item) {
  const data = item.data || {};
  const id = data.persona_id || data.id || "";
  const name = data.first_name || data.name || data.persona_name || "";
  return [id, name].filter(Boolean).join(" · ") || item.filename;
}

function renderLibrary() {
  const search = $("#search").value.toLowerCase();

  $("#persona-count").textContent = `${personas.length} files`;

  const visible = personas.filter((item) =>
    `${personaLabel(item)} ${item.filename}`.toLowerCase().includes(search)
  );

  $("#persona-list").innerHTML = visible.length
    ? visible.map((item) => `
      <button class="file-button ${item.key === activePersona ? "selected" : ""}"
              data-key="${item.key}">
        <strong>${escapeHTML(personaLabel(item))}</strong>
        <small>${escapeHTML(item.filename)}</small>
        <small class="${item.error ? "error" : ""}">
          ${item.error ? "Needs attention" : "Readable JSON · Schema not checked"}
        </small>
      </button>
    `).join("")
    : `<p class="muted">No personas to display.</p>`;

  $("#persona-list").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      activePersona = button.dataset.key;
      renderLibrary();
    });
  });

  const item = personas.find((persona) => persona.key === activePersona);
  if (!item) return;

  if (item.error) {
    $("#persona-preview").innerHTML =
      `<h2>${escapeHTML(item.filename)}</h2>
       <p class="error">${escapeHTML(item.error)}</p>`;
    return;
  }

  $("#persona-preview").classList.remove("empty-state");
  $("#persona-preview").innerHTML = `
    <h2>${escapeHTML(personaLabel(item))}</h2>
    <span class="badge warning">Clinical approval not verified</span>
    ${Object.entries(item.data).map(([key, value]) =>
      field(key.replaceAll("_", " "), value)
    ).join("")}
    <button id="select-persona" class="button" style="margin-top:20px">
      Select for testing
    </button>
    <details>
      <summary>Original JSON</summary>
      <pre>${escapeHTML(JSON.stringify(item.data, null, 2))}</pre>
    </details>
  `;

  $("#select-persona").addEventListener("click", () => {
    selected.add(item.key);
    openPage("setup");
  });
}

$("#persona-upload").addEventListener("change", async (event) => {
  await importPersonas(event.target.files);
  event.target.value = "";
});

$("#search").addEventListener("input", renderLibrary);

const dropZone = $("#drop-zone");

["dragenter", "dragover"].forEach((type) => {
  dropZone.addEventListener(type, (event) => {
    event.preventDefault();
    dropZone.classList.add("dragging");
  });
});

dropZone.addEventListener("dragleave", () => {
  dropZone.classList.remove("dragging");
});

dropZone.addEventListener("drop", async (event) => {
  event.preventDefault();
  dropZone.classList.remove("dragging");
  await importPersonas(event.dataTransfer.files);
});

// TEST SETUP

function updateTotal() {
  const input = $("#runs");
  const valid = input.validity.valid && input.value !== "";
  $("#total-runs").textContent = valid
    ? selected.size * Number(input.value)
    : "—";
  $("#selection-summary").textContent =
    `${selected.size} personas selected${valid ? "" : " · Enter 1–100 conversations"}`;
}

function renderSetup() {
  const validPersonas = personas.filter((item) => item.data);

  $("#test-personas").innerHTML = validPersonas.length
    ? validPersonas.map((item) => `
      <label class="check-row">
        <input type="checkbox" data-key="${item.key}"
               ${selected.has(item.key) ? "checked" : ""}>
        <span>${escapeHTML(personaLabel(item))}</span>
      </label>
    `).join("")
    : `<p class="muted">Upload a persona in the library first.</p>`;

  $("#test-personas").querySelectorAll("input").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selected.add(checkbox.dataset.key);
      else selected.delete(checkbox.dataset.key);
      updateTotal();
    });
  });

  updateTotal();
}

$("#runs").addEventListener("input", updateTotal);

// TRANSCRIPT IMPORT
// Supports the text export structure supplied by your teammate.

function parseTranscript(text, filename) {
  const normalized = text.replace(/\r\n?/g, "\n");

  if (!normalized.includes("TRANSCRIPT") ||
      !normalized.includes("CONVERSATION DETAILS")) {
    throw new Error("This file does not match the supplied harness transcript format.");
  }

  const capture = (pattern) => normalized.match(pattern)?.[1]?.trim() || "Not reported";

  const section = normalized.split(/^TRANSCRIPT\s*$/m)[1] || "";
  const body = section.split(/^POST-CHAT ANALYSIS.*$/m)[0];

  const messages = [];
  let current = null;

  for (const line of body.split("\n")) {
    const speaker = line.match(/^(User|Agent)\s+(.*)$/);

    if (speaker) {
      current = {
        role: speaker[1] === "User" ? "Caller" : "Aven",
        metadata: speaker[2].trim(),
        lines: []
      };
      messages.push(current);
      continue;
    }

    // Technical trace lines remain available in the original text.
    if (/^\s*\[/.test(line) || /^={3,}\s*$/.test(line)) continue;
    if (current) current.lines.push(line);
  }

  return {
    key: crypto.randomUUID(),
    filename,
    raw: text,
    id: capture(/^SIMULATED TEXT TEST - (.+)$/m),
    persona: capture(/^Persona: (.+)$/m),
    disposition: capture(/^Disposition: (\S+)/m),
    termination: capture(/^Termination: (.*?)\s+Caller turns:/m),
    turns: capture(/Caller turns:\s*(\d+)/),
    cost: capture(/Cost:\s*(\$[\d.]+)/),
    chatSuccess: capture(/^chat_successful:\s*(.+)$/m),
    messages: messages.map((message) => ({
      ...message,
      text: message.lines.join("\n").trim()
    }))
  };
}

$("#transcript-upload").addEventListener("change", async (event) => {
  const errors = [];
  let added = 0;

  for (const file of event.target.files) {
    try {
      transcripts.push(parseTranscript(await file.text(), file.name));
      added++;
    } catch (error) {
      errors.push(`${file.name}: ${error.message}`);
    }
  }

  $("#transcript-status").textContent =
    `${added} transcript(s) imported. ${errors.join(" ")}`;

  renderTranscripts();
  if (added) showTranscript(transcripts.at(-1));
  event.target.value = "";
});

function renderTranscripts() {
  $("#transcript-list").innerHTML = transcripts.length
    ? transcripts.map((item) => `
      <button class="file-button" data-key="${item.key}">
        <strong>${escapeHTML(item.persona)}</strong>
        <small>${escapeHTML(item.id)}</small>
        <small>${escapeHTML(item.disposition)}</small>
      </button>
    `).join("")
    : `<p class="muted">No transcripts imported yet.</p>`;

  $("#transcript-list").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      showTranscript(transcripts.find((item) => item.key === button.dataset.key));
    });
  });
}

function showTranscript(item) {
  $("#conversation-preview").classList.remove("empty-state");
  $("#conversation-preview").innerHTML = `
    <h2>${escapeHTML(item.persona)}</h2>
    <p class="muted">${escapeHTML(item.id)}</p>
    <div class="notice">Synthetic conversation · Imported harness export</div>
    ${field("Caller validity — as reported", item.disposition)}
    ${field("Retell chat success — as reported", item.chatSuccess)}
    ${field("Termination", item.termination)}
    ${field("Reported caller turns", item.turns)}
    ${field("Reported cost", item.cost)}
    <p class="muted">
      A provisional pass does not mean clinical approval or completed judge checks.
    </p>
    <div class="messages">
      ${item.messages.map((message) => `
        <article class="message ${message.role === "Caller" ? "caller" : ""}">
          <strong>${escapeHTML(message.role)}</strong>
          <small>${escapeHTML(message.metadata)}</small>
          <p>${escapeHTML(message.text)}</p>
        </article>
      `).join("")}
    </div>
    <details>
      <summary>Original transcript and technical trace</summary>
      <pre>${escapeHTML(item.raw)}</pre>
    </details>
  `;
}
$("#run-mock").addEventListener("click", async () => {
  const button = $("#run-mock");
  button.disabled = true;

  $("#mock-status").textContent = "Running the offline rehearsal…";
  $("#mock-output").textContent = "";

  try {
    const response = await fetch("/api/mock-run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({})
    });

    const result = await response.json();

    if (!response.ok) {
      throw new Error(result.error || "The rehearsal failed.");
    }

    $("#mock-status").textContent =
      "Offline rehearsal completed. Results saved in the runs folder.";

    $("#mock-output").textContent = result.output;
  } catch (error) {
    $("#mock-status").textContent = `Could not run: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});
$("#load-latest-run").addEventListener("click", async () => {
  const button = $("#load-latest-run");
  button.disabled = true;
  $("#transcript-status").textContent = "Loading saved conversations…";

  try {
    const response = await fetch("/api/latest-run");
    const result = await response.json();

    if (!response.ok) {
      throw new Error(result.error || "Could not load the run.");
    }

    let added = 0;
    let skipped = 0;
    const imported = [];

    for (const file of result.transcripts) {
      try {
        const conversation = parseTranscript(file.text, file.filename);

        if (transcripts.some((item) => item.id === conversation.id)) {
          continue;
        }

        transcripts.push(conversation);
        imported.push(conversation);
        added++;
      } catch {
        skipped++;
      }
    }

    renderTranscripts();

    if (imported.length) {
      showTranscript(imported[0]);
    }

    $("#transcript-status").textContent =
      `Run ${result.run_id}: ${added} conversations added. ` +
      `Previously loaded conversations were kept. ` +
      (skipped ? `${skipped} files could not be read.` : "");
  } catch (error) {
    $("#transcript-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

renderLibrary();
renderSetup();
renderTranscripts();