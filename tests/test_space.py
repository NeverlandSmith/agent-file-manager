"""Use temporary fixtures. Successful trash transfers always use an isolated stand-in."""
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import ANY, patch

from agent_file_manager.archive import apply, preview, restore
from agent_file_manager.config import Config
from agent_file_manager.space import _TRASH_SCRIPT, _review, _trash, clean, report
from agent_file_manager.transaction import move


class SpaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.trash = self.root / "test trash"
        self.trash.mkdir()
        self.d = self.root / "input"
        self.d.mkdir()
        self.cfg = Config(self.d, self.root / "archive", self.root / "recover", [], 0, [], [],
                          archive_unmatched=True, retention_days=0)
        self.original = self.d / "A.step"
        self.alias = self.d / "B .bin"
        self.test_bytes = b"simulated physical model"
        self.original.write_bytes(self.test_bytes)
        self.alias.write_bytes(self.test_bytes)
        # No test, including failure cases, may send real files to system Trash.
        guard = patch("agent_file_manager.space._trash", side_effect=self.transfer)
        self.mock_trash = guard.start()
        self.addCleanup(guard.stop)

    def transfer(self, path, proof):
        self.assertIn(self.cfg.recovery, path.parents)
        dst = self.trash / path.name
        move(path, dst)
        return str(dst)

    def archive(self):
        self.batch = apply(self.cfg, plan_id=preview(self.cfg)["plan_id"])["batch"]
        self.folder = self.cfg.recovery / self.batch
        self.copy = self.folder / "重复副本" / self.alias.name
        self.assertTrue(self.copy.is_file())

    def test_report_is_read_only_and_counts_once(self):
        summary = report(self.cfg)
        self.assertEqual(summary["duplicate_groups"], 1)
        self.assertEqual(summary["potential_bytes"], len(self.test_bytes))
        self.assertGreater(summary["total_bytes"], summary["free_bytes"])
        self.assertEqual(summary["eligible_count"], 0)
        self.assertFalse(self.cfg.archive.exists())
        self.assertFalse(self.cfg.recovery.exists())
        self.assertFalse(self.original.is_symlink())
        json.dumps(summary)

    def test_trash_then_put_back_then_undo(self):
        self.archive()
        summary = report(self.cfg)
        self.assertEqual(summary["eligible_count"], 1)
        self.assertEqual(summary["eligible_bytes"], len(self.test_bytes))
        self.assertEqual(summary["duplicate_bytes"], len(self.test_bytes))
        self.assertEqual(summary["duplicate_groups"], 0)
        self.assertEqual(summary["items"][0]["keeper"], str(self.original.resolve()))
        self.assertEqual(summary["recovery_bytes"], summary["other_bytes"] + len(self.test_bytes))
        result = clean(self.cfg, plan_id=summary["plan_id"])
        self.assertEqual((result["moved_count"], result["moved_bytes"]), (1, len(self.test_bytes)))
        self.assertEqual(self.alias.read_bytes(), self.test_bytes)
        self.assertEqual(self.original.read_bytes(), self.test_bytes)
        self.assertFalse(self.copy.exists())
        self.assertEqual(report(self.cfg)["eligible_count"], 0)
        with self.assertRaisesRegex(RuntimeError, "废纸篓"):
            restore(self.cfg, self.batch, False)
        move(Path(result["trash"][0]), self.copy)
        restore(self.cfg, self.batch, False)
        self.assertFalse(self.original.is_symlink())
        self.assertFalse(self.alias.is_symlink())

    def test_retention_uses_receipt_instead_of_old_download_modification_time(self):
        os.utime(self.alias, (100, 100))
        self.archive()
        cfg = replace(self.cfg, retention_days=30)
        self.assertIn("保留期", report(cfg)["items"][0]["reason"])
        with patch("agent_file_manager.space.time") as clock:
            clock.time.return_value = (self.folder / "receipt.json").stat().st_mtime + 30 * 86400
            self.assertEqual(report(cfg)["eligible_count"], 1)
        self.assertEqual(report(cfg)["eligible_bytes"], 0)
        with self.assertRaises(RuntimeError):
            clean(cfg, plan_id=report(self.cfg)["plan_id"])
        self.mock_trash.assert_not_called()

    def test_unconfirmed_changed_and_open_files_are_never_trashed(self):
        self.archive()
        plan = report(self.cfg)["plan_id"]
        with self.assertRaises(RuntimeError):
            clean(self.cfg, plan_id=None)
        with self.copy.open("rb"):
            self.assertEqual(report(self.cfg)["eligible_count"], 0)
            with self.assertRaises(RuntimeError):
                clean(self.cfg, plan_id=plan)
        self.original.write_bytes(b"edited")
        with self.assertRaises(RuntimeError):
            clean(self.cfg, plan_id=plan)
        self.mock_trash.assert_not_called()
        self.assertEqual(self.copy.read_bytes(), self.test_bytes)

    def test_manual_copy_edited_and_broken_owned_link_are_protected(self):
        self.archive()
        (self.copy.parent / "manual.bin").write_bytes(self.test_bytes)
        self.assertEqual(report(self.cfg)["protected_count"], 1)
        self.copy.write_bytes(b"edited after archiving")
        self.assertEqual(report(self.cfg)["eligible_count"], 0)
        self.copy.write_bytes(self.test_bytes)
        self.alias.unlink()
        self.assertEqual(report(self.cfg)["eligible_count"], 0)

    def test_link_to_recovery_and_hardlink_block_cleanup(self):
        self.archive()
        other = self.d / "other"
        other.symlink_to(self.copy)
        self.assertEqual(report(self.cfg)["eligible_count"], 0)
        other.unlink()
        os.link(self.copy, other)
        self.assertEqual(report(self.cfg)["eligible_count"], 0)

    def test_marker_after_partial_transfer_allows_review_of_remaining(self):
        (self.d / "C.bin").write_bytes(self.test_bytes)
        self.archive()
        first = report(self.cfg)
        self.assertEqual(first["eligible_count"], 2)

        def stop(path, proof):
            if path.name == "C.bin":
                raise OSError("simulated interruption")
            return self.transfer(path, proof)

        self.mock_trash.side_effect = stop
        with self.assertRaisesRegex(RuntimeError, "清理中断"):
            clean(self.cfg, plan_id=first["plan_id"])
        self.assertTrue(list(self.folder.glob("trash-*.json")))
        self.assertEqual(self.alias.read_bytes(), self.test_bytes)
        self.assertEqual(report(self.cfg)["eligible_count"], 1)
        with self.assertRaisesRegex(RuntimeError, "重新预览"):
            clean(self.cfg, plan_id=first["plan_id"])

    def test_old_versions_images_unknown_files_and_links_are_not_candidates(self):
        (self.d / "photo.jpeg").write_bytes(b"photo")
        (self.d / "photo copy.png").write_bytes(b"photo")
        for name in ("a.dat", "b.dat"):
            (self.d / name).write_bytes(b"\xff\xd8\xff image")
        self.archive()
        old = self.folder / "已替换旧版" / "previous"
        old.parent.mkdir()
        old.write_bytes(b"older")
        link = self.copy.parent / "outside"
        link.symlink_to(self.original.resolve())
        stats = report(self.cfg)
        self.assertEqual(stats["history_bytes"], 5)
        self.assertEqual(stats["protected_count"], 2)
        self.assertEqual(stats["eligible_count"], 1)
        clean(self.cfg, plan_id=stats["plan_id"])
        self.mock_trash.assert_called_once_with(self.copy, ANY)
        self.assertTrue(link.is_symlink())
        self.assertEqual(old.read_bytes(), b"older")

    def test_tampered_receipt_and_pending_batch_block_cleanup(self):
        self.archive()
        (self.folder / "steps/000001.json").write_text("{}")
        self.assertEqual(report(self.cfg)["eligible_count"], 0)
        (self.folder / "receipt.json").unlink()
        plan = report(self.cfg)
        self.assertTrue(plan["warnings"])
        with self.assertRaises(RuntimeError):
            clean(self.cfg, plan_id=plan["plan_id"])
        self.mock_trash.assert_not_called()

    def test_replacement_in_symlinked_directory_never_selected(self):
        self.archive()
        previous = report(self.cfg)
        redirected = self.root / "outside"
        self.copy.parent.rename(redirected)
        self.copy.parent.symlink_to(redirected)
        with self.assertRaises(RuntimeError):
            clean(self.cfg, plan_id=previous["plan_id"])
        self.mock_trash.assert_not_called()

    def test_empty_clean_does_not_create_any_archive_or_log(self):
        result = clean(self.cfg, plan_id=report(self.cfg)["plan_id"])
        self.assertEqual(result["moved_bytes"], 0)
        self.assertEqual(result["trash"], [])
        self.assertFalse(self.cfg.archive.exists())
        self.assertFalse(self.cfg.recovery.exists())

    def test_reuses_current_external_original(self):
        output = self.root / "output"
        output.mkdir()
        master = output / "master.step"
        master.write_bytes(self.test_bytes)
        self.cfg = replace(self.cfg, originals=[output])
        self.archive()
        result = report(self.cfg)
        self.assertEqual(result["eligible_count"], 2)
        clean(self.cfg, plan_id=result["plan_id"])
        self.assertEqual(master.read_bytes(), self.test_bytes)
        self.assertEqual(self.original.resolve(), master)
        self.assertEqual(self.alias.resolve(), master)

    @unittest.skipUnless(sys.platform == "darwin", "macOS native operation")
    def test_native_verifier_with_an_isolated_destination(self):
        self.archive()
        proof = _review(self.cfg)[1][self.copy]
        # Only the final move is replaced. Exercise real Foundation metadata
        # and byte comparisons while keeping both locations inside the fixture.
        script = _TRASH_SCRIPT.replace(
            "set {ok, dest, err} to manager's trashItemAtURL:itemURL resultingItemURL:(reference)",
            'set dest to current application\'s NSURL\'s fileURLWithPath:((item 1 of argv) & ".isolated")\n'
            "  set {ok, err} to manager's moveItemAtURL:itemURL toURL:dest")
        self.assertNotIn("trashItemAtURL", script)
        with patch("agent_file_manager.space._TRASH_SCRIPT", script):
            self.original.write_bytes(self.test_bytes.upper())
            with self.assertRaisesRegex(RuntimeError, "文件内容已变更"):
                _trash(self.copy, proof)
            self.assertTrue(self.copy.exists())
            self.original.write_bytes(self.test_bytes)
            dest = Path(_trash(self.copy, proof))
            self.assertEqual(dest, Path(str(self.copy) + ".isolated"))
            self.assertEqual(dest.read_bytes(), self.test_bytes)
            self.assertFalse(self.copy.exists())

    @unittest.skipUnless(sys.platform == "darwin", "macOS native operation")
    def test_native_trash_failure_never_falls_back_to_deletion(self):
        # The only call made to the OS is for a path that has never existed.
        self.archive()
        proof = _review(self.cfg)[1][self.copy]
        missing = self.root / "missing sample"
        with self.assertRaisesRegex(RuntimeError, "missing sample"):
            _trash(missing, proof)
        self.assertFalse(missing.exists())
