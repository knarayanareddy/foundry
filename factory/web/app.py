"""The machine room — a read/write HTTP surface for the whole factory.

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
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from .components import esc

from .. import review as reviewpass
from . import components, data, fmt, jobs, policyedit, screens
from . import screens_ops, screens_proof, screens_setup

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8770
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
MAX_BODY = 2 * 1024 * 1024


def _profile_names(root: str) -> set[str]:
    return {p.get("name", "") for p in data.setup(root)["profiles"]}


class FoundryApp:
    def __init__(self, root: str = ".") -> None:
        self.root = os.path.abspath(root)

    # -- shared chrome ---------------------------------------------------
    def pips(self) -> str:
        try:
            return fmt.pips(data.machine(self.root), data.evals(self.root))
        except Exception:  # noqa: BLE001 - a broken probe must not take the chrome down
            return '<span class="pip bad"><em></em>probes failing</span>'

    def build_stamp(self) -> str:
        return fmt.build_stamp(self.root)

    def ticker(self) -> str:
        try:
            events = data.recent_events(self.root, 8)
        except Exception:  # noqa: BLE001 - a missing ledger must not blank the shell
            return ""
        parts = []
        for e in events:
            stamp = (e.get("ts") or "")[11:19]
            parts.append(f'<span><b>{esc(stamp)}</b> {esc(e.get("kind", ""))} '
                         f'{esc(e.get("run_id", ""))[-18:]} <span class="dim">'
                         f'{esc(e.get("outcome", ""))}</span></span>')
        return "".join(parts)


class Handler(BaseHTTPRequestHandler):
    server_version = "foundry-ui/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing --------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("[ui] %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str, head_only: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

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
            try:
                with open(os.path.join(ASSETS, name), "rb") as fh:
                    body = fh.read()
            except OSError:
                self._text(404, "asset missing", head_only)
                return
            self._send(200, body, f"{ctype}; charset=utf-8", head_only)
            return

        if path in ("/healthz", "/api/health"):
            self._json(200, {"ok": True, "root": root,
                             "runs": len(data.runs(root)["runs"])}, head_only)
            return

        if path.startswith("/api/"):
            self._api(path, query, head_only)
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
            html = screens.run_detail(root, run_id)
            if html is None:
                self._html(404, components.page("runs", self._not_found_html(
                    f"no run named {run_id!r}", "/runs", "runs"),
                    pips=self.server.app.pips(), build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
                return
            self._html(200, components.page("runs", html, pips=self.server.app.pips(),
                                            build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
            return
        if slug.startswith("library/"):
            item = screens_ops.library(root, slug[len("library/"):])
            if item is None:
                self._html(404, components.page("library", self._not_found_html(
                    "no such document", "/library", "library"),
                    pips=self.server.app.pips(), build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
                return
            self._html(200, components.page("library", item, pips=self.server.app.pips(),
                                            build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
            return
        if slug.startswith("jobs/"):
            page = screens_setup.jobs_page(root, slug[len("jobs/"):])
            if page is None:
                self._html(404, components.page("jobs", self._not_found_html(
                    "no such job", "/jobs", "jobs"),
                    pips=self.server.app.pips(), build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
                return
            self._html(200, components.page("jobs", page, pips=self.server.app.pips(),
                                            build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)
            return

        simple = {
            "deck": (screens.deck, "", None),
            "tickets": (screens.tickets, "", None),
            "gates": (screens.gates, "", None),
            "access": (screens_ops.access, "", None),
            "models": (screens_ops.models, "", None),
            "monitor": (screens_ops.monitor, "", None),
            "evals": (screens_proof.evals, "", None),
            "review": (screens_proof.review, "", None),
            "evidence": (screens_proof.evidence, "", None),
            "security": (screens_proof.security, "", None),
            "setup": (screens_setup.setup, "", None),
        }
        special = {"runs": query.get("q", ""), "policy": query.get("file", "")}
        if slug in special:
            builder = {"runs": screens.runs, "policy": screens.policy}[slug]
            content = builder(root, special[slug])
        elif slug in simple:
            content = simple[slug][0](root)
        elif slug == "library":
            content = screens_ops.library(root)
        elif slug == "jobs":
            content = screens_setup.jobs_page(root)
        else:
            content = None
        if content is not None:
            page = components.page(slug, content, pips=self.server.app.pips(),
                                   build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker())
            self._html(200, page, head_only)
            return

        self._html(404, components.page("deck", self._not_found_html(
            "no such screen", "/", "deck"), pips=self.server.app.pips(),
            build=self.server.app.build_stamp(),
                                            ticker=self.server.app.ticker()), head_only)

    @staticmethod
    def _not_found_html(what: str, href: str, label: str) -> str:
        return (components.head("404", "Not found", components.esc(what),
                                action=components.a(href, f"← {label}")))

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

    def _drain(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length:
            try:
                self.rfile.read(min(length, MAX_BODY))
            except OSError:
                pass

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

    def _post(self) -> None:
        if not self._guard():
            return
        path = unquote(urlsplit(self.path).path)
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

    def __init__(self, host: str, port: int, root: str, quiet: bool = False) -> None:
        self.root = os.path.abspath(root)
        self.app = FoundryApp(self.root)
        self.quiet = quiet
        super().__init__((host, port), Handler)


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, root: str = ".",
          quiet: bool = False) -> int:
    if not os.path.isdir(os.path.join(root, "evidence")):
        print(f"foundry: {root!r} has no evidence/ directory — run `make simulate` first",
              file=sys.stderr)
        return 2
    server = FoundryServer(host, port, root, quiet=quiet)
    actual = server.server_address[1]
    print(f"foundry machine room on http://{host}:{actual}  "
          f"(root {server.root}; GET renders, POST runs named jobs)\n"
          f"  /deck /runs /tickets /gates /policy /access /models /library /monitor\n"
          f"  /evals /review /evidence /security /setup /jobs", flush=True)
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
        description="The factory machine room: every screen, and every job behind a name.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--root", default=".")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    return serve(args.host, args.port, args.root, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
