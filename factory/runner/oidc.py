"""OIDC token verification (R-018) — operator identity that is verified, not assumed.

OpenJCockpit's authorization starts at a Keycloak realm: every API call
carries a bearer token whose `realm_access.roles` decide what the caller may
do, and an unmapped route is refused. Foundry's runner has no server, but the
question is the same one governance §1 asks: **who is running the factory, and
may they?** `tick` on a VM or in CI runs under a human's or a service's
credentials; today that identity is assumed. This module makes it checkable —
stdlib only, no OIDC library:

- **RS256 verification in pure Python.** A JWT's signature is checked with
  `pow()` against the RSA public key from a JWKS (file or URL), PKCS#1 v1.5
  padding verified strictly (leading `00 01`, ≥8 `0xFF`, `00` separator, the
  exact SHA-256 DigestInfo). No dependencies, no C extensions.
- **Fail closed, R-007 style.** The algorithm is an allow-list of one (`RS256`
  — `none` and HMAC variants are refused, not "handled"); `exp` is required;
  `iss`/`aud` are checked when configured; leeway is explicit and injectable
  (`now=`) so tests are deterministic (AC5 discipline).
- **Realm roles → the R-015 registry.** Keycloak realm roles named
  `foundry-{admin,operator,approver,viewer}` map onto `authz.ROLES` one-for-one;
  everything else in `realm_access.roles` grants nothing (the OpenJCockpit
  discipline: built-in realm roles like `default-roles-*` and `offline_access`
  are ignored). The mapped roles become a `RoleRegistry`, so `can(login,
  action)` — including the merge-to-nobody guarantee — is the same enforcement
  point as the file-backed registry.
- **What this is NOT:** a Keycloak deployment, an OIDC client, a session or
  refresh layer. The runner verifies *one token per invocation* and exits; the
  deployment artifacts (`deploy/keycloak/`) and the swap path (realm roles →
  this verifier, or the file registry → a live IdP feed) are documented in
  `deploy/keycloak/README.md`. The forge login remains the admission boundary
  for *tickets* (R-015); this layer gates *operators*.

CLI:
    python3 -m factory.runner.oidc verify <token-file> --jwks <path|url>
        [--issuer I] [--audience A] [--action run_tick] [--leeway 60]
    python3 -m factory.runner.oidc roles  <token-file> --jwks <path|url>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request

from .authz import ROLES, RoleRegistry

#: The only algorithm accepted. `none` and HS* are refused at the door
#: (R-007's fail-closed philosophy applied to tokens).
ALLOWED_ALG = "RS256"

#: DER DigestInfo for sha256WithRSAEncryption (PKCS#1 v1.5, 19-byte prefix):
#: SEQUENCE { SEQUENCE { OID 2.16.840.1.101.3.4.2.1, NULL }, OCTET STRING(32) }
DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

#: Realm-role prefix mapping onto authz.ROLES (OpenJCockpit uses
#: `openjcockpit-*`; Foundry mirrors the pattern with `foundry-*`).
ROLE_PREFIX = "foundry-"

DEFAULT_LEEWAY_SEC = 60


class OidcError(ValueError):
    """Any verification failure — one dialect, callers never parse strings."""


# ----------------------------------------------------------------------
# base64url + JWK
# ----------------------------------------------------------------------
def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + pad)
    except Exception as exc:  # base64.binascii errors vary; one dialect
        raise OidcError(f"invalid base64url segment: {exc}") from exc


def _json_segment(segment: str, label: str) -> dict:
    """Decode one base64url JWT segment as a JSON object (one error dialect)."""
    try:
        parsed = json.loads(_b64url_decode(segment))
    except OidcError:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise OidcError(f"malformed token: {label} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise OidcError(f"malformed token: {label} is not a JSON object")
    return parsed


def _b64url_uint(n: int) -> str:
    length = (n.bit_length() + 7) // 8 or 1
    return base64.urlsafe_b64encode(n.to_bytes(length, "big")).rstrip(b"=").decode()


def jwk_to_rsa(jwk: dict) -> tuple[int, int]:
    """(n, e) from an RSA JWK; anything else is an OidcError."""
    if not isinstance(jwk, dict) or jwk.get("kty") != "RSA":
        raise OidcError("JWK is not an RSA key")
    try:
        n = int.from_bytes(_b64url_decode(str(jwk["n"])), "big")
        e = int.from_bytes(_b64url_decode(str(jwk["e"])), "big")
    except KeyError as exc:
        raise OidcError(f"RSA JWK missing '{exc.args[0]}'") from exc
    except (ValueError, TypeError) as exc:
        raise OidcError(f"RSA JWK malformed: {exc}") from exc
    if n <= 0 or e <= 0:
        raise OidcError("RSA JWK has non-positive modulus/exponent")
    return n, e


def load_jwks(source: str, timeout_sec: float = 10.0) -> dict[str, dict]:
    """JWKS from a local file path or an http(s) URL → `{kid: jwk}`.

    A URL is the live-IdP path (Keycloak's `/protocol/openid-connect/certs`);
    a path is the offline/test path (and how `deploy/keycloak/` artifacts are
    exercised without a server). RSA keys only; other `kty`s grant nothing.
    """
    try:
        if source.startswith(("http://", "https://")):
            with urllib.request.urlopen(source, timeout=timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        else:
            with open(source, encoding="utf-8") as fh:
                data = json.load(fh)
    except OidcError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise OidcError(f"cannot load JWKS from {source!r}: {exc}") from exc
    keys: dict[str, dict] = {}
    if isinstance(data, dict):
        for jwk in data.get("keys", []):
            if isinstance(jwk, dict) and jwk.get("kty") == "RSA" \
                    and jwk.get("n") and jwk.get("e"):
                keys[str(jwk.get("kid") or "")] = jwk
    if not keys:
        raise OidcError(f"no usable RSA keys in JWKS source {source!r}")
    return keys


# ----------------------------------------------------------------------
# RS256 signature verification (pure stdlib: pow + strict PKCS#1 v1.5)
# ----------------------------------------------------------------------
def verify_rs256(n: int, e: int, signing_input: bytes, signature: bytes) -> bool:
    """True when `signature` is a valid PKCS#1 v1.5 RS256 signature.

    Recovers the encoded message with `pow(s, e, n)` and checks the exact
    EMSA-PKCS1-v1_5 structure for SHA-256: `00 01 FF..FF(>=8) 00 || DigestInfo
    || hash`, with the DigestInfo compared in constant time. Anything else —
    wrong length, bad padding, wrong digest — is False.
    """
    k = (n.bit_length() + 7) // 8
    tail_len = len(DIGEST_INFO_PREFIX) + 32  # DigestInfo (19) + hash (32)
    if len(signature) != k or k < 11 + tail_len:
        return False
    s = int.from_bytes(signature, "big")
    if s <= 0 or s >= n:
        return False
    try:
        em = pow(s, e, n).to_bytes(k, "big")
    except (OverflowError, ValueError):
        return False
    if em[0] != 0x00 or em[1] != 0x01:
        return False
    separator = k - 1 - tail_len
    if em[separator] != 0x00:
        return False
    padding = em[2:separator]
    if len(padding) < 8 or any(b != 0xFF for b in padding):
        return False
    expected_tail = DIGEST_INFO_PREFIX + hashlib.sha256(signing_input).digest()
    return hmac.compare_digest(em[separator + 1:], expected_tail)


# ----------------------------------------------------------------------
# JWT verification
# ----------------------------------------------------------------------
def verify_token(token: str, keys: dict[str, dict],
                 issuer: str | None = None, audience: str | None = None,
                 leeway_sec: float = DEFAULT_LEEWAY_SEC,
                 now: float | None = None) -> dict:
    """Verify a compact JWT against `keys`; returns the claims on success.

    Raises `OidcError` for: malformed token, unsupported `alg` (allow-list is
    RS256 only), unknown `kid`, bad signature, missing `exp`, expiry/nbf
    beyond leeway, and `iss`/`aud` mismatch when configured. `now` is
    injectable so tests are deterministic.
    """
    if not isinstance(token, str):
        raise OidcError("token must be a string")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise OidcError("malformed token: expected 3 dot-separated parts")
    header = _json_segment(parts[0], "header")
    claims = _json_segment(parts[1], "claims")
    signature = _b64url_decode(parts[2])
    alg = header.get("alg")
    if alg != ALLOWED_ALG:
        raise OidcError(f"unsupported algorithm {alg!r} (allow-list: {ALLOWED_ALG}) — "
                        f"'none' and HMAC variants are refused, not handled")
    kid = header.get("kid")
    jwk = keys.get(str(kid)) if kid is not None else (keys.get("") or
            (next(iter(keys.values())) if len(keys) == 1 else None))
    if jwk is None:
        raise OidcError(f"no key for kid {kid!r}")
    n, e = jwk_to_rsa(jwk)
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    if not verify_rs256(n, e, signing_input, signature):
        raise OidcError("signature verification failed")
    moment = time.time() if now is None else float(now)
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)):
        raise OidcError("token has no exp — refusing (fail closed)")
    # Expired when the clock is past exp + leeway: leeway tolerates clock
    # skew between IdP and runner (RFC 7519 §4.1.4 "some small leeway").
    if moment > exp + leeway_sec:
        raise OidcError(f"token expired at {exp} (now {moment:.0f})")
    nbf = claims.get("nbf")
    if isinstance(nbf, (int, float)) and moment + leeway_sec < nbf:
        raise OidcError(f"token not valid before {nbf}")
    if issuer is not None and claims.get("iss") != issuer:
        raise OidcError(f"issuer mismatch: {claims.get('iss')!r} != {issuer!r}")
    if audience is not None:
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if audience not in auds:
            raise OidcError(f"audience mismatch: {aud!r} does not include {audience!r}")
    return claims


# ----------------------------------------------------------------------
# realm roles → the R-015 registry
# ----------------------------------------------------------------------
def token_login(claims: dict) -> str:
    """The forge-style identity of a token (preferred_username, else sub)."""
    login = str(claims.get("preferred_username") or claims.get("sub") or "")
    if not login:
        raise OidcError("token has no preferred_username or sub")
    return login


def realm_roles(claims: dict, prefix: str = ROLE_PREFIX) -> list[str]:
    """`foundry-*` realm roles mapped onto authz.ROLES; everything else grants
    nothing (the OpenJCockpit discipline for built-in realm roles)."""
    realm_access = claims.get("realm_access")
    raw = realm_access.get("roles", []) if isinstance(realm_access, dict) else []
    out: list[str] = []
    for role in raw:
        if not isinstance(role, str) or not role.startswith(prefix):
            continue
        bare = role[len(prefix):]
        if bare in ROLES and bare not in out:
            out.append(bare)
    return out


def registry_from_claims(claims: dict, prefix: str = ROLE_PREFIX) -> RoleRegistry:
    """A RoleRegistry whose only member is the token's subject.

    `owner_is_admin=False` on purpose: the owner shortcut is a *file-registry*
    convenience (R-015), not something a token should inherit — a token earns
    its roles through the realm, or earns nothing (deny by default).
    """
    login = token_login(claims)
    return RoleRegistry(members={login: realm_roles(claims, prefix)},
                        owner_is_admin=False)


def check_operator(token: str, jwks_source: str, issuer: str | None = None,
                   audience: str | None = None, action: str = "run_tick",
                   leeway_sec: float = DEFAULT_LEEWAY_SEC,
                   now: float | None = None) -> tuple[bool, str, RoleRegistry | None, str]:
    """The full operator chain: verify → map → authorize.

    Returns `(ok, reason, registry, login)`. Any failure is `(False, reason,
    None-or-registry, "")`-shaped — one dialect, no exceptions for the caller
    to parse. `action` defaults to `run_tick` (starting a run needs operator,
    per OpenJCockpit's authorization model); `merge_pr` fails here for every
    role, because `RoleRegistry.can` says so (AG1/R-015).
    """
    try:
        keys = load_jwks(jwks_source)
        claims = verify_token(token, keys, issuer=issuer, audience=audience,
                              leeway_sec=leeway_sec, now=now)
        login = token_login(claims)
        registry = registry_from_claims(claims)
    except OidcError as exc:
        return False, f"token verification failed: {exc}", None, ""
    if not registry.can(login, action):
        return (False,
                f"{login} lacks the '{action}' permission "
                f"(realm roles: {realm_roles(claims) or 'none'})",
                registry, login)
    return True, "", registry, login


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "login":
        # R-022 (plan G2b): token acquisition lives in oidc_login (grants +
        # cache); this module stays the verification side. Lazy import: no
        # cycle, and `verify`/`roles` keep working if that module is absent.
        from . import oidc_login
        return oidc_login.main(argv)
    if not argv or argv[0] not in ("verify", "roles"):
        print("usage: python3 -m factory.runner.oidc login|verify|roles ...",
              file=sys.stderr)
        print("  login   [--profile NAME] --issuer URL --client-id ID "
              "[--client-secret S] [--device] [--out PATH] [--force]",
              file=sys.stderr)
        print("  verify  <token-file> --jwks <path|url> [--issuer I] "
              "[--audience A] [--action A] [--leeway N]", file=sys.stderr)
        print("  roles   <token-file> --jwks <path|url>", file=sys.stderr)
        return 2
    command = argv[0]
    if len(argv) < 2 or argv[1].startswith("--"):
        print("usage: ... verify|roles <token-file> --jwks <path|url>", file=sys.stderr)
        return 2
    token_path = argv[1]

    def opt(name: str, default=None):
        if name in argv:
            i = argv.index(name)
            if i + 1 < len(argv):
                return argv[i + 1]
        return default

    jwks_source = opt("--jwks")
    if not jwks_source:
        print("oidc: --jwks is required", file=sys.stderr)
        return 2
    issuer = opt("--issuer")
    audience = opt("--audience")
    action = opt("--action", "run_tick")
    try:
        leeway = float(opt("--leeway", str(DEFAULT_LEEWAY_SEC)))
    except ValueError:
        print("oidc: --leeway must be a number", file=sys.stderr)
        return 2
    try:
        with open(token_path, encoding="utf-8") as fh:
            token = fh.read().strip()
    except OSError as exc:
        print(f"oidc: cannot read token file: {exc!r}", file=sys.stderr)
        return 1
    if command == "verify":
        ok, reason, registry, login = check_operator(
            token, jwks_source, issuer=issuer, audience=audience,
            action=action, leeway_sec=leeway)
        print(json.dumps({"ok": ok, "login": login, "action": action,
                          "roles": sorted(registry.roles_for(login)) if registry else [],
                          "reason": reason}, indent=2))
        return 0 if ok else 1
    # roles: verification without the action check
    try:
        keys = load_jwks(jwks_source)
        claims = verify_token(token, keys, issuer=issuer, audience=audience,
                              leeway_sec=leeway)
        print(json.dumps({"login": token_login(claims),
                          "realm_roles": sorted(realm_roles(claims))}, indent=2))
        return 0
    except OidcError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
