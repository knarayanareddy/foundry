"""The console — a read/write HTTP surface for the whole factory.

Two kinds of request, and the split is the security model:

- **GET** renders a screen from disk. It never mutates anything, and every page
  is recomputed per request, so there is no cache to poison.
- **POST** exists only for four named things: starting a job from the registry,
  reviewing a pasted diff in-process, and staging/applying/reverting a policy
  edit. There is no endpoint that takes a command, and no route that writes
  outside `evidence/ui/` or the five policy files.

Every POST must carry `X-Foundry-Ui: 1` and, when the browser sends one, an
`Origin` that matches the `Host`. That kills the simplest cross-site write
(a form post from another tab) without pretending to be an auth system: like
the evidence server, this is for trusted networks or behind the edge.

Stdlib only. No templates, no framework, no build step.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

from .components import esc

from .. import review as reviewpass
from . import (components, data, fmt, jobs, policyedit, registry, screens,
               screens_files, screens_intake)
from . import (screens_connectors, screens_map, screens_ops, screens_proof,
               screens_setup, screens_stack, screens_style)

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8770
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")

#: Screens whose renderer is `renderer(root)`. Kept at module scope, not inside
#: the handler, so a test can hold it against `registry.DESTINATIONS`: a screen
#: the rail cannot reach is a bug, and so is a destination with no route.
SIMPLE_SCREENS = {
    "deck": screens.deck,
    "anatomy": screens_stack.anatomy,
    "connectors": screens_connectors.connectors,
    "intake": screens_intake.intake,
    "tickets": screens.tickets,
    "gates": screens.gates,
    "access": screens_ops.access,
    "models": screens_ops.models,
    "monitor": screens_ops.monitor,
    "evals": screens_proof.evals,
    "review": screens_proof.review,
    "evidence": screens_proof.evidence,
    "security": screens_proof.security,
    "setup": screens_setup.setup,
    "style": screens_style.style,
}

#: Screens that read a parameter, or have detail routes under them.
SPECIAL_SCREENS = ("runs", "policy", "library", "evidence", "security", "jobs", "map",
                   "files")

#: Every slug this server renders at "/<slug>".
SERVED_SCREENS = tuple(SIMPLE_SCREENS) + SPECIAL_SCREENS
MAX_BODY = 2 * 1024 * 1024
#: a multipart body is a file plus its envelope; the parser caps it here and
#: `screens_files.store` caps the file itself.
MAX_MULTIPART = 8 * 1024 * 1024 + 64 * 1024
#: How much of a refused body is read and discarded so the client can finish
#: sending and read the answer. Past this the connection closes instead.
DRAIN_CAP = 64 * 1024 * 1024


def _ticket_no(raw: str) -> int | None:
    """A ticket number from a query string or a form field, or nothing.

    The number arrives from a URL, so it is a string that has to earn its way to
    an int: digits only, and small enough to be a ticket rather than a probe.
    """
    text = str(raw or "").strip()
    if not text.isdigit() or len(text) > 6 or text == "0":
        return None
    return int(text)


def _profile_names(root: str) -> set[str]:
    return {p.get("name", "") for p in data.setup(root)["profiles"]}


class FoundryApp:
    def __init__(self, root: str = ".") -> None:
        self.root = os.path.abspath(root)

    # -- shared chrome ---------------------------------------------------
    def prefs(self, cookie_header: str = "") -> dict:
        """The chrome a person chose last time, read from their cookies.

        localStorage is still the instant copy the script uses, but the shell has
        to be right in the *first* painted frame: rendering it from a cookie means
        a light-theme or collapsed-rail reader never sees dark-and-open flash past
        on every navigation. Anything unrecognised falls back to the default.
        """
        jar: dict[str, str] = {}
        for part in (cookie_header or "").split(";"):
            key, _, value = part.strip().partition("=")
            if key:
                jar[key.strip()] = value.strip()
        out = {}
        for name, allowed in components.PREFERENCES.items():
            value = jar.get(f"foundry_{name}", "")
            out[name] = value if value in allowed else allowed[0]
        return out

    def chrome(self) -> tuple[str, str]:
        """The pips and the session row, from one read of the evidence.

        They are two views of the same numbers, so they are read once and
        rendered once: the topbar and the row below it can never disagree. A
        probe that raises must not take the chrome down, and it must not print a
        zero either — a figure we could not read says so in both places.
        """
        try:
            machine, evals_view = data.machine(self.root), data.evals(self.root)
            return fmt.pips(machine, evals_view), fmt.session(machine, evals_view)
        except Exception:  # noqa: BLE001 - a broken probe must not take the chrome down
            return ('<span class="pip bad"><em></em>probes failing</span>',
                    '<div class="ticker" id="session" role="group" aria-label="Session summary">'
                    '<span class="tag"><em></em>evidence session</span>'
                    '<span class="note bad">probes failing — figures withheld</span></div>')

    def build_stamp(self) -> str:
        return fmt.build_stamp(self.root)

class Handler(BaseHTTPRequestHandler):
    server_version = "foundry-ui/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing --------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("[ui] %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str, head_only: bool = False,
              *, cache: str = "no-store", etag: str = "", disposition: str = "") -> None:
        """Every response is `no-store` by default: a screen is a reading of the
        evidence, so caching one would show yesterday's numbers as today's. The
        stylesheet and the script are the exception — they are the same bytes on
        every request, and re-fetching them on every click is what made moving
        between screens flash white."""
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _not_modified(self, etag: str) -> None:
        self.send_response(304)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=600, must-revalidate")
        self.end_headers()

    def _html(self, code: int, text: str, head_only: bool = False) -> None:
        self._send(code, text.encode("utf-8"), "text/html; charset=utf-8", head_only)

    def _json(self, code: int, payload: object, head_only: bool = False) -> None:
        body = json.dumps(payload, sort_keys=True, indent=2, default=str) + "\n"
        self._send(code, body.encode("utf-8"), "application/json; charset=utf-8", head_only)

    def _text(self, code: int, text: str, head_only: bool = False) -> None:
        self._send(code, text.encode("utf-8"), "text/plain; charset=utf-8", head_only)

    def _resolve(self, relpath: str) -> str | None:
        root = os.path.realpath(os.path.join(self.server.root, "evidence"))
        candidate = os.path.realpath(os.path.join(root, relpath.lstrip("/")))
        if candidate != root and not candidate.startswith(root + os.sep):
            return None
        return candidate

    # -- GET -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        self._get(head_only=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._get(head_only=True)

    def _get(self, head_only: bool) -> None:
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        root = self.server.root

        if path in ("/assets/app.css", "/assets/app.js"):
            name = os.path.basename(path)
            ctype = mimetypes.guess_type(name)[0] or "text/plain"
            full = os.path.join(ASSETS, name)
            try:
                stat = os.stat(full)
                etag = f'W/"{int(stat.st_mtime)}-{stat.st_size}"'
                if self.headers.get("If-None-Match") == etag:
                    self._not_modified(etag)
                    return
                with open(full, "rb") as fh:
                    body = fh.read()
            except OSError:
                self._text(404, "asset missing", head_only)
                return
            self._send(200, body, f"{ctype}; charset=utf-8", head_only,
                       cache="public, max-age=600, must-revalidate", etag=etag)
            return

        if path in ("/healthz", "/api/health"):
            self._json(200, {"ok": True, "root": root,
                             "runs": len(data.runs(root)["runs"])}, head_only)
            return

        if path.startswith("/api/"):
            self._api(path, query, head_only)
            return

        if path == "/files/raw":
            self._file_raw(query, head_only)
            return

        if path.startswith("/evidence/"):
            full = self._resolve(path[len("/evidence/"):])
            if full and os.path.isfile(full):
                try:
                    with open(full, "rb") as fh:
                        body = fh.read()
                except OSError as exc:
                    self._text(500, f"read failed: {exc!r}", head_only)
                    return
                ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype == "application/json":
                    ctype += "; charset=utf-8"
                self._send(200, body, ctype, head_only)
                return
            self._text(404, "not under the evidence root", head_only)
            return

        # screens
        slug = path.strip("/").lower()
        if slug in ("", "index.html"):
            slug = "deck"
        if slug.startswith("runs/"):
            run_id = path.strip("/")[len("runs/"):]
            html = screens.run_detail(root, run_id, query.get("tab", "trace"))
            if html is None:
                self._404("runs", f"no run named {run_id!r}", "/runs", "runs", head_only)
                return
            self._page("runs", html, head_only)
            return
        if slug.startswith("library/"):
            item = screens_ops.library(root, slug[len("library/"):])
            if item is None:
                self._404("library", "no such document", "/library", "library", head_only)
                return
            self._page("library", item, head_only)
            return
        if slug.startswith("jobs/"):
            page = screens_setup.jobs_page(root, slug[len("jobs/"):])
            if page is None:
                self._404("jobs", "no such job", "/jobs", "jobs", head_only)
                return
            self._page("jobs", page, head_only)
            return

        tab = query.get("tab", "")
        if slug == "runs":
            content = screens.runs(root, query.get("q", ""), tab)
        elif slug == "policy":
            wanted = query.get("file", "")
            if wanted and wanted not in policyedit.ALLOWED:
                self._404("policy", f"no policy file named {wanted!r}", "/policy",
                          "policy", head_only)
                return
            content = screens.policy(root, wanted)
        elif slug == "library":
            content = screens_ops.library(root, "", tab)
        elif slug in ("evidence", "security"):
            content = {"evidence": screens_proof.evidence,
                       "security": screens_proof.security}[slug](root, tab)
        elif slug == "map":
            content = screens_map.map_screen(root, query.get("node", ""),
                                             query.get("kind", ""), query.get("q", ""),
                                             live=query.get("live", "") != "0")
        elif slug == "tickets":
            content = screens.tickets(root, query.get("opened", ""))
        elif slug == "files":
            if not getattr(self.server, "files_enabled", True):
                content = screens_files.disabled()
                self._page(slug, content, head_only)
                return
            content = screens_files.files_screen(
                root, query.get("path", ""), query.get("q", ""),
                notice=query.get("notice", ""), error=query.get("error", ""))
        elif slug == "intake":
            content = screens_intake.intake(root, ticket=_ticket_no(query.get("ticket", "")))
        elif slug == "connectors":
            content = screens_connectors.connectors(
                root, notice=query.get("notice", ""), error=query.get("error", ""))
        elif slug in SIMPLE_SCREENS:
            content = SIMPLE_SCREENS[slug](root)
        elif slug == "jobs":
            content = screens_setup.jobs_page(root)
        else:
            content = None
        if content is not None:
            self._page(slug, content, head_only)
            return

        self._404("deck", "no such screen", "/", "overview", head_only)

    def _page(self, slug: str, content: str, head_only: bool = False) -> None:
        """Wrap one screen body in the shell and send it."""
        self._html(200, self._shell(slug, content), head_only)

    def _404(self, slug: str, what: str, href: str, label: str,
             head_only: bool = False) -> None:
        body = components.head("Not found", what,
                               action=components.a(href, f"← {label}"),
                               crumb="404")
        pips, session = self.server.app.chrome()
        html = components.page(slug, body, pips=pips,
                               build=self.server.app.build_stamp(), session=session,
                               **self.server.app.prefs(self.headers.get("Cookie", "")))
        self._html(404, html, head_only)

    @staticmethod
    def _not_found_html(what: str, href: str, label: str) -> str:
        return components.head("Not found", what,
                               action=components.a(href, f"← {label}"), crumb="404")

    def _api(self, path: str, query: dict, head_only: bool) -> None:
        root = self.server.root
        if path in ("/api/board.json", "/api/runs.json"):
            self._json(200, data.runs(root), head_only)
            return
        if path == "/api/evals.json":
            self._json(200, data.evals(root), head_only)
            return
        if path.startswith("/api/run/"):
            run_id = path[len("/api/run/"):].removesuffix(".json")
            detail = data.run_detail(root, run_id)
            if detail is None:
                self._json(404, {"error": f"no run {run_id!r}"}, head_only)
                return
            detail.pop("steps", None)
            self._json(200, detail, head_only)
            return
        if path == "/api/jobs":
            self._json(200, {"jobs": jobs.recent(root, 60), "specs": [
                {"name": s.name, "label": s.label, "why": s.why, "mutating": s.mutating,
                 "param": s.param} for s in jobs.SPECS]}, head_only)
            return
        if path.startswith("/api/jobs/"):
            job_id = path[len("/api/jobs/"):].removesuffix(".json")
            job = jobs.get(root, job_id)
            if job is None:
                self._json(404, {"error": f"no job {job_id!r}"}, head_only)
                return
            self._json(200, job, head_only)
            return
        if path == "/api/audit":
            self._json(200, {"audit": jobs.read_audit(root, 200)}, head_only)
            return
        self._json(404, {"error": "no such endpoint"}, head_only)

    # -- POST ------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        self._post()

    def do_PUT(self) -> None:  # noqa: N802
        self._refuse_write("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._refuse_write("DELETE")

    def do_PATCH(self) -> None:  # noqa: N802
        self._refuse_write("PATCH")

    def _refuse_write(self, method: str) -> None:
        self._drain()
        self.send_response(405)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.send_header("Allow", "GET, HEAD, POST")
        self.end_headers()

    def _drain(self, length: int | None = None) -> None:
        """Read and throw away a body that has already been refused.

        Called with no argument it takes the declared Content-Length. The bytes
        are consumed rather than the connection dropped: a browser that is still
        uploading when the refusal arrives will not show it if the socket closes
        underneath. Chunked and bounded — a refused body is never held in memory,
        and past `DRAIN_CAP` the connection is closed instead of read forever.
        """
        if length is None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
        if length > DRAIN_CAP:
            self.close_connection = True
            return
        left = max(0, length)
        while left > 0:
            try:
                chunk = self.rfile.read(min(1 << 16, left))
            except OSError:
                return
            if not chunk:
                return
            left -= len(chunk)

    def _guard(self) -> bool:
        """Same-origin, same-tab writes only. Cheap, and enough for a local tool."""
        if self.headers.get("X-Foundry-Ui") != "1":
            self._drain()
            self._json(403, {"error": "missing X-Foundry-Ui header"})
            return False
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and urlsplit(origin).netloc and urlsplit(origin).netloc != host:
            self._drain()
            self._json(403, {"error": "cross-origin write refused"})
            return False
        return True

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > MAX_BODY:
            return {}
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        raw = self.rfile.read(length)
        if ctype != "application/json":
            return {"_invalid": f"content type {ctype!r} is not application/json"}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {"_invalid": f"not JSON: {exc}"}
        return payload if isinstance(payload, dict) else {"_invalid": "body must be an object"}

    def _form_body(self) -> dict[str, str]:
        """A urlencoded body, so the intake form works with the script off."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > MAX_BODY:
            return {}
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if ctype != "application/x-www-form-urlencoded":
            return {}
        raw_body = self.rfile.read(length).decode("utf-8", "replace")
        return {key: values[0] for key, values in parse_qs(raw_body, keep_blank_values=True).items()}

    def _file_raw(self, query: dict, head_only: bool) -> None:
        """The bytes themselves, straight down the socket.

        A preview is a reading; this is the file. Same deny list, same
        realpath, one hard cap so a stray `path=/dev/zero` cannot fill memory.
        """
        if not getattr(self.server, "files_enabled", True):
            self._text(403, "the file reader is off (--no-files)", head_only)
            return
        try:
            real = screens_files.resolve(query.get("path", ""), self.server.root)
        except screens_files.Refused as exc:
            self._text(403, f"refused: {exc}", head_only)
            return
        if not os.path.isfile(real):
            self._text(404, "not a file", head_only)
            return
        size = os.path.getsize(real)
        if size > screens_files.RAW_CAP:
            self._text(413, f"refused: {size} bytes is over the "
                            f"{screens_files.RAW_CAP}-byte download limit", head_only)
            return
        try:
            with open(real, "rb") as fh:
                body = fh.read()
        except OSError as exc:
            self._text(500, f"read failed: {exc!r}", head_only)
            return
        ctype = mimetypes.guess_type(real)[0] or "application/octet-stream"
        name = os.path.basename(real).replace('"', "")
        self._send(200, body, ctype, head_only,
                   disposition=f'attachment; filename="{name}"')

    def _guard_form(self) -> bool:
        """The same-origin rule for a form that cannot send a header.

        A native `<form>` post cannot set `X-Foundry-Ui`, so this path asks for
        the same thing in the two ways a form can carry it: an `Origin` header
        that matches `Host` — *required* here, where the JSON path merely checks
        it when present — and a `ui=1` field. A cross-site form post fails the
        first; a same-site one is a script running on our own page, which the
        header rule does not stop either.
        """
        origin = self.headers.get("Origin") or ""
        host = self.headers.get("Host", "")
        if not origin or urlsplit(origin).netloc != host:
            self._drain()
            self._json(403, {"error": "form writes need a same-origin Origin header"})
            return False
        return True

    def _multipart(self) -> list[dict]:
        """A form with a file in it, parsed enough to be safe.

        Reads at most `MAX_MULTIPART` bytes, splits on the boundary the client
        declared, and keeps the bytes of each part exactly as sent. Anything
        that does not look like a well-formed multipart body yields no parts, and
        the caller refuses.
        """
        ctype = self.headers.get("Content-Type") or ""
        if not ctype.startswith("multipart/form-data"):
            return []
        match = re.search(r'boundary="?([^";]+)"?', ctype)
        if not match:
            return []
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return []
        if length <= 0 or length > MAX_MULTIPART:
            return []
        raw = self.rfile.read(length)
        boundary = ("--" + match.group(1)).encode()
        parts = []
        for chunk in raw.split(boundary)[1:]:
            if chunk.startswith(b"--"):
                break
            if chunk.startswith(b"\r\n"):
                chunk = chunk[2:]
            head, sep, body = chunk.partition(b"\r\n\r\n")
            if not sep:
                continue
            if body.endswith(b"\r\n"):
                body = body[:-2]
            headers = head.decode("utf-8", "replace")
            name = re.search(r'name="([^"]*)"', headers)
            filename = re.search(r'filename="([^"]*)"', headers)
            parts.append({"name": name.group(1) if name else "",
                          "filename": filename.group(1) if filename else "",
                          "data": body})
        return parts

    def _files_post(self, path: str) -> None:
        """The inbox's two writes: receive a file, delete one it received.

        Every refusal here happens *before* the body is read, so every refusal
        also drains the body: a browser told "no" while still uploading will not
        show the answer if the socket closes under it.
        """
        root = self.server.root
        try:
            declared = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            declared = 0

        def refuse(code: int, message: str) -> None:
            self._drain(declared)
            self._json(code, {"error": message})

        if not getattr(self.server, "files_enabled", True):
            refuse(403, "the file reader is off (--no-files)")
            return
        if not self._guard_form():
            return

        if path == "/files/upload":
            # refuse the envelope by its declared length before the parser ever
            # holds it: a 400 MB body should not be read to be told it is big.
            if declared > MAX_MULTIPART:
                self._drain(declared)
                self._redirect("/files?error=" + quote_plus(
                    f"that upload is {screens_files.human(declared)}; the inbox takes "
                    f"files up to {screens_files.human(screens_files.MAX_UPLOAD)}"))
                return
            parts = self._multipart()
            declared = 0          # the parser either consumed the body or refused it
            marker = any(p["name"] == "ui" and p["data"].strip() == b"1" for p in parts)
            if not marker:
                refuse(403, "missing the form marker")
                return
            upload = next((p for p in parts if p["filename"]), None)
            if upload is None:
                refuse(400, "no file in the form")
                return
            try:
                kept = screens_files.store(root, upload["filename"], upload["data"])
            except screens_files.Refused as exc:
                self._redirect("/files?error=" + quote_plus(str(exc)))
                return
            policyedit.note(root, {"event": "inbox.upload", "file": kept["name"],
                                   "bytes": kept["bytes"], "sha256": kept["sha256"],
                                   "actor": "ui"})
            self._redirect("/files?notice=" + quote_plus(f"received {kept['name']}"))
            return

        fields = self._form_body()
        declared = 0              # the body is already in hand; nothing left to drain
        if fields.get("ui") != "1":
            refuse(403, "missing the form marker")
            return
        try:
            gone = screens_files.remove(root, str(fields.get("name", "")))
        except screens_files.Refused as exc:
            self._redirect("/files?error=" + quote_plus(str(exc)))
            return
        policyedit.note(root, {"event": "inbox.delete", "file": gone["name"],
                              "bytes": gone["bytes"], "actor": "ui"})
        self._redirect("/files?notice=" + quote_plus(f"deleted {gone['name']}"))

    def _secrets_post(self) -> None:
        """Write one credential into the local file, or remove one.

        The value enters here and leaves only as a mode-0600 file: the response is
        a redirect to a page that shows the *name*, and the HTTP body of this
        reply never contains what was typed — not on success, not on refusal.
        """
        from .. import secrets as secret_store
        root = self.server.root
        declared = 0
        try:
            declared = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            declared = 0
        if not self._guard_form():
            return
        fields = self._form_body()
        name = str(fields.get("name", ""))
        try:
            if fields.get("forget") == "1":
                gone = secret_store.forget(root, name)
                policyedit.note(root, {"event": "secret.forget", "name": gone["name"],
                                       "bytes": gone["bytes"], "actor": "ui"})
                self._redirect("/connectors?notice=" + quote_plus(
                    f"forgot {gone['name']}"))
                return
            if fields.get("ui") != "1":
                self._redirect("/connectors?error=" + quote_plus("missing the form marker"))
                return
            kept = secret_store.save(root, name, str(fields.get("value", "")))
        except secret_store.SecretError as exc:
            # the message names the variable and never the value (SecretError is
            # raised before the value is looked at, except for emptiness/length)
            self._redirect("/connectors?error=" + quote_plus(str(exc)))
            return
        policyedit.note(root, {"event": "secret.set", "name": kept["name"],
                               "bytes": kept["bytes"], "actor": "ui"})
        self._redirect("/connectors?notice=" + quote_plus(
            f"wrote {kept['name']} ({kept['bytes']} bytes) — the page cannot read it back"))

    def _redirect(self, where: str) -> None:
        """303 back to a page, so a refresh cannot repeat a write."""
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _intake(self, path: str) -> None:
        """The ticket form: preview (stage), then one confirm (apply).

        Both are ordinary form posts with a real page back, because this is the
        one write in the console that a person may reasonably want to do with the
        script switched off.
        """
        root = self.server.root
        if not self._guard_form():
            return
        fields = self._form_body()
        if not fields:
            self._json(400, {"error": "expected a urlencoded form body"})
            return
        if fields.get("ui") != "1":
            self._json(403, {"error": "missing the form marker"})
            return

        if path == "/intake":
            ticket = _ticket_no(fields.get("ticket", ""))
            values = {key: str(fields.get(key, "")) for key in
                      ("title", "why", "criteria", "must_not_break", "allowed")}
            markdown = screens_intake.render_markdown(
                values["title"], values["why"], values["criteria"],
                values["must_not_break"], values["allowed"])
            target = (screens_intake.existing_ticket(root, ticket) if ticket else "") \
                or screens_intake.ticket_path(values["title"],
                                              ticket or screens_intake.next_ticket(root)[0])
            try:
                staged = policyedit.stage(root, target, markdown)
            except policyedit.PolicyError as exc:
                values["markdown"] = markdown
                self._html(400, self._shell("intake", screens_intake.intake(
                    root, values, str(exc), ticket=ticket)))
                return
            values["markdown"] = markdown
            self._html(200, self._shell("intake", screens_intake.intake(
                root, values, "", staged, ticket=ticket)))
            return

        try:
            done = policyedit.apply(root, str(fields.get("token", "")))
        except policyedit.PolicyError as exc:
            self._html(400, self._shell("intake", screens_intake.intake(
                root, {}, str(exc))))
            return
        # 303: the browser turns the confirm into a read of the tickets screen,
        # so a refresh cannot write a second ticket.
        self._redirect(f"/tickets?opened={quote_plus(done['file'].split('/')[-1])}")

    def _shell(self, slug: str, content: str) -> str:
        pips, session = self.server.app.chrome()
        return components.page(slug, content, pips=pips,
                               build=self.server.app.build_stamp(), session=session,
                               **self.server.app.prefs(self.headers.get("Cookie", "")))

    def _post(self) -> None:
        path = unquote(urlsplit(self.path).path)
        if path in ("/intake", "/intake/apply"):
            # a native form cannot send the UI header; it carries the same
            # promise in an Origin header and a field (see _guard_form)
            self._intake(path)
            return
        if path in ("/files/upload", "/files/delete"):
            self._files_post(path)
            return
        if path == "/secrets":
            self._secrets_post()
            return
        if not self._guard():
            return
        root = self.server.root
        payload = self._body()
        if "_invalid" in payload:
            self._json(400, {"error": payload["_invalid"]})
            return

        if path == "/api/jobs":
            name = str(payload.get("name", ""))
            params = payload.get("params") or {}
            if not isinstance(params, dict):
                self._json(400, {"error": "params must be an object"})
                return
            try:
                job = jobs.start(name, root, params, {"profile": _profile_names(root)})
            except KeyError:
                self._json(404, {"error": f"no such job: {name!r}"})
                return
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(202, job.as_dict())
            return

        if path == "/api/review":
            diff_text = str(payload.get("diff", ""))
            report = reviewpass.review_diff(diff_text)
            if payload.get("json"):
                self._json(200, report.as_dict())
            else:
                self._text(200, reviewpass.render(report))
            return

        if path == "/api/policy/stage":
            try:
                staged = policyedit.stage(root, str(payload.get("file", "")),
                                          str(payload.get("text", "")))
            except policyedit.PolicyError as exc:
                self._json(400, {"error": str(exc)})
                return
            except OSError as exc:
                self._json(500, {"error": f"cannot read the policy file: {exc!r}"})
                return
            self._json(200, staged)
            return

        if path == "/api/policy/apply":
            try:
                self._json(200, policyedit.apply(root, str(payload.get("token", ""))))
            except policyedit.PolicyError as exc:
                self._json(400, {"error": str(exc)})
                return
            return

        if path == "/api/policy/revert":
            try:
                self._json(200, policyedit.revert(root, str(payload.get("backup", ""))))
            except policyedit.PolicyError as exc:
                self._json(400, {"error": str(exc)})
                return
            return

        self._drain()
        self._json(404, {"error": "no such endpoint"})


class FoundryServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, host: str, port: int, root: str, quiet: bool = False,
                 files_enabled: bool = True) -> None:
        self.root = os.path.abspath(root)
        self.app = FoundryApp(self.root)
        self.quiet = quiet
        self.files_enabled = files_enabled
        super().__init__((host, port), Handler)


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, root: str = ".",
          quiet: bool = False, files_enabled: bool = True) -> int:
    if not os.path.isdir(os.path.join(root, "evidence")):
        print(f"foundry: {root!r} has no evidence/ directory — run `make simulate` first",
              file=sys.stderr)
        return 2
    server = FoundryServer(host, port, root, quiet=quiet,
                           files_enabled=files_enabled)
    actual = server.server_address[1]
    served = " ".join(f"/{slug}" for slug in registry.slugs())
    print(f"foundry console on http://{host}:{actual}  "
          f"(root {server.root}; GET renders, POST runs named jobs)\n"
          f"  {served}", flush=True)
    if files_enabled:
        print("  /files reads this device and /files/upload receives files. "
              "There is no login: bind to 127.0.0.1\n"
              "  unless this machine is one you would hand the whole disk to "
              "(--no-files turns both off).", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down", flush=True)
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="foundry-ui",
        description="The factory console: every screen, and every job behind a name.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--root", default=".")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--no-files", action="store_true",
                        help="disable the file reader and the inbox")
    args = parser.parse_args(argv)
    return serve(args.host, args.port, args.root, quiet=args.quiet,
                 files_enabled=not args.no_files)


if __name__ == "__main__":
    sys.exit(main())
