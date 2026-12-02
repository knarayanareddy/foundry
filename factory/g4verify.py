"""G4 board verifier — `python3 -m factory.g4verify` (plan-06 §5).

Reads the artifacts under `evidence/live/` and reports the G4 board per
item — PROVEN / PARTIAL / OPEN, each OPEN item naming the exact command
that closes it. The board is CLOSED only when every item is PROVEN; exit
code 0 then, 1 otherwise. This is the single "did we close the loop?"
question, answered from artifacts, never from memory.

Artifacts consumed (written by the tools that RAN — never by hand; an
artifact whose generator never executed on real infrastructure does not
exist, and the board says OPEN until it does):

  g4b-policy-equivalence-<ts>.json   `make policy-equivalence` (real opa)
  g4b-shadow-audit-<ts>.json         `python3 -m factory.shadowaudit`
  g4a-e2e-oidc-<ts>.jsonl            `deploy/keycloak/e2e-oidc.sh` (Docker host)
  g4c-e2e-sandbox-<ts>.jsonl         `deploy/sandbox/e2e-sandbox.sh` (Docker host)
  g4d-fixture-pr-<date>.md           human evidence, per the template in
                                     docs/factory/g4d-fixture-pr-template.md

Acceptance is the plan's own, per item:
  G4a  the A1-A8 matrix in the script header — including admin `merge_pr`
       DENY through the LIVE path (AG1), and the built-in-roles grant
       nothing; one FAIL record opens the item.
  G4b  TWO artifacts: equivalence at 100% (>= threshold cases, zero
       disagreements) AND a shadow window verdict READY-FOR-CUTOVER.
  G4c  B1..B6 all PASS in one artifact (a version-less B1b-only run is
       PARTIAL — pinning proven, the rest unproven — never a pass).
  G4d  the fixture-pair evidence file carries every marker: the scan PR
       link, its merge, PLANTED->RED and CLEAN->GREEN with URLs, the
       required-check flip, and the recorded scan output.

Usage:
    python3 -m factory.g4verify                 # human table + exit code
    python3 -m factory.g4verify --json          # machine-readable board
    python3 -m factory.g4verify --live-dir DIR  # tests / alternate host
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

#: G4a's required record matrix — the acceptance criteria of
#: deploy/keycloak/e2e-oidc.sh's header, as predicates over the JSONL
#: records that script writes. The two files are coupled by design: if the
#: script's labels change, this matrix changes with them (the tests in
#: factory/test/test_g4_tools.py build records from this matrix, so a
#: drift fails CI, not the operator at 2am).
def _role(check: str, action: str, want: str) -> dict:
    return {"check": check, "desc_ends": action, "want": want, "got": want}

REQUIRED_G4A = [
    {"check": "A1", "result": "PASS"},
    {"check": "A2", "result": "PASS"},
    _role("operator", "run_tick", "allow"),          # A3
    {"check": "operator", "desc_ends": "approve_gate", "want": "deny",
     "got": "deny", "result": "PASS"},               # A3 (and the cap)
    _role("approver", "run_tick", "deny"),           # A4
    {"check": "approver", "desc_ends": "approve_gate", "want": "allow",
     "got": "allow", "result": "PASS"},
    _role("viewer", "run_tick", "deny"),             # A5
    {"check": "viewer", "desc_ends": "view_evidence", "want": "allow",
     "got": "allow", "result": "PASS"},
    _role("admin", "run_tick", "allow"),             # A6
    {"check": "admin", "desc_ends": "merge_pr", "want": "deny",
     "got": "deny", "result": "PASS"},               # A6/AG1 through LIVE
    {"check": "builtin-roles-only", "desc_ends": "run_tick", "want": "deny",
     "got": "deny", "result": "PASS"},               # A8
    {"check": "summary", "result": "PASS"},
]

REQUIRED_G4C = ["B1", "B2", "B3", "B4a", "B4b", "B5a", "B5b", "B6", "summary"]

#: G4d evidence markers (docs/factory/g4d-fixture-pr-template.md defines
#: the file; these regexes are its machine-checkable contract).
G4D_MARKERS = [
    (r"^-\s*PR:\s*https?://\S+", "the scan-step PR link"),
    (r"^-\s*MERGED:\s*\S+", "the merge confirmation (human, per playbook)"),
    (r"^-\s*PLANTED:.*\bRED\b", "planted-secret fixture blocked (RED)"),
    (r"^-\s*CLEAN:.*\bGREEN\b", "clean fixture passed (GREEN)"),
    (r"^-\s*REQUIRED-CHECK:.*\byes\b", "scan-pr is a required check"),
    (r"^-\s*SCAN-OUTPUT:", "the scan output was recorded"),
]

CLOSE_COMMANDS = {
    "G4a": "on a Docker machine: export KC_ADMIN_PASSWORD='…'; "
           "bash deploy/keycloak/e2e-oidc.sh",
    "G4b-equivalence": "on the policy host (opa installed): "
                       "make policy-equivalence",
    "G4b-shadow": "after the shadow week, on the policy host: "
                  "python3 -m factory.shadowaudit --days 7",
    "G4c": "on a Docker machine: bash deploy/sandbox/e2e-sandbox.sh "
           "<PINNED_CLAUDE_CODE_VERSION>",
    "G4d": "docs/factory/g4-last-mile.md §G4d — open the PR from "
           "docs/factory/g4d-scan-pr-body.md, human-merge, then "
           "scripts/g4d-fixture-pr.sh --planted|--clean --run",
}


def latest(live_dir: str, pattern: str) -> str | None:
    """The newest artifact matching the glob (timestamps live in the names,
    so lexicographic order is chronological)."""
    matches = sorted(glob.glob(os.path.join(live_dir, pattern)))
    return matches[-1] if matches else None


def _read_jsonl(path: str) -> list[dict]:
    records = []
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except json.JSONDecodeError:
                    break  # torn tail: the chain's own rule
                if isinstance(rec, dict):
                    records.append(rec)
    except OSError:
        pass
    return records


def check_g4a(path: str | None) -> dict:
    if path is None:
        return {"status": "OPEN",
                "detail": "no g4a-e2e-oidc-*.jsonl — the realm was never "
                          "proven on a Docker machine",
                "close": CLOSE_COMMANDS["G4a"]}
    records = _read_jsonl(path)
    if not records:
        return {"status": "OPEN", "detail": "artifact empty/unreadable",
                "close": CLOSE_COMMANDS["G4a"]}
    failed = [r.get("description", "?") for r in records
              if r.get("result") != "PASS"]
    if failed:
        return {"status": "OPEN",
                "detail": f"{len(failed)} record(s) did not PASS: "
                          + "; ".join(map(str, failed[:5])),
                "close": CLOSE_COMMANDS["G4a"]}
    missing = []
    for req in REQUIRED_G4A:
        found = False
        for r in records:
            if r.get("check") != req.get("check"):
                continue
            if req.get("result") and r.get("result") != req["result"]:
                continue
            ends = req.get("desc_ends")
            if ends and not str(r.get("description", "")).endswith(ends):
                continue
            if req.get("want") and (r.get("want") != req["want"]
                                    or r.get("got") != req["got"]):
                continue
            found = True
            break
        if not found:
            missing.append(f"{req.get('check')}:"
                           f"{req.get('desc_ends', req.get('result', '?'))}")
    if missing:
        return {"status": "OPEN",
                "detail": f"acceptance matrix incomplete, missing: "
                          + ", ".join(missing),
                "close": CLOSE_COMMANDS["G4a"]}
    return {"status": "PROVEN",
            "detail": f"{os.path.basename(path)}: A1-A8 all PASS "
                      f"(admin merge_pr DENY through the live path)",
            "artifact": os.path.basename(path)}


def check_g4c(path: str | None) -> dict:
    if path is None:
        return {"status": "OPEN",
                "detail": "no g4c-e2e-sandbox-*.jsonl — the image was never "
                          "booted on a Docker machine",
                "close": CLOSE_COMMANDS["G4c"]}
    records = _read_jsonl(path)
    by_check: dict[str, list[dict]] = {}
    for r in records:
        by_check.setdefault(str(r.get("check")), []).append(r)
    failed = [r.get("description", "?") for r in records
              if r.get("result") != "PASS"]
    if failed:
        return {"status": "OPEN",
                "detail": f"{len(failed)} record(s) did not PASS: "
                          + "; ".join(map(str, failed[:5])),
                "close": CLOSE_COMMANDS["G4c"]}
    missing = [c for c in REQUIRED_G4C if c not in by_check]
    if missing:
        if "B2" in missing and "B1b" in by_check:
            return {"status": "PARTIAL",
                    "detail": "B1b only — pinning enforced, but B2..B6 "
                              "unproven (pass a pinned version)",
                    "close": CLOSE_COMMANDS["G4c"]}
        return {"status": "OPEN",
                "detail": "acceptance incomplete, missing: " + ", ".join(missing),
                "close": CLOSE_COMMANDS["G4c"]}
    return {"status": "PROVEN",
            "detail": f"{os.path.basename(path)}: B1-B6 all PASS",
            "artifact": os.path.basename(path)}


def check_g4b_equivalence(path: str | None) -> dict:
    if path is None:
        return {"status": "OPEN", "detail": "no equivalence artifact",
                "close": CLOSE_COMMANDS["G4b-equivalence"]}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "OPEN", "detail": f"unreadable: {exc!r}",
                "close": CLOSE_COMMANDS["G4b-equivalence"]}
    matrix = data.get("matrix") or {}
    if (data.get("verdict") == "EQUIVALENT"
            and matrix.get("disagreements") == 0
            and isinstance(matrix.get("checked"), int)
            and matrix["checked"] >= int(matrix.get("threshold") or 70)):
        opa = (data.get("opa") or {}).get("version", "?").splitlines()[0]
        return {"status": "PROVEN",
                "detail": f"{matrix['checked']}/{matrix['checked']} agree "
                          f"vs {opa} ({os.path.basename(path)})",
                "artifact": os.path.basename(path)}
    return {"status": "OPEN",
            "detail": f"verdict={data.get('verdict')} "
                      f"disagreements={matrix.get('disagreements')}",
            "close": CLOSE_COMMANDS["G4b-equivalence"]}


def check_g4b_shadow(path: str | None) -> dict:
    if path is None:
        return {"status": "OPEN",
                "detail": "no shadow-audit artifact — the shadow week has "
                          "not been audited",
                "close": CLOSE_COMMANDS["G4b-shadow"]}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "OPEN", "detail": f"unreadable: {exc!r}",
                "close": CLOSE_COMMANDS["G4b-shadow"]}
    verdict = data.get("verdict")
    if verdict == "READY-FOR-CUTOVER":
        return {"status": "PROVEN",
                "detail": f"zero disagreements over {data.get('period_days')} "
                          f"day(s), {data.get('runs_scanned')} run(s) "
                          f"({os.path.basename(path)})",
                "artifact": os.path.basename(path)}
    if verdict == "DISAGREEMENTS-FOUND":
        return {"status": "OPEN",
                "detail": f"{data.get('disagreements')} shadow disagreement(s) "
                          f"in the window — investigate before cutover",
                "close": "fix the drift (R-021), rerun the window, then "
                         "python3 -m factory.shadowaudit"}
    return {"status": "OPEN",
            "detail": f"verdict={verdict} "
                      f"({data.get('runs_scanned', 0)} run(s), "
                      f"{data.get('period_days', 0)} day(s) observed)",
            "close": CLOSE_COMMANDS["G4b-shadow"]}


def check_g4d(path: str | None) -> dict:
    if path is None:
        return {"status": "OPEN",
                "detail": "no g4d-fixture-pr-*.md — the fixture pair was "
                          "never run against live CI",
                "close": CLOSE_COMMANDS["G4d"]}
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return {"status": "OPEN", "detail": f"unreadable: {exc!r}",
                "close": CLOSE_COMMANDS["G4d"]}
    missing = [label for pattern, label in
               ((re.compile(p, re.MULTILINE), label)
                for p, label in G4D_MARKERS)
               if not pattern.search(text)]
    if missing:
        return {"status": "OPEN",
                "detail": "evidence markers missing: " + "; ".join(missing),
                "close": CLOSE_COMMANDS["G4d"]}
    return {"status": "PROVEN",
            "detail": f"{os.path.basename(path)}: fixture pair + required "
                      f"check recorded",
            "artifact": os.path.basename(path)}


def verify(live_dir: str) -> dict:
    """The whole board as a pure dict (tests call this directly)."""
    g4a = check_g4a(latest(live_dir, "g4a-e2e-oidc-*.jsonl"))
    g4c = check_g4c(latest(live_dir, "g4c-e2e-sandbox-*.jsonl"))
    g4b_eq = check_g4b_equivalence(
        latest(live_dir, "g4b-policy-equivalence-*.json"))
    g4b_shadow = check_g4b_shadow(
        latest(live_dir, "g4b-shadow-audit-*.json"))
    g4d = check_g4d(latest(live_dir, "g4d-fixture-pr-*.md"))
    g4b = "PROVEN" if g4b_eq["status"] == "PROVEN" \
        and g4b_shadow["status"] == "PROVEN" else \
        ("PARTIAL" if "PROVEN" in (g4b_eq["status"], g4b_shadow["status"])
         else "OPEN")
    items = {
        "G4a-keycloak": g4a,
        "G4b-opa": {"status": g4b,
                    "detail": f"equivalence: {g4b_eq['detail']} | "
                              f"shadow: {g4b_shadow['detail']}",
                    "subchecks": {"equivalence": g4b_eq,
                                  "shadow": g4b_shadow}},
        "G4c-sandbox": g4c,
        "G4d-ci-scan": g4d,
    }
    closed = all(item["status"] == "PROVEN" for item in items.values())
    return {"board": "CLOSED" if closed else "OPEN", "items": items}


def _print_board(board: dict) -> None:
    width = max(len(name) for name in board["items"])
    for name, item in board["items"].items():
        mark = {"PROVEN": "PROVEN", "PARTIAL": "PARTIAL",
                "OPEN": "OPEN  "}[item["status"]]
        print(f"  {name:<{width}}  [{mark}]  {item['detail']}")
        if item["status"] != "PROVEN" and item.get("close"):
            print(f"  {'':<{width}}           close with: {item['close']}")
        for sub_name, sub in (item.get("subchecks") or {}).items():
            if sub["status"] != "PROVEN":
                print(f"  {'':<{width}}           ({sub_name}: {sub['status']}"
                      f" — {sub['detail']})")
                if sub.get("close"):
                    print(f"  {'':<{width}}           ({sub_name} closes with:"
                          f" {sub['close']})")
    print(f"\nboard: {board['board']}")
    if board["board"] != "CLOSED":
        print("the loop is not closed; the items above name what proves it "
              "(docs/factory/g4-last-mile.md)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="g4-verify",
        description="Verify the G4 board from evidence/live/ artifacts; "
                    "exit 0 only when every item is PROVEN.")
    parser.add_argument("--live-dir",
                        default=os.path.join("evidence", "live"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    board = verify(args.live_dir)
    if args.json:
        print(json.dumps(board, indent=2, sort_keys=True))
    else:
        print("G4 board (from artifacts under "
              f"{os.path.abspath(args.live_dir)}):")
        _print_board(board)
    return 0 if board["board"] == "CLOSED" else 1


if __name__ == "__main__":
    sys.exit(main())