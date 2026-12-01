"""Quality-gate policy (GATE 5) — the machine-readable face of factory/gates/quality-gate.md.

Policy source of truth for humans: `factory/gates/quality-gate.md`.
This module encodes the same contract so the runner enforces it deterministically.
If the two ever disagree, the markdown file wins and this module is a bug.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

GATE_FILE = os.path.join("factory", "gates", "quality-gate.md")

FIX_SEVERITIES = frozenset({"High", "Medium"})
FLAG_SEVERITIES = frozenset({"Low"})

#: Dispositions that clear a finding from the blocker set. "needs-info" does NOT
#: clear: per the quality gate, an unresolved question at/above threshold means
#: the task is reported not-done. "disputed" requires evidence recorded in the
#: finding note (resolve-findings playbook).
CLEARING_DISPOSITIONS = frozenset({"fixed", "disputed"})

ALL_DISPOSITIONS = frozenset({"fixed", "disputed", "needs-info"})


@dataclass(frozen=True)
class GatePolicy:
    fix_severities: frozenset[str] = FIX_SEVERITIES
    flag_severities: frozenset[str] = FLAG_SEVERITIES
    max_fix_rounds: int = 2
    wisdom_max_open_questions: int = 2
    checks_command: str = "python3 -m unittest discover -s tests -q"
    notes: str = field(default="mirrors factory/gates/quality-gate.md", repr=False)


def must_fix(severity: str, policy: GatePolicy | None = None) -> bool:
    """True when a finding of this severity blocks 'done' under the gate."""
    policy = policy or GatePolicy()
    return severity in policy.fix_severities


def open_blockers(findings, policy: GatePolicy | None = None):
    """Findings that must be resolved before the run can report done.

    `findings` is any iterable of objects with `.severity` and `.disposition`.
    """
    policy = policy or GatePolicy()
    return [
        f
        for f in findings
        if f.severity in policy.fix_severities
        and (f.disposition or "") not in CLEARING_DISPOSITIONS
    ]


def flagged(findings, policy: GatePolicy | None = None):
    """Findings reported for human attention but not fixed by the agent (Lows)."""
    policy = policy or GatePolicy()
    return [f for f in findings if f.severity in policy.flag_severities]


def is_stall(current_files) -> bool:
    """A fix round that produced no diff is a stall — escalate, never loop."""
    return len(current_files or []) == 0


def gate_file_exists(repo_root: str) -> bool:
    return os.path.isfile(os.path.join(repo_root, GATE_FILE))
