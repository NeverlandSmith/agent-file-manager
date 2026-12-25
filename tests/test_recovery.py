"""Real process exits at the journal / rename boundary, with synthetic data."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_file_manager.archive import apply, preview, restore
from agent_file_manager.config import load
from agent_file_manager.recovery import pending, recover
from agent_file_manager.scan import digest


_CHILD = """
import os, signal, sys
from pathlib import Path
from agent_file_manager import transaction
from agent_file_manager.archive import apply, preview, restore
from agent_file_manager.config import load
from agent_file_manager.recovery import recover

cfg = load(Path(sys.argv[1]))
phase, batch = sys.argv[2:]
p = cfg.downloads / "sample.step"
move = transaction.move

def interrupt(src, dst, link=False):
    if phase == "before" and src == p and not link:
        os.kill(os.getpid(), signal.SIGKILL)
    move(src, dst, link=link)
    if ((phase == "after" and src == p and not link)
            or (phase == "link" and dst == p and link)
            or (phase == "retire" and src == p and dst.parent.name == ".links")
            or (phase == "index" and dst == cfg.csv)
            or (phase in ("undo", "recover") and src == p and link)):
        os.kill(os.getpid(), signal.SIGKILL)

transaction.move = interrupt
if phase == "undo":
    restore(cfg, batch, False)
elif phase == "recover":
    recover(cfg, batch, False)
else:
    apply(cfg, plan_id=preview(cfg)["plan_id"])
"""


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / "config.json"
        incoming = self.home / "incoming"
        incoming.mkdir()
        policy = dict(downloads=str(incoming), archive=str(self.home / "archive"),
                      recovery=str(self.home / "recovery"), min_age=0,
                      rules=[dict(pattern="*.step", project="01 Ocean",
                                  category="01 Model", topic="Housing")],
                      originals=[], versions=[])
        self.config.write_text(json.dumps(policy))
        self.cfg = load(self.config)
        self.item = incoming / "sample.step"
        self.item.write_bytes(b"synthetic sample")
        self.inode = self.item.stat().st_ino

    def crash(self, phase, batch=""):
        result = subprocess.run([sys.executable, "-B", "-c", _CHILD, str(self.config), phase, batch],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, -signal.SIGKILL, result.stderr)
        interrupted = pending(self.cfg)
        self.assertEqual(len(interrupted), 1)
        return interrupted[0]

    def check_restored(self, batch):
        self.assertFalse(self.item.is_symlink())
        self.assertEqual(self.item.stat().st_ino, self.inode)
        self.assertEqual(self.item.read_bytes(), b"synthetic sample")
        self.assertEqual(pending(self.cfg), [])
        with self.assertRaises(RuntimeError):
            recover(self.cfg, batch, False)

    def test_before_move_only_the_root_link_needs_rollback(self):
        batch = self.crash("before")
        self.assertEqual(recover(self.cfg, batch)["steps"], 1)
        root = self.cfg.downloads / self.cfg.archive.name
        self.assertTrue(root.is_symlink())
        self.assertFalse(self.item.is_symlink())
        with self.assertRaisesRegex(RuntimeError, "未完成批次"):
            apply(self.cfg, plan_id=preview(self.cfg)["plan_id"])
        recover(self.cfg, batch, False)
        self.assertFalse(os.path.lexists(root))
        self.check_restored(batch)

    def test_after_move_intent_locates_original_even_without_receipt(self):
        batch = self.crash("after")
        self.assertEqual(recover(self.cfg, batch)["steps"], 2)
        self.assertFalse(os.path.lexists(self.item))
        recover(self.cfg, batch, False)
        self.check_restored(batch)

    def test_new_file_at_original_name_blocks_entire_recovery(self):
        batch = self.crash("after")
        self.item.write_bytes(b"new file")
        for check in (True, False):
            with self.assertRaises(RuntimeError):
                recover(self.cfg, batch, check)
        self.assertEqual(self.item.read_bytes(), b"new file")
        self.assertTrue((self.cfg.downloads / self.cfg.archive.name).is_symlink())
        self.assertEqual(next(self.cfg.archive.rglob(self.item.name)).read_bytes(), b"synthetic sample")

    def test_user_changes_after_interrupted_link_are_protected(self):
        batch = self.crash("link")
        self.item.write_bytes(b"user edit")
        with self.assertRaises(RuntimeError):
            recover(self.cfg, batch, False)
        self.assertTrue(self.item.is_symlink())
        self.assertEqual(self.item.read_bytes(), b"user edit")

    def test_interrupted_recovery_resumes_with_remaining_prefix(self):
        batch = self.crash("link")
        self.assertEqual(recover(self.cfg, batch)["steps"], 3)
        self.assertEqual(self.crash("recover", batch), batch)
        self.assertEqual(recover(self.cfg, batch)["steps"], 2)
        recover(self.cfg, batch, False)
        self.check_restored(batch)

    def test_undo_resumes_after_interruption(self):
        batch = apply(self.cfg, plan_id=preview(self.cfg)["plan_id"])["batch"]
        self.assertEqual(self.crash("undo", batch), batch)
        self.assertEqual(recover(self.cfg, batch)["status"], "可继续撤回")
        self.assertEqual(recover(self.cfg, batch, False)["status"], "已撤回")
        self.check_restored(batch)
        with self.assertRaises(RuntimeError):
            restore(self.cfg, batch, False)

    def test_prior_indexes_restored_after_interrupted_publish(self):
        self.item.rename(self.cfg.downloads / "previous.step")
        apply(self.cfg, plan_id=preview(self.cfg)["plan_id"])
        before = self.cfg.csv.read_bytes(), self.cfg.html.read_bytes()
        self.item.write_bytes(b"synthetic sample")
        self.inode = self.item.stat().st_ino
        batch = self.crash("index")
        self.assertNotEqual(self.cfg.csv.read_bytes(), before[0])
        recover(self.cfg, batch, False)
        self.assertEqual((self.cfg.csv.read_bytes(), self.cfg.html.read_bytes()), before)
        self.check_restored(batch)

    def test_interrupted_version_retirement_restores_original_link_identity(self):
        final = self.cfg.downloads / "accepted.step"
        final.write_bytes(b"accepted sample")
        initial = apply(self.cfg, plan_id=preview(self.cfg)["plan_id"])["batch"]
        inode = self.item.lstat().st_ino
        config = json.loads(self.config.read_text())
        config["versions"] = [dict(project="01 Ocean", category="01 Model",
                                   older=digest(self.item.resolve()), final=digest(final.resolve()),
                                   reason="Reviewed test revision")]
        self.config.write_text(json.dumps(config))
        self.cfg = load(self.config)
        batch = self.crash("retire")
        self.assertFalse(os.path.lexists(self.item))
        recover(self.cfg, batch, False)
        self.assertEqual(self.item.lstat().st_ino, inode)
        restore(self.cfg, initial, False)
        self.assertEqual(self.item.stat().st_ino, self.inode)
        self.assertEqual(final.read_bytes(), b"accepted sample")

    def test_recovery_rejects_redirected_journal_directory(self):
        batch = self.crash("after")
        steps = self.cfg.recovery / batch / "steps"
        outside = self.home / "elsewhere"
        steps.rename(outside)
        steps.symlink_to(outside)
        with self.assertRaises(RuntimeError):
            recover(self.cfg, batch, False)
        self.assertTrue((self.cfg.downloads / self.cfg.archive.name).is_symlink())
        self.assertFalse(os.path.lexists(self.item))

    def test_recovery_rejects_outside_path_and_missing_step(self):
        batch = self.crash("after")
        steps = self.cfg.recovery / batch / "steps"
        path = steps / "000002.json"
        event = json.loads(path.read_text())
        outside = self.home / "outside"
        event["path"] = str(outside)
        path.write_text(json.dumps(event))
        with self.assertRaises(RuntimeError):
            recover(self.cfg, batch, False)
        self.assertFalse(outside.exists())
        (steps / "000001.json").unlink()
        with self.assertRaises(RuntimeError):
            recover(self.cfg, batch, False)
        self.assertTrue((self.cfg.downloads / self.cfg.archive.name).is_symlink())
