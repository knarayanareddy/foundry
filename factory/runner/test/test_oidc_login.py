"""OIDC login/cache tests (R-022, plan G2b) — token ergonomics, offline.

The grants, the cache, and the CLI are exercised against a fake IdP transport
(a callable standing in for the HTTP POST) — no network, no Keycloak, no
secrets on disk beyond tmpdirs. The runner-side gate is exercised end to end
with REAL tokens minted by the test keys (`oidc_keys.py`): operator allowed,
viewer/approver refused, missing/expired cache refused with the login hint.

What is NOT covered here (and says so plainly): a live Keycloak. That is
`deploy/keycloak/e2e-oidc.sh`, a G4a proof the operator runs on a Docker
machine.
"""
import io
import json
import os
import shutil
import stat
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from factory.runner import oidc_login
from factory.runner.oidc_login import (
    DEVICE_GRANT,
    OidcLoginError,
    acquire_token,
    cache_is_fresh,
    device_endpoint,
    login_client_credentials,
    login_device_flow,
    login_refresh,
    read_token_cache,
    token_endpoint,
    write_token_cache,
)
from factory.runner.test.oidc_keys import generate_keypair, jwks_document, mint_token
from factory.runner.test.test_oidc import _NOW, _session_keypair
from factory.runner.test.test_evidence_wiring import (
    LABEL_DONE,
    LABEL_NEEDS_HELP,
    WiringHarness,
)
from factory.runner.journal import read_journal
from factory.runner.ledger import LEDGER_NAME

ISSUER = "https://idp.example/realms/foundry"


class FakeIdP:
    """A callable standing in for the HTTP POST. Routes by URL, answers from
    scripted responses; records every (url, form) for assertions."""

    def __init__(self, device=None, polls=None, token=None):
        self.device = device or {"device_code": "dc-1", "user_code": "WXYZ-1234",
                                 "verification_uri": "https://idp.example/device",
                                 "interval": 5, "expires_in": 60}
        self.polls = list(polls or [])
        self.token = token or {"access_token": "at-new", "expires_in": 300,
                               "refresh_token": "rt-new", "token_type": "Bearer",
                               "scope": "openid"}
        self.calls = []
        self.sleeps = []

    def __call__(self, url, form, timeout):
        self.calls.append((url, form))
        if oidc_login.DEVICE_PATH in url:
            return dict(self.device)
        if self.polls:
            nxt = self.polls.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return dict(self.token)

    def grants(self):
        return [form.get("grant_type") for _url, form in self.calls]


def _pending(code="authorization_pending"):
    return OidcLoginError(f"idp says {code}", code)


class EndpointTests(unittest.TestCase):
    def test_keycloak_convention(self) -> None:
        self.assertEqual(
            token_endpoint(ISSUER),
            ISSUER + "/protocol/openid-connect/token")
        self.assertEqual(
            token_endpoint(ISSUER + "/"),
            ISSUER + "/protocol/openid-connect/token")
        self.assertEqual(
            device_endpoint(ISSUER),
            ISSUER + "/protocol/openid-connect/auth/device")

    def test_overrides_win(self) -> None:
        self.assertEqual(token_endpoint(ISSUER, "http://x/t"), "http://x/t")
        self.assertEqual(device_endpoint(ISSUER, "http://x/d"), "http://x/d")


class HttpMappingTests(unittest.TestCase):
    """_http_post_form: the only socket in the module, mapped to OidcLoginError."""

    def test_success_parses_json(self) -> None:
        response = mock.MagicMock()
        response.__enter__ = mock.Mock(return_value=response)
        response.__exit__ = mock.Mock(return_value=False)
        response.read = mock.Mock(
            return_value=json.dumps({"access_token": "at"}).encode())
        with mock.patch("urllib.request.urlopen", return_value=response):
            out = oidc_login._http_post_form("http://idp/t", {"a": "b"}, 5.0)
        self.assertEqual(out, {"access_token": "at"})

    def test_http_error_carries_the_oidc_code(self) -> None:
        body = json.dumps({"error": "invalid_client",
                           "error_description": "no such client"}).encode()
        err = urllib.error.HTTPError("http://idp/t", 401, "Unauthorized", {},
                                     io.BytesIO(body))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(OidcLoginError) as caught:
                oidc_login._http_post_form("http://idp/t", {}, 5.0)
        self.assertEqual(caught.exception.error_code, "invalid_client")
        self.assertIn("no such client", str(caught.exception))

    def test_connection_failure_is_named(self) -> None:
        err = urllib.error.URLError("connection refused")
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(OidcLoginError) as caught:
                oidc_login._http_post_form("http://idp/t", {}, 5.0)
        self.assertIsNone(caught.exception.error_code)
        self.assertIn("cannot reach", str(caught.exception))

    def test_non_json_body_is_named(self) -> None:
        response = mock.MagicMock()
        response.__enter__ = mock.Mock(return_value=response)
        response.__exit__ = mock.Mock(return_value=False)
        response.read = mock.Mock(return_value=b"<html>proxy error</html>")
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(OidcLoginError):
                oidc_login._http_post_form("http://idp/t", {}, 5.0)


class GrantTests(unittest.TestCase):
    def test_client_credentials_form_and_expiry(self) -> None:
        idp = FakeIdP(token={"access_token": "at", "expires_in": 120})
        out = login_client_credentials(idp, ISSUER, "foundry-runner",
                                       client_secret="s3", now=_NOW)
        url, form = idp.calls[0]
        self.assertEqual(url, token_endpoint(ISSUER))
        self.assertEqual(form["grant_type"], "client_credentials")
        self.assertEqual(form["client_id"], "foundry-runner")
        self.assertEqual(form["client_secret"], "s3")
        self.assertEqual(out["expires_at"], _NOW + 120)

    def test_public_client_sends_no_secret(self) -> None:
        idp = FakeIdP()
        login_client_credentials(idp, ISSUER, "foundry-dashboard", now=_NOW)
        self.assertNotIn("client_secret", idp.calls[0][1])

    def test_missing_access_token_is_an_error(self) -> None:
        with self.assertRaises(OidcLoginError):
            login_client_credentials(lambda u, f, t: {"token_type": "Bearer"},
                                     ISSUER, "cid", now=_NOW)

    def test_device_flow_happy_path_with_pending(self) -> None:
        echoes = []
        sleeps = []
        idp = FakeIdP(polls=[_pending(),
                             {"access_token": "at-dev", "expires_in": 900}])
        out = login_device_flow(idp, ISSUER, "foundry-dashboard",
                                sleep=sleeps.append, clock=lambda: _NOW,
                                echo=echoes.append)
        self.assertEqual(out["access_token"], "at-dev")
        self.assertEqual(out["expires_at"], _NOW + 900)
        self.assertTrue(any("WXYZ-1234" in line and "https://idp.example/device"
                            in line for line in echoes), echoes)
        self.assertEqual(sleeps, [5], "one pending poll, IdP interval honoured")
        self.assertEqual(idp.calls[0][0], device_endpoint(ISSUER))
        self.assertEqual(idp.calls[1][1]["grant_type"], DEVICE_GRANT)
        self.assertEqual(idp.calls[1][1]["device_code"], "dc-1")

    def test_slow_down_grows_the_interval(self) -> None:
        sleeps = []
        idp = FakeIdP(polls=[_pending(), _pending("slow_down"),
                             {"access_token": "at", "expires_in": 60}])
        login_device_flow(idp, ISSUER, "cid", sleep=sleeps.append,
                          clock=lambda: _NOW, echo=lambda *_: None)
        # first pending: the IdP's interval; after slow_down: interval + 5
        self.assertEqual(sleeps, [5.0, 10.0])

    def test_expired_and_denied_are_fatal(self) -> None:
        for code in ("expired_token", "access_denied"):
            with self.subTest(code=code):
                idp = FakeIdP(polls=[_pending(code)])
                with self.assertRaises(OidcLoginError) as caught:
                    login_device_flow(idp, ISSUER, "cid",
                                      sleep=lambda s: None,
                                      clock=lambda: _NOW,
                                      echo=lambda *_: None)
                self.assertIn(code, str(caught.exception))

    def test_ceiling_gives_up_loudly(self) -> None:
        # a clock that jumps past the IdP's expires_in on the second reading
        ticks = iter([_NOW, _NOW + 10_000, _NOW + 20_000])
        idp = FakeIdP(polls=[_pending()])
        with self.assertRaises(OidcLoginError) as caught:
            login_device_flow(idp, ISSUER, "cid", sleep=lambda s: None,
                              clock=lambda: next(ticks),
                              echo=lambda *_: None)
        self.assertIn("gave up", str(caught.exception))

    def test_device_endpoint_without_code_is_an_error(self) -> None:
        with self.assertRaises(OidcLoginError):
            login_device_flow(lambda u, f, t: {"user_code": "X"},
                              ISSUER, "cid", echo=lambda *_: None)

    def test_refresh_form(self) -> None:
        idp = FakeIdP(token={"access_token": "at", "expires_in": 60})
        out = login_refresh(idp, ISSUER, "cid", "rt-old", now=_NOW)
        self.assertEqual(idp.calls[0][1]["grant_type"], "refresh_token")
        self.assertEqual(idp.calls[0][1]["refresh_token"], "rt-old")
        self.assertEqual(out["expires_at"], _NOW + 60)


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "token.json")

    def _response(self, **over):
        response = {"access_token": "at-1", "token_type": "Bearer",
                    "expires_at": _NOW + 300, "refresh_token": "rt-1",
                    "scope": "openid"}
        response.update(over)
        return response

    def test_write_sets_mode_and_fields(self) -> None:
        cache = write_token_cache(self.path, self._response(),
                                  grant="client_credentials",
                                  client_id="foundry-runner", issuer=ISSUER)
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600, "a token cache is a credential")
        self.assertEqual(cache["grant"], "client_credentials")
        self.assertEqual(cache["client_id"], "foundry-runner")
        self.assertEqual(read_token_cache(self.path)["access_token"], "at-1")
        self.assertEqual([p for p in os.listdir(self.tmp) if ".tmp." in p], [],
                         "no temp litter left behind")

    def test_read_accepts_bare_jwt(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("header.payload.signature\n")
        cache = read_token_cache(self.path)
        self.assertEqual(cache["access_token"], "header.payload.signature")
        self.assertIsNone(cache["expires_at"],
                          "a bare JWT has no known expiry — verify checks exp")

    def test_read_refusals(self) -> None:
        self.assertIsNone(read_token_cache(os.path.join(self.tmp, "nope.json")))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("   ")
        self.assertIsNone(read_token_cache(self.path))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{not json and not a jwt}")
        self.assertIsNone(read_token_cache(self.path))

    def test_freshness(self) -> None:
        self.assertTrue(cache_is_fresh({"expires_at": _NOW + 3600}, now=_NOW))
        self.assertFalse(cache_is_fresh({"expires_at": _NOW - 1}, now=_NOW))
        self.assertFalse(cache_is_fresh({"expires_at": None}, now=_NOW))
        self.assertFalse(cache_is_fresh(None, now=_NOW))
        # leeway boundary: exactly at expiry-minus-leeway is already stale
        self.assertFalse(cache_is_fresh({"expires_at": _NOW + 60}, now=_NOW))
        self.assertTrue(cache_is_fresh({"expires_at": _NOW + 61}, now=_NOW,
                                       leeway_sec=60))


class AcquireTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "token.json")
        self.echoes = []
        self.echo = self.echoes.append

    def _cache(self, **over):
        cache = {"access_token": "at-old", "expires_at": _NOW - 10,
                 "refresh_token": "rt-old", "grant": "client_credentials"}
        cache.update(over)
        return cache

    def test_fresh_cache_never_touches_the_idp(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._cache(expires_at=_NOW + 3600), fh)
        idp = FakeIdP()
        out = acquire_token(idp, issuer=ISSUER, client_id="cid",
                            cache_path=self.path, now=_NOW, echo=self.echo)
        self.assertEqual(out["access_token"], "at-old")
        self.assertEqual(idp.calls, [])
        self.assertTrue(any("still valid" in e for e in self.echoes))

    def test_stale_cache_refreshes(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._cache(), fh)
        idp = FakeIdP()
        out = acquire_token(idp, issuer=ISSUER, client_id="cid",
                            cache_path=self.path, now=_NOW, echo=self.echo)
        self.assertEqual(idp.grants(), ["refresh_token"])
        self.assertEqual(out["access_token"], "at-new")
        self.assertEqual(read_token_cache(self.path)["grant"], "refresh_token")

    def test_invalid_grant_falls_through_to_full_login(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._cache(), fh)

        class Rotated(FakeIdP):
            def __call__(self, url, form, timeout):
                if form.get("grant_type") == "refresh_token":
                    self.calls.append((url, form))
                    raise _pending("invalid_grant")
                return super().__call__(url, form, timeout)

        idp = Rotated()
        out = acquire_token(idp, issuer=ISSUER, client_id="cid",
                            cache_path=self.path, now=_NOW, echo=self.echo)
        self.assertEqual(idp.grants(), ["refresh_token", "client_credentials"])
        self.assertEqual(out["grant"], "client_credentials")
        self.assertTrue(any("logging in again" in e for e in self.echoes))

    def test_other_refresh_errors_propagate(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._cache(), fh)
        idp = FakeIdP()

        def broken(url, form, timeout):
            if form.get("grant_type") == "refresh_token":
                raise _pending("invalid_client")
            return idp(url, form, timeout)

        with self.assertRaises(OidcLoginError):
            acquire_token(broken, issuer=ISSUER, client_id="cid",
                          cache_path=self.path, now=_NOW, echo=self.echo)

    def test_force_skips_a_fresh_cache(self) -> None:
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self._cache(expires_at=_NOW + 3600), fh)
        idp = FakeIdP()
        out = acquire_token(idp, issuer=ISSUER, client_id="cid",
                            cache_path=self.path, force=True, now=_NOW,
                            echo=self.echo)
        self.assertEqual(idp.grants(), ["client_credentials"])
        self.assertEqual(out["access_token"], "at-new")

    def test_device_mode_via_acquire(self) -> None:
        idp = FakeIdP(polls=[_pending(),
                             {"access_token": "at-dev", "expires_in": 90}])
        out = acquire_token(idp, issuer=ISSUER, client_id="cid", device=True,
                            cache_path=self.path, now=_NOW, clock=lambda: _NOW,
                            sleep=lambda s: None, echo=self.echo)
        self.assertEqual(out["grant"], "device_code")
        self.assertEqual(read_token_cache(self.path)["grant"], "device_code")

    def test_no_cache_path_returns_the_raw_response(self) -> None:
        idp = FakeIdP()
        out = acquire_token(idp, issuer=ISSUER, client_id="cid", now=_NOW,
                            echo=self.echo)
        self.assertEqual(out["access_token"], "at-new")
        self.assertFalse(os.path.exists(self.path))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_usage_errors(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(oidc_login.main([]), 2)
            self.assertEqual(oidc_login.main(["login"]), 2)
            self.assertEqual(
                oidc_login.main(["login", "--issuer", "http://x"]), 2)
        self.assertIn("required", err.getvalue())

    def test_success_prints_metadata_never_the_token(self) -> None:
        out_path = os.path.join(self.tmp, "tok.json")
        out = io.StringIO()
        with mock.patch.object(oidc_login, "acquire_token") as acquire:
            acquire.return_value = {"grant": "client_credentials",
                                    "expires_at": _NOW + 60,
                                    "access_token": "SUPER-SECRET-JWT"}
            with redirect_stdout(out):
                rc = oidc_login.main(["login", "--issuer", ISSUER,
                                      "--client-id", "cid", "--out", out_path])
        self.assertEqual(rc, 0)
        printed = out.getvalue()
        self.assertNotIn("SUPER-SECRET-JWT", printed)
        self.assertIn('"ok": true', printed)
        kwargs = acquire.call_args.kwargs
        self.assertEqual(kwargs["issuer"], ISSUER)
        self.assertEqual(kwargs["cache_path"], out_path)

    def test_profile_supplies_issuer_and_out(self) -> None:
        profiles = os.path.join(self.tmp, "deploy", "profiles")
        os.makedirs(profiles)
        with open(os.path.join(profiles, "vm.json"), "w", encoding="utf-8") as fh:
            json.dump({"oidc_issuer": ISSUER,
                       "token_file": os.path.join(self.tmp, "cache.json")}, fh)
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        out = io.StringIO()
        with mock.patch.object(oidc_login, "acquire_token") as acquire:
            acquire.return_value = {"grant": "client_credentials",
                                    "expires_at": None}
            with redirect_stdout(out):
                rc = oidc_login.main(["login", "--profile", "vm",
                                      "--client-id", "cid"])
        self.assertEqual(rc, 0)
        kwargs = acquire.call_args.kwargs
        self.assertEqual(kwargs["issuer"], ISSUER)
        self.assertEqual(kwargs["cache_path"], os.path.join(self.tmp, "cache.json"))

    def test_failure_exits_one(self) -> None:
        err = io.StringIO()
        with mock.patch.object(oidc_login, "acquire_token") as acquire:
            acquire.side_effect = OidcLoginError("token endpoint returned HTTP 401")
            with redirect_stderr(err):
                rc = oidc_login.main(["login", "--issuer", ISSUER,
                                      "--client-id", "cid"])
        self.assertEqual(rc, 1)
        self.assertIn("401", err.getvalue())

    def test_oidc_module_dispatches_login(self) -> None:
        from factory.runner import oidc
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(oidc.main(["login"]), 2)  # no issuer -> usage
        self.assertIn("--issuer", err.getvalue())


def _mint(role: str, *, expired: bool = False) -> str:
    keypair = _session_keypair()
    now = time.time()
    claims = {
        "sub": "abc123",
        "preferred_username": f"{role}-person",
        "iss": ISSUER,
        "aud": "foundry-runner",
        "iat": now - 60,
        "exp": (now - 60) if expired else (now + 3600),
        "realm_access": {"roles": [f"foundry-{role}"]},
    }
    return mint_token(claims, keypair)


class RunnerTokenGateTests(WiringHarness):
    """The R-022 gate inside real ticks, with real minted tokens."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.keypair = _session_keypair()
        cls._jwks_cache = None

    def setUp(self) -> None:
        super().setUp()
        # WiringHarness.tmp is a TemporaryDirectory OBJECT (string: .name)
        root = self.tmp.name
        jwks = os.path.join(root, "jwks.json")
        with open(jwks, "w", encoding="utf-8") as fh:
            json.dump(jwks_document(self.keypair), fh)
        self.jwks = jwks
        self.token_path = os.path.join(root, "operator-token.json")

    def _gate(self, token, *, cache_json: bool = True):
        if cache_json:
            with open(self.token_path, "w", encoding="utf-8") as fh:
                json.dump({"access_token": token, "expires_at": None,
                           "grant": "client_credentials"}, fh)
        else:
            with open(self.token_path, "w", encoding="utf-8") as fh:
                fh.write(token)
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, git, _ = self.make_runner(
            forge, require_operator_token=True, token_file=self.token_path,
            oidc_jwks=self.jwks, oidc_issuer=ISSUER,
            oidc_audience="foundry-runner")
        return runner, git

    def test_operator_token_lets_the_run_through(self) -> None:
        runner, git = self._gate(_mint("operator"))
        self.assertEqual(runner.tick(), LABEL_DONE)
        self.assertEqual(len(git.pushes), 1)

    def test_bare_jwt_file_also_works(self) -> None:
        runner, _ = self._gate(_mint("operator"), cache_json=False)
        self.assertEqual(runner.tick(), LABEL_DONE)

    def test_viewer_is_refused_and_it_is_on_the_record(self) -> None:
        runner, git = self._gate(_mint("viewer"))
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [])
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        refused = [e for e in entries
                   if e.get("outcome") == "operator-token-refused"]
        self.assertTrue(refused, entries)
        self.assertIn("run_tick", refused[0].get("payload", {}).get("reason", ""))

    def test_approver_cannot_tick(self) -> None:
        runner, git = self._gate(_mint("approver"))
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [])

    def test_expired_token_is_refused(self) -> None:
        runner, git = self._gate(_mint("operator", expired=True))
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        self.assertEqual(git.pushes, [])

    def test_missing_cache_says_how_to_get_one(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(
            forge, require_operator_token=True,
            token_file=os.path.join(self.tmp.name, "absent.json"),
            oidc_jwks=self.jwks)
        self.assertEqual(runner.tick(), LABEL_NEEDS_HELP)
        entries = read_journal(os.path.join(self.run_dir(), LEDGER_NAME),
                               strict=False)
        refused = [e for e in entries
                   if e.get("outcome") == "operator-token-refused"]
        self.assertTrue(refused)
        self.assertIn("oidc login",
                      refused[0].get("payload", {}).get("reason", ""))

    def test_gate_off_is_today_behaviour(self) -> None:
        forge = self.clean_review_hook()
        self.seed(forge)
        runner, _, _ = self.make_runner(forge)  # no token configured at all
        self.assertEqual(runner.tick(), LABEL_DONE)


if __name__ == "__main__":
    unittest.main()
