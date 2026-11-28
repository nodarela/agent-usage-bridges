"""Tests for the Antigravity quota bridge.

Everything runs on synthetic responses: no test invokes the real CLI or consumes quota.
It also covers the regression of the incident that spent an inference turn through path
conversion.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parent / "antigravity_quota_bridge.py"

_TMP = tempfile.TemporaryDirectory(prefix="antigravity-quota-tests-")
unittest.addModuleCleanup(_TMP.cleanup)

_spec = importlib.util.spec_from_file_location("antigravity_quota_bridge", SCRIPT)
assert _spec is not None and _spec.loader is not None
usage_source = importlib.util.module_from_spec(_spec)
with patch.dict(os.environ, {"LOCALAPPDATA": _TMP.name, "ANTIGRAVITY_PROVIDER_INSTANCE": "antigravity"}):
    _spec.loader.exec_module(usage_source)


def setUpModule() -> None:
    guard = patch.object(usage_source.subprocess, "run", side_effect=AssertionError("unmocked subprocess"))
    guard.start()
    unittest.addModuleCleanup(guard.stop)


def bucket(identifier: str, window: str, fraction: object, reset: str | None = None) -> dict:
    entry: dict = {"id": identifier, "name": "Limit", "window": window, "remaining_fraction": fraction}
    if reset is not None:
        entry["reset_time"] = reset
    return entry


def payload(groups: list[dict], turns: int = 0, tokens: int = 0) -> dict:
    return {
        "num_turns": turns,
        "usage": {
            "input_tokens": tokens,
            "output_tokens": tokens,
            "thinking_tokens": 0,
            "total_tokens": tokens,
        },
        "command": {"name": "usage", "data": {"groups": groups}},
    }


def full_payload() -> dict:
    return payload(
        [
            {
                "name": "Gemini Models",
                "buckets": [
                    bucket("gemini-weekly", "weekly", 0.42, "2027-02-12T00:46:51Z"),
                    bucket("gemini-5h", "5h", 0.9, "2026-11-27T23:03:38Z"),
                ],
            },
            {
                "name": "Claude and GPT models",
                "buckets": [
                    bucket("3p-weekly", "weekly", 0.0),
                    bucket("3p-5h", "5h", 0.5, "2026-11-27T22:39:10Z"),
                ],
            },
        ]
    )


class FakeRunner:
    """Stand-in for the CLI: returns what it is told and counts invocations."""

    def __init__(self, responses: list) -> None:
        self.responses = responses
        self.calls = 0

    def __call__(self, _exe: Path):
        self.calls += 1
        index = min(self.calls - 1, len(self.responses) - 1)
        return self.responses[index]


def new_cache(runner) -> object:
    return usage_source.UsageCache(runner=runner, cli=Path("C:/fake/agy.exe"))


def expire(cache) -> None:
    """Forces the cache to expire so a new query can be observed."""
    cache._fetched_at = time.monotonic() - (usage_source.CACHE_TTL_S + 1)
    cache._retry_at = 0.0


class ContractTests(unittest.TestCase):
    def test_argv_is_an_explicit_list(self) -> None:
        argv = usage_source.usage_argv(Path("C:/runtime/agy.exe"))
        self.assertEqual(
            argv, ["C:\\runtime\\agy.exe", "-p", "/usage", "--output-format", "json"]
        )
        self.assertIsInstance(argv, list)

    def test_argv_rejects_git_bash_path_conversion(self) -> None:
        # Incident regression: a `/usage` converted into a path spent a real turn.
        converted = [
            "C:/runtime/agy.exe",
            "-p",
            "C:/Program Files/Git/usage",
            "--output-format",
            "json",
        ]
        self.assertFalse(usage_source.argv_is_safe(converted))
        self.assertFalse(
            usage_source.argv_is_safe(
                ["C:/runtime/agy.exe", "-p", "C:\\Program Files\\Git\\usage", "--output-format", "json"]
            )
        )
        self.assertTrue(usage_source.argv_is_safe(usage_source.usage_argv(Path("C:/runtime/agy.exe"))))

    def test_run_cli_never_uses_a_shell(self) -> None:
        captured: dict = {}

        class Completed:
            returncode = 0
            stdout = json.dumps(full_payload())
            stderr = ""

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            return Completed()

        with patch.object(usage_source.subprocess, "run", side_effect=fake_run):
            data, error = usage_source.run_cli(Path("C:/runtime/agy.exe"))

        self.assertIsNone(error)
        self.assertIsInstance(data, dict)
        self.assertIsInstance(captured["argv"], list)
        self.assertIs(captured["kwargs"]["shell"], False)
        self.assertIs(captured["kwargs"]["stdin"], usage_source.subprocess.DEVNULL)
        if os.name == "nt":
            self.assertEqual(
                captured["kwargs"]["creationflags"],
                getattr(usage_source.subprocess, "CREATE_NO_WINDOW", 0),
            )

    def test_zero_turn_payload_accepted(self) -> None:
        self.assertIsNone(usage_source.contract_error(full_payload()))

    def test_zero_tokens_at_top_level_accepted(self) -> None:
        data = full_payload()
        del data["usage"]
        data["input_tokens"] = 0.0
        data["output_tokens"] = 0
        self.assertEqual(usage_source.check_contract(data), (None, None))

    def test_num_turns_must_be_the_integer_zero(self) -> None:
        for value in (False, True, 0.0, "0", None, -1):
            with self.subTest(value=value):
                data = full_payload()
                data["num_turns"] = value
                error, incident = usage_source.check_contract(data)
                self.assertIn("num_turns", error)
                self.assertIsNone(incident)

    def test_tokens_must_be_finite_and_zero(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf"), "0", None, -1):
            with self.subTest(value=value):
                data = full_payload()
                data["usage"]["output_tokens"] = value
                error, incident = usage_source.check_contract(data)
                self.assertIn("output_tokens", error)
                self.assertIsNone(incident)

    def test_other_command_rejected(self) -> None:
        wrong = full_payload()
        wrong["command"]["name"] = "quota"
        for invalid in (wrong, {}, None):
            error, incident = usage_source.check_contract(invalid)
            self.assertIn("not verifiable", error)
            self.assertIsNone(incident)


class TranslationTests(unittest.TestCase):
    def test_four_buckets_become_four_windows(self) -> None:
        accounts, problems = usage_source.build_accounts(full_payload())
        self.assertEqual(problems, [])
        windows = [window for account in accounts for window in account["windows"]]
        self.assertEqual(len(windows), 4)
        self.assertEqual({window["kind"] for window in windows}, {"session", "weekly"})
        labels = [window["label"] for window in windows]
        self.assertEqual(labels, ["Weekly", "5 h", "Weekly", "5 h"])

    def test_used_percent_inverts_remaining_fraction(self) -> None:
        windows, _ = usage_source.build_group_windows(
            "Gemini", [bucket("gemini-5h", "5h", 0.25)], set()
        )
        self.assertEqual(windows[0]["usedPercent"], 75.0)

    def test_exhausted_bucket_is_one_hundred(self) -> None:
        windows, _ = usage_source.build_group_windows("Gemini", [bucket("g", "weekly", 0.0)], set())
        self.assertEqual(windows[0]["usedPercent"], 100.0)

    def test_missing_fraction_is_not_zero(self) -> None:
        windows, problems = usage_source.build_group_windows(
            "Gemini", [bucket("gemini-5h", "5h", None)], set()
        )
        self.assertEqual(windows, [])
        self.assertEqual(problems, ["Gemini \u00b7 5 h: no percentage"])

    def test_invalid_fractions_are_dropped(self) -> None:
        for value in (1.5, -0.1, float("nan"), "0.5", True, [0.5]):
            windows, problems = usage_source.build_group_windows(
                "Gemini", [bucket("gemini-5h", "5h", value)], set()
            )
            self.assertEqual(windows, [], f"fraction {value!r} must not be translated")
            self.assertEqual(len(problems), 1)

    def test_group_without_valid_bucket_is_declared(self) -> None:
        accounts, _ = usage_source.build_accounts(
            payload([{"name": "Gemini Models", "buckets": [bucket("g", "5h", None)]}])
        )
        self.assertEqual(accounts[0]["windows"], [])
        self.assertIn("quota unavailable", accounts[0]["label"])
        self.assertNotIn("usedPercent", json.dumps(accounts))

    def test_reset_time_maps_to_resets_at(self) -> None:
        windows, _ = usage_source.build_group_windows(
            "Gemini", [bucket("g", "weekly", 0.5, "2027-02-12T00:46:51Z")], set()
        )
        self.assertEqual(windows[0]["resetsAt"], "2027-02-12T00:46:51Z")

    def test_no_invented_money_or_payg(self) -> None:
        accounts, _ = usage_source.build_accounts(full_payload())
        for account in accounts:
            for window in account["windows"]:
                self.assertNotIn("amount", window)
                self.assertNotIn("payg", window)
                self.assertNotIn("windowDurationMins", window)

    def test_payload_matches_http_contract_shape(self) -> None:
        accounts, _ = usage_source.build_accounts(full_payload())
        body = {"version": 1, "accounts": accounts}
        self.assertEqual(body["version"], 1)
        seen: set[str] = set()
        for account in body["accounts"]:
            self.assertTrue(account["id"] and account["label"])
            self.assertEqual(account["providerInstanceId"], "antigravity")
            self.assertIsInstance(account["windows"], list)
            for window in account["windows"]:
                self.assertIn(window["kind"], {"session", "weekly", "monthly", "other"})
                self.assertGreaterEqual(window["usedPercent"], 0.0)
                self.assertLessEqual(window["usedPercent"], 100.0)
                self.assertNotIn(window["id"], seen)
                seen.add(window["id"])

    def test_duplicate_ids_stay_unique(self) -> None:
        seen: set[str] = set()
        windows, _ = usage_source.build_group_windows(
            "Gemini",
            [bucket("same", "weekly", 0.1), bucket("same", "5h", 0.2)],
            seen,
        )
        self.assertEqual(len({window["id"] for window in windows}), 2)

    def test_group_label_drops_models_suffix(self) -> None:
        self.assertEqual(usage_source.group_label("Gemini Models"), "Gemini")
        self.assertEqual(usage_source.group_label("Claude and GPT models"), "Claude and GPT")
        self.assertEqual(usage_source.group_label(""), "Antigravity")


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        state_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.incident_path = state_dir / "inference-incident.json"
        self.enterContext(patch.multiple(
            usage_source,
            STATE_DIR=state_dir,
            LOG_PATH=state_dir / "bridge.log",
            INCIDENT_PATH=self.incident_path,
        ))

    def test_partial_failure_keeps_last_valid_data(self) -> None:
        runner = FakeRunner([(full_payload(), None), (None, "timed out")])
        cache = new_cache(runner)
        first = cache.get()
        self.assertEqual(sum(len(item["windows"]) for item in first["accounts"]), 4)
        expire(cache)
        second = cache.get()
        self.assertEqual(sum(len(item["windows"]) for item in second["accounts"]), 4)
        self.assertTrue(any("stale" in item["label"] for item in second["accounts"]))
        self.assertEqual(runner.calls, 2)

    def test_cli_exit_error_reports_only_exit_code(self) -> None:
        completed = usage_source.subprocess.CompletedProcess([], 7, "", "private diagnostic on stderr")
        with patch.object(usage_source.subprocess, "run", return_value=completed):
            body = new_cache(usage_source.run_cli).get()
        self.assertEqual(body["accounts"], [])
        self.assertEqual(body["error"], "CLI failed (exit code 7)")
        self.assertNotIn("usedPercent", json.dumps(body))

    def assert_unverifiable_with_backoff(self, data: dict, field: str) -> None:
        runner = FakeRunner([(data, None), (full_payload(), None)])
        cache = new_cache(runner)
        with patch.object(usage_source.time, "monotonic", return_value=1_000) as clock:
            first = cache.get()
            clock.return_value += usage_source.CACHE_TTL_S - 1
            self.assertEqual(cache.get(), first)
            self.assertEqual(runner.calls, 1)
            clock.return_value += 1
            self.assertEqual(len(cache.get()["accounts"]), 2)
        self.assertEqual(first["accounts"], [])
        self.assertIn("not verifiable", first["error"])
        self.assertIn(field, first["error"])
        self.assertEqual(runner.calls, 2)
        self.assertFalse(self.incident_path.exists())

    def test_missing_num_turns_uses_backoff(self) -> None:
        data = full_payload()
        del data["num_turns"]
        self.assert_unverifiable_with_backoff(data, "num_turns")

    def test_missing_tokens_use_backoff(self) -> None:
        for name in ("input_tokens", "output_tokens"):
            with self.subTest(name=name):
                data = full_payload()
                del data["usage"][name]
                self.assert_unverifiable_with_backoff(data, name)

    def test_bool_tokens_use_backoff(self) -> None:
        for value in (False, True):
            with self.subTest(value=value):
                data = full_payload()
                data["usage"]["input_tokens"] = value
                self.assert_unverifiable_with_backoff(data, "input_tokens")

    def test_positive_turn_locks_across_clock_advance_and_restart(self) -> None:
        runner = FakeRunner([(payload([], turns=1), None), (full_payload(), None)])
        with patch.object(usage_source.time, "monotonic", return_value=1_000) as clock:
            cache = new_cache(runner)
            first = cache.get()
            clock.return_value += 7 * 24 * 60 * 60
            self.assertEqual(cache.get(), first)
            clock.return_value = 5
            self.assertEqual(new_cache(runner).get(), first)
        self.assertEqual(first["accounts"], [])
        self.assertEqual(first["error"], usage_source.INCIDENT_ERROR)
        self.assertEqual(runner.calls, 1)
        incident = json.loads(self.incident_path.read_text(encoding="utf-8"))
        self.assertIsNotNone(datetime.fromisoformat(incident["timestamp"]).tzinfo)
        self.assertEqual(incident["reason"], "inference detected")
        self.assertEqual(incident["num_turns"], 1)
        self.assertEqual(incident["tokens"]["input_tokens"], 0)

    def test_positive_tokens_lock_and_mark_cached_data_stale(self) -> None:
        data = full_payload()
        del data["num_turns"]
        data["usage"]["output_tokens"] = 3
        runner = FakeRunner([(full_payload(), None), (data, None)])
        cache = new_cache(runner)
        first = cache.get()
        expire(cache)
        blocked = cache.get()
        self.assertEqual(blocked["error"], usage_source.INCIDENT_ERROR)
        for current, previous in zip(blocked["accounts"], first["accounts"], strict=True):
            self.assertEqual(current["windows"], previous["windows"])
            self.assertIn("stale", current["label"])
        incident = json.loads(self.incident_path.read_text(encoding="utf-8"))
        self.assertIsNone(incident["num_turns"])
        self.assertEqual(incident["tokens"]["output_tokens"], 3)
        self.assertEqual(runner.calls, 2)

    def test_existing_marker_blocks_subprocess_even_if_record_is_incomplete(self) -> None:
        self.incident_path.write_text("{", encoding="utf-8")
        with patch.object(usage_source.subprocess, "run") as run:
            data, error = usage_source.run_cli(Path("C:/runtime/agy.exe"))
        run.assert_not_called()
        self.assertIsNone(data)
        self.assertEqual(error, usage_source.INCIDENT_ERROR)

    def test_cache_blocks_and_retries_record_after_write_failure(self) -> None:
        runner = FakeRunner([(payload([], turns=1), None), (full_payload(), None)])
        cache = new_cache(runner)
        with patch.object(usage_source, "record_incident", return_value=False):
            self.assertIn("could not be saved", cache.get()["error"])
            self.assertFalse(self.incident_path.exists())
        self.assertEqual(cache.get()["error"], usage_source.INCIDENT_ERROR)
        self.assertTrue(self.incident_path.exists())
        self.assertEqual(runner.calls, 1)

    def test_clear_incident_prints_record_and_allows_next_request(self) -> None:
        runner = FakeRunner([(payload([], tokens=2), None), (full_payload(), None)])
        cache = new_cache(runner)
        self.assertEqual(cache.get()["error"], usage_source.INCIDENT_ERROR)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(usage_source.main(["--clear-incident"]), 0)
        self.assertFalse(self.incident_path.exists())
        self.assertIn(str(self.incident_path), output.getvalue())
        self.assertEqual(json.loads(output.getvalue().splitlines()[-1])["tokens"]["input_tokens"], 2)
        self.assertEqual(len(cache.get()["accounts"]), 2)
        self.assertEqual(runner.calls, 2)

    def test_backoff_grows_and_caps(self) -> None:
        cache = new_cache(FakeRunner([(None, "failure")]))
        cache.get()
        first_wait = cache._retry_at - time.monotonic()
        expire(cache)
        cache.get()
        second_wait = cache._retry_at - time.monotonic()
        self.assertGreater(second_wait, first_wait)
        self.assertLessEqual(second_wait, usage_source.BACKOFF_MAX_S)

    def test_cache_prevents_repeated_execution(self) -> None:
        runner = FakeRunner([(full_payload(), None)])
        cache = new_cache(runner)
        for _ in range(5):
            cache.get()
        self.assertEqual(runner.calls, 1)

    def test_no_executable_reported_clearly(self) -> None:
        cache = new_cache(FakeRunner([(None, "must not be called")]))
        cache._executable = lambda: (None, "Antigravity runtime not found")
        body = cache.get()
        self.assertEqual(body["accounts"], [])
        self.assertIn("runtime", body["error"])
        self.assertEqual(cache._runner.calls, 0)

    def test_fresh_cache_leaves_labels_alone(self) -> None:
        # Freshness is already painted by T3 in the source header; the account name does not repeat it.
        cache = new_cache(FakeRunner([(full_payload(), None)]))
        body = cache.get()
        self.assertEqual([item["label"] for item in body["accounts"]], ["Gemini", "Claude and GPT"])

    def test_stale_cache_marks_the_label(self) -> None:
        cache = new_cache(FakeRunner([(full_payload(), None), (None, "failure")]))
        cache.get()
        expire(cache)
        body = cache.get()
        self.assertTrue(all("stale" in item["label"] for item in body["accounts"]))


class RuntimeResolutionTests(unittest.TestCase):
    def _tree(self, base: Path, release: str, name: str = "agy.exe") -> Path:
        directory = base / "versions" / release
        directory.mkdir(parents=True, exist_ok=True)
        exe = directory / name
        exe.write_text("stub", encoding="utf-8")
        return exe

    def test_active_release_wins_even_if_older(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            older = self._tree(base, "release-old")
            newer = self._tree(base, "release-new")
            old_time = time.time() - 5000
            os.utime(older, (old_time, old_time))
            (base / "active.json").write_text(json.dumps({"releaseId": "release-old"}), encoding="utf-8")
            resolved, problem = usage_source.resolve_cli(base)
            self.assertIsNone(problem)
            self.assertEqual(resolved, older)
            self.assertNotEqual(resolved, newer)

    def test_without_active_json_picks_newest(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            older = self._tree(base, "release-old")
            newer = self._tree(base, "release-new")
            old_time = time.time() - 5000
            os.utime(older, (old_time, old_time))
            resolved, problem = usage_source.resolve_cli(base)
            self.assertIsNone(problem)
            self.assertEqual(resolved, newer)

    def test_missing_runtime_is_explained(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            resolved, problem = usage_source.resolve_cli(Path(raw))
            self.assertIsNone(resolved)
            self.assertIn("not found", problem or "")

    def test_broken_active_json_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            exe = self._tree(base, "release-only")
            (base / "active.json").write_text("{", encoding="utf-8")
            resolved, problem = usage_source.resolve_cli(base)
            self.assertIsNone(problem)
            self.assertEqual(resolved, exe)


class ListenerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection_factory = self.enterContext(patch.object(usage_source.http.client, "HTTPConnection"))
        self.connection = self.connection_factory.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.log = self.enterContext(patch.object(usage_source, "log"))
        self.server = self.enterContext(patch.object(usage_source, "ThreadingHTTPServer"))
        self.bindable = self.enterContext(patch.object(usage_source, "port_is_bindable", return_value=False))

    def test_own_listener_is_reported_as_already_running(self) -> None:
        self.response.read.return_value = json.dumps({
            "service": usage_source.SERVICE_ID,
            "script": str(usage_source.SCRIPT_PATH),
        }).encode()
        self.assertEqual(usage_source.main([]), 0)
        self.connection_factory.assert_called_once_with("127.0.0.1", 8793, timeout=usage_source.HEALTH_TIMEOUT_S)
        self.connection.request.assert_called_once_with("GET", "/health")
        self.connection.close.assert_called_once()
        self.assertIn("instance already running", self.log.call_args.args[0])
        self.server.assert_not_called()

    def test_foreign_listener_exits_nonzero(self) -> None:
        for body in (
            json.dumps({"service": "other", "script": str(usage_source.SCRIPT_PATH)}).encode(),
            json.dumps({"service": usage_source.SERVICE_ID, "script": "another.py"}).encode(),
            b"not JSON",
            b"[]",
        ):
            with self.subTest(body=body):
                self.response.read.return_value = body
                output = io.StringIO()
                with redirect_stderr(output):
                    self.assertEqual(usage_source.main([]), 1)
                self.assertIn("port 8793 is held by a process that is not this bridge", output.getvalue())
                self.log.assert_called_with(output.getvalue().strip())
        self.server.assert_not_called()

    def test_unresponsive_listener_is_foreign(self) -> None:
        self.connection.getresponse.side_effect = TimeoutError
        self.assertEqual(usage_source.listener_status(), "foreign")
        self.connection.close.assert_called_once()

    def test_bindable_port_is_free_without_connecting(self) -> None:
        self.bindable.return_value = True
        self.assertEqual(usage_source.listener_status(), "free")
        self.connection_factory.assert_not_called()

    def test_refused_connection_means_port_is_free(self) -> None:
        self.connection.connect.side_effect = ConnectionRefusedError
        self.assertEqual(usage_source.listener_status(), "free")
        self.connection.close.assert_called_once()


class ResetTimeTests(unittest.TestCase):
    def test_epoch_and_invalid_resets_are_omitted(self) -> None:
        for value in ("1970-01-01T00:00:00Z", "", "tomorrow", None, 0, "2026-12-04T17:39:10"):
            with self.subTest(value=value):
                self.assertIsNone(usage_source.valid_reset(value))

    def test_real_reset_is_kept(self) -> None:
        self.assertEqual(usage_source.valid_reset("2026-12-04T17:39:10Z"), "2026-12-04T17:39:10Z")


class CliTests(unittest.TestCase):
    def test_self_test_runs_without_the_cli(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(usage_source.main(["--self-test"]), 0)
        self.assertIn("self-test OK", output.getvalue())
        self.assertIn('"version": 1', output.getvalue())

    def test_port_is_validated(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            usage_source.main(["--port", "0"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
