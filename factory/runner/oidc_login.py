"""Operator token acquisition + caching (R-022, plan G2b) — session ergonomics without a session service.

The verification half lives in oidc.py (pure stdlib RS256, realm roles -> the
R-015 registry). This module is the other half of the honest answer to "how
does a human or CI job get a token": **no daemon, no session service** (that
is OpenJCockpit's architecture and deliberately out of scope here). The
operator runs one command; the token is cached to a file with an expiry;
`tick` reads the cache and verifies it like any other token.

Three grants, all plain form POSTs (Keycloak speaks all three; stdlib only):

* **client_credentials** — service accounts and CI. The workhorse: no human
  in the loop, secret from the environment (never a flag default).
* **device flow** — humans on machines without a browser redirect. The CLI
  prints a user code + verification URI; the operator approves in any
  browser; the CLI polls. `authorization_pending` and `slow_down` are the
  protocol's "keep waiting", not errors.
* **refresh_token** — silent renewal of a cached token while it still works.

The cache is a JSON file (mode 0600, written tmp+replace) holding
`access_token`, `expires_at`, and whatever the IdP handed back. A bare JWT
dropped into the file by hand also works (`read_token_cache` accepts both);
its `exp` inside is verified by oidc.py like always. Expiry handling is
leeway-aware and clock-injectable so tests are deterministic.

What this is NOT: a token broker, a secrets store, or a place the secret is
logged. On failure the error carries the IdP's OIDC error code and nothing
else — no request bodies, no secrets, no tokens, ever printed.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

#: The device-flow grant type URI (RFC 8628) — spelled out, not abbreviated.
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

#: Keycloak's conventional paths, derivable from the realm issuer.
TOKEN_PATH = "/protocol/openid-connect/token"
DEVICE_PATH = "/protocol/openid-connect/auth/device"

#: A cached token this close to expiry is already stale (clock skew, network
#: latency to the forge). Mirrors oidc.DEFAULT_LEEWAY_SEC's intent.
DEFAULT_LEEWAY_SEC = 60.0

#: Device-flow polling ceiling when the IdP does not say expires_in.
DEFAULT_DEVICE_MAX_SEC = 600.0


class OidcLoginError(RuntimeError):
    """A token request failed. `.error_code` carries the IdP's OIDC code
    (`authorization_pending`, `slow_down`, `invalid_client`, ...) or None."""

    def __init__(self, message: str, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


# ----------------------------------------------------------------------
# endpoints
# ----------------------------------------------------------------------
def token_endpoint(issuer: str, override: str | None = None) -> str:
    return override or issuer.rstrip("/") + TOKEN_PATH


def device_endpoint(issuer: str, override: str | None = None) -> str:
    return override or issuer.rstrip("/") + DEVICE_PATH


# ----------------------------------------------------------------------
# the only HTTP in this module
# ----------------------------------------------------------------------
def _http_post_form(url: str, form: dict, timeout: float) -> dict:
    """POST a form; parse the JSON reply. HTTP errors become OidcLoginError
    carrying the OIDC `error` code — the body is a protocol message, and
    error codes like `authorization_pending` are control flow, not failures."""
    data = urllib.parse.urlencode(form).encode("ascii")
    request = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            code = payload.get("error") if isinstance(payload, dict) else None
            description = (payload.get("error_description")
                           if isinstance(payload, dict) else None)
        except (ValueError, OSError, UnicodeDecodeError):
            code, description = None, None
        detail = f": {description}" if description else ""
        raise OidcLoginError(f"token endpoint returned HTTP {exc.code}{detail}",
                             code) from None
    except (urllib.error.URLError, OSError) as exc:
        raise OidcLoginError(f"cannot reach the token endpoint {url}: {exc}") from None
    try:
        parsed = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        raise OidcLoginError("token endpoint returned non-JSON output") from None
    if not isinstance(parsed, dict):
        raise OidcLoginError("token endpoint returned a JSON non-object")
    return parsed


def _require_access_token(response: dict, grant: str) -> dict:
    token = response.get("access_token")
    if not isinstance(token, str) or not token:
        raise OidcLoginError(f"token response for {grant} carries no access_token")
    return response


# ----------------------------------------------------------------------
# the three grants (post/sleep/now/echo injectable — offline-testable)
# ----------------------------------------------------------------------
def _with_expiry(response: dict, now: float) -> dict:
    out = dict(response)
    expires_in = response.get("expires_in")
    out["expires_at"] = (now + float(expires_in)
                         if isinstance(expires_in, (int, float)) else None)
    return out


def login_client_credentials(post, issuer: str, client_id: str,
                             client_secret: str | None = None,
                             scope: str = "openid", timeout: float = 15.0,
                             endpoint: str | None = None,
                             now: float | None = None) -> dict:
    form = {"grant_type": "client_credentials", "client_id": client_id,
            "scope": scope}
    if client_secret:
        form["client_secret"] = client_secret
    response = _require_access_token(
        post(token_endpoint(issuer, endpoint), form, timeout),
        "client_credentials")
    return _with_expiry(response, time.time() if now is None else now)


def login_device_flow(post, issuer: str, client_id: str,
                      client_secret: str | None = None, scope: str = "openid",
                      timeout: float = 15.0,
                      device_auth_endpoint: str | None = None,
                      token_ep: str | None = None,
                      sleep=time.sleep, clock=None,
                      echo=print, max_sec: float = DEFAULT_DEVICE_MAX_SEC) -> dict:
    """RFC 8628 device flow: ask for a code, show it to the operator, poll.

    `echo` receives the human instructions (user code + verification URI) —
    stdout by default, a list in tests. `clock` is a callable (tests inject a
    fake that advances); polling honours the IdP's `interval` and grows it on
    `slow_down`; `authorization_pending` is expected, so it is control flow,
    never an error.
    """
    moment = clock if callable(clock) else time.time
    issued = post(device_endpoint(issuer, device_auth_endpoint),
                  {"client_id": client_id, "scope": scope}, timeout)
    device_code = issued.get("device_code")
    user_code = issued.get("user_code")
    verification_uri = issued.get("verification_uri")
    if not isinstance(device_code, str) or not device_code:
        raise OidcLoginError("device endpoint returned no device_code")
    if user_code and verification_uri:
        echo(f"Open {verification_uri} and enter the code: {user_code}")
    elif user_code:
        echo(f"Enter the code: {user_code}")
    else:
        echo("The IdP returned no user code — check the device flow is enabled "
             "for this client")
    interval = float(issued.get("interval") or 5)
    ceiling = float(issued.get("expires_in") or max_sec)
    started = moment()
    form = {"grant_type": DEVICE_GRANT, "device_code": device_code,
            "client_id": client_id}
    if client_secret:
        form["client_secret"] = client_secret
    while True:
        try:
            response = _require_access_token(
                post(token_endpoint(issuer, token_ep), form, timeout),
                "device_code")
            return _with_expiry(response, moment())
        except OidcLoginError as exc:
            if exc.error_code == "authorization_pending":
                pass  # the operator has not approved yet — keep waiting
            elif exc.error_code == "slow_down":
                interval += 5.0  # the protocol says: back off, politely
            elif exc.error_code in ("expired_token", "access_denied"):
                raise OidcLoginError(
                    f"device flow {exc.error_code}: the operator did not "
                    f"approve in time (or refused)") from None
            else:
                raise
            if moment() - started >= ceiling:
                raise OidcLoginError(
                    f"device flow gave up after {int(ceiling)}s without an "
                    f"approval") from None
            sleep(interval)


def login_refresh(post, issuer: str, client_id: str, refresh_token: str,
                  client_secret: str | None = None, timeout: float = 15.0,
                  endpoint: str | None = None,
                  now: float | None = None) -> dict:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token,
            "client_id": client_id}
    if client_secret:
        form["client_secret"] = client_secret
    response = _require_access_token(
        post(token_endpoint(issuer, endpoint), form, timeout), "refresh_token")
    return _with_expiry(response, time.time() if now is None else now)


# ----------------------------------------------------------------------
# the cache
# ----------------------------------------------------------------------
def write_token_cache(path: str, response: dict, *, grant: str,
                      client_id: str, issuer: str) -> dict:
    """Persist the token response (0600, tmp+replace). Never logs the token."""
    cache = {"access_token": response.get("access_token"),
             "token_type": response.get("token_type", "Bearer"),
             "expires_at": response.get("expires_at"),
             "refresh_token": response.get("refresh_token"),
             "scope": response.get("scope"),
             "grant": grant, "client_id": client_id, "issuer": issuer,
             "obtained_at": time.time()}
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # 0600 — it is a credential
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return cache


def read_token_cache(path: str) -> dict | None:
    """The cache as a dict, a bare JWT as `{"access_token": ...}`, or None.

    None means "no usable token here" (missing, empty, or unreadable) — the
    caller refuses, it never guesses. A bare JWT has no known expiry; its
    `exp` inside is verified by oidc.py at use time, which is the point of
    verifying rather than trusting the cache.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            content = fh.read().strip()
    except OSError:
        return None
    if not content:
        return None
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("access_token"), str):
        return parsed
    if not isinstance(parsed, dict) and content.count(".") == 2:
        return {"access_token": content, "expires_at": None}
    return None


def cache_is_fresh(cache: dict | None, now: float | None = None,
                   leeway_sec: float = DEFAULT_LEEWAY_SEC) -> bool:
    """A cached token is fresh when its expiry is known and still ahead.

    Unknown expiry (bare JWT) is NOT fresh for login purposes — `acquire`
    would rather re-authenticate than serve a token it cannot date. The
    runner does not use this: it hands the token to oidc.verify, which
    checks `exp` cryptographically.
    """
    if not cache:
        return False
    expires_at = cache.get("expires_at")
    if not isinstance(expires_at, (int, float)):
        return False
    moment = time.time() if now is None else now
    return moment < expires_at - leeway_sec


# ----------------------------------------------------------------------
# orchestration: acquire (cache-first), used by the CLI and tests
# ----------------------------------------------------------------------
def acquire_token(post=None, *, issuer: str, client_id: str,
                  client_secret: str | None = None, scope: str = "openid",
                  device: bool = False, cache_path: str | None = None,
                  force: bool = False, now: float | None = None,
                  sleep=time.sleep, clock=None, echo=print, timeout: float = 15.0,
                  token_ep: str | None = None,
                  device_ep: str | None = None) -> dict:
    """Return a fresh token cache, hitting the IdP only when needed.

    Order: fresh cache -> serve it; stale cache with a refresh_token -> try
    the refresh grant (an IdP that says `invalid_grant` falls through to a
    full login, because rotation invalidated it); otherwise the requested
    grant. `force` skips the cache entirely (and the refresh, which is the
    point of forcing).
    """
    post = post or _http_post_form
    moment = time.time() if now is None else now
    if cache_path and not force:
        cached = read_token_cache(cache_path)
        if cache_is_fresh(cached, now=moment):
            echo("cached operator token is still valid — nothing to fetch")
            return cached
        refresh = (cached or {}).get("refresh_token")
        if refresh and not device:
            try:
                response = login_refresh(
                    post, issuer, client_id, refresh,
                    client_secret=client_secret, timeout=timeout,
                    endpoint=token_ep, now=moment)
                return write_token_cache(cache_path, response,
                                         grant="refresh_token",
                                         client_id=client_id, issuer=issuer)
            except OidcLoginError as exc:
                if exc.error_code != "invalid_grant":
                    raise
                echo(f"refresh rejected ({exc.error_code}) — logging in again")
    if device:
        response = login_device_flow(
            post, issuer, client_id, client_secret=client_secret, scope=scope,
            timeout=timeout, device_auth_endpoint=device_ep,
            token_ep=token_ep, sleep=sleep, clock=clock, echo=echo)
        grant = "device_code"
    else:
        response = login_client_credentials(
            post, issuer, client_id, client_secret=client_secret, scope=scope,
            timeout=timeout, endpoint=token_ep, now=moment)
        grant = "client_credentials"
    if cache_path:
        return write_token_cache(cache_path, response, grant=grant,
                                 client_id=client_id, issuer=issuer)
    return response


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def _profile_defaults(profile: str) -> dict:
    """oidc_issuer + token_file from a deploy profile (raw read — login is
    an operator convenience, not a validation gate)."""
    path = os.path.join("deploy", "profiles", f"{profile}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise OidcLoginError(f"cannot read profile {profile!r}: {exc}") from None
    return {"issuer": data.get("oidc_issuer"),
            "out": data.get("token_file")}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    def opt(name: str, default=None):
        return argv[argv.index(name) + 1] if name in argv and \
            argv.index(name) + 1 < len(argv) else default

    def flag(name: str) -> bool:
        return name in argv

    usage = ("usage: python3 -m factory.runner.oidc login [--profile NAME] "
             "--issuer URL --client-id ID [--client-secret S] [--device] "
             "[--scope S] [--out PATH] [--force] [--token-endpoint URL] "
             "[--device-endpoint URL] [--timeout N]\n"
             "  the secret may also come from FOUNDRY_OIDC_CLIENT_SECRET "
             "(preferred over a flag)")
    if not argv or argv[0] != "login":
        print(usage, file=sys.stderr)
        return 2
    if "--issuer" not in argv and "--profile" not in argv:
        print(f"oidc login: --issuer (or --profile) is required\n{usage}",
              file=sys.stderr)
        return 2
    issuer = opt("--issuer")
    out = opt("--out")
    profile_name = opt("--profile")
    if profile_name:
        try:
            defaults = _profile_defaults(profile_name)
        except OidcLoginError as exc:
            print(f"oidc: {exc}", file=sys.stderr)
            return 2
        issuer = issuer or defaults["issuer"]
        out = out or defaults["out"]
    client_id = opt("--client-id")
    if not issuer or not client_id:
        print(f"oidc login: --issuer and --client-id are required\n{usage}",
              file=sys.stderr)
        return 2
    secret = opt("--client-secret") or os.environ.get("FOUNDRY_OIDC_CLIENT_SECRET")
    if not out:
        out = os.path.join(".factory", "operator-token.json")
    try:
        timeout = float(opt("--timeout", "15"))
    except ValueError:
        print("oidc: --timeout must be a number", file=sys.stderr)
        return 2
    try:
        cache = acquire_token(
            issuer=issuer, client_id=client_id, client_secret=secret,
            scope=opt("--scope", "openid"), device=flag("--device"),
            cache_path=out, force=flag("--force"), timeout=timeout,
            token_ep=opt("--token-endpoint"),
            device_ep=opt("--device-endpoint"))
    except OidcLoginError as exc:
        print(f"oidc login failed: {exc}", file=sys.stderr)
        return 1
    expires_at = cache.get("expires_at")
    print(json.dumps({"ok": True, "out": out, "grant": cache.get("grant"),
                      "expires_at": expires_at,
                      "note": "the token itself is never printed"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
