"""Tests for the one-shot installer.

Every test runs against a temporary settings file and a temporary login directory: the real
application data is never read or written, and nothing is started.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "install.py"

_spec = importlib.util.spec_from_file_location("agent_usage_install", SCRIPT)
assert _spec is not None and _spec.loader is not None
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = install.main(argv)
    return code, out.getvalue(), err.getvalue()


class SettingsPathTests(unittest.TestCase):
    def test_flag_wins(self) -> None:
        with patch.dict(os.environ, {"T3CODE_HOME": "/ignored"}):
            self.assertEqual(install.resolve_settings_path("/tmp/x.json"), Path("/tmp/x.json"))

    def test_t3code_home_is_used(self) -> None:
        with patch.dict(os.environ, {"T3CODE_HOME": "/tmp/home"}, clear=False):
            self.assertEqual(
                install.resolve_settings_path(None), Path("/tmp/home") / "userdata" / "settings.json"
            )

    def test_default_is_the_data_directory(self) -> None:
        with patch.dict(os.environ, {"T3CODE_HOME": ""}, clear=False):
            self.assertEqual(
                install.resolve_settings_path(None), Path.home() / ".t3" / "userdata" / "settings.json"
            )


class ProviderTests(unittest.TestCase):
    def test_parse_accepts_both_spellings(self) -> None:
        self.assertEqual(install.parse_providers("mistral,antigravity"), (["mistral", "antigravity"], None))
        self.assertEqual(install.parse_providers(" Mistral , Antigravity "), (["mistral", "antigravity"], None))
        self.assertEqual(install.parse_providers("mistral,mistral"), (["mistral"], None))

    def test_parse_rejects_unknown_and_empty(self) -> None:
        names, error = install.parse_providers("gemini")
        self.assertEqual(names, [])
        self.assertIn("unknown provider", error or "")
        names, error = install.parse_providers(" , ")
        self.assertEqual(names, [])
        self.assertIn("no provider", error or "")

    def test_entries_match_the_contract(self) -> None:
        mistral = install.source_entry("mistral")
        antigravity = install.source_entry("antigravity")
        self.assertEqual(mistral["kind"], "http")
        self.assertEqual(mistral["url"], "http://127.0.0.1:8790/usage")
        self.assertEqual(antigravity["url"], "http://127.0.0.1:8793/usage")
        for entry in (mistral, antigravity):
            self.assertEqual(entry["managementKey"], "")
            self.assertIs(entry["enabled"], True)
            self.assertTrue(entry["label"])


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = self.dir / "settings.json"
        self.settings.write_text(
            json.dumps({"version": 1, "usageLimitSources": {"mine": {"kind": "http", "url": "http://x.test"}},
                        "theme": "dark"}),
            encoding="utf-8",
        )

    def test_install_adds_both_and_keeps_unknown_keys(self) -> None:
        code, out, _ = run(["--settings", str(self.settings), "--providers", "mistral,antigravity", "--yes"])
        self.assertEqual(code, 0)
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "dark")
        self.assertIn("mine", data["usageLimitSources"])
        self.assertEqual(data["usageLimitSources"]["mistral-quota"], install.source_entry("mistral"))
        self.assertIn("backup", out)

    def test_a_backup_is_written_and_is_valid_json(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        backups = sorted(self.dir.glob("settings.json.backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("usageLimitSources", json.loads(backups[0].read_text(encoding="utf-8")))

    def test_second_run_changes_nothing(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        before = self.settings.read_text(encoding="utf-8")
        code, out, _ = run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        self.assertEqual(code, 0)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), before)
        self.assertIn("already registered", out)
        self.assertEqual(len(sorted(self.dir.glob("settings.json.backup-*"))), 1)

    def test_antigravity_is_opt_in(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertIn("mistral-quota", data["usageLimitSources"])
        self.assertNotIn("antigravity-quota", data["usageLimitSources"])

    def test_dry_run_writes_nothing(self) -> None:
        before = self.settings.read_text(encoding="utf-8")
        code, out, _ = run(["--settings", str(self.settings), "--providers", "mistral", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("dry run", out)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), before)
        self.assertEqual(sorted(self.dir.glob("settings.json.backup-*")), [])

    def test_no_temporary_file_is_left_behind(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        self.assertEqual(sorted(self.dir.glob("*.tmp")), [])

    def test_uninstall_removes_only_our_entries(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral,antigravity",
             "--startup-dir", str(self.dir / "startup"), "--yes"])
        code, out, _ = run(["--settings", str(self.settings), "--uninstall",
                            "--startup-dir", str(self.dir / "startup")])
        self.assertEqual(code, 0)
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertIn("mine", data["usageLimitSources"])
        self.assertNotIn("mistral-quota", data["usageLimitSources"])
        self.assertNotIn("antigravity-quota", data["usageLimitSources"])
        self.assertIn("removed", out)

    def test_status_reports_both_states(self) -> None:
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        code, out, _ = run(["--status", "--settings", str(self.settings)])
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:8790/usage", out)
        self.assertIn("not registered", out)

    def test_restore_puts_the_previous_file_back(self) -> None:
        original = self.settings.read_text(encoding="utf-8")
        run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        backup = sorted(self.dir.glob("settings.json.backup-*"))[0]
        code, _, _ = run(["--restore", str(backup), "--settings", str(self.settings)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")),
                         json.loads(original))

    def test_a_broken_file_is_refused(self) -> None:
        self.settings.write_text("{", encoding="utf-8")
        code, _, err = run(["--settings", str(self.settings), "--providers", "mistral", "--yes"])
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", err)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{")

    def test_creating_a_missing_file_is_allowed(self) -> None:
        missing = self.dir / "nested" / "settings.json"
        code, _, _ = run(["--settings", str(missing), "--providers", "antigravity", "--yes"])
        self.assertEqual(code, 0)
        data = json.loads(missing.read_text(encoding="utf-8"))
        self.assertEqual(data["usageLimitSources"]["antigravity-quota"], install.source_entry("antigravity"))


class AutostartTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_login_plan_points_at_the_bridge(self) -> None:
        dest, content, _ = install.login_plan("antigravity", self.dir / "item")
        self.assertTrue(str(dest).endswith("item"))
        self.assertIn("antigravity_quota_bridge.py", content)
        self.assertIn("8793", content)

    def test_dry_run_creates_nothing(self) -> None:
        target = self.dir / "startup" / "item"
        ok, message = install.apply_autostart("mistral", dry_run=True, target=target)
        self.assertTrue(ok)
        self.assertIn("would create", message)
        self.assertFalse(target.exists())

    def test_remove_reports_a_missing_item(self) -> None:
        ok, message = install.remove_autostart("mistral", dry_run=False, target=self.dir / "absent")
        self.assertTrue(ok)
        self.assertIn("no login item", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
