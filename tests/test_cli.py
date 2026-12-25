"""Exercise the public CLI against an isolated home, including stale reviews."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.inbox = self.home / "Downloads"
        self.inbox.mkdir()
        self.archive = self.home / "Documents/Agent File Manager"
        self.recovery = self.home / "Documents/Agent File Manager Recovery"
        self.cfg = self.home / ".config/agent-file-manager/config.json"
        self.file = self.new("Ocean.step", b"model")
        self.run_cli("init", answers="\n\n\nOcean*\n01 Ocean\n01 Design\nHull\n\n")

    def new(self, name, content):
        item = self.inbox / name
        item.write_bytes(content)
        os.utime(item, (10, 10))
        return item

    def run_cli(self, *args, answers="", rc=0):
        result = subprocess.run([sys.executable, "-B", "-m", "agent_file_manager", *args],
                                input=answers, capture_output=True, text=True, timeout=45,
                                env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(result.returncode, rc, result.stderr)
        return result.stdout if not rc else result.stderr

    def preview(self):
        return json.loads(self.run_cli("plan", "--json"))["plan_id"]

    def assert_stopped(self, token):
        self.assertIn("重新预览", self.run_cli("apply", "--confirm", token, rc=1))
        self.assertFalse(self.file.is_symlink())
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.recovery.exists())

    def test_preview_default_is_read_only_and_confirm_is_required(self):
        text = self.run_cli()
        self.assertIn("只读预览", text)
        self.assertIn("Ocean.step", text)
        self.assertIn("Hull", text)
        self.assertIn("匹配规则 Ocean*", text)
        self.assertIn("--confirm " + self.preview(), text)
        self.assertIn("--confirm", self.run_cli("apply", rc=2))
        self.assert_stopped("0" * 64)
        self.assertEqual(json.loads(self.run_cli("pending")), {"batches": []})

    def test_files_arriving_after_review_are_not_swept_up(self):
        token = self.preview()
        other = self.new("Ocean 2.step", b"second")
        self.assert_stopped(token)
        self.assertFalse(other.is_symlink())
        self.assertEqual(other.read_bytes(), b"second")

    def test_same_bytes_replaced_at_same_name_are_detected(self):
        token = self.preview()
        self.file.rename(self.home / "previous")
        self.new(self.file.name, b"model")
        self.assert_stopped(token)

    def test_changed_content_or_config_requires_review(self):
        token = self.preview()
        self.new(self.file.name, b"older")
        self.assert_stopped(token)
        fresh = self.preview()
        config = json.loads(self.cfg.read_text())
        config["min_age"] += 1
        self.cfg.write_text(json.dumps(config))
        self.assert_stopped(fresh)

    def test_index_change_invalidates_review(self):
        batch = json.loads(self.run_cli("apply", "--confirm", self.preview(), "--json"))["batch"]
        self.assertTrue(batch)
        second = self.new("Ocean 2.step", b"new model")
        token = self.preview()
        index = self.archive / "00 打开项目索引.html"
        index.write_bytes(index.read_bytes() + b"\n")
        self.assertIn("重新预览", self.run_cli("apply", "--confirm", token, rc=1))
        self.assertFalse(second.is_symlink())

    def test_preview_escapes_control_characters_in_file_names(self):
        self.new("Ocean\nforged-line.step", b"another")
        self.assertIn("Ocean\\nforged-line.step", self.run_cli())
