import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_file_manager.archive import apply as execute, preview, restore
from agent_file_manager.config import load
from agent_file_manager.index import read_rows
from agent_file_manager.plan import make_plan
from agent_file_manager.scan import digest


def apply(cfg):
    return execute(cfg, plan_id=preview(cfg)["plan_id"])


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.d = self.home / "incoming"
        self.a = self.home / "projects"
        self.o = self.home / "originals"
        self.r = self.home / "recovery"
        self.d.mkdir()
        self.o.mkdir()
        self.settings = self.home / "config.json"
        self.rule = {"pattern": "*海风*", "project": "01 海风", "category": "01 装配",
                     "topic": "样机及附件"}
        self.data = dict(downloads=str(self.d), archive=str(self.a), recovery=str(self.r),
                         archive_unmatched=True,
                         originals=[str(self.o)], rules=[self.rule], versions=[], min_age=0)
        self.cfg = self.configure()

    def configure(self):
        self.settings.write_text(json.dumps(self.data))
        return load(self.settings)

    def cli(self, *args):
        if args == ("apply",):
            args += ("--confirm", self.cli("plan")["plan_id"])
        p = subprocess.run([sys.executable, "-B", "-m", "agent_file_manager", *args, "--json",
                            "--config", str(self.settings)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_cli_roundtrip_including_different_names_and_external_original(self):
        p = self.d / "海风.stp"
        q = self.d / "海风副本.bin"
        x = self.d / "规格.pdf"
        master = self.o / "master.dat"
        for a in (p, q):
            a.write_bytes(b"model")
        for a in (x, master):
            a.write_bytes(b"reference")
        original = {a: (a.stat().st_ino, a.read_bytes()) for a in (p, q, x, master)}
        self.assertEqual(len(self.cli("scan")["duplicates"]), 2)
        self.assertEqual(len(self.cli()["actions"]), 4)
        self.assertFalse(self.a.exists())
        self.assertFalse(self.r.exists())
        batch = self.cli("apply")["batch"]
        self.assertEqual((self.d / self.a.name).resolve(), self.a)
        for a in (p, q, x):
            self.assertTrue(a.is_symlink())
            self.assertEqual(a.read_bytes(), original[a][1])
        self.assertEqual(p.resolve(), q.resolve())
        self.assertEqual(x.resolve(), master)
        self.assertEqual(len(p.resolve().relative_to(self.a).parts), 4)
        self.assertRegex(p.resolve().parent.name, r"^\d{6} 样机及附件$")
        self.assertEqual(len(list((self.r / batch / "重复副本").iterdir())), 2)
        self.assertEqual(len(read_rows(self.cfg.csv)), 4)
        self.assertIn(q.name, self.cfg.html.read_text())
        mtime = self.cfg.html.stat().st_mtime_ns
        self.assertEqual(self.cli("plan")["actions"], [])
        self.assertIsNone(self.cli("apply")["batch"])
        self.assertEqual(self.cfg.html.stat().st_mtime_ns, mtime)
        self.cli("check", "--batch", batch)
        self.cli("undo", "--batch", batch)
        for a, value in original.items():
            self.assertFalse(a.is_symlink())
            self.assertEqual((a.stat().st_ino, a.read_bytes()), value)
        self.assertFalse(self.cfg.csv.exists())

    def test_conflicting_name_preserves_both_and_restores_index(self):
        p = self.d / "海风.step"
        p.write_bytes(b"version 1")
        apply(self.cfg)
        first = p.resolve()
        before = self.cfg.csv.read_bytes()
        p.unlink()
        p.write_bytes(b"version 2")
        batch = apply(self.cfg)["batch"]
        self.assertEqual(first.read_bytes(), b"version 1")
        self.assertNotEqual(p.resolve(), first)
        self.assertEqual(p.resolve().name, p.name)
        restore(self.cfg, batch, False)
        self.assertEqual(self.cfg.csv.read_bytes(), before)
        self.assertEqual(p.read_bytes(), b"version 2")

    def test_stale_paste_only_retires_with_explicit_evidence(self):
        final = self.d / "海风 V10.step"
        draft = self.d / "海风 V2.step"
        final.write_bytes(b"approved")
        draft.write_bytes(b"draft")
        old_hash = digest(draft)
        rule = dict(project=self.rule["project"], category=self.rule["category"],
                    older=old_hash, final=digest(final), reason="同批同用途，验收记录确认")
        apply(self.cfg)
        self.data["versions"] = [rule]
        cfg = self.configure()
        self.assertEqual(make_plan(cfg)[0]["actions"][0]["op"], "retire")
        dep = self.d / "foreign"
        dep.symlink_to(draft.resolve())
        self.assertTrue(make_plan(cfg)[0]["warnings"])
        dep.unlink()
        other = self.a / "additional"
        other.symlink_to(draft.resolve())
        self.assertTrue(make_plan(cfg)[0]["warnings"])
        other.unlink()
        old_path = draft.resolve()
        draft.unlink()
        draft.write_bytes(b"draft")
        batch = apply(cfg)["batch"]
        self.assertFalse(old_path.exists())
        self.assertIn(self.r / batch / "已替换旧版", draft.resolve().parents)
        self.assertEqual(draft.read_bytes(), b"draft")
        self.assertEqual(final.read_bytes(), b"approved")
        self.assertEqual(cfg.html.read_text().count("<li data-kind="), 1)
        restore(cfg, batch, False)
        self.assertEqual(old_path.read_bytes(), b"draft")

    def test_undo_conflict_fails_before_moving_anything(self):
        one, two = self.d / "a", self.d / "b"
        one.write_text("first")
        two.write_text("second")
        batch = apply(self.cfg)["batch"]
        one.unlink()
        one.write_text("other")
        with self.assertRaises(RuntimeError):
            restore(self.cfg, batch, False)
        self.assertTrue(two.is_symlink())
        self.assertEqual(one.read_text(), "other")
        self.assertTrue(self.cfg.csv.exists())

    def test_failure_rolls_back(self):
        item = self.d / "sample.txt"
        item.write_bytes(b"old")
        with patch("agent_file_manager.archive.render_html", side_effect=RuntimeError("injected")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                apply(self.cfg)
        self.assertFalse(item.is_symlink())
        self.assertEqual(item.read_bytes(), b"old")
        self.assertFalse(os.path.lexists(self.d / self.a.name))

    def test_block_link_traversal_and_overlapping_directories(self):
        self.a.mkdir()
        (self.a / self.rule["project"]).symlink_to(self.o)
        (self.d / "海风.pdf").write_text("report")
        with self.assertRaises(ValueError):
            apply(self.cfg)
        self.assertEqual(list(self.o.iterdir()), [])
        self.data["recovery"] = str(self.a / "trash")
        with self.assertRaises(ValueError):
            self.configure()

    def test_conflicting_rules_route_to_review(self):
        self.data["rules"].append(dict(self.rule, pattern="*.pdf", project="02 云"))
        item = self.d / "海风.pdf"
        item.write_bytes(b"pdf")
        apply(self.configure())
        self.assertIn(self.a / "99 待归类", item.resolve().parents)

    def test_owned_link_survives_revision_and_two_undos(self):
        old = self.d / "海风 v2.txt"
        new = self.d / "海风 v10.txt"
        old.write_text("prior contents")
        new.write_text("approved")
        self.data["versions"] = [dict(project=self.rule["project"], category=self.rule["category"],
                                      older=digest(old), final=digest(new), reason="同一说明书已验收")]
        original = apply(self.cfg)["batch"]
        cfg = self.configure()
        old_inode = old.lstat().st_ino
        initial_index = cfg.html.read_bytes()
        newer = apply(cfg)["batch"]
        self.assertEqual(old.read_text(), "prior contents")
        self.assertIn(self.r / newer, old.resolve().parents)
        self.assertEqual(make_plan(cfg)[0]["actions"], [])
        self.assertEqual(cfg.html.read_text().count("<li data-kind="), 1)
        restore(cfg, newer, False)
        self.assertEqual(old.lstat().st_ino, old_inode)
        self.assertEqual(cfg.html.read_bytes(), initial_index)
        restore(cfg, original, False)
        self.assertFalse(old.is_symlink())
        self.assertEqual((old.read_text(), new.read_text()), ("prior contents", "approved"))

    def test_known_project_beats_unknown_copy(self):
        (self.d / "a.bin").write_text("data")
        (self.d / "海风.step").write_text("data")
        apply(self.cfg)
        self.assertIn(self.a / "01 海风", (self.d / "a.bin").resolve().parents)

    def test_failed_index_update_restores_both_controls_and_incoming(self):
        from agent_file_manager.transaction import Journal
        (self.d / "older").write_text("old")
        apply(self.cfg)
        controls = [self.cfg.csv, self.cfg.html]
        saved = [p.read_bytes() for p in controls]
        new = self.d / "added"
        new.write_text("added")
        publish = Journal.publish

        def fail(tx, path, data, previous):
            publish(tx, path, data, previous)
            if path == self.cfg.html:
                raise OSError("interrupted")

        with patch.object(Journal, "publish", fail):
            with self.assertRaisesRegex(OSError, "interrupted"):
                apply(self.cfg)
        self.assertEqual(saved, [p.read_bytes() for p in controls])
        self.assertFalse(new.is_symlink())
        self.assertEqual(new.read_text(), "added")

    def test_undo_failure_reverts_the_partially_undone_batch(self):
        from agent_file_manager.transaction import move
        sample = self.d / "海风.txt"
        sample.write_text("sample")
        batch = apply(self.cfg)["batch"]
        inode = sample.lstat().st_ino

        def fail(src, dst, link=False):
            if dst == sample and not link:
                raise OSError("injected")
            move(src, dst, link=link)

        with patch("agent_file_manager.transaction.move", side_effect=fail):
            with self.assertRaisesRegex(OSError, "injected"):
                restore(self.cfg, batch, False)
        self.assertEqual(sample.lstat().st_ino, inode)
        self.assertTrue(self.cfg.html.is_file())
        self.assertTrue(restore(self.cfg, batch)["status"])
        restore(self.cfg, batch, False)
        self.assertFalse(sample.is_symlink())

    def test_mutated_original_prevents_undo(self):
        sample = self.d / "readme.txt"
        sample.write_text("before")
        batch = apply(self.cfg)["batch"]
        sample.write_text("edited")
        with self.assertRaises(RuntimeError):
            restore(self.cfg, batch, False)
        self.assertEqual(sample.read_text(), "edited")
        self.assertTrue(sample.is_symlink())

    def test_unmanaged_archive_file_is_not_moved(self):
        self.a.mkdir()
        existing = self.a / "private.txt"
        existing.write_text("data")
        incoming = self.d / "same.bin"
        incoming.write_text("data")
        plan = make_plan(self.cfg)[0]
        self.assertTrue(plan["warnings"])
        self.assertEqual(plan["actions"], [])
        self.assertFalse(incoming.is_symlink())
