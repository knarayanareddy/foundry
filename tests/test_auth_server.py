"""Server + auth tests — live stdlib HTTP server on an ephemeral port."""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request

from pulse.auth import AuthError, bearer_from_header, require_token
from pulse.server import make_server
from pulse.store import Store

TOKEN = "test-token-abc123"


class AuthUnitTests(unittest.TestCase):
    def test_bearer_extraction(self) -> None:
        self.assertEqual(bearer_from_header("Bearer xyz"), "xyz")
        self.assertIsNone(bearer_from_header("Basic xyz"))
        self.assertIsNone(bearer_from_header(None))
        self.assertIsNone(bearer_from_header("Bearer"))

    def test_missing_token_401(self) -> None:
        os.environ["PULSE_API_TOKEN"] = TOKEN
        try:
            with self.assertRaises(AuthError) as ctx:
                require_token(None)
            self.assertEqual(ctx.exception.status, 401)
        finally:
            os.environ.pop("PULSE_API_TOKEN", None)

    def test_wrong_token_401(self) -> None:
        os.environ["PULSE_API_TOKEN"] = TOKEN
        try:
            with self.assertRaises(AuthError):
                require_token("wrong")
        finally:
            os.environ.pop("PULSE_API_TOKEN", None)

    def test_unconfigured_server_fails_closed_503(self) -> None:
        os.environ.pop("PULSE_API_TOKEN", None)
        with self.assertRaises(AuthError) as ctx:
            require_token(TOKEN)
        self.assertEqual(ctx.exception.status, 503)

    def test_correct_token_passes(self) -> None:
        os.environ["PULSE_API_TOKEN"] = TOKEN
        try:
            require_token(TOKEN)
        finally:
            os.environ.pop("PULSE_API_TOKEN", None)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["PULSE_API_TOKEN"] = TOKEN
        cls.store = Store(":memory:")
        cls.server = make_server(cls.store, port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.store.close()
        os.environ.pop("PULSE_API_TOKEN", None)

    def _request(self, method: str, path: str, body: dict | None = None,
                 token: str | None = TOKEN) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_health_needs_no_auth(self) -> None:
        status, payload = self._request("GET", "/health", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")

    def test_entries_require_auth(self) -> None:
        status, _ = self._request("GET", "/api/entries", token=None)
        self.assertEqual(status, 401)

    def test_entry_lifecycle_and_digest(self) -> None:
        status, payload = self._request("POST", "/api/entries", {
            "author": "ada", "did": "built it", "blockers": "db down", "date": "2026-11-02"})
        self.assertEqual(status, 201)
        self.assertEqual(payload["entry"]["author"], "ada")

        status, payload = self._request("POST", "/api/entries", {
            "author": "grace", "will": "review", "date": "2026-11-02"})
        self.assertEqual(status, 201)

        status, payload = self._request("GET", "/api/entries?date=2026-11-02")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["entries"]), 2)

        status, payload = self._request("POST", "/api/digests", {"date": "2026-11-02"})
        self.assertEqual(status, 201)
        self.assertIn("BLOCKED: db down", payload["digest"]["body"])

        status, payload = self._request("GET", "/api/digests/latest")
        self.assertEqual(status, 200)
        self.assertEqual(payload["digest"]["digest_date"], "2026-11-02")

    def test_entry_without_author_400(self) -> None:
        status, _ = self._request("POST", "/api/entries", {"did": "nothing"})
        self.assertEqual(status, 400)

    def test_unknown_route_404(self) -> None:
        status, _ = self._request("GET", "/api/nope")
        self.assertEqual(status, 404)

    def test_latest_digest_404_when_empty(self) -> None:
        # digests exist from earlier tests in this class; use a fresh store instead
        store = Store(":memory:")
        server = make_server(store, port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/digests/latest")
            req.add_header("Authorization", f"Bearer {TOKEN}")
            try:
                with urllib.request.urlopen(req) as resp:
                    self.fail(f"expected 404 on empty store, got {resp.status}")
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            store.close()


if __name__ == "__main__":
    unittest.main()
