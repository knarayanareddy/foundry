/* Foundry console — the entire client.
 *
 * No framework, by design. The server renders every screen; this file adds the
 * small set of behaviours a console needs and each one degrades to a readable
 * page if the script never runs:
 *
 *   1. rail preferences — theme and density, remembered locally;
 *   2. the command palette (⌘K / Ctrl-K) over the server-rendered destinations;
 *   3. buttons that start a *named job* and stream its output into a side panel;
 *   4. the policy editor's two-step stage → diff → apply;
 *   5. pasted-diff review.
 *
 * Every write goes through a POST helper that sets the same-origin guard header.
 * Nothing here can name a command: a button carries a job name and nothing else.
 */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const root = document.documentElement;

  const toast = (message, bad = false) => {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.classList.toggle("bad", bad);
    el.classList.add("on");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("on"), 4200);
  };

  const post = async (path, payload) => {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Foundry-Ui": "1" },
      body: JSON.stringify(payload || {}),
    });
    const text = await res.text();
    let data;
    try { data = JSON.parse(text); } catch { data = { raw: text }; }
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  };

  /* ── 1. theme + density ───────────────────────────────────────────── */
  const stored = (key) => { try { return localStorage.getItem(key); } catch { return null; } };
  const store = (key, value) => { try { localStorage.setItem(key, value); } catch { /* private mode */ } };

  const theme = stored("foundry.theme");
  if (theme) root.dataset.theme = theme;
  const density = stored("foundry.density");
  if (density) root.dataset.density = density;

  const themeButton = $("[data-theme-toggle]");
  if (themeButton) {
    themeButton.addEventListener("click", () => {
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      store("foundry.theme", next);
    });
  }
  const densityButton = $("[data-density-toggle]");
  if (densityButton) {
    densityButton.addEventListener("click", () => {
      const next = root.dataset.density === "compact" ? "comfortable" : "compact";
      root.dataset.density = next;
      store("foundry.density", next);
    });
  }

  /* ── 2. command palette ───────────────────────────────────────────── */
  const palette = $("#palette");
  if (palette) {
    const input = $("#palette-input");
    const list = $("#palette-list");
    const items = $$("[data-palette-item]", list);
    let cursor = 0;

    const visible = () => items.filter((a) => !a.hidden);

    const paint = () => {
      items.forEach((a) => a.classList.remove("sel"));
      const shown = visible();
      if (!shown.length) return;
      cursor = Math.max(0, Math.min(cursor, shown.length - 1));
      shown[cursor].classList.add("sel");
      shown[cursor].scrollIntoView({ block: "nearest" });
    };

    const filter = () => {
      const q = input.value.trim().toLowerCase();
      items.forEach((a) => {
        a.hidden = q !== "" && !a.textContent.toLowerCase().includes(q);
      });
      cursor = 0;
      paint();
    };

    const open = () => {
      palette.hidden = false;
      palette.classList.add("on");
      input.value = "";
      filter();
      input.focus();
    };
    const close = () => {
      palette.classList.remove("on");
      palette.hidden = true;
    };

    $("[data-palette]").addEventListener("click", open);
    palette.addEventListener("click", (event) => {
      if (event.target === palette) close();
    });
    input.addEventListener("input", filter);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { close(); return; }
      if (event.key === "Enter") {
        const shown = visible();
        if (shown[cursor]) location.href = shown[cursor].href;
        return;
      }
      if (event.key === "ArrowDown") { cursor += 1; paint(); event.preventDefault(); }
      if (event.key === "ArrowUp") { cursor -= 1; paint(); event.preventDefault(); }
    });
    document.addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        palette.classList.contains("on") ? close() : open();
      }
    });
  }

  /* ── 3. jobs: a named job, streamed into a side panel ─────────────── */
  const panel = () => {
    let el = $("#job-panel");
    if (el) return el;
    el = document.createElement("section");
    el.id = "job-panel";
    el.className = "side-panel";
    el.innerHTML =
      '<header><b data-role="name">Job</b><span class="spacer"></span>' +
      '<span class="meta" data-role="state">starting…</span>' +
      '<button class="btn ghost sm" type="button" data-role="close" aria-label="Close">✕</button></header>' +
      '<pre data-role="log">queued…</pre>';
    document.body.appendChild(el);
    $('[data-role="close"]', el).addEventListener("click", () => el.remove());
    return el;
  };

  const watch = (job) => {
    const el = panel();
    const state = $('[data-role="state"]', el);
    const log = $('[data-role="log"]', el);
    $('[data-role="name"]', el).textContent = job.name || "Job";
    const started = performance.now();
    const poll = async () => {
      try {
        const current = await (await fetch(`/api/jobs/${job.id}`)).json();
        log.textContent = current.log_text || "(no output yet)";
        log.scrollTop = log.scrollHeight;
        const elapsed = ((performance.now() - started) / 1000).toFixed(1);
        state.textContent = `${current.status} · ${elapsed}s`;
        if (current.status === "running" || current.status === "queued") {
          setTimeout(poll, 700);
          return;
        }
        state.textContent = `${current.status} · exit ${current.rc}`;
        toast(`${job.name}: ${current.status} (exit ${current.rc})`, current.rc !== 0);
        const link = document.createElement("a");
        link.href = `/jobs/${job.id}`;
        link.textContent = "open in job log →";
        link.className = "btn sm";
        state.after(link);
        if (current.rc === 0) setTimeout(() => location.reload(), 900);
      } catch (err) {
        state.textContent = "poll failed";
        toast(`could not read job: ${err.message}`, true);
      }
    };
    poll();
  };

  $$("[data-job]").forEach((button) => {
    button.addEventListener("click", async () => {
      const confirmText = button.getAttribute("data-confirm");
      if (confirmText && !window.confirm(`${confirmText}\n\ncontinue?`)) return;
      const params = {};
      Object.entries(button.dataset).forEach(([key, value]) => {
        if (key.startsWith("param")) params[key.slice(5).toLowerCase()] = value;
      });
      button.disabled = true;
      try {
        const job = await post("/api/jobs", { name: button.dataset.job, params });
        watch(job);
      } catch (err) {
        toast(err.message, true);
        button.disabled = false;
      }
    });
  });

  /* ── 4. policy: validate → stage → apply ──────────────────────────── */
  const stageButton = $("#policy-stage");
  if (stageButton) {
    const state = $("#policy-state");
    const out = $("#policy-diff");
    stageButton.addEventListener("click", async () => {
      const text = $("#policy-text").value;
      state.textContent = "validating…";
      try {
        const staged = await post("/api/policy/stage", {
          file: stageButton.dataset.policy, text,
        });
        state.textContent = "";
        out.innerHTML =
          '<div class="pre" style="max-height:260px">' +
          staged.diff.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])) +
          "</div>" +
          '<div class="row" style="margin-top:10px">' +
          `<button class="btn primary" id="policy-apply" data-token="${staged.token}">Apply — writes a backup first</button>` +
          '<span class="muted" style="font-size:12px">' +
          `${staged.entries_before ?? "?"} → ${staged.entries_after} entries · ` +
          `${staged.before_bytes} → ${staged.after_bytes} bytes</span></div>`;
        $("#policy-apply").addEventListener("click", async (event) => {
          const button = event.currentTarget;
          button.disabled = true;
          try {
            const applied = await post("/api/policy/apply", { token: staged.token });
            toast(`applied ${applied.file} · backup ${applied.backup}`);
            setTimeout(() => location.reload(), 700);
          } catch (err) {
            toast(err.message, true);
            button.disabled = false;
          }
        });
      } catch (err) {
        state.textContent = "";
        out.innerHTML = "";
        toast(err.message, true);
      }
    });
  }

  $$("[data-revert]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm(`restore ${button.dataset.revert}?\n\nthis writes the policy file.`)) return;
      try {
        const result = await post("/api/policy/revert", { backup: button.dataset.revert });
        toast(`restored ${result.file}`);
        setTimeout(() => location.reload(), 600);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  /* ── 5. review a pasted diff ──────────────────────────────────────── */
  const reviewButton = $("#review-paste");
  if (reviewButton) {
    reviewButton.addEventListener("click", async () => {
      const diff = $("#diff-text").value;
      const state = $("#review-state");
      const out = $("#review-out");
      if (!diff.trim()) { toast("paste a diff first", true); return; }
      state.textContent = "reviewing…";
      out.innerHTML = "";
      try {
        const asJson = $("#review-json") && $("#review-json").checked;
        const res = await fetch("/api/review", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Foundry-Ui": "1" },
          body: JSON.stringify({ diff, json: asJson }),
        });
        const text = await res.text();
        if (!res.ok) throw new Error(text);
        state.textContent = "";
        out.innerHTML = '<pre style="max-height:420px"></pre>';
        out.firstChild.textContent = text;
      } catch (err) {
        state.textContent = "";
        toast(err.message, true);
      }
    });
  }

  /* ── a job page keeps its log live while it runs ──────────────────── */
  const jobLog = $("#job-log");
  if (jobLog && jobLog.dataset.jobId) {
    const id = jobLog.dataset.jobId;
    const pollJob = async () => {
      try {
        const current = await (await fetch(`/api/jobs/${id}`)).json();
        jobLog.textContent = current.log_text || "(no output yet)";
        jobLog.scrollTop = jobLog.scrollHeight;
        if (current.status === "running" || current.status === "queued") {
          setTimeout(pollJob, 800);
        }
      } catch { /* the page is still readable without this */ }
    };
    pollJob();
  }
})();
