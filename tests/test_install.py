"""Exercise both user entry points without touching the current user's installation."""
import http.client
import json
import select
import shlex
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_file_manager import __version__


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "A user's 测试目录"
        self.home.mkdir()
        self.cli = self.home / ".local/bin/afm"
        self.app = self.home / "Library/Application Support/Agent File Manager"
        self.panel = self.home / "Applications/Agent File Manager.command"
        self.repo = Path(__file__).resolve().parents[1]
        self.source = self.base / "下载 copy"
        self.source.mkdir()
        for name in ("install.command", "install.py", self.panel.name, "LICENSE"):
            shutil.copy2(self.repo / name, self.source / name)
        shutil.copytree(self.repo / "agent_file_manager", self.source / "agent_file_manager",
                        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        self.installer = self.source / "install.command"
        self.config = self.home / ".config/agent-file-manager/config.json"
        self.task = self.home / "Library/LaunchAgents/io.github.neverlandsmith.agent-file-manager.plist"
        self.env = {**os.environ, "HOME": str(self.home),
                    "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}

    def invoke(self, *args, ok=True):
        cmd = subprocess.run(args, env=self.env, cwd=self.base, input="", capture_output=True,
                             text=True, timeout=45)
        self.assertEqual(cmd.returncode == 0, ok, cmd.stdout + cmd.stderr)
        return cmd.stdout if ok else cmd.stderr

    def test_install_without_shell_changes_launch_and_uninstall_after_source_moves(self):
        self.assertIn(__version__, self.invoke(self.installer))
        self.assertTrue(os.access(self.panel, os.X_OK))
        self.assertFalse(self.task.exists())
        self.assertFalse(self.config.exists())
        self.assertFalse((self.home / ".zshrc").exists())
        self.assertTrue((self.app / "LICENSE").is_file())
        self.source.rename(self.base / "moved")
        self.assertIn(__version__, self.invoke(self.cli, "doctor"))
        self.assertIn(__version__, self.invoke(self.cli, "--version"))
        (self.home / "Downloads").mkdir()
        self.invoke(self.cli, "init", "--defaults")
        settings = self.config.read_bytes()
        self.assertEqual(json.loads(self.invoke(self.cli, "plan", "--json"))["actions"], [])
        record = self.home / "Documents/Agent File Manager Recovery/batch.txt"
        record.parent.mkdir(parents=True)
        record.write_text("keep")
        self.invoke(self.cli, "uninstall", ok=False)
        self.assertTrue(self.cli.exists())
        self.invoke(self.cli, "uninstall", "--yes")
        self.assertFalse(any(os.path.lexists(p) for p in (self.cli, self.panel, self.app)))
        self.assertEqual(self.config.read_bytes(), settings)
        self.assertEqual(record.read_text(), "keep")

    def test_installed_preview_reuses_correct_executable(self):
        self.invoke(self.installer)
        inbox = self.home / "Downloads"
        inbox.mkdir()
        self.invoke(self.cli, "init", "--defaults")
        config = json.loads(self.config.read_text())
        config.update(min_age=0, rules=[dict(pattern="*.txt", project="01 海风",
                                            category="01 文档", topic="样机")])
        self.config.write_text(json.dumps(config))
        item = inbox / "样机.txt"
        item.write_text("fixture")
        plan = self.invoke(self.cli, "plan")
        args = shlex.split(plan.splitlines()[-1])
        self.assertEqual(args[:2], [str(self.cli), "apply"])
        self.invoke(*args)
        self.assertTrue(item.is_symlink())
        self.assertEqual(item.read_text(), "fixture")

    def check_panel(self, entry):
        with subprocess.Popen([entry, "--demo", "--no-browser"], cwd=self.base, env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 15)[0], "panel timeout")
                proc.stdout.readline()
                address = proc.stdout.readline().strip()
                self.assertTrue(address.startswith("http://127.0.0.1:"))
                origin, key = address.split("/#")
                client = http.client.HTTPConnection(origin.split("//")[1], timeout=8)
                for asset in ("index.html", "app.css", "app.js"):
                    client.request("GET", "/" if asset == "index.html" else "/" + asset)
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(), (self.repo / "agent_file_manager/web" / asset).read_bytes())
                client.request("POST", "/api", json.dumps({"op": "quit"}),
                               {"Content-Type": "application/json", "X-Panel-Key": key, "Origin": origin})
                self.assertEqual(client.getresponse().status, 200)
                client.close()
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_portable_and_installed_panels_serve_bundled_assets(self):
        self.check_panel(self.source / self.panel.name)
        self.invoke(self.installer)
        self.source.rename(self.base / "moved")
        self.check_panel(self.panel)
        self.assertFalse(self.task.exists())
        self.assertFalse(self.config.exists())

    def test_upgrade_refreshes_program_and_static_files_only(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("unchanged")
        web = self.source / "agent_file_manager/web"
        web.mkdir(exist_ok=True)
        asset = web / "sample.css"
        asset.write_text("before")
        self.invoke("/bin/sh", self.installer)
        self.assertEqual((self.app / asset.relative_to(self.source)).read_text(), "before")
        asset.write_text("after")
        self.invoke(self.installer, "install")
        self.assertEqual((self.app / asset.relative_to(self.source)).read_text(), "after")
        self.assertEqual(self.config.read_text(), "unchanged")
        self.invoke(self.installer, "doctor")

    def test_refuse_foreign_entry_and_non_owned_installation(self):
        self.panel.parent.mkdir()
        self.panel.write_text("another app")
        self.invoke(self.installer, ok=False)
        self.assertEqual(self.panel.read_text(), "another app")
        self.assertFalse(os.path.lexists(self.cli))
        self.panel.unlink()
        self.cli.parent.mkdir(parents=True, exist_ok=True)
        self.cli.symlink_to("does-not-exist")
        self.invoke(self.installer, ok=False)
        self.assertEqual(os.readlink(self.cli), "does-not-exist")
        self.cli.unlink()
        self.app.mkdir(parents=True, exist_ok=True)
        sentinel = self.app / "private.dat"
        sentinel.write_text("private")
        self.invoke(self.installer, ok=False)
        self.assertEqual(sentinel.read_text(), "private")
        self.assertFalse(os.path.lexists(self.panel))

    def test_refuse_redirected_destination(self):
        outside = self.base / "other"
        outside.mkdir()
        self.panel.parent.symlink_to(outside)
        self.invoke(self.installer, ok=False)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse(self.app.exists())

    def test_modified_installation_blocks_doctor_upgrade_and_uninstall(self):
        self.invoke(self.installer)
        extra = self.app / "user data"
        extra.mkdir()
        self.invoke(self.cli, "doctor", ok=False)
        self.invoke(self.installer, ok=False)
        self.invoke(self.cli, "uninstall", "--yes", ok=False)
        self.assertTrue(extra.is_dir())
        extra.rmdir()
        (self.app / "LICENSE").write_text("my edits")
        self.invoke(self.installer, "uninstall", "--yes", ok=False)
        self.assertEqual((self.app / "LICENSE").read_text(), "my edits")
        self.assertTrue(self.cli.is_symlink())

    def test_incomplete_upgrade_leaves_installed_version_available(self):
        self.invoke(self.installer)
        (self.source / "agent_file_manager/__main__.py").unlink()
        self.invoke(self.installer, ok=False)
        self.assertIn(__version__, self.invoke(self.cli, "doctor"))
        self.assertIn(__version__, self.invoke(self.cli, "--version"))

    def test_failed_activation_rolls_back_old_program_and_both_entry_points(self):
        self.invoke(self.installer)
        before = (self.app / ".afm-install.json").read_bytes()
        module = self.source / "agent_file_manager/__main__.py"
        # Fail the real launcher after the staged copy has already passed its check.
        module.write_text(module.read_text() +
                          '\nif Path(__file__).parents[1].name == "Agent File Manager":\n'
                          '    raise RuntimeError("activation interrupted")\n')
        self.invoke(self.installer, ok=False)
        self.assertEqual((self.app / ".afm-install.json").read_bytes(), before)
        self.assertIn(__version__, self.invoke(self.cli, "doctor"))
        self.assertTrue(self.panel.is_symlink())
        self.assertFalse(list(self.app.parent.glob(".afm-*")))

    def test_missing_static_asset_does_not_publish_broken_panel(self):
        (self.source / "agent_file_manager/web/index.html").unlink()
        self.invoke(self.installer, ok=False)
        self.assertFalse(any(os.path.lexists(p) for p in (self.cli, self.panel, self.app)))

    def test_schedule_requires_explicit_stop_before_uninstall(self):
        self.invoke(self.installer)
        self.task.parent.mkdir(parents=True, exist_ok=True)
        self.task.write_text("fixture")
        self.assertIn("schedule-off", self.invoke(self.cli, "uninstall", "--yes", ok=False))
        self.assertTrue(self.panel.exists())
        self.assertEqual(self.task.read_text(), "fixture")
