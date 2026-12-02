/* Foundry machine room — the entire client.
 *
 * There is no framework here on purpose. The server renders every screen; this
 * file adds exactly four behaviours, each of which degrades to a plain page if
 * the script never runs:
 *
 *   1. a clock, because a control room has one;
 *   2. buttons that start a *named job* and show its output as it runs;
 *   3. the policy editor's two-step stage → diff → apply;
 *   4. pasted-diff review.
 *
 * Every write goes through POST helpers that set the same-origin guard header.
 */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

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

  /* ── 1. clock ─────────────────────────────────────────────────────── */
  const clock = $("#clock");
  if (clock) {
    const tick = () => {
      const now = new Date();
      clock.textContent = [now.getHours(), now.getMinutes(), now.getSeconds()]
        .map((n) => String(n).padStart(2, "0")).join(":");
    };
    tick();
    setInterval(tick, 1000);
  }

  /* ── 2. jobs ──────────────────────────────────────────────────────── */
  const drawer = () => {
    let el = $("#job-drawer");
    if (!el) {
      el = document.createElement("section");
      el.id = "job-drawer";
      el.className = "panel";
      el.style.marginTop = "14px";
      el.innerHTML =
        '<header><b>Job</b><span class="spacer"></span>' +
        '<span class="meta" data-role="state">queued</span></header>' +
        '<div class="body" style="padding:0"><pre data-role="log" style="max-height:340px">starting…</pre></div>';
      const main = $("main");
      if (main) main.prepend(el);
    }
    return el;
  };

  const watch = (job) => {
    const el = drawer();
    const state = $('[data-role="state"]', el);
    const log = $('[data-role="log"]', el);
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
        link.textContent = "open full log →";
        link.style.marginLeft = "12px";
        state.appendChild(link);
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

  /* ── 3. policy: validate → stage → apply ──────────────────────────── */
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
          `<button class="btn primary" id="policy-apply" data-token="${staged.token}">Apply (writes a backup first)</button>` +
          '<span class="muted" style="font-size:11px">' +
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

  /* ── 4. review a pasted diff ──────────────────────────────────────── */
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
