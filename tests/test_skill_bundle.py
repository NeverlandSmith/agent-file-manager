"""Verify the shareable ZIP without installing any files."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
FILES = ("SKILL.md", "agents/openai.yaml", "LICENSE", "scripts/organize.py")
MODULES = ("__init__", "archive", "config", "index", "plan", "recovery", "scan",
           "setup", "transaction")
FILES += tuple(f"agent_file_manager/{name}.py" for name in MODULES)


class SkillBundleTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.source = self.base / "模拟 仓库"
        self.output = self.base / "分享.zip"
        for name in (*FILES, "scripts/build_skill.py"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)

    def build(self, destination, ok=True):
        result = subprocess.run(
            [sys.executable, "-IB", self.source / "scripts/build_skill.py", destination],
            cwd=self.base, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_exact_files_reproducible_and_standalone(self):
        for name in ("config.json", "README.md", ".env", "agents/secret", "scripts/local.py",
                     "agent_file_manager/cache.py", "agent_file_manager/config.json"):
            (self.source / name).write_text("private")
        self.build(self.output)
        os.utime(self.source / "SKILL.md", (1, 1))
        again = self.base / "再次生成.zip"
        self.build(again)
        self.assertEqual(self.output.read_bytes(), again.read_bytes())
        with ZipFile(self.output) as archive:
            self.assertCountEqual(archive.namelist(), ["agent-file-manager/" + n for n in FILES])
            archive.extractall(self.base)
        skill = self.base / "agent-file-manager"
        for name in FILES:
            self.assertEqual((skill / name).read_bytes(), (ROOT / name).read_bytes())
        result = subprocess.run(
            [sys.executable, "-IB", skill / "scripts/organize.py", "--help"],
            env={**os.environ, "HOME": str(self.base)}, cwd=self.base,
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_does_not_overwrite(self):
        self.output.write_bytes(b"keep")
        self.build(self.output, ok=False)
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_missing_or_symlinked_source_leaves_no_output(self):
        doc = self.source / "SKILL.md"
        doc.unlink()
        self.build(self.output, ok=False)
        self.assertFalse(self.output.exists())
        doc.symlink_to(ROOT / "SKILL.md")
        self.build(self.output, ok=False)
        self.assertFalse(self.output.exists())
        doc.unlink()
        shutil.copyfile(ROOT / "SKILL.md", doc)
        (self.source / "agents").rename(self.base / "moved")
        (self.source / "agents").symlink_to(self.base / "moved")
        self.build(self.output, ok=False)
        self.assertFalse(self.output.exists())
