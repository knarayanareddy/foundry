"""Editing files from the browser — a two-step, backed-up, audited write.

It began as the policy editor, and policy is still its most dangerous family:
`factory/policy/*.json` decides what an agent may do. The same machinery now
carries the other files this console may write — a ticket the gate will accept,
and (next) the provider profile and the local secrets file — because a second
write path would be a second set of rules about what may be written, and those
rules are the whole point of this module.

What may be written is a whitelist of path patterns, and each pattern carries
the check its family needs: policy is parsed and shape-checked, a ticket is
checked against the same rule the runner's gate 0 applies. A path outside the
whitelist is refused before anything is staged.

The three steps, unchanged:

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
import fnmatch
import hashlib
import json
import os
import re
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

#: Every file this module may write, as (pattern, family, may_create). A bare
#: name that is in `ALLOWED` still resolves to `factory/policy/<name>`, so the
#: policy editor's contract did not move when this list appeared.
TARGETS: tuple[tuple[str, str, bool], ...] = (
    ("factory/policy/*.json", "policy", False),
    ("tickets/ticket-*.md", "ticket", True),
)

#: The ticket headings the runner's gate 0 demands (`runner.ticket_problems`),
#: plus the ones this form will not save without. The form is stricter than the
#: gate on purpose: a ticket that satisfies the heading test but has no checkable
#: criterion is exactly the run that ends `agent-needs-help`.
TICKET_SECTIONS = ("## What/Why", "## Acceptance criteria", "## Must not break")


class PolicyError(ValueError):
    """A refusal with a reason a person can act on."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _target(name: str) -> tuple[str, str, bool]:
    """Resolve a name to (repo-relative path, family, may_create).

    Two shapes are accepted: a bare policy file name (the editor's original
    contract) and a repo-relative path that matches the whitelist. Anything
    else — a traversal, an absolute path, a second separator in the name — is
    refused here, so no caller can reach it by accident.
    """
    if name in ALLOWED:
        return f"{POLICY_DIR}/{name}", "policy", False
    bad = (not name or os.path.isabs(name) or ".." in name.replace("\\", "/").split("/")
           or "\\" in name)
    if not bad:
        for pattern, family, may_create in TARGETS:
            if fnmatch.fnmatch(name, pattern) and "/" not in name.split("/", 1)[1]:
                return name, family, may_create
    raise PolicyError(f"{name!r} is not a file this UI may write")


def _path(root: str, name: str) -> str:
    rel, _family, _create = _target(name)
    return os.path.join(root, rel)


def exists(root: str, name: str) -> bool:
    return os.path.isfile(_path(root, name))


def read(root: str, name: str) -> str:
    """The bytes on disk, or "" for a target that may be created and is not."""
    path = _path(root, name)
    if not os.path.isfile(path):
        _rel, _family, may_create = _target(name)
        if may_create:
            return ""
        raise PolicyError(f"{name!r} is not on disk")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def validate(name: str, text: str) -> dict:
    """Parse and shape-check. Raises PolicyError with the reason otherwise."""
    _rel, family, _may_create = _target(name)
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise PolicyError(f"refused: {len(text)} bytes is larger than {MAX_BYTES}")
    if family == "ticket":
        return _validate_ticket(text)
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


#: One checkable criterion, as the ticket standard draws it.
_CRITERION = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s*\S", re.M)
#: Any non-empty bullet or line under a heading.
_BULLET = re.compile(r"^\s*(?:[-*]|\d+\.)\s*\S", re.M)


def _sections(text: str) -> dict[str, str]:
    """`## Heading` → the text under it, so a check can look at one section."""
    out: dict[str, str] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("## "):
            current = line.strip().lower()
            out[current] = ""
        elif current:
            out[current] += line + "\n"
    return out


def _section_text(text: str, heading: str) -> str:
    return _sections(text).get(heading.lower(), "").strip()


def ticket_problems(text: str) -> list[str]:
    """Everything that would make this a ticket the factory cannot use.

    The two headings come from the runner itself — `runner.ticket_problems` is
    the gate's own rule, imported rather than retyped — and the rest is what the
    ticket standard asks for in prose and nobody was checking: a heading with no
    checkable criterion under it is how a run ends up waiting for a person.
    """
    from factory.runner.runner import ticket_problems as gate_problems

    out = list(gate_problems(text))
    if "## What/Why".lower() not in text.lower():
        out.append("## What/Why")
    if _sections(text) and "## What/Why".lower() not in out \
            and not _section_text(text, "## What/Why"):
        out.append("something under ## What/Why — the problem, in words")
    body = _sections(text)
    criteria = body.get("## acceptance criteria", "")
    if "## Acceptance criteria" not in out and not _CRITERION.search(criteria):
        out.append("at least one `- [ ]` criterion under ## Acceptance criteria")
    must = body.get("## must not break", "")
    if "## Must not break" not in out and not _BULLET.search(must):
        out.append("at least one `- item` under ## Must not break")
    allowed = body.get("## allowed files", "")
    if "## allowed files" in body and not _BULLET.search(allowed):
        out.append("## Allowed files is empty — give it a path or remove the heading")
    return out


def _validate_ticket(text: str) -> dict:
    if not text.strip():
        raise PolicyError("an empty ticket is not a ticket")
    if not text.lstrip().startswith("# "):
        raise PolicyError("a ticket starts with a `# title` line")
    problems = ticket_problems(text)
    if problems:
        raise PolicyError("the gate would refuse this: " + "; ".join(problems))
    return {"parsed": {"sections": len(_sections(text))}, "entries": None}


def diff(name: str, current: str, proposed: str) -> str:
    before = f"{name} (on disk)" if current else f"{name} (not on disk yet)"
    lines = difflib.unified_diff(current.splitlines() if current else [],
                                 proposed.splitlines(),
                                 fromfile=before, tofile=f"{name} (proposed)",
                                 lineterm="", n=3)
    return "\n".join(lines) or "no textual change"


def stage(root: str, name: str, text: str, actor: str = "ui") -> dict:
    """Validate + hold a proposed edit. Nothing is written outside evidence/ui."""
    _rel, family, may_create = _target(name)
    checked = validate(name, text)
    creating = not exists(root, name)
    if creating and not may_create:
        raise PolicyError(f"no {name!r} on disk, and this UI may not create it")
    current = "" if creating else read(root, name)
    token = secrets.token_hex(12)
    record = {"token": token, "name": name, "actor": actor, "family": family,
              "creating": creating,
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
    family = record.get("family", "policy")
    creating = bool(record.get("creating"))
    target = _path(root, name)
    current = "" if creating else read(root, name)
    if not creating and _sha(current) != record["before_sha"]:
        raise PolicyError("the file changed after this edit was staged — review it again")
    validate(name, text)  # re-validate: staging is a promise, apply is the check
    backup = ""
    if not creating:
        os.makedirs(os.path.join(root, BACKUP_DIR), exist_ok=True)
        backup = f"{os.path.basename(name).split('.')[0]}.{record['before_sha'][:10]}.json"
        with open(os.path.join(root, BACKUP_DIR, backup), "w", encoding="utf-8") as fh:
            fh.write(current)
        # which file these bytes came from, so a revert knows where to put them
        # back. A backup used to be named after a policy file and nothing else;
        # once tickets could be edited, the name stopped carrying the path.
        with open(os.path.join(root, BACKUP_DIR, backup + ".src"), "w",
                  encoding="utf-8") as fh:
            fh.write(name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        with open(target, "x" if creating else "w", encoding="utf-8") as fh:
            fh.write(text)
    except FileExistsError as exc:
        raise PolicyError("a file appeared at that path after this was staged — "
                          "nothing was written") from exc
    os.remove(path)
    _audit(root, {"event": ("ticket.create" if creating and family == "ticket"
                           else "policy.apply"), "file": name, "family": family,
                  "created": creating, "actor": actor,
                  "before_sha": record["before_sha"], "after_sha": _sha(text),
                  "backup": backup, "entries_before": record["entries_before"],
                  "entries_after": record["entries_after"]})
    return {"file": name, "backup": backup, "after_sha": _sha(text), "created": creating}


def _source_of(root: str, backup: str) -> str:
    """Which file a backup holds the old bytes of.

    New backups say so in a `.src` sidecar; a backup taken before that existed
    is a policy file whose name is the first segment, which is still the truth
    for every one of them.
    """
    sidecar = os.path.join(root, BACKUP_DIR, backup + ".src")
    if os.path.isfile(sidecar):
        with open(sidecar, encoding="utf-8") as fh:
            return fh.read().strip()
    return backup.split(".")[0] + ".json"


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
        if not name.endswith(".json") or name.endswith(".src.json"):
            continue
        full = os.path.join(base, name)
        out.append({"name": name, "bytes": os.path.getsize(full),
                    "mtime": os.path.getmtime(full),
                    "file": _source_of(root, name)})
    return sorted(out, key=lambda item: item["mtime"], reverse=True)


def revert(root: str, backup: str, actor: str = "ui") -> dict:
    base = os.path.join(root, BACKUP_DIR)
    if os.sep in backup or "/" in backup or not backup.endswith(".json"):
        raise PolicyError("not a backup name")
    full = os.path.join(base, backup)
    if not os.path.isfile(full):
        raise PolicyError(f"no backup named {backup!r}")
    name = _source_of(root, backup)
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


def note(root: str, event: dict) -> None:
    """Write one audited fact that is not an edit — an upload, a deletion.

    The inbox does not change a policy file, but it does change what this
    machine holds, and the audit log is where this console says so.
    """
    _audit(root, event)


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
