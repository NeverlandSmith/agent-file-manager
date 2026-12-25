"""Use an isolated desktop, temporary app policy and the real loopback HTTP handler."""
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from agent_file_manager.config import DATES, DEFAULT_LAYOUT, load, validate
from agent_file_manager.panel import LocalServer, Panel, demo_config
from agent_file_manager.setup import defaults_for_user


class PanelTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.home = Path(area.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.desktop = self.home / "Desktop"
        self.desktop.mkdir()
        self.path = self.home / "private/config.json"
        self.panel = Panel(self.path)
        self.initial = self.panel.state()
        self.raw = self.initial["config"]
        self.raw.update(downloads="~/Desktop", min_age=0, rules=[
            dict(pattern="*Harbor*", project="01 Harbor", category="02 Model", topic="Hull")])

    def test_existing_v1_policy_and_versions_survive_editor(self):
        raw = defaults_for_user()
        raw.update(downloads="~/Desktop", versions=[dict(project="01 Harbor", category="02 Model",
                    older="1" * 64, final="2" * 64, reason="Confirmed by owner")])
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(raw))
        state = self.panel.state()
        self.assertEqual(state["config"]["layout"], DEFAULT_LAYOUT)
        self.assertEqual(state["config"]["retention_days"], 30)
        before = self.path.read_bytes()
        self.panel.save(state)
        self.assertEqual(self.path.read_bytes(), before)
        state["config"]["retention_days"] = 7
        backup = Path(self.panel.save(state)["backup"])
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(json.loads(backup.read_text()), raw)
        self.assertEqual(load(self.path).versions, raw["versions"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        state = self.panel.state()
        state["config"]["versions"] = []
        with self.assertRaises(ValueError):
            self.panel.save(state)
        self.assertEqual(load(self.path).versions, raw["versions"])

    def test_first_save_concurrent_edit_and_validation(self):
        self.assertFalse(self.path.exists())
        self.panel.save(self.initial)
        self.assertFalse(load(self.path).archive.exists())
        with self.assertRaisesRegex(ValueError, "其他位置"):
            self.panel.save(self.initial)
        state = self.panel.state()
        source = self.path.read_bytes()
        state["config"]["recovery"] = str(self.desktop)
        with self.assertRaises(ValueError):
            self.panel.save(state)
        self.assertEqual(self.path.read_bytes(), source)
        self.path.write_bytes(source + b"\n")
        with self.assertRaisesRegex(ValueError, "其他位置"):
            self.panel.action("plan", state)

    def test_symlink_config_cannot_replace_unrelated_file(self):
        other = self.home / "other"
        other.write_bytes(b"{}")
        self.path.parent.mkdir()
        self.path.symlink_to(other)
        with self.assertRaises(ValueError):
            self.panel.save(self.initial)
        self.assertEqual(other.read_bytes(), b"{}")

    def test_preview_execute_then_undo_with_desktop_and_custom_folders(self):
        item = self.desktop / "Harbor.stp"
        item.write_bytes(b"fixture")
        self.raw.update(layout="{project}/{category}/{date}/{topic}", date_format="%Y-%m-%d")
        state = self.panel.save(self.initial)
        plan = self.panel.action("plan", state)
        result = self.panel.action("apply", dict(state, plan_id=plan["plan_id"]))
        location = item.resolve().relative_to(load(self.path).archive)
        self.assertEqual(location.parts[:2], ("01 Harbor", "02 Model"))
        self.assertRegex(location.parts[2], r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(location.parts[3:], ("Hull", "Harbor.stp"))
        self.assertFalse(self.panel.action("plan", state)["actions"])
        state.update(batch=result["batch"])
        self.panel.action("check", state)
        self.panel.action("undo", state)
        self.assertFalse(item.is_symlink())
        self.assertEqual(item.read_bytes(), b"fixture")

    def test_supported_date_formats_and_non_recursive_substitution(self):
        for fmt in DATES:
            self.raw.update(layout="{project}/【{date}】 {topic}", date_format=fmt)
            cfg = validate(self.raw, self.path)
            when = datetime(2026, 12, 25)
            self.assertEqual(cfg.folders("01 A", "01 B", "{project}", when),
                             ("01 A", "【"+when.strftime(fmt)+"】 {project}"))

    def test_invalid_settings_do_not_write_anything(self):
        for value in ["../{date} {topic}", "{project}/../{topic} {date}",
                      "{project}/{category}/{date}{topic}/", "{project}/{date}/{topic}/{evil}",
                      "{project}/{date}/{date}/{topic}", "{project}/{topic}"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate(dict(self.raw, layout=value), self.path)
        for value in [True, 0.5, -1, 3651, "1"]:
            with self.assertRaises(ValueError):
                validate(dict(self.raw, retention_days=value), self.path)
        with self.assertRaises(ValueError):
            validate(dict(self.raw, date_format="%s/../"), self.path)
        self.assertFalse(self.path.exists())

    def test_demo_rejects_external_paths_schedule_and_trash(self):
        sandbox = self.home / "demo"
        sandbox.mkdir()
        panel = Panel(demo_config(sandbox), True)
        state = panel.state()
        for op in ("clean", "choose", "schedule-on", "schedule-off"):
            with self.assertRaises(ValueError):
                panel.action(op, state)
        state["config"]["downloads"] = str(self.desktop)
        with self.assertRaises(ValueError):
            panel.save(state)
        self.assertFalse(list(self.desktop.iterdir()))

    def test_loopback_startup_never_waits_for_name_resolution(self):
        with patch("socket.getfqdn", side_effect=AssertionError("reverse lookup during startup")):
            with LocalServer(self.panel) as server:
                host, port = server.socket.getsockname()[:2]
                self.assertEqual(host, "127.0.0.1")
                self.assertGreater(port, 0)
                self.assertEqual((server.server_name, server.server_port), (host, port))
                self.assertEqual(server.host, f"{host}:{port}")

    def test_real_http_session_checks_origin_host_and_key(self):
        with LocalServer(self.panel) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                request = http.client.HTTPConnection(server.host, timeout=3)
                headers = {"Origin": "http://" + server.host, "Content-Type": "application/json",
                           "X-Panel-Key": server.key}
                for changed in ({"Origin": "null"}, {"X-Panel-Key": "wrong"}, {"Host": "other"},
                                {"Content-Type": "text/plain"}):
                    request.request("POST", "/api", '{"op":"state"}', {**headers, **changed})
                    response = request.getresponse()
                    self.assertEqual(response.status, 403)
                    self.assertNotIn(b"downloads", response.read())
                request.request("GET", "/config.json")
                self.assertEqual(request.getresponse().status, 404)
                request.request("POST", "/api", '{"op":"state"}', headers)
                response = request.getresponse()
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertEqual(json.loads(response.read())["config"]["rules"], [])
                request.close()
                self.assertFalse(self.path.exists())
            finally:
                server.shutdown()
                thread.join()
