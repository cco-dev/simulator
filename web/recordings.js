(() => {
    const $ = (selector) => document.querySelector(selector);
  
    let runs = [];
    let activeRun = null;
    let activeConversation = null;
    let revealed = 0;
    let playing = false;
    let timer = null;
  
    const escapeHTML = (value) =>
      String(value ?? "").replace(/[&<>"']/g, (character) => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
      })[character]);
  
    const money = (value) =>
      typeof value === "number" && Number.isFinite(value)
        ? `$${value.toFixed(2)}`
        : "Not reported";
  
    function dateLabel(value) {
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return "Date not reported";
  
      return date.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit"
      });
    }
  
    function statusBadge(status) {
      const value = String(status || "not_reported");
      const style = value.includes("reject")
        ? "error"
        : value.includes("flag") ? "warning" : "neutral";
  
      return `
        <span class="badge ${style}">
          ${escapeHTML(value.replaceAll("_", " "))}
        </span>
      `;
    }
  
    function pause() {
      playing = false;
      clearTimeout(timer);
      timer = null;
  
      $("#play-button").textContent =
        revealed > 0 ? "Resume Playback" : "Play Recording";
  
      if (activeConversation && revealed >= activeConversation.messages.length) {
        $("#play-button").textContent = "Replay Recording";
      }
  
      $("#playback-state").textContent =
        revealed === 0 ? "Ready to replay" : "Playback paused";
  
      if (activeConversation && revealed >= activeConversation.messages.length) {
        $("#playback-state").textContent = "Recording complete";
      }
    }
  
    function renderGallery() {
      $("#run-gallery").innerHTML = runs.map((run, index) => `
        <button class="run-tile ${run.id === activeRun?.id ? "selected" : ""}"
                data-index="${index}"
                aria-pressed="${run.id === activeRun?.id}">
          <span class="badge neutral">Recorded AI test</span>
          <strong>${escapeHTML(dateLabel(run.finished))}</strong>
          <small>${escapeHTML(run.id)}</small>
          <span class="tile-count">${run.recorded}</span>
          <small>Recorded conversations · ${money(run.reportedCost)} reported</small>
        </button>
      `).join("");
  
      $("#run-gallery").querySelectorAll("button").forEach((button) => {
        button.addEventListener("click", () => {
          chooseRun(runs[Number(button.dataset.index)]);
        });
      });
    }
  
    function chooseRun(run) {
      pause();
      activeRun = run;
  
      $("#run-workspace").hidden = false;
      $("#archive-filter").value = "all";
      $("#run-title").textContent = run.id;
  
      $("#run-description").textContent =
        `${dateLabel(run.finished)} · ${run.model} · ` +
        `Standard ${run.standard} / Prompt ${run.prompt} · ` +
        `${run.recorded} records, ${run.planned ?? "unknown"} planned`;
  
      const records = run.conversations;
  
      const values = [
        [records.length, "Recorded conversations"],
        [records.filter(c => c.status === "provisional_pass").length,
          "Provisional passes"],
        [records.filter(c => /flag/i.test(c.status)).length, "Flagged"],
        [records.filter(c => /reject/i.test(c.status)).length, "Rejected"],
        [records.filter(c => c.termination === "error").length,
          "Execution errors"],
        [money(run.reportedCost), "Reported batch API cost"]
      ];
  
      $("#archive-stats").innerHTML = values.map(([value, label]) => `
        <div class="stat">
          <strong>${escapeHTML(value)}</strong>
          <span>${escapeHTML(label)}</span>
        </div>
      `).join("");
  
      renderGallery();
  
      if (records.length) {
        chooseConversation(records[0]);
      } else {
        activeConversation = null;
        renderConversationList();
      }
    }
  
    function renderConversationList() {
      const filter = $("#archive-filter").value;
  
      const visible = activeRun.conversations.filter((conversation) => {
        if (filter === "all") return true;
        if (filter === "pass") {
          return conversation.status === "provisional_pass";
        }
        if (filter === "error") {
          return conversation.termination === "error";
        }
        return conversation.status.includes(filter);
      });
  
      $("#archive-conversations").innerHTML = visible.length
        ? visible.map((conversation) => `
          <button class="file-button ${
            activeConversation?.id === conversation.id ? "selected" : ""
          }" data-id="${escapeHTML(conversation.id)}">
            <strong>${escapeHTML(conversation.persona)}</strong>
            <small>${escapeHTML(conversation.name)}</small>
            ${statusBadge(conversation.status)}
            <small>
              ${escapeHTML(conversation.callerTurns ?? "Unknown")} caller messages ·
              ${money(conversation.cost)}
            </small>
            ${conversation.termination === "error"
              ? '<span class="badge error">Execution error</span>' : ""}
          </button>
        `).join("")
        : '<p class="muted">No conversations match this filter.</p>';
  
      $("#archive-conversations").querySelectorAll("button").forEach((button) => {
        button.addEventListener("click", () => {
          const conversation = activeRun.conversations.find(
            item => item.id === button.dataset.id
          );
          chooseConversation(conversation);
        });
      });
    }
  
    function chooseConversation(conversation) {
      pause();
      activeConversation = conversation;
      revealed = 0;
  
      $("#player-title").textContent =
        `${conversation.persona} · ${conversation.name}`;
  
      $("#player-description").textContent =
        `${conversation.id} · Saved synthetic AI test`;
  
      $("#recorded-outcome").hidden = true;
      $("#playback-feed").innerHTML = `
        <div class="playback-waiting">
          <strong>A conversation worth exploring.</strong>
          Press Play Recording to reveal the saved exchange,
          or show the full transcript immediately.
        </div>
      `;
  
      $("#playback-state").textContent = "Ready to replay";
      $("#play-button").textContent = "Play Recording";
  
      updateProgress();
      renderConversationList();
    }
  
    function updateProgress() {
      const messages = activeConversation?.messages || [];
      const shown = messages.slice(0, revealed);
  
      $("#playback-progress").max = Math.max(messages.length, 1);
      $("#playback-progress").value = revealed;
      $("#message-progress").textContent = `${revealed} / ${messages.length}`;
  
      $("#caller-progress").textContent =
        shown.filter(message => message.speaker === "caller").length;
  
      $("#node-progress").textContent =
        shown.at(-1)?.node || "Not started";
    }
  
    function appendMessage(message, previous) {
      const feed = $("#playback-feed");
  
      if (!previous || message.node !== previous.node) {
        const marker = document.createElement("div");
        marker.className = "node-marker";
        marker.innerHTML =
          `<span>Recorded node · ${escapeHTML(message.node || "Not reported")}</span>`;
        feed.appendChild(marker);
      }
  
      const caller = message.speaker === "caller";
      const article = document.createElement("article");
      article.className = `message ${caller ? "caller" : ""}`;
  
      const turnLabel = message.personaTurn != null
        ? `Persona turn ${message.personaTurn}`
        : caller ? "Opening / intake" : "Recorded Aven response";
  
      article.innerHTML = `
        <strong>${caller ? "Synthetic Caller" : "Aven"}</strong>
        <small>${escapeHTML(turnLabel)}</small>
        <p>${escapeHTML(message.text)}</p>
        ${message.disruptor
          ? `<small>Scheduled disruptor: ${escapeHTML(message.disruptor)}</small>`
          : ""}
      `;
  
      feed.appendChild(article);
      feed.scrollTop = feed.scrollHeight;
    }
  
    function showOutcome() {
      const item = activeConversation;
      const result = $("#recorded-outcome");
  
      result.hidden = false;
      result.innerHTML = `
        <p class="eyebrow">SAVED RESULT</p>
        <h3>Recording finished</h3>
        ${statusBadge(item.status)}
  
        <div class="outcome-grid">
          <div>
            <small>Termination reason</small>
            <strong>${escapeHTML(item.termination)}</strong>
          </div>
          <div>
            <small>Reported API cost at generation</small>
            <strong>${money(item.cost)}</strong>
          </div>
          <div>
            <small>Reported caller messages, including intake</small>
            <strong>${escapeHTML(item.callerTurns ?? "Not reported")}</strong>
          </div>
          <div>
            <small>Retell chat success — separate measure</small>
            <strong>${
              item.chatSuccess === true ? "True"
              : item.chatSuccess === false ? "False" : "Not reported"
            }</strong>
          </div>
        </div>
  
        ${item.error
          ? `<div class="notice">Recorded execution error: ${escapeHTML(item.error)}</div>`
          : ""}
  
        ${item.summary
          ? `<details>
               <summary>Recorded post-chat summary</summary>
               <p class="muted">${escapeHTML(item.summary)}</p>
             </details>` : ""}
  
        <details>
          <summary>Caller-validity checks</summary>
          ${(item.checks || []).map(check => `
            <div class="check-row">
              <strong>
                ${escapeHTML(check.code)} · ${escapeHTML(check.name)}
              </strong>
              <span class="badge neutral">
                ${escapeHTML(String(check.result).replaceAll("_", " "))}
              </span>
              <small>${escapeHTML(check.detail || "")}</small>
            </div>
          `).join("") || '<p class="muted">No checks recorded.</p>'}
        </details>
  
        <p class="muted">
          These are historical, provisional results.
          Checks marked “not run” were not evaluated.
          A caller-validity pass is not a verdict on Aven’s coaching quality.
        </p>
      `;
    }
  
    function tick() {
      if (!playing || !activeConversation) return;
  
      const messages = activeConversation.messages;
  
      if (revealed === 0) {
        $("#playback-feed").innerHTML = "";
      }
  
      if (revealed < messages.length) {
        appendMessage(messages[revealed], messages[revealed - 1]);
        revealed++;
        updateProgress();
      }
  
      if (revealed >= messages.length) {
        playing = false;
        timer = null;
        $("#play-button").textContent = "Replay Recording";
        $("#playback-state").textContent = "Recording complete";
        showOutcome();
        return;
      }
  
      timer = setTimeout(tick, Number($("#playback-speed").value));
    }
  
    $("#play-button").addEventListener("click", () => {
      if (!activeConversation) return;
  
      if (playing) {
        pause();
        return;
      }
  
      if (revealed >= activeConversation.messages.length) {
        revealed = 0;
        $("#recorded-outcome").hidden = true;
      }
  
      playing = true;
      $("#play-button").textContent = "Pause Playback";
      $("#playback-state").textContent = "Playing saved recording";
      tick();
    });
  
    $("#restart-button").addEventListener("click", () => {
      if (activeConversation) chooseConversation(activeConversation);
    });
  
    $("#show-all-button").addEventListener("click", () => {
      if (!activeConversation) return;
  
      pause();
      $("#playback-feed").innerHTML = "";
  
      activeConversation.messages.forEach((message, index, messages) => {
        appendMessage(message, messages[index - 1]);
      });
  
      revealed = activeConversation.messages.length;
      updateProgress();
  
      $("#playback-feed").scrollTop = 0;
      $("#play-button").textContent = "Replay Recording";
      $("#playback-state").textContent = "Full transcript";
      showOutcome();
    });
  
    $("#archive-filter").addEventListener("change", renderConversationList);
  
    $("#playback-speed").addEventListener("change", () => {
      if (playing) {
        clearTimeout(timer);
        timer = setTimeout(tick, Number($("#playback-speed").value));
      }
    });
  
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) pause();
    });
  
    window.addEventListener("pagehide", pause);
  
    async function loadArchive() {
      try {
        const response = await fetch("recordings-data.json");
  
        if (!response.ok) {
          throw new Error("Could not find recordings-data.json.");
        }
  
        const data = await response.json();
  
        if (!Array.isArray(data.runs) || !data.runs.length) {
          throw new Error("No recorded runs were found.");
        }
  
        runs = data.runs;
  
        $("#archive-status").textContent =
          `${runs.length} saved development runs available. Select a batch to explore.`;
  
        chooseRun(runs[0]);
      } catch (error) {
        $("#archive-status").textContent =
          `${error.message} Check that the generated data file is inside web/.`;
      }
    }
  
    loadArchive();
  })();