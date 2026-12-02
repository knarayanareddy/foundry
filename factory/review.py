"""First-party review pass — diff + policy + scan, with dispositions.

The repo reads review verdicts from third-party bots (`reviews.py`). That is
convenient, and it means the last piece of judgement in the loop belongs to
something the owner does not control: on this repository CodeRabbit posts a
*skip notice*, Qodo publishes nothing on small PRs, and a "skipped" review is
not a pass. The gate then either waits forever or trusts a bot that said
nothing.

This module is the pass the owner can run: deterministic rules over a diff,
each finding carrying severity, location, evidence and a disposition, and a
verdict (`approve` / `flag-human` / `changes-requested`). No model, no network,
no clock — the same diff always yields the same report, so it can gate CI and be
argued with.

Two things it deliberately does not do:

- **It never approves silence.** An empty diff, an unreadable diff or a review
  with nothing to look at reports `nothing-to-review`, not `approve`.
- **It never hides a finding.** A finding outside the blocker severities is
  reported and flagged for a human; it is not filtered out of the report.

Usage:
    python3 -m factory.review --base origin/main     # review the branch
    python3 -m factory.review --diff path/to.diff    # review a saved diff
    python3 -m factory.review --base main --json     # machine-readable
    python3 -m factory.review --base main --record evidence/reviews/x.json
    python3 -m factory.review --base main --ledger evidence/runs/<run-id>

Exit codes: 0 no blocking finding (approve or flag-human), 1 changes requested
(a finding in a blocker severity is open), 2 the review could not run.
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

from .runner.gates import FIX_SEVERITIES, GatePolicy
from .runner.scan import added_lines_with_file, scan_diff

#: Paths whose modification deserves a human's eyes regardless of size. Kept as
#: globs so a caller can extend them without editing the rules.
PROTECTED_PATHS = (".github/*", "deploy/*", "governance/*", "CODEOWNERS",
                   "SECURITY.md", ".gitignore")

#: Files that are source (test changes are expected to accompany them).
SOURCE_ROOTS = ("pulse/", "factory/", "scripts/")
TEST_MARKERS = ("tests/", "test/", "_test.py", "test_", "conftest.py")

#: Dependency manifests: a supply-chain change is never a "nit".
DEPENDENCY_FILES = ("requirements.txt", "requirements-dev.txt", "pyproject.toml",
                    "setup.py", "setup.cfg", "package.json", "package-lock.json",
                    "poetry.lock", "uv.lock", "Pipfile", "Pipfile.lock")

#: Added lines that are unambiguous debug leftovers.
#:
#: `print(` is deliberately NOT here: half of this repository is CLI entry
#: points, and a rule that flags every `print` produces a report nobody reads.
#: A review pass that cries wolf is worse than no review pass, because it
#: teaches the reviewer to skip the report.
_DEBUG = re.compile(r"(?<![\w.])(breakpoint\(\)|pdb\.set_trace|console\.log|debugger;)")
#: Markers that need a reference to be reviewable ("TODO(#123): …" is fine).
_TODO = re.compile(r"\b(TODO|FIXME|XXX)\b(?!\(?#?\d)")
_TODO_REF = re.compile(r"\b(TODO|FIXME|XXX)\(#\d+\)")
#: Broad exception handling swallows the failure the run is supposed to report.
_BROAD_EXCEPT = re.compile(r"^\s*except(\s+Exception)?\s*(as\s+\w+)?\s*:")
_BINARY = re.compile(r"^Binary files .* differ$", re.MULTILINE)

#: A diff larger than this cannot be reviewed by a human in one sitting; the
#: report says so instead of pretending "no findings" means "fine".
MAX_ADDED_LINES = 800
MAX_FILES = 40


#: Severity order, worst first — used by `--fail-on`.
SEVERITY_ORDER = ("High", "Medium", "Low")


class ReviewError(ValueError):
    """The review could not run (no diff, bad ref, unreadable file)."""


def apply_threshold(report: ReviewReport, fail_on: str | None) -> ReviewReport:
    """Re-decide which findings block, for a caller with a different appetite.

    The default threshold is the gate policy (High + Medium block, Low is
    flagged). CI uses `high`, because a secret shape must stop a merge and a diff
    that is merely large must not — a gate that fires on everything is a gate
    people learn to route around.
    """
    if fail_on is None:
        return report
    if fail_on == "none":
        blocking = set()
    elif fail_on == "low":
        blocking = set(SEVERITY_ORDER)
    elif fail_on == "medium":
        blocking = {"High", "Medium"}
    elif fail_on == "high":
        blocking = {"High"}
    else:  # pragma: no cover - argparse restricts the choices
        raise ReviewError(f"unknown fail-on threshold {fail_on!r}")
    for finding in report.findings:
        finding.disposition = "open" if finding.severity in blocking else "flag"
    if report.verdict != "nothing-to-review":
        report.verdict = ("changes-requested" if report.blocking
                          else "flag-human" if report.flagged else "approve")
    return report


@dataclass
class ReviewFinding:
    rule: str
    severity: str                 # High | Medium | Low
    title: str
    detail: str
    path: str = ""
    line: int | None = None
    disposition: str = "open"     # open | flag

    def as_dict(self) -> dict:
        return {"rule": self.rule, "severity": self.severity, "title": self.title,
                "detail": self.detail, "path": self.path, "line": self.line,
                "disposition": self.disposition}


@dataclass
class ReviewReport:
    verdict: str                                    # approve | flag-human | changes-requested | nothing-to-review
    findings: list[ReviewFinding] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    added_lines: int = 0
    scanned_secrets: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def blocking(self) -> list[ReviewFinding]:
        return [f for f in self.findings if f.disposition == "open"]

    @property
    def flagged(self) -> list[ReviewFinding]:
        return [f for f in self.findings if f.disposition == "flag"]

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "added_lines": self.added_lines,
            "changed_files": sorted(self.changed_files),
            "scanned_secrets": self.scanned_secrets,
            "findings": [f.as_dict() for f in self.findings],
            "blocking": len(self.blocking),
            "flagged": len(self.flagged),
            "notes": list(self.notes),
        }


def changed_files(diff_text: str) -> list[str]:
    """Paths touched by the diff, from its `+++` headers (delete-aware)."""
    out: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith("+++ ") or line.startswith("--- "):
            path = line[4:].strip()
            if path in ("/dev/null", ""):
                continue
            out.append(re.sub(r"^[ab]/", "", path))
        elif line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                out.append(re.sub(r"^[ab]/", "", parts[3]))
    return sorted(set(out))


def _is_test(path: str) -> bool:
    return any(marker in path for marker in TEST_MARKERS)


def _matches(path: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(path, glob) for glob in globs)


def review_diff(diff_text: str, policy: GatePolicy | None = None,
                scan_allowlist: str | None = "factory/scan-allowlist.json",
                protected: tuple[str, ...] = PROTECTED_PATHS) -> ReviewReport:
    """Apply every rule to one diff. Pure: same input, same report."""
    policy = policy or GatePolicy()
    files = changed_files(diff_text)
    added = added_lines_with_file(diff_text)
    report = ReviewReport(verdict="approve", changed_files=files, added_lines=len(added))

    binary = bool(_BINARY.search(diff_text))
    if not diff_text.strip() or (not added and not binary):
        report.verdict = "nothing-to-review"
        report.notes.append("no added lines: an empty review is not an approval")
        return report
    if not added:
        # a binary-only change: nothing to scan line by line, but not nothing
        report.notes.append("no added text lines; a binary change still needs a human")

    def add(finding: ReviewFinding) -> None:
        # Disposition follows the policy, never the author's convenience.
        finding.disposition = "open" if finding.severity in policy.fix_severities else "flag"
        report.findings.append(finding)

    # 1) secrets — the scanner's own tiers, not a second implementation
    scan = scan_diff(diff_text, allowlist_path=scan_allowlist)
    report.scanned_secrets = len(scan.findings)
    for hit in scan.high:
        add(ReviewFinding("secret-shape", "High", f"{hit.rule} in the diff",
                          f"masked as {hit.masked}; a shape match is not arguable",
                          hit.path, None))
    for hit in scan.medium[:3]:
        add(ReviewFinding("high-entropy", "Low", "high-entropy added line",
                          f"{hit.rule} at {hit.where}; review it, do not assume it is a key",
                          hit.path, None))
    if len(scan.medium) > 3:
        add(ReviewFinding("high-entropy", "Low",
                          f"{len(scan.medium) - 3} more high-entropy line(s) not listed",
                          "the secret scanner already covers shapes; entropy is a hint, and a "
                          "wall of hints is not a review"))

    # 2) governance paths
    for path in files:
        if _matches(path, protected):
            add(ReviewFinding("protected-path", "Medium", f"protected path changed: {path}",
                              "governance, deploy and security files deserve a human's eyes",
                              path))

    # 3) tests travel with source
    sources = [p for p in files if p.startswith(SOURCE_ROOTS) and not _is_test(p)
               and p.endswith(".py")]
    tests = [p for p in files if _is_test(p)]
    if sources and not tests:
        add(ReviewFinding("no-test-change", "Medium",
                          "source changed with no accompanying test",
                          f"{len(sources)} source file(s) changed: {', '.join(sources[:4])}",
                          sources[0]))

    # 4) dependency changes
    deps = [p for p in files if os.path.basename(p) in DEPENDENCY_FILES]
    for path in deps:
        add(ReviewFinding("dependency-change", "Medium", f"dependency manifest changed: {path}",
                          "a supply-chain change is a decision, not a nit", path))

    # 5) line-level leftovers
    for path, lineno, text in added:
        if _is_test(path):
            continue
        if "re.compile(" in text:
            # A line that defines a pattern is a pattern, not a use of it: the
            # review pass's own rule table would otherwise flag itself, and a
            # report that flags its own source is a report nobody trusts.
            continue
        if _DEBUG.search(text):
            add(ReviewFinding("debug-leftover", "Low", "debug statement in shipped code",
                              text.strip()[:120], path, lineno))
        elif _TODO.search(text) and not _TODO_REF.search(text):
            add(ReviewFinding("todo-without-ticket", "Low", "TODO without a ticket reference",
                              text.strip()[:120], path, lineno))
        if path.endswith(".py") and _BROAD_EXCEPT.search(text):
            add(ReviewFinding("broad-except", "Low", "broad except swallows the failure",
                              text.strip()[:120], path, lineno))

    # 6) reviewability
    if len(added) > MAX_ADDED_LINES:
        add(ReviewFinding("oversized-diff", "Medium", "diff too large to review in one pass",
                          f"{len(added)} added line(s) (limit {MAX_ADDED_LINES})"))
    if len(files) > MAX_FILES:
        add(ReviewFinding("too-many-files", "Medium", "diff spans too many files",
                          f"{len(files)} file(s) (limit {MAX_FILES})"))
    if binary:
        add(ReviewFinding("binary-file", "Medium", "binary file in the diff",
                          "a binary change cannot be reviewed as text", ""))

    # 7) verdict
    if report.blocking:
        report.verdict = "changes-requested"
    elif report.flagged:
        report.verdict = "flag-human"
    else:
        report.verdict = "approve"
    return report


def render(report: ReviewReport) -> str:
    """The human report: verdict first, then the findings that decided it."""
    lines = [f"review: {report.verdict} — {len(report.findings)} finding(s), "
             f"{len(report.blocking)} blocking, {len(report.flagged)} flagged · "
             f"{len(report.changed_files)} file(s), {report.added_lines} added line(s)"]
    if report.notes:
        lines += [f"  note: {note}" for note in report.notes]
    if report.verdict == "nothing-to-review":
        return "\n".join(lines)
    if not report.findings:
        lines.append("")
        lines.append("no findings — every rule ran and none fired; this is a narrow claim, not a "
                     "review of the design")
        return "\n".join(lines)
    lines += ["", "| # | severity | rule | where | finding |", "|---|---|---|---|---|"]
    for index, finding in enumerate(report.findings, 1):
        where = f"{finding.path}:{finding.line}" if finding.line else (finding.path or "—")
        lines.append(f"| {index} | {finding.severity} | `{finding.rule}` | `{where}` | "
                     f"{finding.title} — {finding.detail} |")
    if report.blocking:
        lines += ["", "blocking (must be fixed or disputed before merge):"]
        lines += [f"- {f.rule}: {f.title}" for f in report.blocking]
    if report.flagged:
        lines += ["", "flagged for a human (not blocking, not hidden):"]
        lines += [f"- {f.rule}: {f.title}" for f in report.flagged]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# diff acquisition
# ----------------------------------------------------------------------
def _git(*args: str, cwd: str | None = None) -> str:
    try:
        proc = subprocess.run(["git", *args], capture_output=True, text=True,
                              timeout=120, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReviewError(f"git {' '.join(args)} failed: {exc}") from exc
    if proc.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} failed: {proc.stderr.strip()[:200]}")
    return proc.stdout


def diff_from_git(base: str | None, cwd: str | None = None) -> str:
    """Diff of the working tree against the merge base of `base`.

    Deliberately not `base...HEAD`: a review you can only run *after* committing
    is a review that happens after the habit has formed. Extended past the merge
    base, the same command covers the branch and whatever is still in the
    working tree — and on CI's clean checkout the two are identical.
    `base=None` reviews only uncommitted work. `cwd` reviews another checkout.
    """
    if base:
        try:
            merge_base = _git("merge-base", base, "HEAD", cwd=cwd).strip()
        except ReviewError:
            # no common ancestor: show the two revisions rather than nothing
            return _git("diff", f"{base}...HEAD", cwd=cwd)
        return _git("diff", merge_base or base, cwd=cwd)
    return _git("diff", "HEAD", cwd=cwd)


def record(path: str, report: ReviewReport, extra: dict | None = None) -> None:
    payload = dict(report.as_dict())
    if extra:
        payload.update(extra)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")


def ledger_event(run_dir: str, report: ReviewReport) -> dict:
    """Append the verdict to a run's hash-chained ledger.

    A review that exists only as console output is not evidence. Writing it to
    the ledger puts it on the same chain as the gates and the finish outcome, so
    "what did the review say" is answerable from the same artifact an auditor
    already verifies.
    """
    from .runner.journal import GENESIS  # noqa: F401  (documents the chain root)
    from .runner.ledger import Ledger
    run_id = os.path.basename(run_dir.rstrip(os.sep))
    ledger = Ledger(run_dir, run_id)
    return ledger.append("review", stage="review", actor="review",
                         outcome=report.verdict,
                         findings=len(report.findings),
                         blocking=[f.rule for f in report.blocking],
                         flagged=[f.rule for f in report.flagged],
                         added_lines=report.added_lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory.review", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default=None,
                        help="review HEAD against this ref (default: uncommitted changes)")
    parser.add_argument("--diff", default=None, help="review a saved diff file")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--record", default=None, metavar="PATH",
                        help="write the report as JSON evidence")
    parser.add_argument("--ledger", default=None, metavar="RUN_DIR",
                        help="append the verdict to this run's ledger")
    parser.add_argument("--protected", action="append", default=None, metavar="GLOB",
                        help="extra protected path glob (repeatable)")
    parser.add_argument("--fail-on", default=None, choices=["high", "medium", "low", "none"],
                        help="override which severities block (default: the gate policy, "
                             "High+Medium); CI uses `high` so secrets block and size does not")
    args = parser.parse_args(argv)

    try:
        if args.diff:
            try:
                with open(args.diff, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError as exc:
                print(f"review: cannot read diff: {exc}", file=sys.stderr)
                return 2
        else:
            text = diff_from_git(args.base)
    except ReviewError as exc:
        print(f"review: {exc}", file=sys.stderr)
        return 2

    protected = tuple(PROTECTED_PATHS) + tuple(args.protected or ())
    report = review_diff(text, protected=protected)
    report = apply_threshold(report, args.fail_on)
    if args.fail_on:
        report.notes.append(f"fail-on: {args.fail_on}")

    if args.record:
        record(args.record, report, extra={"base": args.base, "source": args.diff})
    if args.ledger:
        if not os.path.isdir(args.ledger):
            print(f"review: no such run directory: {args.ledger}", file=sys.stderr)
            return 2
        event = ledger_event(args.ledger, report)
        if not args.json:
            print(f"review: ledger entry {event.get('seq')} written to {args.ledger}")

    if args.json:
        print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
    else:
        print(render(report))

    return 1 if report.blocking else 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
