"""What this console can actually reach, and how it knows.

The console makes no outbound request while it renders a page. That is a
property worth keeping: a screen that quietly dials the internet is a screen that
takes four seconds on a plane. So this panel is the one place where a connection
is attempted, and it is attempted the way everything else in the console changes
something — as a **named job**, with a timeout, an audit line, and a cached
result. `/connectors` itself only reads.

Three states, and no fourth:

- **configured, and the last check reached it** — the row carries when, and how
  long it took.
- **configured, and the last check did not** — the row carries the real error,
  verbatim: `HTTP 401`, `timed out`, the `gh` message. Not "check your settings".
- **not configured** — the row names the exact variable or binary that is
  missing, because "set an environment variable" is not an instruction.

A connector nobody has checked says so. `unchecked` is a state, not a green tick:
a panel that guessed "reachable" from the presence of a variable would be the
black box this screen exists to answer.

Credentials are named here and never read aloud. The probe sends a key to the
endpoint that key belongs to, and to nothing else; the cached record carries the
connector, the verdict, the error text and the timing, never a token. `screen()`
asserts that in a test: a canary key in the environment must not appear in the
page.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from .. import secrets as secret_store

UI_DIR = os.path.join("evidence", "ui")
CACHE = os.path.join(UI_DIR, "connectors.json")
#: One short attempt. A connector that cannot answer in this long is, for a
#: person waiting on a page, down.
TIMEOUT = 2.5
#: Nothing here needs a body of any size: a status line is the answer.
READ_CAP = 64 * 1024


def _supplied(names: tuple[str, ...], root: str = ".") -> list[str]:
    """Which of these names have a value here — environment or the secrets file.

    Names only. The console can say *that* a key is supplied and since when; it
    never holds the value long enough to render it (see `factory/secrets.py`).
    """
    from_file = secret_store.present(root)
    return [n for n in names if os.environ.get(n) or n in from_file]


#: The five things the runner reaches out to, each with what it powers and what
#: it needs. This is the whole registry; the screen renders it, the probe walks
#: it, and a test fails if a row exists with no way to check it.
CONNECTORS: tuple[dict, ...] = (
    {
        "id": "github",
        "label": "GitHub",
        "powers": "issues, labels, PR bodies and CI checks — the queue every tick reads",
        "needs": "the gh CLI, and GH_TOKEN or GITHUB_TOKEN",
        "cli": "gh",
        "env": ("GH_TOKEN", "GITHUB_TOKEN"),
        "how": "`gh api rate_limit` — authenticated, costs nothing, proves both the "
               "binary and the token",
    },
    {
        "id": "model",
        "label": "Model provider",
        "powers": "every agent stage: the coding agent is the thing being paid for",
        "needs": "one of ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, "
                 "CLAUDE_CODE_OAUTH_TOKEN, OPENAI_API_KEY",
        "cli": "claude",
        "env": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY"),
        "how": "`GET /v1/models` with the key — a listing, not a completion, so a "
               "check bills nothing",
    },
    {
        "id": "osv",
        "label": "OSV",
        "powers": "the dependency-advisory lookup the secret scan makes",
        "needs": "no credential — api.osv.dev has to answer",
        "url": "https://api.osv.dev/v1/query",
        "how": "one query for a package that is not vulnerable",
    },
    {
        "id": "oidc",
        "label": "OIDC",
        "powers": "who a person is: a role in factory/authz/roles.json is keyed by "
                  "an issuer and a subject",
        "needs": "OIDC_ISSUER (or FOUNDRY_OIDC_ISSUER) — the realm, not a token",
        "env": ("OIDC_ISSUER", "FOUNDRY_OIDC_ISSUER"),
        "how": "the discovery document under the issuer",
    },
    {
        "id": "opa",
        "label": "OPA",
        "powers": "policy decisions when a bundle is evaluated by the engine rather "
                  "than the built-in rules",
        "needs": "the opa binary on PATH",
        "cli": "opa",
        "how": "`opa version` — a local binary, no network at all",
    },
)


def by_id(name: str) -> dict | None:
    return next((c for c in CONNECTORS if c["id"] == name), None)


# ── configuration: offline, always answerable ──────────────────────────────
def config(connector: dict, *, which=shutil.which, root: str = ".") -> dict:
    """What is on this box for this connector, with no packet sent.

    `which` is injectable so a test can ask "what if opa were not installed"
    without uninstalling it.
    """
    found = which(connector["cli"]) if connector.get("cli") else ""
    set_env = _supplied(tuple(connector.get("env", ())), root)
    missing = []
    if connector.get("cli") and not found:
        missing.append(f"`{connector['cli']}` on PATH")
    if connector.get("env") and not set_env:
        names = connector["env"]
        missing.append(" or ".join(f"`{n}`" for n in names))
    issuer = ""
    if connector["id"] == "oidc" and set_env:
        issuer = os.environ.get("OIDC_ISSUER") or os.environ.get("FOUNDRY_OIDC_ISSUER", "")
    return {
        "configured": not missing,
        "missing": missing,
        "cli_path": found,
        "env_set": set_env,
        "issuer": issuer,
    }


def cache_path(root: str = ".") -> str:
    return os.path.join(root, CACHE)


def read_cache(root: str = ".") -> dict:
    """The last check, or an empty answer. Never an exception: a missing or
    corrupt cache is "nothing has been checked", not a broken page."""
    try:
        with open(cache_path(root), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"checked_at": "", "checks": {}}
    if not isinstance(data, dict):
        return {"checked_at": "", "checks": {}}
    data.setdefault("checked_at", "")
    if not isinstance(data.get("checks"), dict):
        data["checks"] = {}
    return data


def write_cache(root: str, payload: dict) -> str:
    path = cache_path(root)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path


# ── the probe: the one place a packet leaves ───────────────────────────────
def _http(url: str, *, data: bytes | None = None, headers: dict | None = None,
          timeout: float = TIMEOUT) -> tuple[bool, str]:
    """One request. The status line is the answer; the body is read and dropped.

    Returns `(ok, detail)` where detail is the real error when it is not ok —
    the exception's own words, not a paraphrase.
    """
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST"
                                if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(READ_CAP)
            return True, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(READ_CAP).decode("utf-8", "replace")
        except Exception:                       # noqa: BLE001 - a body is a bonus
            body = ""
        detail = f"HTTP {exc.code} {exc.reason}".strip()
        snippet = " ".join(body.split())[:200]
        return False, f"{detail} — {snippet}" if snippet else detail
    except Exception as exc:                    # noqa: BLE001 - urllib is a zoo
        return False, f"{type(exc).__name__}: {exc}"


def _run(argv: list[str], timeout: float = TIMEOUT,
         env: dict | None = None) -> tuple[bool, str]:
    """One command, no shell, short rope. Its stderr is the error you see."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              shell=False, env=env)
    except FileNotFoundError:
        return False, f"{argv[0]}: not on PATH"
    except subprocess.TimeoutExpired:
        return False, f"`{' '.join(argv)}` did not answer in {timeout}s"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if done.returncode == 0:
        first = (done.stdout or "").strip().splitlines()
        return True, (first[0][:120] if first else "exit 0")
    said = (done.stderr or done.stdout or "").strip().splitlines()
    return False, f"exit {done.returncode}" + (f": {said[-1]}" if said else "")


def check_one(connector: dict, cfg: dict, *, timeout: float = TIMEOUT,
              http=_http, run=_run, root: str = ".") -> dict:
    """The verdict for one connector, with what was actually tried."""
    started = time.time()
    if not cfg["configured"]:
        return {"state": "absent", "detail": "needs " + ", ".join(cfg["missing"]),
                "how": connector["how"], "ms": 0}
    cid = connector["id"]

    def attempt(fn, *args, **kwargs) -> tuple[bool, str]:
        """A probe that throws is a probe that failed — never a broken page."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:                # noqa: BLE001 - the verdict is the point
            return False, f"{type(exc).__name__}: {exc}"

    if cid == "github":
        # A token written through the console lives in the file, not in this
        # process: hand it to the one child that needs it and to nothing else.
        token = (secret_store.lookup("GH_TOKEN", root)
                 or secret_store.lookup("GITHUB_TOKEN", root))
        child = {}
        if token and not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
            child = {"env": {**os.environ, "GH_TOKEN": token}}
        ok, said = attempt(run, ["gh", "api", "rate_limit"], timeout, **child)
        # the command prints a JSON blob on success; the useful fact is that it
        # answered at all, so the row says that rather than `{`
        detail = "the API answered" if ok else said
    elif cid == "model":
        key = (secret_store.lookup("ANTHROPIC_API_KEY", root)
               or secret_store.lookup("ANTHROPIC_AUTH_TOKEN", root) or "")
        headers = {"anthropic-version": "2023-06-01", "accept": "application/json"}
        if key:
            headers["x-api-key"] = key
        elif secret_store.lookup("OPENAI_API_KEY", root):
            headers["authorization"] = (
                f"Bearer {secret_store.lookup('OPENAI_API_KEY', root)}")
        base = os.environ.get("ANTHROPIC_BASE_URL", "").rstrip("/")
        url = (base or "https://api.anthropic.com") + "/v1/models"
        ok, detail = attempt(http, url, headers=headers, timeout=timeout)
    elif cid == "osv":
        ok, detail = attempt(http,
            connector["url"], data=json.dumps(
                {"package": {"name": "not-a-real-package-foundry", "ecosystem": "PyPI"},
                 "version": "0.0.0"}).encode(),
            headers={"Content-Type": "application/json"}, timeout=timeout)
    elif cid == "oidc":
        issuer = cfg["issuer"].rstrip("/")
        ok, detail = attempt(http, issuer + "/.well-known/openid-configuration",
                             timeout=timeout)
    elif cid == "opa":
        ok, detail = attempt(run, ["opa", "version"], timeout)
        detail = detail if not ok or not detail.startswith("{") else "the binary answered"
    else:                                       # a row with no probe is a bug
        return {"state": "unchecked", "detail": "no probe is wired for this connector",
                "how": connector["how"], "ms": 0}
    return {"state": "ok" if ok else "unreachable", "detail": detail,
            "how": connector["how"], "ms": int((time.time() - started) * 1000)}


def probe(root: str = ".", *, timeout: float = TIMEOUT, which=shutil.which,
          http=_http, run=_run) -> dict:
    """Check every connector, write the cache, return what was found."""
    checks = {}
    for connector in CONNECTORS:
        cfg = config(connector, which=which, root=root)
        checks[connector["id"]] = check_one(connector, cfg, timeout=timeout,
                                            http=http, run=run, root=root)
    payload = {"checked_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
               "checks": checks}
    write_cache(root, payload)
    return payload


def screen_rows(root: str = ".", *, which=shutil.which) -> list[dict]:
    """One row per connector, ready to render: config now, verdict as cached."""
    cache = read_cache(root)
    checked_at = cache.get("checked_at", "")
    rows = []
    for connector in CONNECTORS:
        cfg = config(connector, which=which, root=root)
        verdict = cache.get("checks", {}).get(connector["id"]) or {}
        state = verdict.get("state", "")
        if not cfg["configured"]:
            state = "absent"
        elif state not in ("ok", "unreachable"):
            state = "unchecked"
        rows.append({
            "id": connector["id"],
            "label": connector["label"],
            "powers": connector["powers"],
            "needs": connector["needs"],
            "how": verdict.get("how") or connector["how"],
            "state": state,
            "detail": "" if state == "absent" else verdict.get("detail", ""),
            "ms": verdict.get("ms"),
            "checked_at": checked_at,
        })
    return rows


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="foundry-connectors",
        description="Check what this box can reach, and cache the answer.")
    parser.add_argument("--probe", action="store_true",
                        help="check every connector and cache the answer (the default)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--timeout", type=float, default=TIMEOUT)
    args = parser.parse_args(argv)
    # a key supplied through the console's file is in play for this check, and
    # for nothing else in this process.
    secret_store.apply(args.root)
    result = probe(args.root, timeout=args.timeout)
    width = max(len(c["label"]) for c in CONNECTORS)
    for connector in CONNECTORS:
        got = result["checks"][connector["id"]]
        print(f"{connector['label']:<{width}}  {got['state']:<12}  {got['detail']}")
    print(f"\ncached in {cache_path(args.root)} at {result['checked_at']}")
    # A connector being down is a fact about this machine, not a failure of the
    # check: the job's exit code says "the check ran", which it did.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
