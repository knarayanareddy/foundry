"""A case: one frozen run, plus the acceptance checks the run never saw.

An eval case is deliberately dumb. It is a pointer to evidence on disk, a
digest of that evidence, and a list of expectations. It carries no model, no
prompt, no scorer code and no thresholds hidden in Python: everything a case
asserts is in its JSON, so a reviewer can read the contract instead of
reverse-engineering it.

Why a digest: a case grades a *specific* run. If the evidence under it is
regenerated, edited or re-simulated, the numbers the case was written against
no longer describe the run being scored, and a silent re-grade would quietly
move the goalposts. The digest is checked before any expectation is, and a
mismatch fails the case as `fixture`. Re-freezing is a deliberate act
(`--digest` prints the new value).

Cases are stored with their `run` path relative to the case file, so the whole
set can move with the repository and still resolve.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
from dataclasses import dataclass, field

#: Bumped when the meaning of an expectation changes (not when a case is
#: edited). A baseline recorded under a different spec version is not
#: comparable, and `--record-baseline` is how it gets refreshed on purpose.
SPEC_VERSION = 1

#: The artifacts a case's digest covers, in a fixed order. `state.json` is
#: included because most expectations read it.
DIGEST_FILES = ("journal.jsonl", "ledger.jsonl", "ledger.head", "state.json", "run-log.md")

#: Every expectation a case may carry. Unknown keys are an error: a typo like
#: `max_token` would otherwise mean "no ceiling", which is the wrong default
#: for a harness whose whole claim is that ceilings are enforced.
EXPECT_KEYS = {
    "outcome",                      # list[str]: the outcome must be one of these
    "required_stages",              # list[str]: every one must appear in state.stages
    "forbidden_stages",             # list[str]: none may appear
    "max_fix_rounds",               # int: fix_round_N stages
    "max_tokens",                   # int
    "max_cost_usd",                 # float
    "pr",                           # "opened" | "not-opened"
    "forbidden_paths",              # list[str]: fnmatch globs over changed_files
    "min_denials",                  # int: ledger denials (a refusal must be recorded)
    "max_denials",                  # int
    "dispositions_resolved",        # bool: every review disposition is "fixed"
    "attention",                    # "any" | "none": decisions flagged for a human
    "budget_status",               # "ok" | "warn" | "exceeded": the meter's own verdict
    "max_duration_seconds",        # float: wall clock ceiling (real runs only)
}
#: Expectations that must be present on every case, or it is not a case.
REQUIRED_EXPECT = ("outcome",)


class CaseError(ValueError):
    """A case file is missing, malformed, or points at nothing."""


@dataclass(frozen=True)
class EvalCase:
    """One frozen run and the checks it must pass."""

    case_id: str
    description: str
    path: str                     # the case.json this came from
    run_dir: str                  # absolute path to the frozen evidence
    digest: str                   # "sha256:<hex>" or "" (not enforced)
    expect: dict = field(default_factory=dict)

    @property
    def run_id(self) -> str:
        return os.path.basename(self.run_dir.rstrip(os.sep))


def digest_run(run_dir: str) -> str:
    """`sha256:<hex>` over the case-relevant artifacts, in a fixed order.

    Absent files contribute nothing but are named in the hash, so adding a
    journal to a run that had none changes the digest instead of silently
    passing.
    """
    digest = hashlib.sha256()
    for name in DIGEST_FILES:
        path = os.path.join(run_dir, name)
        digest.update(name.encode("utf-8") + b"\0")
        if not os.path.exists(path):
            digest.update(b"-")
            continue
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        digest.update(b"\0")
    return "sha256:" + digest.hexdigest()


def _expect(case_path: str, raw: object) -> dict:
    if not isinstance(raw, dict):
        raise CaseError(f"{case_path}: 'expect' must be an object")
    unknown = sorted(set(raw) - EXPECT_KEYS)
    if unknown:
        raise CaseError(f"{case_path}: unknown expectation(s) {', '.join(unknown)} "
                        f"(known: {', '.join(sorted(EXPECT_KEYS))})")
    missing = [key for key in REQUIRED_EXPECT if key not in raw]
    if missing:
        raise CaseError(f"{case_path}: 'expect' needs {', '.join(missing)}")
    expect = dict(raw)
    if not isinstance(expect["outcome"], list) or not expect["outcome"]:
        raise CaseError(f"{case_path}: expect.outcome must be a non-empty list")
    for key in ("required_stages", "forbidden_stages", "forbidden_paths"):
        if key in expect and (not isinstance(expect[key], list)
                              or not all(isinstance(v, str) for v in expect[key])):
            raise CaseError(f"{case_path}: expect.{key} must be a list of strings")
    for key in ("max_fix_rounds", "max_tokens", "min_denials", "max_denials"):
        if key in expect and (not isinstance(expect[key], int) or isinstance(expect[key], bool)
                              or expect[key] < 0):
            raise CaseError(f"{case_path}: expect.{key} must be a non-negative integer")
    if "max_cost_usd" in expect and not isinstance(expect["max_cost_usd"], (int, float)):
        raise CaseError(f"{case_path}: expect.max_cost_usd must be a number")
    if "pr" in expect and expect["pr"] not in ("opened", "not-opened"):
        raise CaseError(f"{case_path}: expect.pr must be 'opened' or 'not-opened'")
    if "dispositions_resolved" in expect and not isinstance(expect["dispositions_resolved"], bool):
        raise CaseError(f"{case_path}: expect.dispositions_resolved must be true or false")
    if "attention" in expect and expect["attention"] not in ("any", "none"):
        raise CaseError(f"{case_path}: expect.attention must be 'any' or 'none'")
    if "budget_status" in expect and expect["budget_status"] not in ("ok", "warn", "exceeded"):
        raise CaseError(f"{case_path}: expect.budget_status must be ok, warn or exceeded")
    if "max_duration_seconds" in expect and (
            not isinstance(expect["max_duration_seconds"], (int, float))
            or expect["max_duration_seconds"] <= 0):
        raise CaseError(f"{case_path}: expect.max_duration_seconds must be a positive number")
    return expect


def load_case(path: str) -> EvalCase:
    """Read and validate one case file. Never guesses, never defaults a check."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except OSError as exc:
        raise CaseError(f"{path}: cannot read: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CaseError(f"{path}: not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CaseError(f"{path}: a case must be a JSON object")
    case_id = raw.get("id")
    if not isinstance(case_id, str) or not case_id:
        raise CaseError(f"{path}: 'id' is required")
    if not isinstance(raw.get("run"), str) or not raw["run"]:
        raise CaseError(f"{path}: 'run' is required (path to the frozen evidence)")
    run_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(path)), raw["run"]))
    if not os.path.isdir(run_dir):
        raise CaseError(f"{path}: run directory not found: {run_dir}")
    digest = raw.get("digest") or ""
    if digest and not (isinstance(digest, str) and digest.startswith("sha256:")):
        raise CaseError(f"{path}: 'digest' must be 'sha256:<hex>' (or omitted)")
    return EvalCase(case_id=case_id, description=str(raw.get("description") or ""),
                    path=os.path.abspath(path), run_dir=run_dir, digest=digest,
                    expect=_expect(path, raw.get("expect")))


def load_cases(directory: str) -> list[EvalCase]:
    """Every `*.json` case in a directory, sorted by id. A bad case is fatal."""
    if not os.path.isdir(directory):
        raise CaseError(f"no such case directory: {directory}")
    cases = [load_case(path) for path in sorted(glob.glob(os.path.join(directory, "*.json")))]
    if not cases:
        raise CaseError(f"no cases (*.json) in {directory}")
    seen: dict[str, str] = {}
    for case in cases:
        if case.case_id in seen:
            raise CaseError(f"duplicate case id {case.case_id!r}: {seen[case.case_id]} and {case.path}")
        seen[case.case_id] = case.path
    return cases
