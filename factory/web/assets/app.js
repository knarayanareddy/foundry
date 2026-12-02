/* Foundry console — the entire client.
 *
 * No framework, by design. The server renders every screen; this file adds the
 * small set of behaviours a console needs and each one degrades to a readable
 * page if the script never runs:
 *
 *   1. chrome preferences — rail collapsed, theme, density, open nav groups;
 *   2. the command palette (⌘K / Ctrl-K) over the server-rendered destinations;
 *   3. buttons that start a *named job* and stream its output into a side panel;
 *   4. the policy editor's two-step stage → diff → apply;
 *   5. pasted-diff review;
 *   6. row bookmarks — the row you last opened stays marked on the way back.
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

  /* ── 1. chrome preferences ────────────────────────────────────────── */
  const stored = (key) => { try { return localStorage.getItem(key); } catch { return null; } };
  const store = (key, value) => { try { localStorage.setItem(key, value); } catch { /* private mode */ } };

  /* The rail. It never turns into a strip across the top: it collapses to icons,
     and on a phone it slides in as a drawer. */
  const app = document.querySelector(".app");
  const railToggle = $("[data-rail-toggle]");
  const drawerButton = $("[data-drawer]");

  const setRail = (collapsed) => {
    if (!app) return;
    app.dataset.rail = collapsed ? "collapsed" : "open";
    if (railToggle) {
      railToggle.setAttribute("aria-expanded", String(!collapsed));
      railToggle.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
    }
  };
  if (app) {
    // Only an explicit choice is remembered. Nothing collapses by viewport
    // width: a rail that folded itself and showed bare icons read as a broken,
    // unreadable sidebar. Under 1180px the CSS narrows the type instead, and
    // under 760px the rail is a drawer opened on purpose.
    const remembered = stored("foundry.rail");
    if (remembered) setRail(remembered === "collapsed");
  }
  if (railToggle) {
    railToggle.addEventListener("click", () => {
      const collapsed = app.dataset.rail !== "collapsed";
      setRail(collapsed);
      store("foundry.rail", collapsed ? "collapsed" : "open");
    });
  }

  /* A collapsed rail peeks open on hover or keyboard focus, so no destination
     is ever an unlabelled glyph. */
  const side = $(".side");
  if (app && side) {
    const peek = (on) => {
      if (app.dataset.rail !== "collapsed") { delete app.dataset.railPeek; return; }
      if (on) app.dataset.railPeek = "1";
      else delete app.dataset.railPeek;
    };
    side.addEventListener("mouseenter", () => peek(true));
    side.addEventListener("mouseleave", () => peek(false));
    side.addEventListener("focusin", () => peek(true));
    side.addEventListener("focusout", (e) => {
      if (!side.contains(e.relatedTarget)) peek(false);
    });
  }

  const setDrawer = (open) => {
    if (!app) return;
    if (open) app.dataset.drawer = "open";
    else delete app.dataset.drawer;
    if (drawerButton) drawerButton.setAttribute("aria-expanded", String(open));
  };
  if (drawerButton) {
    drawerButton.addEventListener("click", () => setDrawer(app.dataset.drawer !== "open"));
  }
  document.addEventListener("click", (event) => {
    if (!app || app.dataset.drawer !== "open") return;
    if (event.target.closest(".side") || event.target.closest("[data-drawer]")) return;
    setDrawer(false);
  });

  /* Nav groups fold, and remember. The group you are in stays open. */
  $$(".nav .grp").forEach((group) => {
    const summary = $("summary", group);
    if (!summary) return;
    const key = "foundry.grp." + summary.textContent.trim();
    const holdsCurrent = !!$('[aria-current="page"]', group);
    if (!holdsCurrent && stored(key) === "closed") group.open = false;
    group.addEventListener("toggle", () => store(key, group.open ? "open" : "closed"));
  });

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
      if (event.key === "Escape") setDrawer(false);
      // "[" folds the rail away, the way every console of this shape does.
      if (event.key === "[" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        const t = event.target;
        if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
        event.preventDefault();
        const app = $(".app");
        if (app) setRail(app.getAttribute("data-rail") === "collapsed" ? "open" : "collapsed");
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
      button.classList.add("is-loading");
      try {
        const job = await post("/api/jobs", { name: button.dataset.job, params });
        button.classList.remove("is-loading");
        button.classList.add("is-ok");
        watch(job);
      } catch (err) {
        button.classList.remove("is-loading");
        button.classList.add("is-error");
        toast(err.message, true);
        setTimeout(() => {
          button.classList.remove("is-error");
          button.disabled = false;
        }, 2200);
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

  /* ── 6. row bookmarks ─────────────────────────────────────────────── */
  /* A row is not a control: it does not do anything, so it is not focusable and
     it carries no ARIA state. Clicking a row just says "this is where I was",
     and the mark survives the trip to a detail page and back. Clicks on a link
     or a button inside the row are left alone — they have their own job. */
  const marked = (table, id) => id && table.dataset.select + ":" + id;
  const readMarks = () => {
    try { return JSON.parse(sessionStorage.getItem("foundry.rows") || "{}") || {}; }
    catch { return {}; }
  };
  const writeMarks = (marks) => {
    try { sessionStorage.setItem("foundry.rows", JSON.stringify(marks)); } catch { /* private mode */ }
  };
  $$("table[data-select]").forEach((table) => {
    const key = table.dataset.select;
    const rows = $$("tbody tr[data-row]", table);
    const marks = readMarks();
    const paint = (row, on) => {
      if (on) row.dataset.selected = "true"; else delete row.dataset.selected;
    };
    const remembered = marks[key];
    rows.forEach((row) => paint(row, row.dataset.row === remembered));
    rows.forEach((row) => {
      row.addEventListener("click", (event) => {
        if (event.target.closest("a, button, input, select, textarea")) return;
        const id = row.dataset.row;
        const already = row.dataset.selected === "true";
        rows.forEach((other) => paint(other, false));
        if (already) {
          delete marks[key];
        } else {
          paint(row, true);
          marks[key] = id;
        }
        writeMarks(marks);
      });
    });
  });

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
