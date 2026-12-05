const personas = [];
const transcripts = [];

let activePersona = null;
let activeTranscript = null;

const $ = (selector) => document.querySelector(selector);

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
  if (value === null || value === undefined || value === "") {
    return "Not specified";
  }
  if (Array.isArray(value)) {
    return value.map(readable).join("\n");
  }
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, entry]) => `${key.replaceAll("_", " ")}: ${readable(entry)}`)
      .join("\n");
  }
  return String(value);
}

function field(label, value) {
  return `
    <div class="profile-field">
      <strong>${escapeHTML(label.replaceAll("_", " "))}</strong>
      <p>${escapeHTML(readable(value))}</p>
    </div>
  `;
}

// Find common fields even when they are inside a nested object.
function findValue(data, keys, depth = 0) {
  if (!data || typeof data !== "object" || depth > 6) return null;

  for (const key of keys) {
    if (
      Object.prototype.hasOwnProperty.call(data, key) &&
      data[key] !== null &&
      data[key] !== ""
    ) {
      return data[key];
    }
  }

  for (const value of Object.values(data)) {
    if (value && typeof value === "object" && !Array.isArray(value)) {
      const result = findValue(value, keys, depth + 1);
      if (result !== null) return result;
    }
  }

  return null;
}

function profileInfo(item) {
  const data = item.data || {};
  return {
    id: findValue(data, ["persona_id", "id"]) ||
      item.filename.replace(/\.json$/i, ""),
    name: findValue(data, ["first_name", "persona_name", "name"]) ||
      "Caller profile",
    focus: findValue(data, ["focus_area", "clinical_domain", "behavior", "domain"]),
    readiness: findValue(data, ["readiness", "stage_of_change", "stage"])
  };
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
}

document.querySelectorAll(".nav-button[data-page]").forEach((button) => {
  button.addEventListener("click", () => openPage(button.dataset.page));
});

// PERSONA LIBRARY

async function importPersonas(files) {
  let added = 0;
  let skipped = 0;

  for (const file of files) {
    let raw = "";

    try {
      raw = await file.text();

      if (personas.some((item) =>
        item.filename === file.name && item.raw === raw
      )) {
        skipped++;
        continue;
      }

      const item = {
        key: crypto.randomUUID(),
        filename: file.name,
        raw,
        data: null,
        error: ""
      };

      try {
        if (!file.name.toLowerCase().endsWith(".json")) {
          throw new Error("Choose a .json file.");
        }

        const data = JSON.parse(raw);

        if (!data || typeof data !== "object" || Array.isArray(data)) {
          throw new Error("Expected one persona as a JSON object.");
        }

        item.data = data;
      } catch (error) {
        item.error = error.message;
      }

      personas.push(item);
      added++;

      if (!activePersona) activePersona = item.key;
    } catch {
      $("#upload-status").textContent = `Could not read ${file.name}.`;
    }
  }

  $("#upload-status").textContent =
    `${added} file(s) added. ${skipped ? `${skipped} duplicate(s) skipped. ` : ""}` +
    "Full schema validation is not connected.";

  renderLibrary();
}

function renderLibrary() {
  const search = $("#search").value.toLowerCase();

  const visible = personas.filter((item) => {
    const info = profileInfo(item);
    return `${info.id} ${info.name} ${item.filename}`
      .toLowerCase().includes(search);
  });

  $("#persona-count").textContent = `${personas.length} files`;

  $("#persona-list").innerHTML = visible.length
    ? visible.map((item) => {
      const info = profileInfo(item);
      const initials = String(info.name).split(/\s+/)
        .slice(0, 2).map((word) => word[0]).join("").toUpperCase();

      return `
        <button class="persona-card ${item.key === activePersona ? "selected" : ""}"
                data-key="${item.key}"
                aria-pressed="${item.key === activePersona}">
          <div class="avatar">${escapeHTML(initials)}</div>
          <strong>${escapeHTML(info.name)}</strong>
          <small>${escapeHTML(info.id)} · ${escapeHTML(item.filename)}</small>
          <span class="badge ${item.error ? "warning" : "neutral"}">
            ${item.error ? "Needs attention" : "Readable JSON"}
          </span>
          <div class="tags">
            ${typeof info.focus === "string"
              ? `<span class="badge">${escapeHTML(info.focus)}</span>` : ""}
            ${typeof info.readiness === "string"
              ? `<span class="badge neutral">${escapeHTML(info.readiness)}</span>` : ""}
          </div>
        </button>
      `;
    }).join("")
    : `<p class="muted">${personas.length ? "No matching profiles." : "Your uploaded profiles will appear here."}</p>`;

  $("#persona-list").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      activePersona = button.dataset.key;
      renderLibrary();
    });
  });

  const item = personas.find((entry) => entry.key === activePersona);
  if (item) renderProfile(item);
}

function renderProfile(item) {
  if (item.error) {
    $("#persona-preview").innerHTML = `
      <span class="badge warning">Needs attention</span>
      <h2 style="margin-top:15px">${escapeHTML(item.filename)}</h2>
      <p>${escapeHTML(item.error)}</p>
      <p class="muted">Correct the source file and upload the revised version.</p>
    `;
    return;
  }

  const info = profileInfo(item);
  const groups = {
    overview: [],
    behavior: [],
    plan: [],
    outcome: []
  };

  for (const [key, value] of Object.entries(item.data)) {
    const entry = field(key, value);

    if (/ground_truth|outcome|end_state|commitment_allowed/i.test(key)) {
      groups.outcome.push(entry);
    } else if (/turn|disruptor|reversal|phase/i.test(key)) {
      groups.plan.push(entry);
    } else if (/style|vocab|verbosity|prohibit|behavior|ambivalence|instruction|stress/i.test(key)) {
      groups.behavior.push(entry);
    } else {
      groups.overview.push(entry);
    }
  }

  const group = (title, entries, expanded = false) => entries.length
    ? `<details ${expanded ? "open" : ""}>
         <summary>${title}</summary>${entries.join("")}
       </details>`
    : "";

  $("#persona-preview").innerHTML = `
    <div class="profile-heading">
      <div class="avatar">${escapeHTML(String(info.name).charAt(0).toUpperCase())}</div>
      <div>
        <h2>${escapeHTML(info.name)}</h2>
        <p>${escapeHTML(info.id)}</p>
      </div>
    </div>

    <span class="badge warning">Clinical approval not verified</span>
    <p class="muted">Grouped view of uploaded fields. Original JSON is preserved below.</p>

    ${group("Overview", groups.overview, true)}
    ${group("Caller Behavior", groups.behavior)}
    ${group("Turn Plan", groups.plan)}
    ${group("Expected Outcome", groups.outcome)}

    <details>
      <summary>Original JSON</summary>
      <pre>${escapeHTML(JSON.stringify(item.data, null, 2))}</pre>
    </details>

    <button id="download-persona" class="button secondary" style="margin-top:20px">
      Download JSON
    </button>
  `;

  $("#download-persona").addEventListener("click", () => {
    const url = URL.createObjectURL(
      new Blob([item.raw], { type: "application/json" })
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = item.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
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

// SERVER REQUESTS

async function requestJSON(url, options) {
  const response = await fetch(url, options);
  const type = response.headers.get("content-type") || "";

  if (!type.includes("application/json")) {
    throw new Error(
      "The Python backend is unavailable at this address. Use the Render app or local Python server."
    );
  }

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.error || "The request could not be completed.");
  }

  return data;
}

// DEMO SUITE

$("#run-mock").addEventListener("click", async () => {
  const button = $("#run-mock");
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.innerHTML = `<span class="spinner" aria-hidden="true"></span> Running Demo…`;

  $("#mock-status").textContent =
    "Running 20 scripted conversations. This may take a moment.";
  $("#mock-output").textContent = "";
  $("#open-results").hidden = true;

  try {
    const result = await requestJSON("/api/mock-run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({})
    });

    $("#mock-status").textContent =
      "Demo complete. Open Results and load the latest saved run.";
    $("#mock-output").textContent = result.output || result.message;
    $("#open-results").hidden = false;
  } catch (error) {
    $("#mock-status").textContent = error.message;
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.innerHTML = `<span aria-hidden="true">▷</span> Run Demo Suite`;
  }
});

$("#open-results").addEventListener("click", () => {
  openPage("results");
  loadLatestRun();
});

// TRANSCRIPTS

function parseTranscript(text, filename) {
  const normalized = text.replace(/\r\n?/g, "\n");

  if (
    !normalized.includes("TRANSCRIPT") ||
    !normalized.includes("CONVERSATION DETAILS")
  ) {
    throw new Error("File does not match the supported harness transcript format.");
  }

  const capture = (pattern) =>
    normalized.match(pattern)?.[1]?.trim() || "Not reported";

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

    if (/^\s*\[/.test(line) || /^={3,}\s*$/.test(line)) continue;
    if (current) current.lines.push(line);
  }

  const caller = capture(/^Caller: (.+)$/m);
  const costText = capture(/Cost:\s*(\$[\d.]+)/);

  return {
    key: crypto.randomUUID(),
    filename,
    raw: text,
    id: capture(/^SIMULATED TEXT TEST - (.+)$/m),
    persona: capture(/^Persona: (.+)$/m),
    disposition: capture(/^Disposition:\s*(\S+)/m),
    termination: capture(/^Termination: (.*?)\s+Caller turns:/m),
    turns: capture(/Caller turns:\s*(\d+)/),
    costText,
    cost: costText.startsWith("$") ? Number(costText.slice(1)) : null,
    chatSuccess: capture(/^chat_successful:\s*(.+)$/m),
    mock: /\bmock\b/i.test(caller),
    messages: messages.map((message) => ({
      ...message,
      text: message.lines.join("\n").trim()
    }))
  };
}

function addTranscript(text, filename) {
  const item = parseTranscript(text, filename);
  if (transcripts.some((existing) => existing.id === item.id)) return null;
  transcripts.push(item);
  return item;
}

function dispositionBadge(status) {
  const lower = status.toLowerCase();
  const style = lower.includes("reject") ? "error"
    : lower.includes("flag") ? "warning"
    : lower === "provisional_pass" ? "" : "neutral";

  const label = status === "provisional_pass"
    ? "Provisional pass"
    : status.replaceAll("_", " ");

  return `<span class="badge ${style}">${escapeHTML(label)}</span>`;
}

function renderStats() {
  const passes = transcripts.filter((item) =>
    item.disposition === "provisional_pass").length;
  const flags = transcripts.filter((item) =>
    /flag/i.test(item.disposition)).length;
  const rejects = transcripts.filter((item) =>
    /reject/i.test(item.disposition)).length;

  const known = transcripts.filter((item) => item.cost !== null);
  const cost = known.reduce((sum, item) => sum + item.cost, 0);

  const stats = [
    [transcripts.length, "Loaded conversations"],
    [passes, "Provisional passes"],
    [flags, "Flagged"],
    [rejects, "Rejected"],
    [known.length ? `$${cost.toFixed(2)}` : "—", "Reported API cost"]
  ];

  $("#result-stats").innerHTML = stats.map(([value, label]) => `
    <div class="stat">
      <strong>${escapeHTML(value)}</strong>
      <span>${escapeHTML(label)}</span>
    </div>
  `).join("");

  const allMock = transcripts.length && transcripts.every((item) => item.mock);

  $("#cost-note").textContent = allMock
    ? "Mock runs · No paid API calls. Hosting costs are excluded."
    : "Totals cover all unique loaded transcripts, not the entire test corpus. " +
      "API costs are reported by the harness, exclude hosting, and are not verified billing totals." +
      (known.length < transcripts.length
        ? ` Cost is missing for ${transcripts.length - known.length} conversation(s).`
        : "");
}

function renderTranscripts() {
  renderStats();

  const filter = $("#result-filter").value;
  const visible = transcripts.filter((item) =>
    filter === "all" ||
    (filter === "provisional_pass"
      ? item.disposition === filter
      : item.disposition.toLowerCase().includes(filter))
  );

  $("#transcript-list").innerHTML = visible.length
    ? visible.map((item) => `
      <button class="file-button ${item.key === activeTranscript ? "selected" : ""}"
              data-key="${item.key}">
        <strong>${escapeHTML(item.persona.split(" spec ")[0])}</strong>
        <small>${escapeHTML(item.id)}</small>
        ${dispositionBadge(item.disposition)}
        <small>${escapeHTML(item.turns)} reported caller turns · ${item.mock ? "Mock" : "Imported AI test"}</small>
      </button>
    `).join("")
    : `<p class="muted">${transcripts.length ? "No conversations match this filter." : "Load a run or import .txt transcripts to begin."}</p>`;

  $("#transcript-list").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      showTranscript(transcripts.find((item) => item.key === button.dataset.key));
      renderTranscripts();
    });
  });
}

function showTranscript(item) {
  activeTranscript = item.key;

  $("#conversation-preview").innerHTML = `
    <span class="eyebrow">${item.mock ? "SCRIPTED MOCK CONVERSATION" : "SYNTHETIC AI CONVERSATION"}</span>
    <h2 style="margin-top:10px">${escapeHTML(item.persona.split(" spec ")[0])}</h2>
    <p class="muted">${escapeHTML(item.id)}</p>

    <div class="conversation-metrics">
      ${dispositionBadge(item.disposition)}
      <span class="badge neutral">${escapeHTML(item.turns)} reported caller turns</span>
      <span class="badge neutral">${escapeHTML(item.costText)} reported API cost</span>
    </div>

    ${item.mock
      ? `<div class="notice">Scripted mock run · No paid API calls. These results demonstrate the workflow.</div>`
      : ""}

    <details>
      <summary>Evaluation and run details</summary>
      ${field("Caller validity — as reported", item.disposition)}
      ${field("Retell chat success — as reported", item.chatSuccess)}
      ${field("Termination", item.termination)}
      ${field("Reported API cost — excludes hosting", item.costText)}
      <p class="muted">
        Provisional checks do not establish clinical approval or complete judge evaluation.
        Reported caller turns may include opening and intake messages.
      </p>
    </details>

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

$("#transcript-upload").addEventListener("change", async (event) => {
  let added = 0;
  const errors = [];
  let first = null;

  for (const file of event.target.files) {
    try {
      const item = addTranscript(await file.text(), file.name);
      if (item) {
        added++;
        first ||= item;
      }
    } catch (error) {
      errors.push(`${file.name}: ${error.message}`);
    }
  }

  if (first) showTranscript(first);
  renderTranscripts();

  $("#transcript-status").textContent =
    `${added} conversation(s) added. Duplicates skipped. ${errors.join(" ")}`;

  event.target.value = "";
});

async function loadLatestRun() {
  const button = $("#load-latest-run");
  button.disabled = true;
  button.textContent = "Loading…";
  $("#transcript-status").textContent = "Reading the latest saved run…";

  try {
    const result = await requestJSON("/api/latest-run");

    let added = 0;
    let failed = 0;
    let first = null;

    for (const file of result.transcripts) {
      try {
        const item = addTranscript(file.text, file.filename);
        if (item) {
          added++;
          first ||= item;
        }
      } catch {
        failed++;
      }
    }

    if (first) showTranscript(first);
    renderTranscripts();

    $("#transcript-status").textContent =
      `Run ${result.run_id}: ${added} conversation(s) added. Duplicates skipped.` +
      (failed ? ` ${failed} file(s) could not be read.` : "");
  } catch (error) {
    $("#transcript-status").textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = "Load Latest Run";
  }
}

$("#load-latest-run").addEventListener("click", loadLatestRun);
$("#result-filter").addEventListener("change", renderTranscripts);

renderLibrary();
renderTranscripts();