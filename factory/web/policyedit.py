"""Editing policy from the browser — a two-step, backed-up, audited write.

Policy is the factory's constitution: `factory/policy/*.json` decides what an
agent may do. Letting a textarea write it in one click would be the single worst
thing this UI could do, so it does not:

1. **stage** — the proposed text is parsed, the top-level shape is checked, and
   the file *it would write* is chosen from a fixed list. A token is issued and
   a diff is shown next to the change. Nothing has been written yet.
2. **apply** — the token is consumed exactly once, the previous bytes are copied
   into `evidence/ui/backups/`, the file is written, and both hashes go into
   `evidence/ui/audit.jsonl`.
3. **revert** — any backup can be restored by name, which is also audited.

JSON that does not parse is refused at staging time; there is no state in which
a bad edit reaches the disk. Staged text expires: a token is good for one apply
and only for the file it was staged against.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import secrets
import time

POLICY_DIR = os.path.join("factory", "policy")
UI_DIR = os.path.join("evidence", "ui")
STAGE_DIR = os.path.join(UI_DIR, "staging")
BACKUP_DIR = os.path.join(UI_DIR, "backups")
MAX_BYTES = 200_000
#: the only files this module will ever write, and only when they exist
ALLOWED = ("admission.json", "budget.json", "paths.json", "stages.json", "tools.json")
#: shapes that are structurally meaningful per file. budget.json is not a list
#: of policy entries: it is one number and a warning fraction, so demanding a
#: "policies" key from it made that file impossible to save (found by the
#: end-to-end pass, which tried to stage every file the editor offers).
REQUIRED_KEYS = {
    "admission.json": ("policies",),
    "budget.json": ("default_token_budget",),
    "paths.json": ("policies",),
    "stages.json": ("policies",),
    "tools.json": ("policies",),
}
#: files whose required key is a list of policy entries
LIST_FILES = ("admission.json", "paths.json", "stages.json", "tools.json")


class PolicyError(ValueError):
    """A refusal with a reason a person can act on."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _path(root: str, name: str) -> str:
    if name not in ALLOWED:
        raise PolicyError(f"{name!r} is not a policy file this UI may write")
    return os.path.join(root, POLICY_DIR, name)


def read(root: str, name: str) -> str:
    with open(_path(root, name), encoding="utf-8") as fh:
        return fh.read()


def validate(name: str, text: str) -> dict:
    """Parse and shape-check. Raises PolicyError with the reason otherwise."""
    if name not in ALLOWED:
        raise PolicyError(f"{name!r} is not a policy file this UI may write")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise PolicyError(f"refused: {len(text)} bytes is larger than {MAX_BYTES}")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PolicyError(f"not valid JSON: {exc.msg} at line {exc.lineno} "
                          f"column {exc.colno}") from exc
    if not isinstance(parsed, dict):
        raise PolicyError("the top level must be an object")
    for key in REQUIRED_KEYS.get(name, ()):
        if key not in parsed:
            raise PolicyError(f"missing required key {key!r}")
        if name in LIST_FILES and not isinstance(parsed[key], list):
            raise PolicyError(f"{key!r} must be a list")
    if name == "budget.json":
        budget = parsed["default_token_budget"]
        if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
            raise PolicyError(f"default_token_budget must be a positive integer, got {budget!r}")
    for entry in parsed.get("policies", []):
        if not isinstance(entry, dict):
            raise PolicyError("every entry in 'policies' must be an object")
        for field in ("id", "effect"):
            if not entry.get(field):
                raise PolicyError(f"a policy entry is missing {field!r}: {entry!r}")
        # the engine's vocabulary, not a guess (factory/runner/policy.py)
        if entry.get("effect") not in ("allow", "deny", "escalate"):
            raise PolicyError(
                f"effect must be allow, deny or escalate, got {entry.get('effect')!r}")
    return {"parsed": parsed, "entries": _entries(text)}


def diff(name: str, current: str, proposed: str) -> str:
    lines = difflib.unified_diff(current.splitlines(), proposed.splitlines(),
                                 fromfile=f"{name} (on disk)", tofile=f"{name} (proposed)",
                                 lineterm="", n=3)
    return "\n".join(lines) or "no textual change"


def stage(root: str, name: str, text: str, actor: str = "ui") -> dict:
    """Validate + hold a proposed edit. Nothing is written outside evidence/ui."""
    _path(root, name)  # name check
    checked = validate(name, text)
    current = read(root, name)
    token = secrets.token_hex(12)
    record = {"token": token, "name": name, "actor": actor,
              "staged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "before_sha": _sha(current), "after_sha": _sha(text),
              "before_bytes": len(current), "after_bytes": len(text),
              "entries_before": _entries(current), "entries_after": checked["entries"],
              "diff": diff(name, current, text), "text": text}
    os.makedirs(os.path.join(root, STAGE_DIR), exist_ok=True)
    with open(os.path.join(root, STAGE_DIR, f"{token}.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
    return {k: v for k, v in record.items() if k != "text"}


def _entries(text: str) -> int | None:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    if "policies" in parsed and isinstance(parsed["policies"], list):
        return len(parsed["policies"])
    return 1 if "default_token_budget" in parsed else None


def apply(root: str, token: str, actor: str = "ui") -> dict:
    """Consume a staged edit: back up, write, audit. One token, one write."""
    path = os.path.join(root, STAGE_DIR, f"{token}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError("unknown or expired staging token") from exc
    name, text = record["name"], record["text"]
    target = _path(root, name)
    current = read(root, name)
    if _sha(current) != record["before_sha"]:
        raise PolicyError("the file changed after this edit was staged — review it again")
    validate(name, text)  # re-validate: staging is a promise, apply is the check
    os.makedirs(os.path.join(root, BACKUP_DIR), exist_ok=True)
    backup = f"{name}.{record['before_sha'][:10]}.json"
    with open(os.path.join(root, BACKUP_DIR, backup), "w", encoding="utf-8") as fh:
        fh.write(current)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.remove(path)
    _audit(root, {"event": "policy.apply", "file": name, "actor": actor,
                  "before_sha": record["before_sha"], "after_sha": _sha(text),
                  "backup": backup, "entries_before": record["entries_before"],
                  "entries_after": record["entries_after"]})
    return {"file": name, "backup": backup, "after_sha": _sha(text)}


def backups(root: str) -> list[dict]:
    """Every backup, newest first.

    Newest by modification time, not by name: a backup is named after the sha of
    the bytes it replaced, so sorting by name ordered them by a hash — the list
    looked shuffled, and "the newest backup" was whichever hash won.
    """
    base = os.path.join(root, BACKUP_DIR)
    out = []
    names = os.listdir(base) if os.path.isdir(base) else []
    for name in names:
        full = os.path.join(base, name)
        out.append({"name": name, "bytes": os.path.getsize(full),
                    "mtime": os.path.getmtime(full),
                    "file": name.split(".")[0] + ".json"})
    return sorted(out, key=lambda item: item["mtime"], reverse=True)


def revert(root: str, backup: str, actor: str = "ui") -> dict:
    base = os.path.join(root, BACKUP_DIR)
    if os.sep in backup or "/" in backup or not backup.endswith(".json"):
        raise PolicyError("not a backup name")
    full = os.path.join(base, backup)
    if not os.path.isfile(full):
        raise PolicyError(f"no backup named {backup!r}")
    name = backup.split(".")[0] + ".json"
    target = _path(root, name)
    with open(full, encoding="utf-8") as fh:
        text = fh.read()
    validate(name, text)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(text)
    _audit(root, {"event": "policy.revert", "file": name, "actor": actor,
                  "restored_from": backup, "after_sha": _sha(text)})
    return {"file": name, "restored_from": backup}


def _audit(root: str, event: dict) -> None:
    path = os.path.join(root, UI_DIR, "audit.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    event = dict(event, ts=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()))
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True) + "\n")


def audit(root: str, limit: int = 100) -> list[dict]:
    path = os.path.join(root, UI_DIR, "audit.jsonl")
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        return []
    return list(reversed(out))[:limit]
