# SPDX-License-Identifier: MIT
# Copyright (c) 2026 nodarela
"""Offline tests with synthetic data. No API key, no external network.

    python -m unittest discover -s bridges/mistral-quota -v
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mistral_quota_bridge as bridge  # noqa: E402

VIBE = dict(bridge.SYNTHETIC_BUDGET["vibe_budget"])
API = dict(bridge.SYNTHETIC_BUDGET["api_budget"])


def budget(vibe: dict | None = None, api: dict | None = None) -> dict:
    body: dict = {}
    if vibe is not None:
        body["vibe_budget"] = vibe
    if api is not None:
        body["api_budget"] = api
    return body


def without(source: dict, key: str) -> dict:
    return {name: value for name, value in source.items() if name != key}


class StateDirTest(unittest.TestCase):
    """Every test writes into a throwaway state directory."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patcher = mock.patch.object(bridge, "STATE_DIR", Path(temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)


class TranslationTest(unittest.TestCase):
    def test_complete_response(self) -> None:
        vibe, api = bridge.build_accounts(budget(VIBE, API))
        self.assertEqual((vibe["label"], api["label"]), ("Vibe Code", "API / Studio"))
        window = vibe["windows"][0]
        self.assertEqual(window["usedPercent"], 42.5)
        self.assertEqual(window["resetsAt"], "2030-01-01T00:00:00Z")
        self.assertIn("85.00 EUR of 200.00 EUR", window["label"])
        self.assertIn("115.00 EUR left", window["label"])
        self.assertIn("derived from %", window["label"])
        self.assertIn("PAYG off", window["label"])

    def test_payg_is_only_reported_for_the_vibe_budget(self) -> None:
        api = bridge.build_accounts(budget(VIBE, {**API, "payg_enabled": True}))[1]
        self.assertNotIn("PAYG", api["windows"][0]["label"])

    def test_missing_or_invalid_payg_is_unknown(self) -> None:
        for vibe in (without(VIBE, "payg_enabled"), {**VIBE, "payg_enabled": "no"}, {**VIBE, "payg_enabled": 0}):
            account = bridge.build_accounts(budget(vibe))[0]
            self.assertIn("PAYG unknown", account["windows"][0]["label"])

    def test_missing_or_invalid_percentage_omits_the_window(self) -> None:
        for value in (None, "42", True, -1, float("nan"), float("inf")):
            account = bridge.build_accounts(budget({**VIBE, "usage_percentage": value}))[0]
            self.assertEqual(account["windows"], [], value)
            self.assertIn("percentage unavailable", account["label"])

    def test_overrun_is_clamped_for_the_bar_and_spelled_out(self) -> None:
        window = bridge.build_accounts(budget({**VIBE, "usage_percentage": 104.5}))[0]["windows"][0]
        self.assertEqual(window["usedPercent"], 100.0)
        self.assertIn("over budget (104.5%)", window["label"])
        self.assertIn("209.00 EUR of 200.00 EUR", window["label"])
        self.assertIn("0.00 EUR left", window["label"])

    def test_missing_amount_is_never_invented(self) -> None:
        for value in (None, "200", False, -5, float("nan")):
            window = bridge.build_accounts(budget({**VIBE, "initial_budget": value}))[0]["windows"][0]
            self.assertIn("unavailable of unavailable", window["label"], value)
            self.assertNotIn("0.00", window["label"], value)

    def test_missing_currency_is_not_assumed(self) -> None:
        window = bridge.build_accounts(budget(without(VIBE, "currency")), structured=True)[0]["windows"][0]
        self.assertNotIn("amount", window)
        self.assertNotIn("USD", window["label"])
        self.assertNotIn("EUR", window["label"])

    def test_invalid_reset_is_omitted(self) -> None:
        for value in (None, "", "soon", "2030-01-01T00:00:00", "1970-01-01T00:00:00Z"):
            window = bridge.build_accounts(budget({**VIBE, "reset_at": value}))[0]["windows"][0]
            self.assertNotIn("resetsAt", window, value)

    def test_structured_format(self) -> None:
        window = bridge.build_accounts(budget(VIBE), structured=True)[0]["windows"][0]
        self.assertEqual(window["label"], "Monthly budget")
        self.assertEqual(
            window["amount"],
            {"limit": 200.0, "currency": "EUR", "used": 85.0, "remaining": 115.0, "derivedFromPercent": True},
        )
        self.assertEqual(window["payg"], "disabled")

    def test_provider_instance_only_on_the_vibe_account(self) -> None:
        vibe, api = bridge.build_accounts(budget(VIBE, API), provider_instance="my-instance")
        self.assertEqual(vibe["providerInstanceId"], "my-instance")
        self.assertNotIn("providerInstanceId", api)
        self.assertNotIn("providerInstanceId", bridge.build_accounts(budget(VIBE), provider_instance=None)[0])

    def test_empty_or_malformed_responses(self) -> None:
        for value in (None, {}, [], "no", budget({}, {})):
            self.assertEqual(bridge.build_accounts(value), [], value)


class CacheTest(StateDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.answer: tuple[dict | None, str | None] = (budget(VIBE, API), None)
        self.calls = 0

        def fetch(_: str) -> tuple[dict | None, str | None]:
            self.calls += 1
            return self.answer

        self.cache = bridge.BudgetCache(lambda: "synthetic-key", fetch)

    def expire(self) -> None:
        self.cache.fetched_at = time.monotonic() - bridge.CACHE_TTL_S - 1
        self.cache.retry_at = 0.0

    def test_one_request_per_ttl(self) -> None:
        self.cache.get()
        self.cache.get()
        self.assertEqual(self.calls, 1)

    def test_healthy_reading_has_no_marks(self) -> None:
        payload = self.cache.get()
        self.assertEqual([a["label"] for a in payload["accounts"]], ["Vibe Code", "API / Studio"])

    def test_failure_keeps_the_last_good_data_marked_stale(self) -> None:
        self.cache.get()
        self.expire()
        self.answer = (None, "HTTP 500")
        payload = self.cache.get()
        self.assertEqual(payload["accounts"][0]["windows"][0]["usedPercent"], 42.5)
        self.assertIn("stale", payload["accounts"][0]["label"])

    def test_partial_response_preserves_the_missing_account(self) -> None:
        self.cache.get()
        self.expire()
        self.answer = (budget(None, {**API, "usage_percentage": 20.0}), None)
        by_id = {a["id"]: a for a in self.cache.get()["accounts"]}
        self.assertEqual(by_id["vibe-code"]["windows"][0]["usedPercent"], 42.5)
        self.assertEqual(by_id["api-studio"]["windows"][0]["usedPercent"], 20.0)
        self.assertIn("incomplete data", by_id["vibe-code"]["label"])

    def test_response_without_windows_is_a_failure(self) -> None:
        self.answer = ({}, None)
        payload = self.cache.get()
        self.assertEqual(payload["accounts"], [])
        self.assertIn("no usable budget window", payload["error"])
        self.assertIsNone(self.cache.fetched_at)

    def test_backoff_stops_immediate_retries(self) -> None:
        self.answer = (None, "HTTP 403")
        self.cache.get()
        self.cache.get()
        self.assertEqual(self.calls, 1)

    def test_old_data_is_marked_stale(self) -> None:
        self.cache.get()
        self.cache.fetched_at = time.monotonic() - bridge.STALE_AFTER_S - 5
        self.cache.retry_at = float("inf")
        self.assertIn("stale", self.cache.get()["accounts"][0]["label"])

    def test_missing_key_makes_no_request(self) -> None:
        cache = bridge.BudgetCache(lambda: None, lambda _: self.fail("must not fetch"))
        self.assertEqual(cache.get()["error"], "no API key available")

    def test_credential_error_hides_the_message(self) -> None:
        def broken() -> str:
            raise RuntimeError("secret detail")

        payload = bridge.BudgetCache(broken, lambda _: (None, None)).get()
        self.assertIn("RuntimeError", payload["error"])
        self.assertNotIn("secret detail", json.dumps(payload))

    def test_key_never_reaches_payload_or_log(self) -> None:
        self.answer = (None, "HTTP 401")
        payload = self.cache.get()
        self.assertNotIn("synthetic-key", json.dumps(payload))
        self.assertNotIn("synthetic-key", bridge.log_path().read_text(encoding="utf-8"))


class CredentialAndNetworkTest(unittest.TestCase):
    def test_env_key(self) -> None:
        with mock.patch.dict("os.environ", {bridge.KEY_ENV: "  abc  "}):
            self.assertEqual(bridge.key_from_env(), "abc")
        with mock.patch.dict("os.environ", {bridge.KEY_ENV: ""}):
            self.assertIsNone(bridge.key_from_env())

    def test_default_key_source_is_the_environment(self) -> None:
        self.assertEqual(bridge.parse_args([]).key_source, "env")

    def test_auth_header_styles(self) -> None:
        self.assertEqual(bridge.auth_header("bearer", "k"), ("Authorization", "Bearer k"))
        self.assertEqual(bridge.auth_header("x-api-key", "k"), ("x-api-key", "k"))

    def test_redirects_are_not_followed(self) -> None:
        self.assertIsNone(bridge.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.invalid"))

    def test_invalid_port_is_rejected(self) -> None:
        for value in ("0", "70000"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                bridge.parse_args(["--port", value])


class HttpTest(StateDirTest):
    """A real listener on an ephemeral loopback port."""

    def setUp(self) -> None:
        super().setUp()
        cache = bridge.BudgetCache(lambda: "k", lambda _: (budget(VIBE), None))
        self.server = bridge.BridgeServer((bridge.HOST, 0), bridge.make_handler(cache))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path: str, method: str = "GET", headers: dict | None = None) -> tuple[int, str]:
        request = urllib.request.Request(f"http://{bridge.HOST}:{self.port}{path}", method=method)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", errors="replace")

    def test_usage(self) -> None:
        status, body = self.request("/usage")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["accounts"][0]["id"], "vibe-code")

    def test_foreign_host_header_is_rejected(self) -> None:
        self.assertEqual(self.request("/usage", headers={"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.request("/health", headers={"Host": f"attacker.example:{self.port}"})[0], 403)

    def test_unknown_paths(self) -> None:
        self.assertEqual(self.request("/")[0], 404)
        self.assertEqual(self.request("/other")[0], 404)

    def test_auth_requires_bearer_and_ignores_query_tokens(self) -> None:
        bridge.auth_path().write_text("local-secret", encoding="utf-8")
        self.assertEqual(self.request("/usage")[0], 401)
        self.assertEqual(self.request("/usage?token=local-secret")[0], 401)
        self.assertEqual(self.request("/usage", headers={"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.request("/usage", headers={"Authorization": "Bearer local-secret"})[0], 200)

    def test_empty_auth_file_never_fails_open(self) -> None:
        bridge.auth_path().write_text("  \n", encoding="utf-8")
        self.assertEqual(self.request("/usage")[0], 503)
        self.assertEqual(self.request("/usage", headers={"Authorization": "Bearer "})[0], 503)

    def test_stop_requires_the_token(self) -> None:
        self.assertEqual(self.request("/shutdown", "POST")[0], 403)
        bridge.token_path().write_text("", encoding="utf-8")
        self.assertEqual(self.request("/shutdown", "POST", {"X-Stop-Token": ""})[0], 403)
        bridge.token_path().write_text("a" * 32, encoding="utf-8")
        self.assertEqual(self.request("/shutdown", "POST", {"X-Stop-Token": "b" * 32})[0], 403)
        self.assertEqual(self.request("/shutdown", "POST", {"X-Stop-Token": "a" * 32})[0], 200)
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())

    def test_second_instance_does_not_share_the_port(self) -> None:
        cache = bridge.BudgetCache(lambda: "k", lambda _: (None, None))
        self.assertEqual(bridge.serve(cache, self.port), 0)

    def test_stop_leaves_foreign_programs_alone(self) -> None:
        with mock.patch.object(bridge, "local_health", return_value={"service": "other"}):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bridge.cmd_stop(self.port), 2)


if __name__ == "__main__":
    unittest.main()
