"""All scheduled jobs use a temporary home and a mocked launchd endpoint."""
import json
import os
import plistlib
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_file_manager import schedule


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        mock = patch.object(schedule, "_launch")
        self.launch = mock.start()
        self.addCleanup(mock.stop)
        self.inbox = self.home / "Downloads"
        self.inbox.mkdir()
        self.archive = self.home / "My archive"
        self.recovery = self.home / "My recovery"
        self.plist = self.home / "Library/LaunchAgents" / (schedule.LABEL + ".plist")
        self.cfg = self.home / "policy with spaces.json"
        self.cfg.write_text(json.dumps({
            "downloads": str(self.inbox), "recovery": str(self.recovery), "archive": str(self.archive),
            "min_age": 0, "rules": [{"pattern": "Boat*", "project": "01 Boat",
                                    "category": "01 Model", "topic": "Hull"}],
            "archive_unmatched": True, "versions": [], "originals": []
        }))
        self.file = self.inbox / "Boat.step"
        self.file.write_bytes(b"sample model")
        self.target = self.home / "Library/Application Support/Agent File Manager/afm"
        self.target.parent.mkdir(parents=True)
        self.target.write_text("#!/bin/sh\n# Agent File Manager CLI\nexit 1\n")
        self.target.chmod(0o700)
        self.link = self.home / ".local/bin/afm"
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.target)

    def enable(self, mode="preview"):
        schedule.enable(self.cfg, at="08:05", mode=mode)
        return plistlib.loads(self.plist.read_bytes())["ProgramArguments"][-1]

    def test_stale_panel_revision_cannot_authorize_different_rules(self):
        with self.assertRaisesRegex(ValueError, "配置已变更"):
            schedule.enable(self.cfg, at="10:00", mode="apply", expected_revision="old")
        self.assertFalse(self.plist.exists())
        self.launch.assert_not_called()

    def test_disable_checks_explicit_configuration(self):
        self.enable()
        with self.assertRaisesRegex(ValueError, "其他配置"):
            schedule.disable(self.home / "different.json")
        self.assertTrue(self.plist.exists())
        self.launch.assert_called_once_with("bootstrap")

    def test_opt_in_only_and_literal_arguments(self):
        self.assertFalse(schedule.status()["enabled"])
        self.assertFalse(self.plist.exists())
        self.launch.assert_not_called()
        result = schedule.enable(self.cfg, at="07:09")
        self.assertTrue(result["enabled"])
        self.assertEqual(result["mode"], "preview")
        self.assertEqual(result["at"], "07:09")
        self.launch.assert_called_once_with("bootstrap")
        self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o600)
        obj = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(obj["StartCalendarInterval"], {"Hour": 7, "Minute": 9})
        self.assertEqual(obj["ProgramArguments"][:-1],
                         [str(self.link), "schedule-tick", "--config", str(self.cfg), "--confirm"])
        self.assertNotIn("RunAtLoad", obj)
        unrelated = self.plist.parent / "other.plist"
        unrelated.write_bytes(b"not ours")
        with self.assertRaises(FileExistsError):
            self.enable()
        self.cfg.unlink()
        self.assertTrue(schedule.status()["paused"])
        self.assertFalse(schedule.disable()["enabled"])
        self.launch.assert_called_with("bootout")
        self.assertEqual(unrelated.read_bytes(), b"not ours")
        self.assertFalse(self.plist.exists())

    def test_preview_is_read_only_and_summary_contains_no_paths(self):
        result = schedule.tick(self.cfg, token=self.enable())
        self.assertEqual(result["files"], 1)
        self.assertFalse(self.file.is_symlink())
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.recovery.exists())
        self.assertEqual(schedule.status()["last"], result)
        data = schedule._summary().read_text()
        self.assertNotIn(str(self.home), data)
        self.assertNotIn(self.file.name, data)
        self.assertEqual(stat.S_IMODE(schedule._summary().stat().st_mode), 0o600)

    def test_opt_in_apply_preserves_unmatched_and_does_not_clean(self):
        unmatched = self.inbox / "leave-this-alone"
        unmatched.write_bytes(b"same")
        copy = self.inbox / "Boat2.step"
        copy.write_bytes(self.file.read_bytes())
        token = self.enable("apply")
        result = schedule.tick(self.cfg, token=token)
        self.assertTrue(result["batch"])
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(self.file.resolve(), copy.resolve())
        self.assertFalse(unmatched.is_symlink())
        self.assertIsNone(schedule.tick(self.cfg, token=token)["batch"])
        self.assertTrue((self.recovery / result["batch"] / "重复副本" / copy.name).is_file())

    def test_old_tokens_new_policy_and_changed_arguments_cannot_move_files(self):
        token = self.enable("apply")
        self.cfg.write_text(self.cfg.read_text() + "\n")
        self.assertTrue(schedule.status()["paused"])
        self.assertIn("变更", schedule.tick(self.cfg, token=token)["status"])
        schedule.disable()
        self.enable("apply")
        with self.assertRaises(ValueError):
            schedule.tick(self.cfg, token=token)
        with self.assertRaises(ValueError):
            schedule.tick(self.home / "elsewhere", token=token)
        self.assertFalse(self.file.is_symlink())

    def test_policy_modified_during_preview_halts_apply(self):
        token = self.enable("apply")
        original = schedule.preview

        def change(cfg):
            data = original(cfg)
            self.cfg.write_text(self.cfg.read_text() + "\n")
            return data

        with patch.object(schedule, "preview", change):
            self.assertIn("变更", schedule.tick(self.cfg, token=token)["status"])
        self.assertFalse(self.file.is_symlink())

    def test_broken_links_pending_and_old_versions_block_auto_apply(self):
        token = self.enable("apply")
        broken = self.inbox / "broken"
        broken.symlink_to("absent")
        self.assertGreater(schedule.tick(self.cfg, token=token)["warnings"], 0)
        broken.unlink()
        self.assertFalse(self.file.is_symlink())
        with patch.object(schedule, "pending", return_value=["batch"]):
            self.assertIn("未完成", schedule.tick(self.cfg, token=token)["status"])
        for op in ("old_download", "retire"):
            data = {"actions": [{"op": op}], "warnings": [], "broken_links": [],
                    "skipped": [], "version_hints": []}
            with patch.object(schedule, "preview", return_value=data):
                self.assertIn("核对", schedule.tick(self.cfg, token=token)["status"])
        self.assertFalse(self.file.is_symlink())

    def test_report_failure_without_private_error_message(self):
        token = self.enable("apply")
        with patch.object(schedule, "preview", side_effect=ValueError(str(self.file))):
            with self.assertRaisesRegex(RuntimeError, "手动检查"):
                schedule.tick(self.cfg, token=token)
        self.assertNotIn(str(self.file), schedule._summary().read_text())

    def test_reject_missing_or_unknown_installation(self):
        self.target.write_text("foreign executable")
        self.assertFalse(schedule.status()["installed"])
        with self.assertRaises(RuntimeError):
            self.enable()
        self.assertFalse(self.plist.exists())
        self.launch.assert_not_called()

    def test_reject_invalid_times_and_unknown_modes(self):
        for when in ("25:00", "21:6", "12:60", "11:11:11", "9:01", "00:00\n"):
            with self.assertRaises(ValueError):
                schedule.enable(self.cfg, at=when)
        with self.assertRaises(ValueError):
            self.enable("cleanup")
        self.launch.assert_not_called()

    def test_existing_foreign_file_and_symlink_are_untouched(self):
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(b"other")
        self.plist.chmod(0o600)
        self.assertTrue(schedule.status()["conflict"])
        with self.assertRaises(FileExistsError):
            self.enable()
        with self.assertRaises(ValueError):
            schedule.disable()
        self.assertEqual(self.plist.read_bytes(), b"other")
        self.plist.unlink()
        self.plist.symlink_to(self.file)
        with self.assertRaises(ValueError):
            schedule.disable()
        self.assertTrue(self.plist.is_symlink())
        self.launch.assert_not_called()

    def test_failed_bootstrap_and_failed_bootout(self):
        self.launch.side_effect = RuntimeError("not loaded")
        with self.assertRaises(RuntimeError):
            self.enable()
        self.assertFalse(self.plist.exists())
        self.launch.side_effect = None
        self.enable()
        data = self.plist.read_bytes()
        self.launch.side_effect = RuntimeError("busy")
        with self.assertRaises(RuntimeError):
            schedule.disable()
        self.assertEqual(self.plist.read_bytes(), data)

    def test_cli_replays_exact_launchd_arguments_without_launchctl(self):
        import subprocess
        import sys
        self.enable()
        args = plistlib.loads(self.plist.read_bytes())["ProgramArguments"][1:]
        result = subprocess.run([sys.executable, "-B", "-m", "agent_file_manager", *args],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), schedule.status()["last"])
        self.assertFalse(self.file.is_symlink())

    def test_foreign_xml_and_interrupted_registration_do_not_override_unknown_files(self):
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(b'<?xml version="1.0"?><plist')
        self.plist.chmod(0o600)
        self.assertTrue(schedule.status()["conflict"])
        self.plist.unlink()

        def replacement(command):
            self.plist.write_bytes(b"unrelated")
            raise RuntimeError("failed")

        self.launch.side_effect = replacement
        with self.assertRaises(ValueError):
            self.enable()
        self.assertEqual(self.plist.read_bytes(), b"unrelated")

    def test_unknown_summary_file_blocks_automatic_changes(self):
        token = self.enable("apply")
        report = schedule._summary()
        report.write_text("{}")
        with self.assertRaises(ValueError):
            schedule.tick(self.cfg, token=token)
        self.assertEqual(report.read_text(), "{}")
        self.assertFalse(self.file.is_symlink())
