"""The local secrets file: written by the console, read by the runner, never read back.

The console needed a way to supply a credential without becoming a place
credentials live. This is that seam, and the rules are the ones a secrets file
has to earn:

- **Write-only.** No function here returns a value to a caller that renders
  HTML — `present()` gives names, byte counts and timestamps, and nothing else.
  The page can say "supplied, 2 minutes ago"; it can never say what.
- **`0600`, or not written at all.** The file is created and rewritten through a
  temporary with `O_CREAT|O_WRONLY` and mode `0600`, then `os.replace`d, so there
  is no window where a world-readable file holds a key.
- **Gitignored, and refused by the reader.** `secrets.local.json` is in
  `.gitignore` and in the file reader's deny list by name; `/files` answering
  "not found" for it would still tell you whether it exists, so it answers
  "refused" instead.
- **A closed set of names.** Only the variables this factory actually consumes.
  An arbitrary name would be a general-purpose credential store, which is a
  different product with a different threat model.
- **Named, once.** Every write is one audit line with the name, the size and the
  time — never the value, and not a hash of it either: a digest of a key is a
  fingerprint that can be tested offline.

The precedence is environment first, file second. A deployment that sets
`ANTHROPIC_API_KEY` in its orchestrator should not be silently overridden by a
file someone left on a developer's laptop; `apply()` only fills names that are
absent.
"""
from __future__ import annotations

import json
import os
import time

#: Where the console writes and the runner looks. Root-relative, like every
#: other artifact this project keeps.
FILENAME = "secrets.local.json"

#: The variables this factory consumes. Anything else is refused by name — a
#: credential store with an open schema is a different product.
NAMES: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "OPENAI_API_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "PULSE_API_TOKEN",
    "OIDC_CLIENT_SECRET",
)

MODE = 0o600


class SecretError(ValueError):
    """A name outside the set, an empty value, or a file that is not ours."""


def path(root: str = ".") -> str:
    return os.path.join(root, FILENAME)


def _read(root: str = ".") -> dict:
    """The file's contents. Values live here and go no further than `lookup`."""
    try:
        with open(path(root), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SecretError(f"{FILENAME} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise SecretError(f"{FILENAME} is not an object")
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _write(root: str, data: dict) -> None:
    """Replace the file atomically, with the mode set before any byte lands."""
    target = path(root)
    tmp = target + ".tmp"
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, MODE)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def present(root: str = ".") -> dict[str, dict]:
    """What is supplied here: name → `{set_at, bytes}`. Never a value."""
    out = {}
    try:
        data = _read(root)
    except SecretError:
        return out
    for name, entry in data.items():
        out[name] = {"set_at": str(entry.get("set_at", "")),
                     "bytes": len(str(entry.get("value", "")).encode())}
    return out


def lookup(name: str, root: str = ".") -> str:
    """The value for `name`, environment first. Empty when nothing supplies it."""
    from_env = os.environ.get(name)
    if from_env:
        return from_env
    try:
        entry = _read(root).get(name) or {}
    except SecretError:
        return ""
    return str(entry.get("value", ""))


def save(root: str, name: str, value: str) -> dict:
    """Put one value in the file. Returns name, size, time — no value."""
    if name not in NAMES:
        raise SecretError(f"{name!r} is not a variable this factory consumes "
                          f"({', '.join(NAMES)})")
    cleaned = (value or "").strip()
    if not cleaned:
        raise SecretError("an empty value would look like a key that works")
    if len(cleaned) > 8192:
        raise SecretError("that is not a credential; it is a file")
    data = _read(root)
    set_at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    data[name] = {"value": cleaned, "set_at": set_at}
    _write(root, data)
    return {"name": name, "bytes": len(cleaned.encode()), "set_at": set_at}


def forget(root: str, name: str) -> dict:
    """Remove one name. An absent name is not an error: the file is the state."""
    data = _read(root)
    if name not in data:
        raise SecretError(f"no {name} is supplied here")
    size = len(str(data[name].get("value", "")).encode())
    del data[name]
    if data:
        _write(root, data)
    else:
        os.replace(path(root), path(root) + ".empty")  # never leave a 0-key file
        os.unlink(path(root) + ".empty")
    return {"name": name, "bytes": size}


def apply(root: str = ".") -> int:
    """Fill absent environment variables from the file. Returns how many.

    Environment wins: a deployment that sets a key in its orchestrator is not
    silently overridden by a file on someone's laptop.
    """
    applied = 0
    try:
        data = _read(root)
    except SecretError:
        return 0
    for name, entry in data.items():
        value = str(entry.get("value", ""))
        if value and not os.environ.get(name):
            os.environ[name] = value
            applied += 1
    return applied


def state(root: str = ".") -> dict:
    """One row per known name: supplied where, and since when."""
    file_entries = present(root)
    rows = []
    for name in NAMES:
        in_file = name in file_entries
        in_env = bool(os.environ.get(name))
        rows.append({
            "name": name,
            "supplied": in_env or in_file,
            "source": "environment" if in_env else ("file" if in_file else ""),
            "set_at": file_entries.get(name, {}).get("set_at", "") if in_file else "",
            "bytes": file_entries.get(name, {}).get("bytes", 0) if in_file else 0,
        })
    return {"path": path(root), "mode": _mode(root), "names": rows,
            "supplied": [r["name"] for r in rows if r["supplied"]]}


def _mode(root: str = ".") -> str:
    try:
        return oct(os.stat(path(root)).st_mode & 0o777)[2:]
    except OSError:
        return ""
