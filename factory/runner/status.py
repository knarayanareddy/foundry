"""Read-only evidence server (plan G3b) — `python3 -m factory.runner.status`.

Stdlib `http.server`, no framework, no writes:

- `GET /`            renders the evidence report live (always fresh from
                     the run dirs — the report is a view, never a cache);
- `GET /evidence/<relpath>`
                     serves raw evidence artifacts (journal/ledger/run-log as
                     downloadable text) from under the evidence root;
- anything else      404; any write method (POST/PUT/DELETE/PATCH) 405 —
                     this surface never mutates evidence, structurally.

The serve mode has **no auth surface beyond what the host provides**: bind
it for trusted networks or behind the edge (the OpenJCockpit per-route
discipline, generalized — R-022 covers the operator identity for RUNS, not
for reading evidence). It binds `0.0.0.0` by default because the live
preview environment requires it; pass `--host 127.0.0.1` for local-only.

Path safety: every requested path is resolved and must stay under the
evidence root — `..` and symlinks out are 404, named in the access log.

Stdlib only. Read-only by construction.
"""
from __future__ import annotations

import argparse
import http.server
import os
import sys
from urllib.parse import unquote, urlsplit

from .report import render_report

DEFAULT_HOST = "0.0.0.0"   # the preview environment requires a public bind
DEFAULT_PORT = 8765

_CONTENT_TYPES = {
    ".json": "application/json; charset=utf-8",
    ".jsonl": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".head": "text/plain; charset=utf-8",
}


def _content_type(path: str) -> str:
    return _CONTENT_TYPES.get(os.path.splitext(path)[1].lower(),
                              "application/octet-stream")


class EvidenceHandler(http.server.BaseHTTPRequestHandler):
    """GET/HEAD only; everything else is 405. `server` carries the config:
    `evidence_root` (raw files), `runs_dir` (the report's input)."""

    server_version = "foundry-evidence/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # quiet, one line per req
        sys.stderr.write("[status] %s - %s\n" % (self.address_string(),
                                                 fmt % args))

    def _send(self, code: int, body: bytes, content_type: str,
              head_only: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")  # evidence is live
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _resolve(self, relpath: str) -> str | None:
        """Safe join under the evidence root; None when it escapes."""
        root = os.path.realpath(self.server.evidence_root)
        candidate = os.path.realpath(os.path.join(root, relpath.lstrip("/")))
        if candidate != root and not candidate.startswith(root + os.sep):
            return None  # traversal or symlink escape — refused, 404 below
        return candidate

    # -- methods ----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        self._read_only("GET", head_only=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._read_only("HEAD", head_only=True)

    def _read_only(self, method: str, head_only: bool) -> None:
        path = unquote(urlsplit(self.path).path)
        if path in ("/", "/index.html", "/report.html"):
            try:
                page = render_report(self.server.runs_dir).encode("utf-8")
            except OSError as exc:
                self._send(500, f"report render failed: {exc!r}".encode(),
                           "text/plain; charset=utf-8", head_only)
                return
            self._send(200, page, "text/html; charset=utf-8", head_only)
            return
        if path.startswith("/evidence/"):
            rel = path[len("/evidence/"):]
            full = self._resolve(rel) if rel else None
            if full and os.path.isfile(full):
                try:
                    with open(full, "rb") as fh:
                        body = fh.read()
                except OSError as exc:
                    body = f"read failed: {exc!r}".encode("utf-8")
                    self._send(500, body, "text/plain; charset=utf-8",
                               head_only)
                    return
                self._send(200, body, _content_type(full), head_only)
                return
            self._send(404, b"not found under the evidence root",
                       "text/plain; charset=utf-8", head_only)
            return
        self._send(404,
                   "not found — try / or /evidence/<run>/ledger.jsonl".encode("utf-8"),
                   "text/plain; charset=utf-8", head_only)

    def _drain_body(self) -> None:
        """Consume (and discard) any request body — a 405 that leaves the
        body unread desynchronises the keep-alive connection, and this
        server discards writes structurally, so draining IS the refusal."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 0:
            try:
                self.rfile.read(min(length, 4 * 1024 * 1024))  # capped drain
            except OSError:
                pass

    def _method_not_allowed(self) -> None:
        self._drain_body()
        self.send_response(405)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.send_header("Allow", "GET, HEAD")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()


class EvidenceServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, host: str, port: int, evidence_root: str,
                 runs_dir: str | None = None) -> None:
        self.evidence_root = os.path.abspath(evidence_root)
        self.runs_dir = runs_dir or os.path.join(self.evidence_root, "runs")
        super().__init__((host, port), EvidenceHandler)


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
          evidence_dir: str = "evidence",
          runs_dir: str | None = None) -> int:
    """Bind and serve until interrupted. Returns 0 on a clean stop."""
    if not os.path.isdir(evidence_dir):
        print(f"evidence dir {evidence_dir!r} does not exist — nothing to serve "
              f"(run `make simulate` first)", file=sys.stderr)
        return 2
    server = EvidenceServer(host, port, evidence_dir, runs_dir)
    actual_port = server.server_address[1]
    print(f"foundry evidence server on http://{host}:{actual_port} "
          f"(root: {server.evidence_root}; read-only — GET/HEAD only)",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down", flush=True)
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="foundry-status",
        description="Read-only evidence server (plan G3b): the rendered "
                    "report at /, raw evidence under /evidence/. No writes.")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help=f"default {DEFAULT_HOST} (preview envs require "
                             "it; use 127.0.0.1 for local-only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--evidence-dir", default="evidence",
                        help="evidence root (the report reads <root>/runs; "
                             "raw files serve from <root>)")
    parser.add_argument("--runs-dir", default=None,
                        help="override the runs dir the report renders from")
    args = parser.parse_args(argv)
    return serve(host=args.host, port=args.port, evidence_dir=args.evidence_dir,
                 runs_dir=args.runs_dir)


if __name__ == "__main__":
    sys.exit(main())