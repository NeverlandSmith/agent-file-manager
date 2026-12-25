"""Scanner fixtures use temporary directories only."""

import csv
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_file_manager.scan import digest, same_bytes, scan


class ScanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.downloads = self.root / "incoming"
        self.archive = self.root / "archive"
        self.originals = self.root / "originals"
        for path in (self.downloads, self.archive, self.originals):
            path.mkdir()

    def report(self, age=0):
        return scan(self.downloads, self.archive, [self.originals], min_age=age)

    def test_duplicate_bytes_and_version_hints_are_separate(self):
        draft = self.downloads / "Project-v2.step"
        final = self.archive / "Project-v10.step"
        master = self.originals / "model.stp"
        draft.write_bytes(b"early")
        final.write_bytes(b"final")
        master.write_bytes(b"final")
        (self.downloads / "copy.bin").write_bytes(b"final")
        (self.archive / "Project-v10.pdf").write_bytes(b"other")
        result = self.report()
        self.assertFalse(result["issues"])
        self.assertEqual(len(result["files"]), 5)
        copies, = result["duplicates"]
        self.assertCountEqual(copies, map(str, [final, master, self.downloads / "copy.bin"]))
        versions, = result["version_hints"]
        self.assertCountEqual(versions, [str(draft), str(final)])
        self.assertEqual(digest(master), hashlib.sha256(b"final").hexdigest())
        self.assertFalse(same_bytes(draft, final))
        self.assertTrue(same_bytes(final, master))

    def test_never_descend_through_links_or_into_download_folders(self):
        link = self.downloads / "archive entry"
        link.symlink_to(self.archive)
        (self.archive / "model.step").write_bytes(b"abc")
        (self.archive / "loop").symlink_to(self.archive)
        broken = self.downloads / "broken"
        broken.symlink_to("gone")
        for folder in [self.downloads / "shared", self.originals / "demo.app"]:
            folder.mkdir()
            (folder / "file.txt").write_bytes(b"private")
        result = self.report()
        self.assertEqual(result["broken_links"], [str(broken)])
        self.assertEqual([f["scope"] for f in result["files"]], ["archive"])
        self.assertIn(str(self.downloads / "shared"), {x["path"] for x in result["skipped"]})
        with self.assertRaises(OSError):
            digest(link / "loop")

    def test_skip_incomplete_busy_and_hardlinked_files(self):
        for name in ["demo.part", "~$work.docx", ".hidden.icloud", "demo.crdownload"]:
            (self.downloads / name).write_bytes(b"x")
        (self.downloads / "empty").touch()
        p = self.downloads / "a"
        p.write_bytes(b"abc")
        os.link(p, self.downloads / "b")
        active = self.downloads / "writing"
        with active.open("wb") as stream:
            stream.write(b"busy")
            stream.flush()
            self.assertEqual(self.report()["files"], [])
        self.assertEqual(self.report(180)["files"], [])
        f, = self.report()["files"]
        self.assertEqual(f["path"], str(active))
        self.assertEqual(f["ino"], active.stat().st_ino)

    def test_archive_controls_legacy_entries_and_similar_user_names(self):
        entry = self.archive / "online.html"
        entry.write_text("example")
        index = "00 打开项目索引.html"
        (self.archive / index).write_text("index")
        (self.downloads / index).write_text("download")
        with (self.archive / "00 归类与去重清单.csv").open(
            "w", newline="", encoding="utf-8-sig"
        ) as file:
            csv.writer(file).writerows([
                ["类型", "归类位置或恢复位置"], ["对话索引", str(entry)]
            ])
        result = self.report()
        self.assertFalse(result["issues"])
        self.assertEqual([f["path"] for f in result["files"]], [str(self.downloads / index)])

    def test_reject_overlapping_roots_and_root_symlinks(self):
        alias = self.root / "ref"
        alias.symlink_to(self.originals)
        for source in [self.archive, self.root, alias]:
            result = scan(self.downloads, self.archive, [source], 0)
            self.assertTrue(result["issues"])
            self.assertFalse(result["files"])

    def test_open_file_does_not_block_unrelated_files(self):
        free = self.downloads / "available.txt"
        free.write_bytes(b"ready")
        busy = self.downloads / "editing.txt"
        busy.write_bytes(b"open")
        with busy.open("rb"):
            result = self.report()
        self.assertFalse(result["issues"])
        self.assertEqual([row["path"] for row in result["files"]], [str(free)])
        self.assertEqual([row["path"] for row in result["skipped"]], [str(busy)])

    def test_comparison_is_independent_of_hash(self):
        (self.downloads / "a").write_bytes(b"a")
        (self.archive / "b").write_bytes(b"b")
        with patch("agent_file_manager.scan.digest", return_value="0" * 64):
            result = self.report()
        self.assertTrue(result["issues"])
        self.assertFalse(result["duplicates"])

    def test_cloud_placeholders_are_not_opened(self):
        item = self.downloads / "cloud.bin"
        item.write_bytes(b"fake")
        original_stat = Path.lstat

        def dataless(path):
            if path == item:
                return SimpleNamespace(st_mode=original_stat(path).st_mode, st_flags=0x40000000)
            return original_stat(path)

        with patch.object(Path, "lstat", dataless), patch("agent_file_manager.scan.os.open") as opened:
            result = self.report()
            with self.assertRaises(OSError):
                digest(item)
        opened.assert_not_called()
        self.assertFalse(result["issues"])
        self.assertEqual([row["path"] for row in result["skipped"]], [str(item)])

    def test_new_archive_is_not_created_on_scan(self):
        self.archive.rmdir()
        self.assertFalse(self.report()["issues"])
        self.assertFalse(self.archive.exists())

    def test_replaced_file_and_symlink_cannot_be_read_as_original(self):
        p = self.downloads / "result"
        p.write_bytes(b"before")
        alias = self.downloads / "alias"
        alias.symlink_to(p)
        with self.assertRaises(OSError):
            digest(alias)
        replacement = self.root / "replacement"
        replacement.write_bytes(b"after")

        real_hash = hashlib.sha256

        def replace():
            replacement.replace(p)
            return real_hash()

        with patch("agent_file_manager.scan.hashlib.sha256", side_effect=replace):
            with self.assertRaises(OSError):
                digest(p)
