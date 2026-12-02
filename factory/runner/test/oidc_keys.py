"""Test-only RSA keygen + RS256 token minting — pure stdlib, tests ONLY.

The OIDC verifier (`factory/runner/oidc.py`) is dependency-free, so its tests
must be too: these helpers generate an RSA keypair in-process (Miller-Rabin
over `secrets.randbits` candidates), sign with PKCS#1 v1.5 (the same spec the
verifier checks), and mint compact JWTs.

**These keys are test artifacts, full stop.** They are generated per test
session, never deployed, never committed, and must never be mistaken for —
or reused as — real credentials. 1024 bits keeps the suite fast (<1 s); the
verification logic under test is key-size agnostic.

Note the deliberate independence: the DigestInfo constant here is written
from the PKCS#1/PKIX spec, not imported from `oidc.py` — a shared constant
would let one wrong byte pass both sides and fail against real Keycloak.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets

# DER DigestInfo for sha256WithRSAEncryption (from the spec:
# SEQUENCE { SEQUENCE { OID 2.16.840.1.101.3.4.2.1, NULL }, OCTET STRING(32) })
_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")

_SMALL_PRIMES = [
    2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71,
    73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139, 149, 151,
    157, 163, 167, 173, 179, 181, 191, 193, 197, 199, 211,
]


def _b64url_uint(n: int) -> str:
    length = (n.bit_length() + 7) // 8 or 1
    return base64.urlsafe_b64encode(n.to_bytes(length, "big")).rstrip(b"=").decode()


def _b64url_bytes(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _is_probable_prime(n: int, rounds: int = 32) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d = n - 1
    r = 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits)
        candidate |= (1 << (bits - 1)) | 1  # exact bit length + odd
        if any(candidate % p == 0 for p in _SMALL_PRIMES):
            continue
        if _is_probable_prime(candidate):
            return candidate


def generate_keypair(bits: int = 1024) -> dict:
    """A fresh RSA keypair: {n, e, d, p, q, bits}. e = 65537."""
    e = 65537
    while True:
        p = _gen_prime(bits // 2)
        q = _gen_prime(bits - bits // 2)
        if p == q:
            continue
        n = p * q
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue  # gcd(e, phi) != 1 — reroll q
        return {"n": n, "e": e, "d": d, "p": p, "q": q, "bits": n.bit_length()}


def jwk_for(keypair: dict, kid: str = "test-key-1") -> dict:
    return {"kty": "RSA", "kid": kid, "alg": "RS256", "use": "sig",
            "n": _b64url_uint(keypair["n"]), "e": _b64url_uint(keypair["e"])}


def jwks_document(keypair: dict, kid: str = "test-key-1") -> dict:
    return {"keys": [jwk_for(keypair, kid)]}


def sign_rs256(keypair: dict, message: bytes) -> bytes:
    """PKCS#1 v1.5 signature: EM = 00 01 FF..FF 00 || DigestInfo, s = EM^d mod n."""
    k = (keypair["n"].bit_length() + 7) // 8
    digest = hashlib.sha256(message).digest()
    t = _DIGEST_INFO + digest
    if len(t) + 11 > k:
        raise ValueError("key too small for RS256")
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    s = pow(int.from_bytes(em, "big"), keypair["d"], keypair["n"])
    return s.to_bytes(k, "big")


def mint_token(claims: dict, keypair: dict, kid: str = "test-key-1",
               header_overrides: dict | None = None) -> str:
    """A compact JWT signed with `keypair` (RS256 unless overridden)."""
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    if header_overrides:
        header.update(header_overrides)
    signing_input = (
        _b64url_bytes(json.dumps(header, sort_keys=True).encode()) + "." +
        _b64url_bytes(json.dumps(claims, sort_keys=True).encode())
    )
    sig = sign_rs256(keypair, signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url_bytes(sig)}"
