import io
import json
import os
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from unittest.mock import patch

GENERIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if GENERIC_DIR not in sys.path:
    sys.path.insert(0, GENERIC_DIR)

from utils.auth import DEFAULT_REQUEST_TIMEOUT, FakeResponse, FatalAuthError, OptiplyAuthenticator


class ResponseStub:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {"data": []}
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        raise Exception(self.text or self.status_code)


class AuthTests(unittest.TestCase):
    def make_auth(self, tmpdir, creds=None):
        config_path = os.path.join(tmpdir, "tenant_config.json")
        with open(config_path, "w") as f:
            json.dump({"apiCredentials": {"access_token": "old"}}, f)
        return OptiplyAuthenticator(
            {"access_token": "old", "client_id": "cid", "client_secret": "csecret", **(creds or {})},
            config_path,
            tmpdir,
        )

    def test_get_data_paginates_and_preserves_params(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir)
            params = {"filter[x]": "y", "page[limit]": 2}
            calls = []

            def fake_request(method, **kwargs):
                calls.append(dict(kwargs["params"]))
                data = [{"id": "1"}] if len(calls) == 1 else []
                return ResponseStub(payload={"data": data})

            with patch.object(auth, "_request", side_effect=fake_request):
                self.assertEqual(auth.get_data("https://example.test/items", params=params), [{"id": "1"}])

            self.assertEqual(params, {"filter[x]": "y", "page[limit]": 2})
            self.assertEqual(calls[0]["page[offset]"], 0)
            self.assertEqual(calls[1]["page[offset]"], 2)
            self.assertEqual(calls[1]["filter[x]"], "y")

    def test_get_data_without_pagination_one_request(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir)
            params = {"a": "b"}
            with patch.object(auth, "_request", return_value=ResponseStub(payload={"data": [{"id": 1}]})) as req:
                self.assertEqual(auth.get_data("u", pagination=False, params=params), [{"id": 1}])
            self.assertEqual(req.call_count, 1)
            self.assertEqual(params, {"a": "b"})
            self.assertEqual(req.call_args.kwargs, {"url": "u", "params": {"a": "b"}})

    def test_default_timeout_and_explicit_timeout_preserved(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir)
            with patch("utils.auth.requests.request", return_value=ResponseStub()) as req:
                auth._request("GET", url="u")
                self.assertEqual(req.call_args.kwargs["timeout"], DEFAULT_REQUEST_TIMEOUT)
                auth._request("GET", url="u", timeout=3)
                self.assertEqual(req.call_args.kwargs["timeout"], 3)

    def test_401_refreshes_once_and_retries_original_request(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir)
            responses = [
                ResponseStub(401, text="expired"),
                ResponseStub(200, {"access_token": "new", "refresh_token": "r"}),
                ResponseStub(200, {"data": []}),
            ]
            with patch("utils.auth.requests.request", side_effect=responses) as req:
                resp = auth._request("GET", url="https://api.test/products")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(auth.config["access_token"], "new")
            self.assertEqual(req.call_count, 3)
            self.assertEqual(req.call_args.kwargs["headers"]["Authorization"], "Bearer new")

    def test_dummy_401_raises_fatal_without_recursive_refresh_or_retry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir)
            with patch("utils.auth.requests.request", return_value=ResponseStub(401, text="bad credentials")) as req, \
                    patch.object(auth, "get_access") as get_access:
                with self.assertRaises(FatalAuthError):
                    auth._request("POST", dummy=True, url="https://dashboard.test/auth/oauth/token", data={})
            self.assertEqual(req.call_count, 1)
            get_access.assert_not_called()

    def test_fake_response_uuid_contract(self):
        data = FakeResponse().json()["data"]
        self.assertIsInstance(data["id"], int)
        uuid.UUID(data["attributes"]["uuid"])

    def test_non_test_request_does_not_log_token_or_payload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir, {"access_token": "super-secret-token"})
            payload = json.dumps({"data": {"attributes": {"name": "sensitive-item"}}})
            out = io.StringIO()
            with patch("utils.auth.requests.request", return_value=ResponseStub()), redirect_stdout(out):
                auth._request("POST", url="https://api.test/products", data=payload)
            printed = out.getvalue()
            self.assertIn("POST URL=[https://api.test/products]", printed)
            self.assertIn("STATUS CODE 200", printed)
            self.assertNotIn("super-secret-token", printed)
            self.assertNotIn("Authorization", printed)
            self.assertNotIn("sensitive-item", printed)

    def test_test_payload_cleanup_missing_remote_data_date_and_no_payload_logging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth = self.make_auth(tmpdir, {"hotglue_test": True})
            payload = json.dumps({"data": {"attributes": {"name": "item", "password": "secret"}}})
            out = io.StringIO()
            with redirect_stdout(out):
                resp = auth._request("POST", url="https://api.test/products", data=payload)
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("secret", out.getvalue())
            self.assertNotIn("password", out.getvalue())
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "test_output.csv")))


if __name__ == "__main__":
    unittest.main()
