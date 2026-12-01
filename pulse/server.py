"""HTTP surface — stdlib only. Auth is delegated to pulse.auth (rule 3)."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pulse import __version__
from pulse.auth import AuthError, bearer_from_header, require_token
from pulse.digest import build_digest
from pulse.store import Store

MAX_BODY_BYTES = 64 * 1024


class PulseHandler(BaseHTTPRequestHandler):
    store: Store  # injected via subclass factory / set_server()
    server_version = f"Pulse/{__version__}"

    # ---- helpers ---------------------------------------------------------
    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise AuthError("payload too large", status=413)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AuthError(f"invalid JSON: {exc}", status=400) from exc
        if not isinstance(data, dict):
            raise AuthError("JSON body must be an object", status=400)
        return data

    def _authenticate(self) -> None:
        require_token(bearer_from_header(self.headers.get("Authorization")))

    def log_message(self, fmt: str, *args) -> None:  # keep tests quiet
        pass

    # ---- routing ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/health":
                self._send_json(200, {"status": "ok", "version": __version__})
                return
            self._authenticate()
            if path == "/api/entries":
                qs = parse_qs(urlparse(self.path).query)
                day = qs.get("date", [None])[0]
                entries = self.store.list_entries(day)
                self._send_json(
                    200,
                    {"entries": [e.__dict__ for e in entries]},
                )
                return
            if path == "/api/digests/latest":
                digest = self.store.latest_digest()
                if digest is None:
                    self._send_json(404, {"error": "no digest yet"})
                    return
                self._send_json(200, {"digest": digest.__dict__})
                return
            self._send_json(404, {"error": "not found"})
        except AuthError as exc:
            self._send_json(exc.status, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            self._authenticate()
            data = self._read_json()
            if path == "/api/entries":
                author = str(data.get("author", ""))
                entry = self.store.add_entry(
                    author=author,
                    did=str(data.get("did", "")),
                    will=str(data.get("will", "")),
                    blockers=str(data.get("blockers", "")),
                    entry_date=data.get("date"),
                )
                self._send_json(201, {"entry": entry.__dict__})
                return
            if path == "/api/digests":
                day = str(data.get("date") or "")
                entries = self.store.list_entries(day or None)
                if not day and entries:
                    day = entries[-1].entry_date
                body = build_digest(entries, day or "unknown")
                digest = self.store.save_digest(day or "unknown", body)
                self._send_json(201, {"digest": digest.__dict__})
                return
            self._send_json(404, {"error": "not found"})
        except AuthError as exc:
            self._send_json(exc.status, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})


def make_server(store: Store, host: str = "127.0.0.1", port: int = 8077) -> ThreadingHTTPServer:
    handler = type("BoundPulseHandler", (PulseHandler,), {"store": store})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    import os

    store = Store(os.environ.get("PULSE_DB", "pulse.db"))
    server = make_server(store)
    host, port = server.server_address[:2]
    print(f"Pulse v{__version__} listening on http://{host}:{port} (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()


if __name__ == "__main__":
    main()
