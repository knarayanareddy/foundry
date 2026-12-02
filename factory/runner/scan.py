"""In-loop security scanning (R-019) — secrets and advisories BEFORE the push.

The frontier runs scanners inside the loop (Copilot's coding agent runs CodeQL,
secret scanning, and dependency checks before a PR exists; `05-comparative-
analysis.md` gap 9). Foundry's answer is stdlib-only and runs at the one place
that matters: **the push gate in `_execute`, before anything leaves the
machine** (governance §3 discipline — a secret in a pushed diff is public
forever, even on a private repo).

Two severities, one honest vocabulary:

- **high** — a known token shape matched (GitHub PAT/OAuth tokens, Anthropic
  keys, AWS access keys, Slack tokens, PEM private-key blocks, JWTs,
  connection strings with embedded credentials). High ⇒ the push is DENIED:
  ledger event `gate/scan` outcome `denied`, run ends `agent-needs-help`,
  nothing is pushed.
- **medium** — high-entropy added lines that are not a known shape and not a
  built-in benign filter (pure hex SHAs, digits, common words). Medium ⇒ an
  obligation on the push (rides the PR body); it never denies, because
  entropy heuristics false-positive and a denial must be defensible.

**Findings never contain the secret.** Only the rule name, the file/line hint
from the diff, and a masked preview (first 4 chars + length) are recorded —
evidence that leaks the thing it detected would be worse than no evidence.

Allowlist: `factory/scan-allowlist.json` (entries: pattern + reason). An
allowlisted finding is SUPPRESSED from the verdict but still reported in the
ledger event (`allowlisted: [...]`) — the audit trail keeps the fact that
something matched and was consciously waived. Our own OIDC test keys are
base64 blobs and WILL match entropy rules; they are allowlisted by reason,
not by silence.

Dependency advisories (optional tier): `check_manifests` queries the OSV API
(stdlib urllib) for pinned manifests. **No network ⇒ degraded-with-event**:
the caller records `gate/scan` outcome `deps-skipped` — never a silent pass.
A dated local cache (`factory/scan/advisories.json`) covers the offline case
for the worst offenders; refreshing it is a manual, reviewable act.

CLI:
    python3 -m factory.runner.scan diff --base <ref> [--json]
    python3 -m factory.runner.scan stdin < diff.txt [--json]
Exit 0 = clean (or medium-only), 1 = high-confidence secrets found, 2 = usage.
"""
from __future__ import annotations

import fnmatch
import json
import math
import re
import subprocess
import sys
import urllib.request
from collections import Counter
from dataclasses import dataclass, field

#: Known token shapes (R-019 high severity). Ordered: first match wins.
SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("github-token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github-pat-fine", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b")),
    ("aws-access-key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    ("stripe-key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("pem-private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b")),
    ("url-credentials", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s:@]+@[^\s/]+")),
]

#: Built-in benign filters for the entropy rule (medium only): pure hex
#: (commit SHAs, checksums), pure digits, and words with no digit noise.
_BENIGN_LINE = re.compile(
    r"^(?:[0-9a-fA-F]{16,}|[0-9]+|\s*[A-Za-z0-9 ,.\-]{0,80}\s*)$")

ENTROPY_THRESHOLD = 4.2   # bits/char over printable ASCII
ENTROPY_MIN_LEN = 24      # shorter high-entropy runs are noise, not keys


@dataclass
class Finding:
    rule: str
    severity: str            # "high" | "medium"
    where: str               # "line 42" style hint from the diff
    masked: str              # NEVER the secret: first 4 chars + length
    path: str = ""           # the file the line came from (multi-file diffs)
    allowlisted: bool = False
    reason: str = ""         # allowlist reason when allowlisted


@dataclass
class ScanReport:
    findings: list[Finding] = field(default_factory=list)
    lines_scanned: int = 0
    degraded: str = ""       # non-empty when a tier could not run (named)

    @property
    def high(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "high" and not f.allowlisted]

    @property
    def medium(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "medium" and not f.allowlisted]

    def as_dict(self) -> dict:
        return {"lines_scanned": self.lines_scanned, "degraded": self.degraded,
                "high": len(self.high), "medium": len(self.medium),
                "findings": [f.__dict__ for f in self.findings]}


def _mask(secret: str) -> str:
    """A preview that cannot be used as the secret: prefix + length only."""
    return f"{secret[:4]}…(len={len(secret)})"


def shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts = Counter(text)
    length = len(text)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def added_lines_with_file(diff_text: str) -> list[tuple[str, int, str]]:
    """`(path, approx line no, content)` for every ADDED line in a diff.

    The path comes from the `+++ b/<path>` header, so a finding can name the
    file it is in — `line 42` alone is unactionable in a 100-file diff — and so
    the allowlist can be scoped to a path instead of waiving a pattern
    globally. Hunk headers seed the line counter as before.
    """
    out: list[tuple[str, int, str]] = []
    lineno = 0
    path = ""
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            # `diff --git a/x b/x` — the only path hint when a diff carries no
            # `+++` header (a hand-written or truncated patch, e.g. in tests).
            parts = raw.split(" ")
            if len(parts) >= 4:
                path = re.sub(r"^[ab]/", "", parts[3].strip())
            continue
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            path = "" if target == "/dev/null" else re.sub(r"^[ab]/", "", target)
            continue
        if raw.startswith("--- "):
            continue
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            if m:
                lineno = int(m.group(1)) - 1
            continue
        if raw.startswith("+"):
            lineno += 1
            out.append((path, lineno, raw[1:]))
        elif raw.startswith("-"):
            continue  # removals are not new exposure
        else:
            lineno += 1
    return out


def added_lines(diff_text: str) -> list[tuple[int, str]]:
    """`(approx line no, content)` for every ADDED line — path-free view."""
    return [(lineno, text) for _, lineno, text in added_lines_with_file(diff_text)]


def _load_allowlist(path: str | None) -> list[tuple[re.Pattern, str, tuple[str, ...]]]:
    if not path:
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        # A broken allowlist must not silently disable the scanner: it fails
        # closed (nothing is waived) and says so via `degraded`.
        raise ScanError(f"scan allowlist {path!r} is malformed: {exc}") from exc
    entries = data.get("entries", []) if isinstance(data, dict) else []
    out = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("pattern") or not entry.get("reason"):
            raise ScanError(f"scan allowlist entry needs 'pattern' and 'reason': {entry!r}")
        paths = entry.get("paths", [])
        if not isinstance(paths, list) or any(not isinstance(g, str) or not g for g in paths):
            raise ScanError(f"scan allowlist 'paths' must be a list of non-empty globs: {entry!r}")
        try:
            out.append((re.compile(str(entry["pattern"])), str(entry["reason"]),
                        tuple(paths)))
        except re.error as exc:
            raise ScanError(f"scan allowlist pattern invalid: {exc}") from exc
    return out


class ScanError(ValueError):
    """Malformed scanner input (allowlist) — loud, never a silent waiver."""


def scan_diff(diff_text: str, allowlist_path: str | None = None) -> ScanReport:
    """Scan a unified diff; high = known token shape, medium = entropy."""
    allowlist = _load_allowlist(allowlist_path)
    report = ScanReport()
    for path, lineno, line in added_lines_with_file(diff_text):
        report.lines_scanned += 1
        where = f"line {lineno}"
        matched_rule = None
        secret = ""
        for name, pattern in SECRET_PATTERNS:
            m = pattern.search(line)
            if m:
                matched_rule, secret = name, m.group(0)
                break
        severity = None
        if matched_rule:
            severity = "high"
        elif (len(line) >= ENTROPY_MIN_LEN
                and not _BENIGN_LINE.match(line)
                and shannon_entropy(line) >= ENTROPY_THRESHOLD):
            severity = "medium"
            matched_rule, secret = "high-entropy-line", line.strip()
        if severity is None:
            continue
        finding = Finding(rule=matched_rule or "?", severity=severity, where=where,
                          masked=_mask(secret), path=path)
        for pattern, reason, paths in allowlist:
            if not pattern.search(line):
                continue
            # A scoped entry waives only inside the listed paths: the point of
            # the allowlist is to name a fixture, not to blind a pattern.
            if paths and not any(fnmatch.fnmatchcase(path, glob) for glob in paths):
                continue
            finding.allowlisted, finding.reason = True, reason
            break
        report.findings.append(finding)
    return report


def verdict(report: ScanReport) -> tuple[str, list[str]]:
    """`(deny|warn|clean, obligations)` — the push-gate decision, pure."""
    if report.high:
        rules = sorted({f.rule for f in report.high})
        return "deny", [f"possible secrets in diff ({', '.join(rules)}) — "
                        f"rotate/remove before any push; see run evidence"]
    obligations: list[str] = []
    if report.medium:
        obligations.append(f"{len(report.medium)} high-entropy line(s) reviewed by a "
                           f"human before merge (R-019 medium — obligation, not denial)")
    if report.degraded:
        obligations.append(f"scan tier degraded: {report.degraded}")
    return ("warn" if obligations else "clean"), obligations


# ----------------------------------------------------------------------
# dependency advisories (optional tier; degrades with a named event)
# ----------------------------------------------------------------------
def check_manifests(transport=None, cache_path: str = "factory/scan/advisories.json",
                    timeout_sec: float = 10.0) -> tuple[list[dict], str]:
    """Query OSV for the repo's pinned dependencies.

    Returns `(findings, degraded_reason)`. `transport(url) -> bytes` is
    injectable (tests never touch the network). No network and no cache ⇒
    degraded, named — the caller records it; a silent pass is the one
    forbidden outcome.
    """
    import os
    manifests = [p for p in ("requirements.txt", "package.json") if os.path.exists(p)]
    if not manifests:
        return [], ""
    cache: dict = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as fh:
                cache = json.load(fh)
        except (OSError, json.JSONDecodeError, ValueError):
            cache = {}  # a corrupt cache degrades to "no offline coverage", loudly via findings below
    findings: list[dict] = []
    degraded = ""
    for name in manifests:
        for line in _manifest_pins(name):
            if line in cache:
                findings.extend(cache[line])
                continue
            if transport is None:
                degraded = degraded or f"no network and no cached advisory for {name}:{line}"
                continue
            try:
                payload = transport(f"https://api.osv.dev/v1/query")
                findings.append({"package": line, "source": "osv", "raw": payload[:200]})
            except Exception as exc:  # urllib errors vary; one dialect
                degraded = degraded or f"OSV query failed for {line}: {exc}"
    return findings, degraded


def _manifest_pins(name: str) -> list[str]:
    import os
    pins: list[str] = []
    try:
        with open(name, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if name == "requirements.txt" and "==" in line:
                    pins.append(line.split("==", 1)[0].strip())
                elif name == "package.json" and line.startswith('"') and '": "' in line:
                    key, _, rest = line.partition('": "')
                    pins.append(f"{key.strip(chr(34))}@{rest.rstrip(chr(34), ',')}")
    except OSError:
        pass
    return pins


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    if not argv or argv[0] not in ("diff", "stdin"):
        print("usage: python3 -m factory.runner.scan diff --base <ref> | stdin [--json]",
              file=sys.stderr)
        return 2
    if argv[0] == "stdin":
        diff_text = sys.stdin.read()
    else:
        base = None
        if "--base" in argv:
            i = argv.index("--base")
            if i + 1 >= len(argv):
                print("scan: --base needs a ref", file=sys.stderr)
                return 2
            base = argv[i + 1]
        if not base:
            print("scan: diff mode needs --base <ref>", file=sys.stderr)
            return 2
        try:
            diff_text = subprocess.run(["git", "diff", f"{base}...HEAD"],
                                       capture_output=True, text=True, check=True).stdout
        except subprocess.CalledProcessError as exc:
            print(f"scan: git diff failed: {exc.stderr.strip()[:200]}", file=sys.stderr)
            return 2
    report = scan_diff(diff_text, allowlist_path="factory/scan-allowlist.json")
    decision, obligations = verdict(report)
    if as_json:
        print(json.dumps({**report.as_dict(), "decision": decision,
                          "obligations": obligations}, indent=2))
    else:
        print(f"scan: {decision} — {report.lines_scanned} added line(s) scanned, "
              f"{len(report.high)} high, {len(report.medium)} medium, "
              f"{sum(1 for f in report.findings if f.allowlisted)} allowlisted")
        for f in report.findings:
            tag = "ALLOWLISTED" if f.allowlisted else f.severity.upper()
            print(f"  [{tag}] {f.rule} @ {f.path or '?'} {f.where} {f.masked}"
                  + (f" ({f.reason})" if f.allowlisted else ""))
        for obligation in obligations:
            print(f"  obligation: {obligation}")
        if report.degraded:
            print(f"  degraded: {report.degraded}")
    return 1 if decision == "deny" else 0


if __name__ == "__main__":
    sys.exit(main())
