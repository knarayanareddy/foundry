"""Synthetic monitoring for Pulse — the L6 observe layer (Day-20 pattern).

Two modes:
- **self-check** (default): boots Pulse on an ephemeral port with a temp DB and
  exercises the full journey — health, auth boundary, entries, digest, latest —
  then writes a JSON record to `evidence/monitoring/`.
- **remote**: with `PULSE_MONITOR_URL` set, runs the same checks against the
  deployed instance (no writes beyond the checks themselves).

Exit code 0 = all checks passed; 1 = at least one failed. Checks are assertions
about *behavior*, never about vibes.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

CHECKS = (
    "health_open",
    "entries_requires_token",
    "entries_rejects_wrong_token",
    "entry_created",
    "digest_created",
    "latest_digest_served",
    "unknown_route_404",
)


def _request(url: str, method: str = "GET", token: str | None = None,
             body: dict | None = None, timeout: float = 10.0) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def run_checks(base_url: str, token: str | None) -> list[dict]:
    """Run the journey; return one record per check: {name, ok, detail}."""
    results: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append({"name": name, "ok": bool(ok), "detail": detail[:200]})

    status, body = _request(f"{base_url}/health")
    check("health_open", status == 200, f"status={status}")

    status, _ = _request(f"{base_url}/api/entries", "POST", body={"author": "x"})
    check("entries_requires_token", status in (401, 503), f"status={status}")

    status, _ = _request(f"{base_url}/api/entries", "POST",
                         token="wrong-token-xyz", body={"author": "x"})
    check("entries_rejects_wrong_token", status == 401, f"status={status}")

    if token:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        status, body = _request(f"{base_url}/api/entries", "POST", token=token,
                                body={"author": f"monitor-{stamp}", "did": "ran the checks",
                                      "will": "ship", "blockers": ""})
        check("entry_created", status == 201, f"status={status}")
        status, _ = _request(f"{base_url}/api/digests", "POST", token=token,
                             body={"date": datetime.now(timezone.utc).date().isoformat()})
        check("digest_created", status == 201, f"status={status}")
        status, body = _request(f"{base_url}/api/digests/latest", token=token)
        ok = status == 200 and "digest" in body
        check("latest_digest_served", ok, f"status={status}")

    status, _ = _request(f"{base_url}/api/nope", token=token)
    check("unknown_route_404", status == 404, f"status={status}")
    return results


def start_pulse_temp() -> tuple[str, str, object]:
    """Boot Pulse on an ephemeral port with a temp in-memory DB.

    Returns (base_url, token, (store, server)); the caller closes store and
    server (see main() and the tests).
    """
    import threading

    from pulse.server import make_server
    from pulse.store import Store

    token = f"mon-{secrets.token_hex(8)}"
    os.environ["PULSE_API_TOKEN"] = token
    store = Store(":memory:")
    server = make_server(store, host="127.0.0.1", port=0)
    host, port = server.server_address[:2]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://{host}:{port}", token, (store, server)


def record(results: list[dict], mode: str, base_url: str,
           out_dir: str = "evidence/monitoring") -> str:
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = os.path.join(out_dir, f"check-{stamp}.json")
    passed = sum(1 for r in results if r["ok"])
    payload = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": mode,
        "target": base_url,
        "passed": passed,
        "total": len(results),
        "ok": passed == len(results),
        "checks": results,
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    return path


def main(argv: list[str] | None = None) -> int:
    remote = os.environ.get("PULSE_MONITOR_URL", "").rstrip("/")
    if remote:
        token = os.environ.get("PULSE_API_TOKEN") or None
        results = run_checks(remote, token)
        mode = "remote"
        path = record(results, mode, remote)
    else:
        base_url, token, (store, server) = start_pulse_temp()
        try:
            time.sleep(0.05)  # let the listener settle
            results = run_checks(base_url, token)
        finally:
            server.server_close()
            store.close()
        mode = "self-check"
        path = record(results, mode, base_url)

    passed = sum(1 for r in results if r["ok"])
    for r in results:
        print(f"{'ok ' if r['ok'] else 'FAIL'} {r['name']}"
              + (f" — {r['detail']}" if not r["ok"] else ""))
    print(f"monitor [{mode}]: {passed}/{len(results)} passed -> {path}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
