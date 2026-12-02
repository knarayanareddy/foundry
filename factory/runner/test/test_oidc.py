"""OIDC verification tests (R-018) — the full chain, offline.

Stdlib only, with test-only RSA keys generated in-process (`oidc_keys.py`):
sign/verify round-trips, every refusal path (alg allow-list, expiry, nbf,
iss/aud, kid, signature, missing exp), realm-role mapping onto the R-015
registry (including merge-to-nobody), the operator check, and the CLI.

`now=` is injected everywhere a clock is involved — the decision path reads no
wall clock beyond that parameter (the AC5 discipline from the digest spec).
"""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stdout

from factory.runner.test.oidc_keys import (
    generate_keypair,
    jwks_document,
    mint_token,
)
from factory.runner import oidc
from factory.runner.oidc import (
    OidcError,
    check_operator,
    jwk_to_rsa,
    load_jwks,
    realm_roles,
    registry_from_claims,
    token_login,
    verify_rs256,
    verify_token,
)

_NOW = 1_800_000_000.0  # fixed epoch; injectable everywhere

_KEYPAIR = None


def _session_keypair() -> dict:
    """One 1024-bit test keypair per session (generation is the slow part)."""
    global _KEYPAIR
    if _KEYPAIR is None:
        _KEYPAIR = generate_keypair(1024)
    return _KEYPAIR


def _claims(**overrides) -> dict:
    claims = {
        "sub": "abc123",
        "preferred_username": "ops-person",
        "iss": "https://idp.example/realms/foundry",
        "aud": "foundry-runner",
        "iat": _NOW - 60,
        "exp": _NOW + 3600,
        "realm_access": {"roles": ["foundry-operator", "default-roles-foundry",
                                   "offline_access", "uma_authorization"]},
    }
    claims.update(overrides)
    return claims


class OidcTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.keypair = _session_keypair()  # test-only keys, never deployed
        cls.keys = {"test-key-1": jwks_document(cls.keypair)["keys"][0]}

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def jwks_path(self, document=None) -> str:
        path = os.path.join(self.tmp, "jwks.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(document if document is not None
                      else jwks_document(self.keypair), fh)
        return path


class VerificationTests(OidcTestCase):
    def test_round_trip(self) -> None:
        token = mint_token(_claims(), self.keypair)
        claims = verify_token(token, self.keys,
                              issuer="https://idp.example/realms/foundry",
                              audience="foundry-runner", now=_NOW)
        self.assertEqual(claims["preferred_username"], "ops-person")

    def test_signature_is_actually_checked(self) -> None:
        # Two tamper vectors, one keypair, one session:
        # 1. re-mint the SAME claims with a DIFFERENT (fresh) test keypair —
        #    structurally identical token, wrong signer;
        # 2. byte-flip a character of the claims segment.
        other = generate_keypair(1024)
        forged = mint_token(_claims(), other)
        with self.assertRaises(OidcError) as ctx:
            verify_token(forged, self.keys, now=_NOW)
        self.assertIn("signature", str(ctx.exception))
        token = mint_token(_claims(), self.keypair)
        head, claims_seg, sig = token.split(".")
        flip = "A" if claims_seg[10] != "A" else "B"
        tampered = f"{head}.{claims_seg[:10]}{flip}{claims_seg[11:]}.{sig}"
        with self.assertRaises(OidcError):
            verify_token(tampered, self.keys, now=_NOW)

    def test_alg_allow_list_refuses_none_and_hmac(self) -> None:
        for bad_alg in ("none", "HS256", "RS512", ""):
            token = mint_token(_claims(), self.keypair,
                               header_overrides={"alg": bad_alg})
            with self.assertRaises(OidcError) as ctx:
                verify_token(token, self.keys, now=_NOW)
            self.assertIn("unsupported algorithm", str(ctx.exception))

    def test_missing_exp_refuses(self) -> None:
        claims = _claims()
        del claims["exp"]
        token = mint_token(claims, self.keypair)
        with self.assertRaises(OidcError) as ctx:
            verify_token(token, self.keys, now=_NOW)
        self.assertIn("exp", str(ctx.exception))

    def test_expired_and_nbf_with_leeway(self) -> None:
        # exp = now - 30: expired 30 s ago. Leeway tolerates skew, so:
        #   leeway 10  -> moment(1800000000) > exp+10 (1799999980) -> rejected
        #   leeway 45  -> moment(1800000000) <= exp+45 (1800000015) -> accepted
        expired = mint_token(_claims(exp=_NOW - 30), self.keypair)
        with self.assertRaises(OidcError):
            verify_token(expired, self.keys, leeway_sec=10, now=_NOW)
        claims = verify_token(expired, self.keys, leeway_sec=45, now=_NOW)
        self.assertEqual(claims["exp"], _NOW - 30)
        future = mint_token(_claims(nbf=_NOW + 3600), self.keypair)
        with self.assertRaises(OidcError):
            verify_token(future, self.keys, now=_NOW)

    def test_issuer_and_audience_mismatches(self) -> None:
        token = mint_token(_claims(), self.keypair)
        with self.assertRaises(OidcError):
            verify_token(token, self.keys, issuer="https://other.example", now=_NOW)
        with self.assertRaises(OidcError):
            verify_token(token, self.keys, audience="other-client", now=_NOW)
        list_aud = mint_token(_claims(aud=["foundry-runner", "other"]), self.keypair)
        claims = verify_token(list_aud, self.keys, audience="other", now=_NOW)
        self.assertEqual(claims["aud"], ["foundry-runner", "other"])

    def test_unknown_kid_refuses(self) -> None:
        token = mint_token(_claims(), self.keypair, kid="another-key")
        with self.assertRaises(OidcError) as ctx:
            verify_token(token, self.keys, now=_NOW)
        self.assertIn("kid", str(ctx.exception))

    def test_malformed_tokens_refuse(self) -> None:
        for bad in ("", "a.b", "a.b.c.d", "not.a.token"):
            with self.assertRaises(OidcError):
                verify_token(bad, self.keys, now=_NOW)

    def test_verify_rs256_unit(self) -> None:
        n, e = self.keypair["n"], self.keypair["e"]
        message = b"signing input"
        from factory.runner.test.oidc_keys import sign_rs256
        sig = sign_rs256(self.keypair, message)
        self.assertTrue(verify_rs256(n, e, message, sig))
        self.assertFalse(verify_rs256(n, e, b"other input", sig))
        flipped = bytearray(sig)
        flipped[0] ^= 0xFF
        self.assertFalse(verify_rs256(n, e, message, bytes(flipped)))
        self.assertFalse(verify_rs256(n, e, message, sig[:-1] + b"\x00"))
        self.assertFalse(verify_rs256(n, e, message, b"\x00" * len(sig)))

    def test_jwk_parsing_refuses_non_rsa(self) -> None:
        with self.assertRaises(OidcError):
            jwk_to_rsa({"kty": "EC", "crv": "P-256"})
        with self.assertRaises(OidcError):
            jwk_to_rsa({"kty": "RSA", "e": "AQAB"})

    def test_load_jwks_from_file_and_failures(self) -> None:
        keys = load_jwks(self.jwks_path())
        self.assertIn("test-key-1", keys)
        with self.assertRaises(OidcError):
            load_jwks(self.jwks_path({"keys": []}))
        with self.assertRaises(OidcError):
            load_jwks(os.path.join(self.tmp, "missing.json"))
        with self.assertRaises(OidcError):
            load_jwks(self.jwks_path("not json"))


class RealmRoleTests(OidcTestCase):
    def test_only_foundry_prefixed_known_roles_map(self) -> None:
        roles = realm_roles(_claims())
        self.assertEqual(roles, ["operator"])  # built-ins grant nothing

    def test_admin_token_maps_all_four(self) -> None:
        claims = _claims(realm_access={"roles": [
            "foundry-admin", "foundry-operator", "default-roles-foundry"]})
        self.assertEqual(sorted(realm_roles(claims)), ["admin", "operator"])

    def test_registry_from_claims_is_deny_by_default(self) -> None:
        registry = registry_from_claims(_claims())
        self.assertTrue(registry.can("ops-person", "ready_ticket"))
        self.assertFalse(registry.can("ops-person", "approve_gate"))  # independent
        self.assertFalse(registry.can("ops-person", "merge_pr"))      # AG1
        self.assertFalse(registry.can("ops-person", "change_policy"))

    def test_owner_shortcut_does_not_apply_to_tokens(self) -> None:
        # A token earns roles through the realm — the file-registry owner
        # convenience must not leak into the OIDC path.
        claims = _claims(preferred_username="the-owner")
        registry = registry_from_claims(claims)
        self.assertFalse(registry.can("the-owner", "change_policy"))

    def test_token_login_requires_subject(self) -> None:
        with self.assertRaises(OidcError):
            token_login({"sub": "", "preferred_username": ""})
        self.assertEqual(token_login({"sub": "svc-account"}), "svc-account")


class CheckOperatorTests(OidcTestCase):
    def _token(self, path=None, **claim_overrides):
        token = mint_token(_claims(**claim_overrides), self.keypair)
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(token)
        return token

    def test_operator_may_run_tick(self) -> None:
        ok, reason, registry, login = check_operator(
            self._token(), self.jwks_path(),
            issuer="https://idp.example/realms/foundry",
            audience="foundry-runner", action="run_tick", now=_NOW)
        self.assertTrue(ok, reason)
        self.assertEqual(login, "ops-person")
        self.assertIsNotNone(registry)

    def test_approver_cannot_run_tick(self) -> None:
        token = self._token(realm_access={"roles": ["foundry-approver"]})
        ok, reason, _, login = check_operator(token, self.jwks_path(),
                                              action="run_tick", now=_NOW)
        self.assertFalse(ok)
        self.assertIn("run_tick", reason)
        self.assertEqual(login, "ops-person")

    def test_roleless_token_gets_nothing(self) -> None:
        token = self._token(realm_access={"roles": ["offline_access"]})
        ok, reason, _, _ = check_operator(token, self.jwks_path(),
                                          action="run_tick", now=_NOW)
        self.assertFalse(ok)
        self.assertIn("lacks", reason)

    def test_admin_cannot_merge_either(self) -> None:
        token = self._token(realm_access={"roles": ["foundry-admin"]})
        ok, reason, _, _ = check_operator(token, self.jwks_path(),
                                          action="merge_pr", now=_NOW)
        self.assertFalse(ok)

    def test_bad_token_fails_the_chain(self) -> None:
        ok, reason, registry, login = check_operator(
            "garbage", self.jwks_path(), action="run_tick", now=_NOW)
        self.assertFalse(ok)
        self.assertIsNone(registry)
        self.assertEqual(login, "")
        self.assertIn("verification failed", reason)


class CliTests(OidcTestCase):
    def run_cli(self, argv) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = oidc.main(argv)
        return code, buf.getvalue()

    def _setup_files(self, **claim_overrides) -> tuple[str, str]:
        # The CLI verifies against the real clock (no --now knob on purpose:
        # a test backdoor in the verifier would be a bypass), so CLI tokens
        # carry wall-clock-relative expiries.
        moment = time.time()
        base = {"exp": moment + 3600, "iat": moment - 60}
        base.update(claim_overrides)
        token_path = os.path.join(self.tmp, "token.txt")
        token = mint_token(_claims(**base), self.keypair)
        with open(token_path, "w", encoding="utf-8") as fh:
            fh.write(token)
        return token_path, self.jwks_path()

    def test_verify_ok(self) -> None:
        token_path, jwks = self._setup_files()
        code, out = self.run_cli(["verify", token_path, "--jwks", jwks,
                                  "--action", "run_tick"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["login"], "ops-person")
        self.assertEqual(payload["roles"], ["operator", "viewer"])

    def test_verify_denied_exit_1(self) -> None:
        token_path, jwks = self._setup_files(
            realm_access={"roles": ["foundry-viewer"]})
        code, out = self.run_cli(["verify", token_path, "--jwks", jwks])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

    def test_roles_command(self) -> None:
        token_path, jwks = self._setup_files()
        code, out = self.run_cli(["roles", token_path, "--jwks", jwks])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["realm_roles"], ["operator"])

    def test_missing_token_file_exit_1(self) -> None:
        code, _ = self.run_cli(["verify", os.path.join(self.tmp, "nope"),
                                "--jwks", self.jwks_path()])
        self.assertEqual(code, 1)

    def test_usage_exit_2(self) -> None:
        code, _ = self.run_cli([])
        self.assertEqual(code, 2)
        code, _ = self.run_cli(["verify", "token.txt"])  # no --jwks
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
