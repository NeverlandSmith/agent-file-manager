"""Run the same local entry point that a file-capable assistant uses."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agent_file_manager.setup import defaults_for_user


TOOL = Path(__file__).resolve().parents[1] / "scripts/organize.py"


class SkillTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.source = self.home / "Downloads"
        self.archive = self.home / "Documents/Agent File Manager"
        self.recovery = self.home / "Documents/Agent File Manager Recovery"
        self.settings = self.home / ".config/agent-file-manager/config.json"
        self.source.mkdir()

    def invoke(self, *args, choices=None, fails=False):
        cmd = [sys.executable, "-IB", TOOL, *args]
        if choices is not None:
            cmd.append("--input")
        p = subprocess.run(cmd, input=json.dumps(choices), text=True, capture_output=True,
                           env={**os.environ, "HOME": str(self.home)}, cwd=self.home, timeout=15)
        if fails:
            self.assertNotEqual(p.returncode, 0, p.stdout)
            return json.loads(p.stderr)["error"]
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def add(self, name, body):
        path = self.source / name
        path.write_text(body)
        os.utime(path, (time.time() - 600,) * 2)
        return path

    def choice(self, plan, name, project="07 海风"):
        item = next(f for f in plan["files"] if f["name"] == name)
        return dict(id=item["id"], project=project, category="02 设计",
                    topic="样机外壳", reason="已有项目名称与交付记录一致")

    def execute(self, plan, choices=None, *flags):
        return self.invoke("apply", "--confirm", plan["plan_id"], *flags, choices=choices)

    def test_zero_config_new_project_archive_renamed_repeat_and_undo(self):
        original = self.add("海风[1]*.step", "same")
        other = self.add("落地文件.bin", "same")
        unknown = self.add("海风1xx.step", "different")
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in self.source.iterdir()}
        self.assertEqual(self.invoke("scope")["downloads"], str(self.source))
        first = self.invoke("plan")
        self.assertFalse(first["actions"])
        self.assertEqual(len(first["duplicates"]), 1)
        self.assertEqual(first["pending_classification"], 3)
        choices = [self.choice(first, original.name)]
        plan = self.invoke("plan", choices=choices)
        self.assertEqual([a["op"] for a in plan["actions"]], ["root", "archive", "duplicate"])
        self.assertFalse(self.archive.exists() or self.recovery.exists() or self.settings.exists())
        result = self.execute(plan, choices)
        self.assertEqual(result["check"], "可撤回")
        self.assertTrue(original.is_symlink() and other.is_symlink() and other.samefile(original))
        self.assertFalse(unknown.is_symlink())
        dst = original.resolve().relative_to(self.archive)
        self.assertEqual(dst.parts[:2], ("07 海风", "02 设计"))
        self.assertRegex(dst.parts[2], r"^[0-9]{6} 样机外壳$")
        self.assertEqual(dst.parts[3:], (original.name,))
        self.assertEqual(self.invoke("plan")["actions"], [])
        again = self.add("另一天又改名.dat", "same")
        repeat = self.invoke("plan")
        self.assertEqual(repeat["projects"], {"07 海风": ["02 设计"]})
        self.assertEqual([a["op"] for a in repeat["actions"]], ["duplicate"])
        second = self.execute(repeat)
        self.assertTrue(again.is_symlink() and again.samefile(original))
        for output in (second, result):
            self.invoke("check", "--batch", output["batch"])
            self.invoke("undo", "--batch", output["batch"])
        for p, state in before.items():
            self.assertFalse(p.is_symlink())
            self.assertEqual((p.stat().st_ino, p.read_bytes()), state)
        self.assertFalse(self.settings.exists())

    def test_conflict_and_explicit_hold_leave_whole_group(self):
        self.add("海风.step", "A")
        self.add("墨竹.step", "A")
        self.add("alias.bin", "A")
        first = self.invoke("plan")
        a, b = self.choice(first, "海风.step"), self.choice(first, "墨竹.step", "08 墨竹")
        for second in (b, {"id": b["id"], "hold": True}):
            plan = self.invoke("plan", choices=[a, second])
            self.assertFalse(plan["actions"])
            self.assertEqual(len(plan["skipped"]), 3)
        self.assertFalse(self.archive.exists())

    def test_configured_matches_and_ambiguous_rules(self):
        self.add("项目样件.step", "A")
        self.add("copy.bin", "A")
        self.add("项目冲突.stp", "B")
        self.add("冲突副本", "B")
        self.add("未知文件", "C")
        rule = dict(pattern="项目*", project="01 测试", category="01 数模", topic="样件")
        raw = dict(defaults_for_user(), rules=[rule, dict(rule, pattern="*冲突.stp")],
                   archive_unmatched=True)
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps(raw))
        plan = self.invoke("plan")
        self.assertEqual([a["op"] for a in plan["actions"]], ["root", "archive", "duplicate"])
        self.assertEqual(len(plan["skipped"]), 3)
        bad = self.choice(plan, "项目冲突.stp")
        self.assertIn("不能覆盖", self.invoke("plan", choices=[bad], fails=True))
        self.assertEqual(json.loads(self.settings.read_text()), raw)

    def test_changed_decision_file_or_review_cannot_write(self):
        p = self.add("海风.stp", "A")
        choice = self.choice(self.invoke("plan"), p.name)
        plan = self.invoke("plan", choices=[choice])
        for changes in ([dict(choice, project="07 海风/越界")], [choice, choice],
                        [dict(choice, reason="")], [dict(choice, pattern="*")],
                        [dict(choice, topic="其他内容")], []):
            self.invoke("apply", "--confirm", plan["plan_id"], choices=changes, fails=True)
        self.add(p.name, "B")
        self.assertIn("文件变更", self.invoke("apply", "--confirm", plan["plan_id"],
                                          choices=[choice], fails=True))
        self.assertFalse(self.archive.exists() or self.recovery.exists())
        self.assertEqual(p.read_text(), "B")

    def test_different_versions_retained_unknown_and_subfolder_left_in_place(self):
        files = [self.add("海风_v1.dxf", "a"), self.add("海风_最终版.dxf", "b")]
        nested = self.source / "子文件夹"
        nested.mkdir()
        (nested / "部件.dxf").write_text("a")
        recent = self.source / "刚下载.step"
        recent.write_text("x")
        base = self.invoke("plan")
        self.assertEqual(len(base["version_hints"]), 1)
        self.assertEqual(base["protected_downloads"], 2)
        choices = [self.choice(base, p.name) for p in files]
        result = self.execute(self.invoke("plan", choices=choices), choices)
        self.assertEqual(result["counts"], {"root": 1, "archive": 2})
        self.assertFalse(files[0].samefile(files[1]))
        self.assertFalse(recent.is_symlink() or nested.is_symlink())
        self.assertEqual((nested / "部件.dxf").read_text(), "a")

    def test_approved_originals_are_only_referenced(self):
        p = self.add("海风.step", "source")
        folder = self.home / "只读交付"
        folder.mkdir()
        master = self.add("master.step", "source").rename(folder / "master.step")
        identity = master.stat().st_ino
        flags = ("--original", str(folder))
        choices = [self.choice(self.invoke("plan", *flags), p.name)]
        plan = self.invoke("plan", *flags, choices=choices)
        self.assertEqual(plan["actions"][-1]["op"], "reference")
        self.execute(plan, choices, *flags)
        self.assertEqual(p.resolve(), master)
        self.assertEqual(master.stat().st_ino, identity)

    def test_named_keeper_precedes_generic_copy_even_if_sorted_last(self):
        self.add("01.bin", "A")
        p = self.add("海风说明书.pdf", "A")
        choice = self.choice(self.invoke("plan"), p.name)
        plan = self.invoke("plan", choices=[choice])
        self.assertEqual(plan["actions"][1]["path"], str(p))
        self.assertEqual(plan["actions"][2]["op"], "duplicate")

    def test_broken_link_blocks_apply(self):
        (self.source / "失效的链接").symlink_to("不存在")
        p = self.add("海风.stp", "A")
        choices = [self.choice(self.invoke("plan"), p.name)]
        plan = self.invoke("plan", choices=choices)
        self.assertEqual(len(plan["broken_links"]), 1)
        error = self.invoke("apply", "--confirm", plan["plan_id"], choices=choices, fails=True)
        self.assertIn("失效链接", error)
        self.assertFalse(self.archive.exists() or self.recovery.exists())
        self.assertFalse(p.is_symlink())
