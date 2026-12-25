"""Exercise first-run policy in a temporary home with fictional files."""
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_file_manager.config import load
from agent_file_manager.plan import make_plan
from agent_file_manager.setup import init_config


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.downloads = self.home / "Downloads"
        self.downloads.mkdir()
        self.config = self.home / ".config" / "agent-file-manager" / "config.json"

    def wizard(self, *answers):
        with patch("sys.stderr", new=io.StringIO()), patch("builtins.input", side_effect=answers):
            return init_config(self.config)

    def test_private_defaults_and_no_moves_without_rules(self):
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            result = init_config(self.config, defaults=True)
        self.assertEqual(result["rules"], 0)
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        cfg = load(self.config)
        self.assertEqual(cfg.downloads, self.downloads)
        self.assertEqual(cfg.archive, self.home / "Documents" / "Agent File Manager")
        self.assertFalse(cfg.archive_unmatched)
        item = self.downloads / "unknown.txt"
        item.write_text("no match")
        os.utime(item, (1, 1))
        plan, _, _ = make_plan(cfg)
        self.assertEqual(plan["actions"], [])
        self.assertEqual(plan["skipped"], [{"path": str(item), "reason": "未匹配分类规则"}])
        self.assertEqual(list(self.downloads.iterdir()), [item])
        self.assertFalse((self.home / "Documents").exists())

    def test_two_rules_skip_ambiguous_and_unmatched_duplicates(self):
        inbox = self.home / "incoming files"
        inbox.mkdir()
        result = self.wizard(str(inbox), "~/归档", "~/恢复",
                             "*海风*", "01 海风", "01 设计", "样机",
                             "*.pdf", "02 萤火", "01 资料", "设计说明", "")
        self.assertEqual(result["rules"], 2)
        cfg = load(self.config)
        self.assertEqual((cfg.archive, cfg.recovery), (self.home / "归档", self.home / "恢复"))
        for name in ("海风.STEP", "renamed.dat", "海风.pdf"):
            item = inbox / name
            item.write_text("same bytes")
            os.utime(item, (1, 1))
        plan, _, _ = make_plan(cfg)
        self.assertEqual([a["op"] for a in plan["actions"]], ["root", "archive"])
        self.assertEqual(Path(plan["actions"][1]["path"]), inbox / "海风.STEP")
        reasons = {Path(s["path"]).name: s["reason"] for s in plan["skipped"]}
        self.assertEqual(reasons, {"renamed.dat": "未匹配分类规则", "海风.pdf": "多条规则匹配"})
        self.assertFalse(cfg.archive.exists())
        self.assertFalse(cfg.recovery.exists())

    def test_interactive_validation_retries_invalid_rule_values(self):
        self.wizard("", "", "", "../*", "*风*", "海风", "01 海风", "01 设计", "..", "样机", "")
        self.assertEqual(load(self.config).rules, [
            {"pattern": "*风*", "project": "01 海风", "category": "01 设计", "topic": "样机"}
        ])

    def test_cancelled_or_invalid_wizard_leaves_no_config(self):
        for exception in (EOFError(), KeyboardInterrupt()):
            with self.assertRaisesRegex(ValueError, "已取消"):
                self.wizard("", exception)
        with self.assertRaisesRegex(ValueError, "互相独立"):
            self.wizard("", "~/Downloads/Archive", "", "")
        self.assertFalse(self.config.parent.exists())

    def test_refuses_config_among_managed_files(self):
        with self.assertRaisesRegex(ValueError, "配置文件"):
            init_config(self.downloads / "config.json", defaults=True)
        self.assertEqual(list(self.downloads.iterdir()), [])

    def test_case_and_unicode_variants_cannot_bypass_directory_separation(self):
        with self.assertRaisesRegex(ValueError, "互相独立"):
            self.wizard("", "~/downloads/Archive", "", "")
        with self.assertRaisesRegex(ValueError, "互相独立"):
            self.wizard("", "~/Café", "~/Cafe\u0301/sub", "")
        with self.assertRaisesRegex(ValueError, "配置文件"):
            init_config(self.home / "DOWNLOADS" / "config.json", defaults=True)
        self.assertFalse(self.config.parent.exists())

    def test_refuses_existing_or_concurrently_created_config(self):
        self.config.parent.mkdir(parents=True)
        sentinel = "existing configuration"

        def concurrent_writer():
            self.config.write_text(sentinel)
            return ""

        with patch("sys.stderr", new=io.StringIO()), patch("builtins.input", concurrent_writer):
            with self.assertRaises(FileExistsError):
                init_config(self.config)
        with self.assertRaises(FileExistsError):
            init_config(self.config, defaults=True)
        self.assertEqual(self.config.read_text(), sentinel)
        self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_example_defaults_to_reporting_and_requires_boolean_opt_in(self):
        example = Path(__file__).resolve().parents[1] / "examples/config.example.json"
        cfg = load(example)
        self.assertFalse(cfg.archive_unmatched)
        self.assertEqual(len(cfg.rules), 2)
        raw = json.loads(example.read_text(encoding="utf-8"))
        raw.pop("archive_unmatched")
        local = self.home / "example.json"
        local.write_text(json.dumps(raw))
        self.assertFalse(load(local).archive_unmatched)
        for value in ("false", 1, None):
            raw["archive_unmatched"] = value
            local.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "archive_unmatched"):
                load(local)
