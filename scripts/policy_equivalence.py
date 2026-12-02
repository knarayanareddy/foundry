#!/usr/bin/env python3
"""G4b equivalence runner — `make policy-equivalence` (plan-06 §5).

Runs the full equivalence matrix — the shipped policy set plus the
full-vocabulary fixture — through BOTH engines (the stdlib JSON evaluator
and a REAL `opa` PDP) and writes the per-case results as a JSON artifact
under `evidence/live/`. This target exists for the policy host: it DEMANDS
a real opa binary (`--opa`, then `$FOUNDRY_OPA`, then PATH) and fails
loudly (exit 2) without one — a skipped equivalence run is a named gap,
never a silent pass (R-021, and the same honesty the offline test suite
applies by skipping the harness with a name).

Exit codes:
  0  every case agrees (verdict EQUIVALENT)
  1  disagreements, named in the artifact and on stdout (DIVERGENCE)
  2  no opa binary / harness error — nothing was proven

After a green run, the rest of G4b is the operator's calendar, not this
script's: flip `policy_backend: shadow` on the vm/k8s profiles, run a
week (shadow mode is free — json decides, opa is asked, disagreements are
evidence), and require ZERO shadow disagreements before cutting over to
`opa`. See evidence/live/README.md for the full G4 board.

Provenance (R-010 discipline): the artifact records the opa binary path +
version output, the rego/policy inputs by sha256, and the case count — a
green matrix is only meaningful next to the exact inputs that produced it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

THRESHOLD = 70  # the matrix must stay a matrix (same floor as the test)


def find_opa(cli: str | None) -> str | None:
    if cli:
        return cli if os.path.exists(cli) else None
    env = os.environ.get("FOUNDRY_OPA")
    if env and os.path.exists(env):
        return env
    return shutil.which("opa")


def _sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _dir_digest(root: str) -> dict:
    """{relpath: sha256} over every file under root — provenance for the
    exact policy/rego inputs the matrix ran against."""
    out: dict[str, str] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            try:
                out[rel] = _sha256_file(full)
            except OSError:
                out[rel] = "unreadable"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="policy-equivalence",
        description="G4b: JSON engine vs real opa over the full equivalence "
                    "matrix; writes a JSON artifact under evidence/live/.")
    parser.add_argument("--opa", default=None,
                        help="opa binary (default: $FOUNDRY_OPA, then PATH)")
    parser.add_argument("--out-dir", default=os.path.join("evidence", "live"),
                        help="where the artifact is written "
                             "(default evidence/live)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    opa = find_opa(args.opa)
    if opa is None:
        print("policy-equivalence: no opa binary (--opa / $FOUNDRY_OPA / PATH)"
              " — nothing was compared, nothing proven (G4b runs this on the"
              " policy host)", file=sys.stderr)
        return 2
    try:
        version = subprocess.run([opa, "version"], capture_output=True,
                                 text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"policy-equivalence: cannot run `{opa} version`: {exc!r}",
              file=sys.stderr)
        return 2

    # The harness lives in the test module on purpose — ONE matrix, two
    # consumers (the offline suite and this artifact runner). OPA_BINARY is
    # resolved at import, so the env is set before the import.
    os.environ["FOUNDRY_OPA"] = opa
    from factory.runner.policy_opa import decisions_agree  # noqa: E402
    from factory.runner.test.test_policy_opa import (  # noqa: E402
        REGO_DIR, SHIPPED_POLICY_DIR, EquivalenceHarnessTests)

    EquivalenceHarnessTests.setUpClass()
    harness = EquivalenceHarnessTests(methodName="run")
    cases: list[dict] = []
    disagreements = 0
    try:
        for action, context in harness._cases():
            expected = harness.json_engine.evaluate(action, context)
            actual = harness.opa_backend.evaluate(action, context)
            agree = decisions_agree(expected, actual) and \
                expected.effect == actual.effect
            if not agree:
                disagreements += 1
            entry = {
                "action": action,
                "context_sha": hashlib.sha256(
                    json.dumps(context, sort_keys=True, default=str)
                    .encode()).hexdigest()[:16],
                "effect_json": expected.effect,
                "effect_opa": actual.effect,
                "agree": agree,
            }
            if not agree:
                # a divergence is only diagnosable with its inputs and both
                # decisions — the artifact carries them verbatim
                entry["context"] = context
                entry["json_decision"] = expected.as_dict()
                entry["opa_decision"] = actual.as_dict()
            cases.append(entry)
    finally:
        EquivalenceHarnessTests.tearDownClass()

    checked = len(cases)
    equivalent = disagreements == 0 and checked >= THRESHOLD
    verdict = "EQUIVALENT" if equivalent else "DIVERGENCE"
    generated = datetime.now(timezone.utc)
    artifact = {
        "artifact": "g4b-policy-equivalence",
        "generated_at": generated.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "opa": {"binary": opa, "version": version},
        "inputs": {
            "rego_dir": REGO_DIR,
            "rego_digest": _dir_digest(REGO_DIR),
            "policy_dir": SHIPPED_POLICY_DIR,
            "policy_digest": _dir_digest(SHIPPED_POLICY_DIR),
            "note": "the harness adds a full-vocabulary fixture policy on "
                    "top of the shipped set (built in a temp dir)",
        },
        "matrix": {
            "checked": checked,
            "agreements": checked - disagreements,
            "disagreements": disagreements,
            "threshold": THRESHOLD,
        },
        "cases": cases,
        "g4b_next_step": (
            "flip policy_backend: shadow on the vm/k8s profiles; a week of "
            "ZERO shadow disagreements is the cutover gate to `opa` "
            "(evidence/live/README.md, G4b)"),
    }

    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(
        args.out_dir,
        f"g4b-policy-equivalence-{generated.strftime('%Y%m%d-%H%M%S')}.json")
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(artifact, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, out_path)

    if not args.quiet:
        print(f"policy-equivalence: {verdict} — {checked - disagreements}/"
              f"{checked} cases agree (threshold {THRESHOLD}), "
              f"opa `{version.splitlines()[0] if version else '?'}`")
        for case in cases:
            if not case["agree"]:
                print(f"  DIVERGENCE [{case['action']}] json="
                      f"{case['effect_json']} opa={case['effect_opa']} "
                      f"context_sha={case['context_sha']}", file=sys.stderr)
        print(f"artifact: {out_path}")
    else:
        print(out_path)
    return 0 if equivalent else 1


if __name__ == "__main__":
    sys.exit(main())