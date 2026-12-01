"""Foundry runner v1 — the deterministic state machine around a coding agent.

Design contract (see docs/factory/pipeline.md):
- Runner owns state; agent owns code. Labels on the ticket are the source of
  truth; `evidence/runs/<run-id>/state.json` is supplementary (cold-start safe).
- Retry limits are script-counted facts, not model hopes.
- The runner pushes; the agent commits. Nothing here can merge (no merge path
  exists on any adapter; server-side rulesets are the backstop).
- Every stage writes timestamped lines to the run log; findings get dispositions.

Usage:
    python3 -m factory.runner.runner tick                 # real forge (needs gh)
    python3 -m factory.runner.runner simulate             # scripted offline run -> evidence/
    python3 -m factory.runner.runner tick --simulate      # simulate a specific scenario set
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from fnmatch import fnmatch
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from .agent import AgentAdapter, AgentResult, ClaudeAgent, StubAgent
from .forge import Finding, Forge, ForgeIntegrationError, PullRequest, Review, StubForge, Ticket
from .gates import GatePolicy, gate_file_exists, is_stall, open_blockers
from .gitops import GitError, GitOps, SimGit, branch_name

LABEL_READY = "ready-for-agent"
LABEL_WORKING = "agent-working"
LABEL_DONE = "agent-done"
LABEL_NEEDS_HELP = "agent-needs-help"
LABEL_STUCK = "agent-stuck"

TEMPLATE_SECTIONS = ("## Acceptance criteria", "## Must not break")
ALLOWED_FILES_SECTION = "## Allowed files"

#: Paths where a change needs human eyes even when the gate is green
#: (`docs/factory/governance.md` §3). Glob-matched against the branch diff so the
#: reviewer sees them called out in the PR body instead of having to diff by hand.
GUARDED_PATHS = (
    "pulse/auth.py",
    "pulse/store.py",
    "factory/runner/agent.py",
    "factory/**",
    ".github/workflows/**",
    "deploy/**",
    "LICENSE",
    "SECURITY.md",
)


def guarded_paths_touched(files: list[str]) -> list[str]:
    """The subset of `files` that lands on a guarded path (sorted, deduped)."""
    return sorted({f for f in files if any(fnmatch(f, pat) for pat in GUARDED_PATHS)})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_REDACTED = "***REDACTED***"

#: `key = value` in every shape logs actually contain: shell (`KEY=value`), YAML
#: (`key: value`), JSON (`"key": "value"`), and code (`environ["KEY"] = "value"`).
#: The key name is kept on purpose — a reader needs to know *which* secret to
#: rotate. F6 in the 2026-12-01 review: the old pattern missed every quoted form,
#: which is the shape a pasted log or tool output usually has.
_REDACT_KEY_VALUE = re.compile(
    r"""(?ix)
    ( ["']? (?: token | secret | password | passwd | passphrase
                 | api[_-]?key | access[_-]?key | client[_-]?secret ) ["']? \]?
      \s* [=:] \s* ["']? )
    [^\s"',;}\]]+
    """
)

#: Credentials embedded in a URL (`https://user:password@host/...`).
_REDACT_URL_USERINFO = re.compile(
    r"((?:[a-z][a-z0-9+.\-]*://)[^/\s:@]+:)[^@\s/]+(@)", re.IGNORECASE
)

#: Vendor-shaped tokens that are recognizable without a key name.
_REDACT_TOKEN_SHAPES = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-_\.=+/]+"),
)


def _mask_keep_prefix(match: re.Match) -> str:
    return (match.group(1) or "") + _REDACTED


def _mask_url_userinfo(match: re.Match) -> str:
    return match.group(1) + _REDACTED + match.group(2)


def redact(text: str) -> str:
    """Scrub obvious secrets before anything hits an evidence log or comment.

    Best-effort by nature — this is a log hygiene control, not a security
    boundary (the boundary is that the agent never receives the credential:
    `agent.py::build_agent_env`). Idempotent: redacting twice changes nothing.
    """
    text = _REDACT_KEY_VALUE.sub(_mask_keep_prefix, text)
    text = _REDACT_URL_USERINFO.sub(_mask_url_userinfo, text)
    text = _REDACT_TOKEN_SHAPES[0].sub(_REDACTED, text)
    text = _REDACT_TOKEN_SHAPES[1].sub(_REDACTED, text)
    text = _REDACT_TOKEN_SHAPES[2].sub(_REDACTED, text)
    text = _REDACT_TOKEN_SHAPES[3].sub(_mask_keep_prefix, text)
    return text


def triage_order(findings: list[Finding]) -> list[Finding]:
    """R8: findings that carry proposed code first, then the rest, stable.

    The published predictor is blunt but usable: a finding with inline suggested
    code is the one most likely to be both real and cheaply fixable (B1, 31k
    review pairs). Ordering is a *nudge*, never a gate — a finding without code
    still blocks the same as before, it just gets examined after the ones the
    reviewer already worked out. Stable within each group so a re-review's
    ordering stays comparable to the previous round's.
    """
    return sorted(findings, key=lambda f: 0 if getattr(f, "suggested_code", "") else 1)


def rollback_note(head_sha: str, changed: list[str], branch: str = "") -> str:
    """What this push changed and how to undo it (R16, rollback transparency).

    Pure and unit-tested so every push can carry it without the agent having to
    remember: trust compounds when a reviewer can undo a change *without*
    reading the diff first. Nothing here is merged by the factory, so the
    honest first line is that closing the PR reverts everything; the commit
    revert is for the case where a bad change already landed.
    """
    files = ", ".join(f"`{f}`" for f in changed) if changed else "(no file changes reported)"
    target = f" on `{branch}`" if branch else ""
    return (
        f"**Rollback:** close this PR unmerged to drop the whole change. "
        f"To undo just this push, `git revert --no-edit {head_sha}`{target}. "
        f"Files in this push: {files}."
    )


@dataclass
class RunnerConfig:
    owner: str
    repo: str = ""
    max_fix_rounds: int = 2
    wisdom_max_open_questions: int = 2
    checks_command: str = "python3 -m unittest discover -s tests -q"
    evidence_dir: str = "evidence/runs"
    lock_timeout_sec: int = 3600
    agent_model: str | None = None
    check_runner: Callable[[], tuple[bool, str]] | None = None  # injectable for tests
    sealed_dir: str | None = None  # sealed acceptance checks (default: evidence/sealed)


class RunLog:
    """Append-only evidence log for one run."""

    def __init__(self, run_id: str, evidence_dir: str) -> None:
        self.run_id = run_id
        self.dir = os.path.join(evidence_dir, run_id)
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, "run-log.md")
        self.state_path = os.path.join(self.dir, "state.json")
        self.state: dict = {"run_id": run_id, "started_at": _now(), "stages": {}}
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(f"# Factory run {run_id}\n\n")

    def line(self, stage: str, message: str) -> None:
        stamp = _now()
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(f"- `{stamp}` **{stage}**: {redact(message)}\n")
        self.state["stages"][stage] = stamp
        self._flush_state()

    def _flush_state(self) -> None:
        with open(self.state_path, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, indent=2, sort_keys=True)

    def record(self, key: str, value) -> None:
        self.state[key] = value
        self._flush_state()


class Runner:
    def __init__(
        self,
        config: RunnerConfig,
        forge: Forge,
        git: GitOps,
        agent: AgentAdapter,
        policy: GatePolicy | None = None,
        evidence_dir: str = "evidence/runs",
    ) -> None:
        self.config = config
        self.forge = forge
        self.git = git
        self.agent = agent
        self.policy = policy or GatePolicy(
            max_fix_rounds=config.max_fix_rounds,
            wisdom_max_open_questions=config.wisdom_max_open_questions,
            checks_command=config.checks_command,
        )
        self.evidence_dir = evidence_dir
        self.lock_path = os.path.join(evidence_dir, "runner.lock")

    # ------------------------------------------------------------------
    # lock (one run at a time; stale takeover after timeout)
    # ------------------------------------------------------------------
    def _lock_is_fresh(self) -> bool:
        """True when a runner lock exists and is younger than the timeout."""
        try:
            with open(self.lock_path, encoding="utf-8") as fh:
                lock = json.load(fh)
            return (time.time() - float(lock.get("started_epoch", 0))) < self.config.lock_timeout_sec
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            return False  # missing or corrupt lock -> not fresh

    def _acquire_lock(self, run_id: str, ticket_number: int) -> bool:
        os.makedirs(self.evidence_dir, exist_ok=True)
        if self._lock_is_fresh():
            return False  # another run holds it
        with open(self.lock_path, "w", encoding="utf-8") as fh:
            json.dump({"run_id": run_id, "ticket": ticket_number,
                       "pid": os.getpid(), "started_epoch": time.time()}, fh)
        return True

    def _release_lock(self) -> None:
        try:
            os.remove(self.lock_path)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # admission (GATE 0)
    # ------------------------------------------------------------------
    def admit(self, ticket: Ticket) -> str | None:
        """Returns a refusal reason, or None when admitted."""
        if ticket.author != self.config.owner:
            return (f"ticket #{ticket.number} was opened by @{ticket.author}, not the repo "
                    f"owner — owner-only admission (prompt-injection & cost control)")
        for section in TEMPLATE_SECTIONS:
            if section.lower() not in ticket.body.lower():
                return f"ticket #{ticket.number} is missing the required '{section}' section"
        return None

    def _observed_changes(self, base_sha: str,
                          reported: list[str]) -> tuple[list[str], list[str]]:
        """The branch diff against what the agent says it touched.

        `changed_files` in the result contract is agent output, not evidence. A
        scope gate that trusted it could be walked around by simply omitting the
        out-of-scope file from the report, so the diff is authoritative here and
        the claim is only additive. Returns `(union, unclaimed)`, where
        `unclaimed` are files the diff contains that the agent never reported —
        a disagreement worth stopping on, because a human reads the PR's
        changed-files list and has to be able to trust it.
        """
        observed = [f for f in self.git.changed_files(base_sha) if f]
        union = sorted(set(observed) | set(reported or []))
        unclaimed = sorted(set(observed) - set(reported or []))
        return union, unclaimed

    def _allowed_files(self, ticket: Ticket) -> list[str] | None:
        if ALLOWED_FILES_SECTION.lower() not in ticket.body.lower():
            return None
        idx = ticket.body.lower().index(ALLOWED_FILES_SECTION.lower())
        rest = ticket.body[idx:].split("\n", 1)
        if len(rest) < 2:
            return []
        block = rest[1].split("\n##", 1)[0]
        files = [ln.strip().lstrip("-` ") for ln in block.splitlines() if ln.strip()]
        return [f for f in files if not f.startswith("#")] or None

    # ------------------------------------------------------------------
    # checks (local verification before push)
    # ------------------------------------------------------------------
    @staticmethod
    def _finding_payload(f: Finding) -> dict:
        """One finding as the fix prompt sees it (R8: keep the reviewer's code)."""
        return {"id": f.id, "severity": f.severity, "type": f.ftype,
                "title": f.title, "body": f.body,
                "suggested_code": getattr(f, "suggested_code", "")}

    def _record_dispositions(self, log: RunLog, findings: list[Finding],
                             round_number: int) -> None:
        """R8: the disposition log rule mining reads.

        A disposition that only exists in a run-log sentence is not data — the
        weekly cycle cannot count "how often did we dispute a functional-defect
        claim and turn out right?" from prose. So each finding's disposition is
        written to `state.json` with enough context to be mined: type, severity,
        whether the reviewer supplied code, and the round it was decided in.
        Re-decided findings keep only the latest verdict (the disposition is
        about what we now believe, not the history of our beliefs).
        """
        recorded = dict(log.state.get("dispositions") or {})
        for f in findings:
            if not f.disposition:
                continue
            recorded[str(f.id)] = {
                "disposition": f.disposition,
                "type": f.ftype,
                "severity": f.severity,
                "has_suggested_code": bool(getattr(f, "suggested_code", "")),
                "round": round_number,
                "title": f.title[:120],
            }
        if recorded:
            log.record("dispositions", recorded)

    def _run_checks(self) -> tuple[bool, str]:
        if self.config.check_runner is not None:
            return self.config.check_runner()
        proc = subprocess.run(
            self.policy.checks_command, shell=True, capture_output=True, text=True, timeout=900
        )
        output = (proc.stdout + proc.stderr).strip()
        return proc.returncode == 0, output[-2000:]

    # ------------------------------------------------------------------
    # sealed acceptance checks (anti-gaming: the agent never sees these)
    # ------------------------------------------------------------------
    def _sealed_path(self, ticket: Ticket) -> str:
        base = self.config.sealed_dir or os.path.join("evidence", "sealed")
        return os.path.join(base, f"ticket-{ticket.number}.txt")

    def _run_sealed_checks(self, ticket: Ticket, log: RunLog,
                           quiet_when_absent: bool = False) -> tuple[bool, str]:
        """Run the owner's sealed acceptance checks — one shell command per line.

        Sealed-envelope pattern (factory-research R2): the checks live in
        `evidence/sealed/ticket-<N>.txt`, are never included in any prompt, and
        neither their contents nor their output are ever logged — only pass/fail
        and the line number. An agent motivated to game its own visible tests
        cannot tailor code to checks it has never seen. Fails closed: an
        unreadable sealed file blocks the run like a failed check.
        """
        path = self._sealed_path(ticket)
        if not os.path.exists(path):
            if not quiet_when_absent:
                log.line("sealed", "no sealed acceptance checks for this ticket")
            return True, "none"
        try:
            with open(path, encoding="utf-8") as fh:
                lines = [ln.strip() for ln in fh
                         if ln.strip() and not ln.strip().startswith("#")]
        except OSError as exc:
            log.line("sealed", f"sealed file unreadable: {exc!r} — failing closed")
            return False, (f"sealed acceptance file `{path}` could not be read; "
                           f"failing closed — nothing was pushed")
        if not lines:
            log.line("sealed", "sealed file present but contains no check lines")
            return True, "empty"
        for idx, cmd in enumerate(lines, 1):
            try:
                proc = subprocess.run(["bash", "-c", cmd],
                                      capture_output=True, text=True, timeout=120)
                ok = proc.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False  # cannot execute = cannot pass; contents stay sealed
            if not ok:
                log.line("sealed", f"FAILED at check {idx}/{len(lines)} "
                                   f"(contents and output remain sealed)")
                return False, (f"sealed acceptance check {idx}/{len(lines)} failed — "
                               f"nothing was pushed; contents remain sealed "
                               f"(owner: `{path}`)")
        log.line("sealed", f"{len(lines)}/{len(lines)} sealed acceptance checks "
                           f"passed (contents remain sealed)")
        return True, f"{len(lines)} passed"

    # ------------------------------------------------------------------
    # main tick
    # ------------------------------------------------------------------
    def tick(self) -> str:
        """One tick = claim + run one ticket to a terminal label. Returns outcome."""
        tickets = self.forge.list_ready_tickets()
        if not tickets:
            # also resume an interrupted run (label agent-working, lock gone)
            resumed = self._try_resume()
            return resumed or "idle"
        ticket = tickets[0]

        refusal = self.admit(ticket)
        run_id = f"run-issue-{ticket.number}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
        log = RunLog(run_id, self.evidence_dir)
        log.record("ticket", ticket.number)

        if refusal:
            log.line("admission", f"REFUSED: {refusal}")
            self._finish(ticket, log, LABEL_NEEDS_HELP, refusal)
            return LABEL_NEEDS_HELP

        if not self._acquire_lock(run_id, ticket.number):
            log.line("claim", "lock held by another run — skipping (concurrency guard)")
            return "locked"

        try:
            return self._execute(ticket, log, run_id)
        except ForgeIntegrationError as exc:
            log.line("integration", f"staged-build boundary reached: {exc}")
            self._finish(ticket, log, LABEL_NEEDS_HELP, str(exc))
            return LABEL_NEEDS_HELP
        except Exception as exc:  # unexpected -> stuck, never silent
            import traceback
            tb = traceback.format_exc(limit=6)
            log.line("error", f"unexpected runner error: {exc!r}\n```\n{tb}\n```")
            self._finish(ticket, log, LABEL_STUCK,
                         f"runner error (see run log): {exc!r}")
            return LABEL_STUCK
        finally:
            self._release_lock()

    def _execute(self, ticket: Ticket, log: RunLog, run_id: str) -> str:
        # claim (idempotent)
        if LABEL_WORKING not in ticket.labels:
            self.forge.set_labels(ticket.number, add=[LABEL_WORKING], remove=[LABEL_READY])
        self.forge.comment(
            ticket.number,
            f"🏭 **Foundry claimed this ticket** (run `{run_id}`). "
            f"Rounds: 0/{self.policy.max_fix_rounds}. The runner pushes; the agent commits; "
            f"nothing here merges.",
        )
        log.line("claim", f"run {run_id} claimed ticket #{ticket.number}")
        base_sha = self.git.head("main")
        log.record("base_sha", base_sha)

        # GATE 1 — wisdom investigation
        wisdom = self.agent.wisdom(ticket.body, ticket.number)
        self._log_telemetry(log, wisdom, "wisdom")
        log.line("investigate", f"open questions: {len(wisdom.open_questions)}")
        if len(wisdom.open_questions) >= self.policy.wisdom_max_open_questions:
            questions = "\n".join(f"- {q}" for q in wisdom.open_questions)
            reason = (f"Wisdom investigation found {len(wisdom.open_questions)} open design "
                      f"questions that decide the approach. Nothing was built. Answer them on "
                      f"the ticket, then re-apply `{LABEL_READY}`:\n{questions}")
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP

        # GATE 2 — build in an isolated branch (scope-checked)
        br = branch_name(ticket.number, ticket.title)
        self.git.create_branch(br, "main")
        checkout = getattr(self.git, "checkout", None)
        if checkout:
            checkout(br)
        result = self.agent.implement(ticket.body, ticket.number,
                                      context=f"branch {br}; base {base_sha}")
        self._log_telemetry(log, result, "build")
        if not result.committed:
            reason = f"agent did not commit changes ({result.notes or 'no notes'})"
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP
        # The scope gate reads the BRANCH, not the agent's report (F1: a
        # self-reported file list is how an out-of-scope edit hides).
        try:
            changed, unclaimed = self._observed_changes(base_sha, result.changed_files)
        except (GitError, OSError) as exc:
            reason = (f"could not verify the changed-file set against base {base_sha} "
                      f"({exc}); the scope gate cannot run, so nothing was pushed.")
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP
        allowed = self._allowed_files(ticket)
        if allowed is not None:
            outside = [f for f in changed if not any(fnmatch(f, pat) for pat in allowed)]
            if outside:
                reason = (f"scope violation: the branch touched {outside} but the ticket "
                          f"allows only {allowed}. Run stopped; nothing was pushed.")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
        if unclaimed:
            reason = (f"change report does not match the branch: {unclaimed} changed but "
                      f"the agent did not list them in `changed_files` (branch diff: "
                      f"{changed}). An understated report is not reviewable evidence; "
                      f"nothing was pushed.")
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP
        # GATE 2 verification — materialize/verify the agent's commit claim.
        # SimGit records the stub agent's commit (it has no git access);
        # RealGit does not — there the agent already committed in the
        # worktree, and the head check catches a lying or failed claim.
        record = getattr(self.git, "record_agent_commit", None)
        if record is not None:
            record(br, changed, f"agent: implement #{ticket.number}")
        build_head = self.git.head(br)
        if build_head == base_sha:
            reason = (f"agent reported committed=True but the branch head did not move "
                      f"from base ({base_sha}) — treating the build as uncommitted; "
                      f"nothing was pushed")
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP
        log.line("build", f"branch {br}; head {build_head}; changed files: {changed}")
        log.record("branch", br)
        log.record("changed_files", changed)
        log.record("head_sha", build_head)

        # local checks before anything is pushed
        ok, output = self._run_checks()
        if not ok:
            reason = f"local checks failed before push:\n```\n{output[-800:]}\n```"
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP
        log.line("checks", "local checks green")

        # GATE 3c — sealed acceptance checks (owner-private; contents never logged)
        sealed_ok, sealed_reason = self._run_sealed_checks(ticket, log)
        if not sealed_ok:
            self._finish(ticket, log, LABEL_NEEDS_HELP, sealed_reason)
            return LABEL_NEEDS_HELP

        # main-moved guard
        current_main = self.git.head("main")
        if current_main != base_sha:
            reason = (f"main moved during the run ({base_sha} -> {current_main}); "
                      f"aborting to avoid a stale-base PR")
            self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
            return LABEL_NEEDS_HELP

        # push (runner-only) + PR
        head_sha = self.git.push(br)
        guarded = guarded_paths_touched(changed)
        if guarded:
            log.line("guarded", f"human review required for {guarded}")
        pr = self._open_pr(ticket, br, head_sha, changed, guarded)
        log.line("pr", f"PR #{pr.number} opened at {head_sha}")
        log.record("pr", pr.number)
        log.record("head_sha", head_sha)

        return self._review_rounds(ticket, log, pr, changed)

    def _open_pr(self, ticket: Ticket, br: str, head_sha: str, changed: list[str],
                 guarded: list[str] | None = None) -> PullRequest:
        criteria = [ln.strip() for ln in ticket.body.splitlines()
                    if ln.strip().startswith(("- [", "* [", "[ ]", "[x]"))]
        checklist = "\n".join(criteria) if criteria else "- (ticket lists no checkboxes; verify each acceptance criterion manually)"
        title = f"{ticket.title} (#{ticket.number})"
        guarded = list(guarded or [])
        guard_block = ""
        if guarded:
            guard_block = (
                "\n## Guarded paths touched — human review required\n"
                + "\n".join(f"- `{f}`" for f in guarded)
                + "\n\nThese are the trust root (`docs/factory/governance.md` §3)."
                  " A green gate is not a substitute for reading them.\n\n"
            )
        body = (
            f"Closes #{ticket.number}\n\n"
            f"**Ticket:** #{ticket.number} — {ticket.title}\n\n"
            f"## Acceptance criteria\n{checklist}\n\n"
            f"## Changed files\n" + "\n".join(f"- `{f}`" for f in changed) + "\n\n"
            + guard_block +
            f"## Rollback\n{rollback_note(head_sha, changed, br)}\n\n"
            f"## Factory evidence\n"
            f"- Run log: `evidence/runs/` (this run)\n"
            f"- Head commit: `{head_sha}`\n\n"
            f"_Opened unattended by the Foundry runner. A human reviews and merges._\n\n"
            f"Co-Authored-By: Foundry Agent <agent@foundry.local>"
        )
        return self.forge.create_pr(br, title, body, head_sha)

    def _review_rounds(self, ticket: Ticket, log: RunLog, pr: PullRequest,
                       changed: list[str]) -> str:
        findings: list[Finding] = []
        seen_lows: list[Finding] = []  # accumulate across re-reviews for the summary
        seen_ids: set[int] = set()     # every distinct finding id seen, across rounds
        resolved_ids: set[int] = set() # findings cleared by fixed/disputed dispositions
        rounds = 0
        head_sha = pr.head_sha

        while True:
            ci = self.forge.ci_status(pr.number)
            log.line("ci", f"status={ci}")
            if ci == "pending":
                reason = f"CI still pending on {head_sha}; run will be re-ticked (stuck-job safety net)"
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            if ci == "red":
                reason = (f"CI is RED on {head_sha}. Use factory/playbooks/ci-failure.md: "
                          f"post `/checks \"<failed job URL>\"` on the PR, verify the diagnosis "
                          f"against source logs before changing code. Runner will not weaken checks.")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP

            review = self.forge.review_for(pr.number, head_sha)
            if review is None or review.status == "pending":
                reason = (f"no completed review for head {head_sha} (any bot: Qodo, Codex, "
                          f"CodeRabbit); state recorded, not guessed")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            if review.status == "skipped":
                detail = f" ({review.notes[:200]})" if review.notes else ""
                reason = (f"The reviewer SKIPPED this PR{detail} — a skipped review "
                          f"cannot pass the gate or be auto-approved; a human decides")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            if review.status in ("timeout", "failed"):
                detail = f" — {review.notes[:300]}" if review.notes else ""
                reason = (f"Review {review.status} on {head_sha}{detail}; "
                          f"recorded, not retried silently")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP

            findings = review.findings
            for f in findings:
                seen_ids.add(f.id)
                if f.disposition in ("fixed", "disputed"):
                    resolved_ids.add(f.id)
            known_low_ids = {f.id for f in seen_lows}
            for f in findings:
                if f.severity == "Low" and f.id not in known_low_ids:
                    seen_lows.append(f)
            blockers = open_blockers(findings, self.policy)
            log.line("review", f"status={review.status}; findings={len(findings)}; "
                               f"open High/Medium blockers={len(blockers)}")
            if not blockers:
                low = seen_lows
                summary = (
                    f"✅ **Done by the gate.** Findings resolved: "
                    f"{len(resolved_ids)}/{len(seen_ids)}; fix rounds used: "
                    f"{rounds}/{self.policy.max_fix_rounds}. "
                    f"Low findings flagged for human attention: "
                    + (", ".join(f"#{f.id} {f.title}" for f in low) if low else "none")
                    + f". Head: {head_sha}. **A human merges.**"
                )
                self._finish(ticket, log, LABEL_DONE, summary)
                return LABEL_DONE

            # GATE 5 — fix round (capped, stall-detected)
            if rounds >= self.policy.max_fix_rounds:
                remaining = ", ".join(f"#{f.id} {f.severity} {f.title}" for f in blockers)
                reason = (f"fix-round cap reached ({self.policy.max_fix_rounds}); unresolved "
                          f"High/Medium findings remain: {remaining}. Stopping for a human.")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP

            rounds += 1
            fix = self.agent.fix_round(
                ticket.body, ticket.number,
                findings=[self._finding_payload(f) for f in triage_order(blockers)],
            )
            self._log_telemetry(log, fix, f"fix_round_{rounds}")
            for fid, disposition in fix.dispositions.items():
                for f in findings:
                    if str(f.id) == fid:
                        f.disposition = disposition
                        if disposition in ("fixed", "disputed"):
                            resolved_ids.add(f.id)
            self._record_dispositions(log, findings, rounds)
            if is_stall(fix.changed_files):
                reason = (f"fix round {rounds} produced no diff — loop stalled. Escalating "
                          f"instead of burning rounds.")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            if not fix.committed:
                reason = (f"fix round {rounds} reports changed files but no commit — "
                          f"uncommitted work is not evidence. Stopping for a human.")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            # Same rule as the build gate: the diff is what a reviewer will
            # eventually see. A fix round reports only its own delta, so the
            # union is used for an honest log; an unreadable diff degrades to
            # the report here rather than blocking a run that already pushed.
            prev_head = head_sha
            try:
                changed, _ = self._observed_changes(prev_head, fix.changed_files)
            except (GitError, OSError):
                changed = list(fix.changed_files)
            record = getattr(self.git, "record_agent_commit", None)
            if record is not None:
                record(pr.branch, changed,
                       f"agent: fix round {rounds} for #{ticket.number}")
            fix_head = self.git.head(pr.branch)
            if fix_head == prev_head:
                reason = (f"fix round {rounds} reported a commit but the branch head did "
                          f"not move from {prev_head}; nothing was pushed")
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            log.line(f"fix_round_{rounds}", f"changed: {changed}; head {prev_head} -> "
                                            f"{fix_head}; dispositions applied: {fix.dispositions}")

            ok, output = self._run_checks()
            if not ok:
                reason = f"fix round {rounds}: local checks failed:\n```\n{output[-800:]}\n```"
                self._finish(ticket, log, LABEL_NEEDS_HELP, reason)
                return LABEL_NEEDS_HELP
            sealed_ok, sealed_reason = self._run_sealed_checks(
                ticket, log, quiet_when_absent=True)
            if not sealed_ok:
                self._finish(ticket, log, LABEL_NEEDS_HELP,
                             f"fix round {rounds}: {sealed_reason}")
                return LABEL_NEEDS_HELP
            head_sha = self.git.push(pr.branch)
            pr.head_sha = head_sha
            self.forge.comment(
                ticket.number,
                f"🏭 **Foundry fix round {rounds}/{self.policy.max_fix_rounds}** checked at "
                f"`{head_sha}`. Rounds and dispositions are recorded per commit in the run log.\n\n"
                + rollback_note(head_sha, changed, pr.branch),
            )
            log.record("head_sha", head_sha)

    # ------------------------------------------------------------------
    # sweep (stuck-job safety net — factory-stuck.yml calls this)
    # ------------------------------------------------------------------
    def sweep(self, stale_after_sec: int = 7200, now: float | None = None) -> list[int]:
        """Mark stale `agent-working` tickets as `agent-stuck`.

        A ticket is swept only when NO live runner lock exists (a fresh lock
        means a run may legitimately be in flight) and the ticket's last forge
        activity is older than `stale_after_sec`. Sweeping never touches the
        branch or the PR — labelling and commenting only, like every runner act.
        """
        now = now if now is not None else time.time()
        if self._lock_is_fresh():
            return []  # a run is in flight; never sweep under it
        swept: list[int] = []
        for ticket in self.forge.list_tickets_with_label(LABEL_WORKING):
            age = now - (ticket.updated_epoch or 0.0)
            if age < stale_after_sec:
                continue
            self.forge.set_labels(ticket.number, add=[LABEL_STUCK], remove=[LABEL_WORKING])
            message = (
                f"No live runner lock and no forge activity for {int(age // 60)} min — "
                f"marked `{LABEL_STUCK}`. Inspect `evidence/runs/` for the last run, answer "
                f"any open questions, then re-apply `{LABEL_READY}` to retry or finish by hand."
            )
            self.forge.comment(ticket.number, f"🏭 **Foundry sweep**\n\n{message}")
            swept.append(ticket.number)
        return swept

    # ------------------------------------------------------------------
    # telemetry (cost/model observability — frontier gap #5)
    # ------------------------------------------------------------------
    def _log_telemetry(self, log: RunLog, result: AgentResult, stage: str = "") -> None:
        usage = getattr(result, "usage", None)
        if usage:
            clean = redact(json.dumps(usage, sort_keys=True, default=str))
            log.line("telemetry", clean)
            log.record("telemetry", usage)
        self._record_provenance(log, stage, result)

    def _record_provenance(self, log: RunLog, stage: str, result: AgentResult) -> None:
        """R10-lite: bind the evidence to the exact agent build and prompt text.

        `state.json` is what a later KPI pass or a lessons mining pass reads, so
        "which prompt produced this outcome?" has to be answerable from the
        artifact alone — not by reconstructing the ticket at that time. A stage
        with no digest records nothing rather than an empty string, so a missing
        value is visibly missing.
        """
        version = str(getattr(result, "agent_version", "") or "unknown")
        model = str((getattr(result, "usage", None) or {}).get("model") or "")
        agent = dict(log.state.get("agent") or {})
        agent["version"] = version
        if model:
            agent["model"] = model
        log.record("agent", agent)
        sha = str(getattr(result, "prompt_sha", "") or "")
        if sha:
            prompts = dict(log.state.get("prompts") or {})
            prompts[stage or "unknown"] = sha
            log.record("prompts", prompts)
        # Also a log line, not just state: in Actions the workspace is ephemeral
        # and the run-log mirror on the ticket is the durable copy (§4b). A
        # provenance record that evaporates with the job cannot attribute anything.
        log.line("provenance", f"{stage or 'unknown'}: agent={version} "
                               f"prompt_sha={sha or 'not-reported'}")

    # ------------------------------------------------------------------
    # resume (cold-start safety)
    # ------------------------------------------------------------------
    def _try_resume(self) -> str | None:
        """If a ticket sits in agent-working with no lock, report it for resume."""
        for number, ticket in sorted(
            (getattr(self.forge, "tickets", {}) or {}).items()
        ):
            if LABEL_WORKING in ticket.labels:
                log = RunLog(f"resume-issue-{number}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}",
                             self.evidence_dir)
                message = (f"ticket #{number} was agent-working with no live lock — an earlier "
                           f"run died mid-flight. The state machine is cold-start safe: re-apply "
                           f"'{LABEL_READY}' to resume from labels, or a human finishes the run. "
                           f"Run state (if any): {log.state_path}")
                log.line("resume", message)
                try:
                    self.forge.comment(number, f"🏭 **Foundry resume notice**\n\n{message}")
                except Exception:
                    pass  # forge may not know this ticket; the log always survives
                return "resume-needed"
        return None

    # ------------------------------------------------------------------
    def _finish(self, ticket: Ticket, log: RunLog, label: str, summary: str) -> None:
        self.forge.set_labels(ticket.number, add=[label], remove=[LABEL_WORKING, LABEL_READY])
        log.line("finish", f"{label}: {summary}")
        # Mirror the full run log onto the ticket: when the runner executes in an
        # ephemeral CI workspace (Actions), evidence/runs/ vanishes with the job —
        # the forge comment is the durable copy. Best-effort; local logs always win.
        try:
            with open(log.path, encoding="utf-8") as fh:
                mirror = fh.read()
            self.forge.comment(ticket.number,
                               f"📜 **Run log mirror** (`{log.run_id}`)\n\n{mirror}")
        except OSError:
            pass
        self.forge.comment(ticket.number, f"🏭 **Foundry run finished: `{label}`**\n\n{summary}")
        log.record("outcome", label)


# --------------------------------------------------------------------------
# simulate — scripted offline runs producing real evidence artifacts
# --------------------------------------------------------------------------
class _ReviewHookForge(StubForge):
    """StubForge that scripts the review queue once the PR head SHA exists."""

    def __init__(self) -> None:
        super().__init__()
        # Fix rounds advance the head; model the reviewer re-reviewing the current head.
        self.rekey_reviews = True

    def create_pr(self, branch, title, body, head_sha):
        pr = super().create_pr(branch, title, body, head_sha)
        self.script_reviews(branch, [
            Review(sha=head_sha, status="completed", findings=[
                Finding(id=1, severity="Medium", ftype="Bug",
                        title="digest ignores empty-input note",
                        body="repro: build_digest([], d) crashes downstream"),
                Finding(id=2, severity="Low", ftype="Rule violation",
                        title="footer wording could be singular-safe", body="nit"),
            ]),
            Review(sha=head_sha, status="completed", findings=[]),
        ])
        return pr


def preflight(repo: str = "", environ: dict[str, str] | None = None,
              which=shutil.which) -> list[str]:
    """Live-run readiness: what would stop a tick, checked before it claims work.

    Every entry is a human-readable problem; an empty list means ready. Run this
    before `tick` on a real repo so a misconfigured workflow fails in seconds
    instead of spending an hour and labelling a ticket `agent-stuck` — which
    looks like a factory problem when it is an environment problem (F2).
    """
    env = os.environ if environ is None else environ
    problems: list[str] = []
    if which("git") is None:
        problems.append("git not found on PATH")
    if which("gh") is None:
        problems.append("gh CLI not found on PATH (the forge adapter shells out to it)")
    if not (env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")):
        problems.append("neither GH_TOKEN nor GITHUB_TOKEN is set — `gh` would be unauthenticated")
    if not repo:
        problems.append("no --repo / FOUNDRY_REPO given — tick would fall back to the "
                        "in-memory stub forge and its labels/comments would vanish")
    if which("claude") is None:
        problems.append("agent CLI `claude` not found on PATH — install it or wire another adapter")
    return problems


def agent_model(environ: dict[str, str] | None = None) -> str | None:
    """Model id for the coding agent, pinned by env; unset -> the CLI's default.

    Kept in one place so the pin is visible and testable rather than a literal
    buried in `main()`. An empty string counts as unset: a workflow that
    interpolates a missing variable into `--model ""` should not reach here.
    """
    env = os.environ if environ is None else environ
    return env.get("FOUNDRY_AGENT_MODEL") or None


def build_simulations(evidence_dir: str) -> list[str]:
    """Run three scripted scenarios; return their outcome summaries."""
    outcomes = []

    # --- scenario 1: happy path with one fix round -------------------------
    forge = _ReviewHookForge()
    forge.seed_ticket(
        7, "owner", "Digest: blockers-first ordering",
        "## What/Why\nTeam leads need blockers on top.\n\n"
        "## Acceptance criteria\n- [ ] Blockers sort first\n- [ ] Empty input returns a note\n\n"
        "## Must not break\n- Existing digest format\n\n"
        "## Allowed files\n- pulse/digest.py\n- tests/test_digest.py\n",
        labels=[LABEL_READY],
    )
    agent = StubAgent(scripts={7: {"open_questions": [],
                                   "usage": {"model": "simulated",
                                             "input_tokens": 1200,
                                             "output_tokens": 340,
                                             "duration_sec": 42.0,
                                             "cost_usd": 0.018}}})
    runner = Runner(
        RunnerConfig(owner="owner", evidence_dir=evidence_dir),
        forge, SimGit(), agent,
        policy=GatePolicy(max_fix_rounds=2),
        evidence_dir=evidence_dir,
    )
    runner.config.check_runner = lambda: (True, "simulated checks green")
    outcome = runner.tick()
    outcomes.append(f"scenario-1 happy-path+1-fix-round -> {outcome}")

    # --- scenario 2: nonconforming ticket is refused ------------------------
    forge2 = StubForge()
    forge2.seed_ticket(8, "owner", "Vague ticket", "## What/Why\nDo stuff.\n",
                       labels=[LABEL_READY])
    runner2 = Runner(RunnerConfig(owner="owner", evidence_dir=evidence_dir), forge2, SimGit(),
                     StubAgent(), evidence_dir=evidence_dir)
    outcome2 = runner2.tick()
    outcomes.append(f"scenario-2 refusal (missing template sections) -> {outcome2}")

    # --- scenario 3: wisdom stop with open questions ------------------------
    forge3 = StubForge()
    forge3.seed_ticket(
        9, "owner", "Rework digest delivery",
        "## What/Why\nMaybe email? maybe Slack?\n\n"
        "## Acceptance criteria\n- [ ] TBD\n\n## Must not break\n- current digests\n",
        labels=[LABEL_READY],
    )
    agent3 = StubAgent(scripts={9: {"open_questions": [
        "Which delivery channel: email, Slack, or both?",
        "Who is the recipient list owner?",
    ]}})
    runner3 = Runner(RunnerConfig(owner="owner", evidence_dir=evidence_dir), forge3, SimGit(),
                     agent3, evidence_dir=evidence_dir)
    runner3.config.check_runner = lambda: (True, "simulated checks green")
    outcome3 = runner3.tick()
    outcomes.append(f"scenario-3 wisdom-stop (2 open questions) -> {outcome3}")

    return outcomes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="foundry-runner", description=__doc__)
    parser.add_argument("command",
                        choices=["tick", "simulate", "sweep", "status", "preflight"])
    parser.add_argument("--owner", default=os.environ.get("FOUNDRY_OWNER", "owner"))
    parser.add_argument("--repo", default=os.environ.get("FOUNDRY_REPO", ""))
    parser.add_argument("--evidence-dir", default="evidence/runs")
    parser.add_argument("--max-rounds", type=int, default=2)
    parser.add_argument("--stale-hours", type=float, default=2.0,
                        help="sweep: age (hours) after which an agent-working ticket is stale")
    args = parser.parse_args(argv)

    if args.command == "preflight":
        problems = preflight(args.repo)
        for problem in problems:
            print(f"MISS {problem}")
        print("preflight: ready" if not problems else
              f"preflight: {len(problems)} problem(s) — fix before running tick")
        return 1 if problems else 0

    if args.command == "simulate":
        outcomes = build_simulations(args.evidence_dir)
        print("Simulation outcomes:")
        for o in outcomes:
            print(" -", o)
        return 0

    if args.command == "status":
        print(json.dumps({"gate_file_present": gate_file_exists(".")}, indent=2))
        return 0

    if args.command == "sweep":
        from .forge import GhForge
        forge = GhForge(args.repo) if args.repo else _LocalForge()
        runner = Runner(RunnerConfig(owner=args.owner, repo=args.repo,
                                     evidence_dir=args.evidence_dir),
                        forge, SimGit(), StubAgent(), evidence_dir=args.evidence_dir)
        swept = runner.sweep(stale_after_sec=int(args.stale_hours * 3600))
        print(f"sweep: marked {len(swept)} ticket(s) agent-stuck"
              + (f": {swept}" if swept else ""))
        return 0

    # tick: real forge
    from .forge import GhForge
    from .gitops import RealGit
    if not args.repo:
        print("WARNING: no --repo/FOUNDRY_REPO — labels and comments go to the "
              "in-memory stub forge while RealGit still pushes. Run `preflight`.",
              file=sys.stderr)
    forge = GhForge(args.repo) if args.repo else _LocalForge()
    git = RealGit(".")
    agent = ClaudeAgent(workdir=".", model=agent_model())
    runner = Runner(RunnerConfig(owner=args.owner, repo=args.repo,
                                 max_fix_rounds=args.max_rounds,
                                 evidence_dir=args.evidence_dir),
                    forge, git, agent, evidence_dir=args.evidence_dir)
    outcome = runner.tick()
    print(f"tick outcome: {outcome}")
    return 0


class _LocalForge(StubForge):
    """Fallback when no --repo is given: run against a local stub (demo mode)."""


if __name__ == "__main__":
    sys.exit(main())
