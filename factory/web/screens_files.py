"""Reading files from this box, and receiving them.

The console could show you a run and not a single byte of the machine it ran on.
This screen is the medium it was missing: a path bar that reads what is actually
on the device, and an inbox that accepts a file from the browser.

Two rules hold it together.

**The reader reads, and never runs.** Nothing here executes a file, imports it,
or hands it to a job. An uploaded file is bytes in `evidence/ui/inbox/` with a
sha in the audit log; the only way it reaches the factory is a job that names it,
and every job's argv is fixed.

**What must never be read is refused where it is found.** The device is readable
on purpose — this is a local, single-user tool and the reader is only useful if
it can see the whole of a machine. But a credential file does not become less of
a credential because a person typed the path, so `DENY` wins over any request:
private keys, `.netrc`, `.git-credentials`, cloud configs, `.env` files and the
local secrets file the console will write. The refusal says what it was and why,
rather than pretending the file is missing.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import pwd  # noqa: F401  (kept for the permissions line on POSIX)
import re
import shutil
import time

from .components import a, button, cell, empty, esc, head, main_cell, num, panel, pre, raw, row, table, tag, toolbar
from .fmt import ago, count

#: 8 MB in, 20 files held. A file is not evidence until it is read, and an inbox
#: that can grow without limit is a disk-filler with a friendly name.
MAX_UPLOAD = 8 * 1024 * 1024
INBOX_LIMIT = 20
#: How much of a text file is rendered. The rest is one click away, not silently
#: dropped: the page says how many bytes it left alone.
TEXT_CAP = 256 * 1024
RAW_CAP = 16 * 1024 * 1024

INBOX = os.path.join("evidence", "ui", "inbox")

#: Names that are a credential by existing.
DENY_FILES = ("secrets.local.json", ".netrc", ".git-credentials", ".env",
              "id_rsa", "id_ed25519", "id_ecdsa", "kubeconfig")
DENY_GLOBS = ("*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", ".env.*")
#: Directories that only ever hold secrets.
DENY_DIRS = (".ssh", ".aws", ".gnupg", ".kube", "gcloud", ".docker")
#: Virtual files that would hand over another process's environment or memory.
DENY_PROC = re.compile(r"^/proc/(?:self|thread-self|\d+)/(?:environ|mem|kmem|maps)$")


class Refused(Exception):
    """A path this console will not read, and the sentence that says why."""


def why_denied(path: str) -> str:
    """The reason, or "" if the path is allowed. Checked on the *resolved* path."""
    real = os.path.realpath(path)
    name = os.path.basename(real)
    if DENY_PROC.match(real):
        return "another process's environment or memory is not a file to browse"
    if name in DENY_FILES or any(fnmatch.fnmatch(name, g) for g in DENY_GLOBS):
        return f"{esc(name)} is a credential by name, and this reader refuses those"
    parts = set(real.split(os.sep))
    if parts & set(DENY_DIRS):
        return "that directory only holds credentials"
    if real.endswith(os.path.join(".git", "config")):
        return "a git config can carry an access token"
    if real.endswith(os.path.join(".config", "gcloud")):
        return "that directory only holds credentials"
    return ""


def resolve(raw: str, root: str = ".") -> str:
    """A path from a URL to a real one, or Refused.

    Relative paths resolve against the repository root — the console's own idea
    of "here" — and absolute ones are taken as the person wrote them, because the
    whole device is the point. Both go through `realpath`, so `..` cannot be used
    to name something the deny list would otherwise have caught.
    """
    text = (raw or "").strip()
    if not text:
        raise Refused("no path given")
    if "\x00" in text:
        raise Refused("a path with a NUL byte is not a path")
    text = os.path.expanduser(text)
    candidate = text if os.path.isabs(text) else os.path.join(root, text)
    real = os.path.realpath(candidate)
    reason = why_denied(real)
    if reason:
        raise Refused(reason)
    return real


def human(n: int) -> str:
    """A size a person reads at a glance, for the one number that is a limit."""
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MB"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.0f} KB"
    return f"{n} bytes"


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def looks_textual(path: str) -> bool:
    """Text if the first bytes are valid UTF-8 and contain no NUL."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8192)
    except OSError:
        return False
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def read_text(path: str, cap: int = TEXT_CAP) -> tuple[str, bool]:
    """The first `cap` bytes as text, and whether there was more."""
    with open(path, "rb") as fh:
        body = fh.read(cap + 1)
    more = len(body) > cap
    return body[:cap].decode("utf-8", "replace"), more


def entries(path: str) -> list[dict]:
    """A directory's contents: directories first, then a name sort."""
    out = []
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        try:
            stat = os.stat(full)
        except OSError:
            out.append({"name": name, "dir": os.path.isdir(full), "size": None,
                        "mtime": None, "link": os.path.islink(full)})
            continue
        out.append({"name": name, "dir": os.path.isdir(full), "size": stat.st_size,
                    "mtime": stat.st_mtime, "link": os.path.islink(full)})
    out.sort(key=lambda item: (not item["dir"], item["name"].lower()))
    return out


# ── the inbox ──────────────────────────────────────────────────────────────
def inbox(root: str = ".") -> str:
    return os.path.join(root, INBOX)


def safe_name(name: str) -> str:
    """A file name that cannot become a path: no separators, no leading dots."""
    base = os.path.basename((name or "").replace("\\", "/"))
    base = re.sub(r"[\x00-\x1f]", "", base).strip().lstrip(".")
    base = re.sub(r"[/\\]", "-", base)
    return base[:120] or "dropped-file"


def stored(root: str = ".") -> list[dict]:
    base = inbox(root)
    out = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        full = os.path.join(base, name)
        if not os.path.isfile(full):
            continue
        stat = os.stat(full)
        out.append({"name": name, "bytes": stat.st_size, "mtime": stat.st_mtime})
    return sorted(out, key=lambda item: item["mtime"], reverse=True)


def store(root: str, name: str, data: bytes) -> dict:
    """Put bytes in the inbox, refusing what would hurt: size, count, emptiness."""
    if len(data) > MAX_UPLOAD:
        raise Refused(f"that file is {count(len(data))} bytes ({human(len(data))}); "
                      f"the inbox takes files up to {human(MAX_UPLOAD)}")
    if not data:
        raise Refused("an empty file carries nothing to read")
    held = stored(root)
    if len(held) >= INBOX_LIMIT:
        raise Refused(f"the inbox holds {INBOX_LIMIT} files already — delete one first "
                      f"(the oldest is {esc(held[-1]['name'])})")
    base = inbox(root)
    os.makedirs(base, exist_ok=True)
    clean = safe_name(name)
    stem, ext = os.path.splitext(clean)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    target = os.path.join(base, f"{stamp}-{clean}")
    n = 2
    while os.path.exists(target):                       # never overwrite
        target = os.path.join(base, f"{stamp}-{stem}-{n}{ext}")
        n += 1
    with open(target, "xb") as fh:
        fh.write(data)
    return {"name": os.path.basename(target), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def remove(root: str, name: str) -> dict:
    """Delete one inbox file, by name, never by path."""
    clean = safe_name(name)
    if clean != name:
        raise Refused("that is not a name in the inbox")
    full = os.path.join(inbox(root), clean)
    if not os.path.isfile(full):
        raise Refused(f"no file named {esc(clean)} in the inbox")
    size = os.path.getsize(full)
    os.remove(full)
    return {"name": clean, "bytes": size}


# ── the screen ─────────────────────────────────────────────────────────────
def _callout(notice: str = "", error: str = "") -> str:
    out = ""
    if error:
        out += f'<div class="callout bad" role="alert"><b>Refused.</b> {error}</div>'
    if notice:
        out += f'<div class="callout ok" role="status">{esc(notice)}</div>'
    return out


def _pathbar(path: str, query: str, next_up: str, is_dir: bool = False) -> str:
    field = ('<input type="text" name="q" class="narrow" ' if is_dir else
             '<input type="hidden" name="q" value="" ')
    return (toolbar(
        '<form method="get" action="/files" class="row grow">'
        f'<input type="text" name="path" class="grow" value="{esc(path)}" '
        'aria-label="A path on this device" spellcheck="false" '
        'placeholder="/var/log/thing.log or tickets/…">'
        + (f'{field}value="{esc(query)}" placeholder="filter" '
           'aria-label="Filter these names">' if is_dir
           else '<input type="hidden" name="q" value="">')
        + '<button class="btn" type="submit">Read</button>'
        + (f'<a class="btn ghost" href="/files?path={esc(next_up)}">Up</a>' if next_up else "")
        + "</form>",
        '<div class="seg"><a href="/files">Inbox</a>'
        f'<a href="/files?path={esc(path or ".")}" aria-current="true">'
        f'{"This directory" if is_dir else "This file"}</a></div>'))


def _listing(path: str, query: str) -> str:
    items = entries(path)
    if query:
        needle = query.lower()
        items = [i for i in items if needle in i["name"].lower()]
    rows = []
    for item in items:
        full = os.path.join(path, item["name"])
        name = item["name"] + ("/" if item["dir"] else "")
        size = "-" if item["dir"] or item["size"] is None else count(item["size"])
        rows.append(row(
            raw(f'<a class="cell-main" href="/files?path={esc(full)}">{esc(name)}</a>'
                + ('<span class="cell-sub">directory</span>' if item["dir"] else "")),
            cell(size, "num"),
            cell(ago(time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                   time.gmtime(item["mtime"]))) if item["mtime"] else "-",
                 "dim nowrap"),
            raw(tag("symlink", "plain") if item["link"] else ""),
        ))
    return panel(f"{path}",
                 table([("name", ""), ("bytes", "num"), ("modified", ""), ("", "")],
                       rows, scroll=True,
                       empty="nothing here" + (f' matching “{esc(query)}”' if query else "")),
                 flush=True,
                 meta=f"{count(len(rows))} of {count(len(entries(path)))} entries")


def _file(path: str) -> str:
    stat = os.stat(path)
    meta = [
        ("path", f"<code>{esc(path)}</code>"),
        ("bytes", count(stat.st_size)),
        ("modified", ago(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)))),
        ("mode", oct(stat.st_mode & 0o777)[2:]),
        ("sha256", f"<code>{esc(sha256(path))}</code>"),
    ]
    kind = "text" if looks_textual(path) else "binary"
    body = ""
    if kind == "text":
        text, more = read_text(path)
        body = pre(text) + (f'<div class="hint">showing the first {count(TEXT_CAP)} '
                            f"bytes of {count(stat.st_size)} — "
                            f'<a data-hard href="/files/raw?path={esc(path)}">download the '
                            f"whole file</a></div>" if more else "")
    else:
        body = ('<div class="body"><p class="muted">Not text: no preview is shown '
                'rather than a page of replacement characters. The hash above is of '
                'the whole file.</p>'
                f'<a class="btn" data-hard href="/files/raw?path={esc(path)}">Download</a></div>')
    rows = "".join(f'<div class="mrow"><span class="mk">{esc(k)}</span>'
                   f'<span class="mv">{v}</span></div>' for k, v in meta)
    return (panel(os.path.basename(path), f'<div class="body">{rows}'
                 f'<div class="mt12">{body}</div></div>',
                 meta=f"{kind} · {count(stat.st_size)} bytes",
                 action=f'<a class="btn sm" data-hard '
                        f'href="/files/raw?path={esc(path)}">Download</a>'))


def _inbox_panel(root: str) -> str:
    held = stored(root)
    rows = []
    for item in held:
        full = os.path.join(inbox(root), item["name"])
        rows.append(row(
            main_cell(item["name"], f'{count(item["bytes"])} bytes'),
            cell(ago(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(item["mtime"]))),
                 "dim nowrap"),
            raw(f'<a class="btn sm" href="/files?path={esc(full)}">Open</a>'
                '<form method="post" action="/files/delete" class="inline">'
                '<input type="hidden" name="ui" value="1">'
                f'<input type="hidden" name="name" value="{esc(item["name"])}">'
                '<button class="btn sm ghost" type="submit">Delete</button></form>'),
        ))
    return panel(
        "Inbox",
        '<form method="post" action="/files/upload" enctype="multipart/form-data" '
        'class="drop"><input type="hidden" name="ui" value="1">'
        '<input type="file" name="file" aria-label="A file to receive" required>'
        '<button class="btn" type="submit">Receive it</button>'
        f'<span class="fhint">Up to {human(MAX_UPLOAD)} a file, {INBOX_LIMIT} files held. '
        "Bytes are stored, hashed and audited; nothing here is executed or imported."
        "</span></form>"
        + table([("file", ""), ("received", ""), ("", "")], rows,
                empty="nothing has been dropped here yet"),
        flush=True, meta=f"{count(len(held))} of {INBOX_LIMIT} held")


def _roots(root: str) -> str:
    here = os.path.realpath(root)
    options = [here, os.path.expanduser("~"), "/tmp", "/"]
    links = []
    for option in options:
        if not os.path.isdir(option):
            continue
        label = option if option != here else f"{option} (this repository)"
        links.append(f'<a class="btn" href="/files?path={esc(option)}">{esc(label)}</a>')
    return panel("Where to look",
                 '<div class="body"><p class="muted">The reader is not sandboxed to the '
                 "repository: you asked for the device, and a log you cannot open is "
                 "not much of a medium. Credentials are refused by name, and the "
                 "refusal says so.</p>"
                 f'<div class="row mt12">{"".join(links)}</div></div>',
                 foot="This console has no login. Bind it to 127.0.0.1 unless the "
                      "machine is one you trust.")


def disabled() -> str:
    """What `/files` says when the operator started with `--no-files`."""
    return ('<div class="files">' + head("Files", "The file reader is switched off on this server.")
            + '<div class="callout"><b>Off by request.</b> This console was started '
            "with <code>--no-files</code>, so no path is read and nothing can be "
            "dropped in. Restart without the flag to use the reader.</div></div>")


def files_screen(root: str = ".", path: str = "", query: str = "",
                 notice: str = "", error: str = "") -> str:
    body = ['<div class="files">', head("Files",
                 "What is on this machine, and what has been dropped into the inbox. "
                 "The reader reads; nothing on this screen is executed.",
                 crumb="Operate / Files",
                 action=a("/evidence", "Evidence files", cls="btn")),
            _callout(notice, error)]
    if not path:
        body += ['<div class="grid g-21 mt16"><div class="grid">',
                 _inbox_panel(root), "</div><div class=\"grid\">",
                 _roots(root), "</div></div>"]
        body.append("</div>")
        return "".join(body)

    try:
        real = resolve(path, root)
    except Refused as exc:
        body.append(_callout("", str(exc)))
        body.append(_roots(root))
        body.append("</div>")
        return "".join(body)

    if not os.path.exists(real):
        body.append(_callout("", f"<code>{esc(real)}</code> is not on this machine"))
        body.append(_roots(root))
        body.append("</div>")
        return "".join(body)

    up = os.path.dirname(real.rstrip(os.sep)) or "/"
    is_dir = os.path.isdir(real)
    body.append(_pathbar(real, query, up if real != "/" else "", is_dir))
    body.append('<div class="mt16">')
    body.append(_file(real) if os.path.isfile(real) else _listing(real, query))
    body.append("</div>")
    body.append("</div>")
    return "".join(body)
