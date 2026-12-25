"""Local, short-lived editor. No network listener outside the loopback interface."""
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from contextlib import nullcontext
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

from . import __version__
from .archive import apply, preview
from .config import DEFAULT_LAYOUT, DATES, validate
from .plan import CST
from .recovery import pending, restore
from .setup import defaults_for_user, publish
from .transaction import exclusive

ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/app.css": ("app.css", "text/css")}
LIMIT = 2 * 1024 * 1024
EXTRAS = dict(layout=DEFAULT_LAYOUT, date_format=DATES[0], retention_days=30)


def read_config(path):
    if not os.path.lexists(path):
        return defaults_for_user(), ""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("配置应为不超过 2 MiB 的普通文件")
    data = path.read_bytes()
    raw = json.loads(data)
    if not isinstance(raw, dict):
        raise ValueError("配置格式无效")
    return raw, hashlib.sha256(data).hexdigest()


def choose_folder():
    if sys.platform != "darwin":
        raise ValueError("请手动输入绝对目录")
    selection = subprocess.run(
        ["/usr/bin/osascript", "-e", 'POSIX path of (choose folder with prompt "选择本机目录")'],
        capture_output=True, text=True, timeout=180)
    if selection.returncode and "-128" not in selection.stderr:
        raise ValueError("无法打开选择窗口，请手动输入目录")
    return {"path": selection.stdout.rstrip("\n")}


class Panel:
    def __init__(self, path, demo=False):
        self.path = path.expanduser().absolute()
        self.demo = demo

    def state(self):
        raw, revision = read_config(self.path)
        for k, v in dict(EXTRAS, archive_unmatched=False).items():
            raw.setdefault(k, v)
        return {"config": raw, "revision": revision, "version": __version__,
                "demo": self.demo, "today": datetime.now(CST).strftime("%Y-%m-%d")}

    def checked(self, data):
        raw, version = read_config(self.path)
        if data.get("revision") != version:
            raise ValueError("配置已在其他位置修改，请重新载入后再操作")
        return raw, version

    def validated(self, raw):
        cfg = validate(raw, self.path)
        if self.demo:
            for p in (cfg.downloads, cfg.archive, cfg.recovery, *cfg.originals):
                if self.path.parent not in p.parents:
                    raise ValueError("演示模式只能使用本次临时目录")
        return cfg

    def save(self, data):
        raw = data["config"]
        self.validated(raw)
        raw = raw.copy()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive(self.path.parent):
            old, previous = self.checked(data)
            if raw["versions"] != old.get("versions", []):
                raise ValueError("面板不能修改已确认的版本关系")
            # A no-op save must preserve v0.1 syntax and active schedule fingerprints.
            for k, value in dict(EXTRAS, archive_unmatched=False).items():
                if k not in old and raw.get(k) == value:
                    del raw[k]
            if previous and raw == old:
                return self.state()
            if len(json.dumps(raw, ensure_ascii=False, indent=2).encode()) >= LIMIT:
                raise ValueError("配置过大")
            backup = None
            if previous and not EXTRAS.keys() & old.keys() and EXTRAS.keys() & raw.keys():
                backup = self.path.with_name(self.path.name + ".v1-" + previous[:12] + ".bak")
                if not os.path.lexists(backup):
                    publish(backup, old)
                elif read_config(backup)[0] != old:
                    raise ValueError("旧版本配置备份位置已被占用")
            publish(self.path, raw, replace=bool(previous))
        result = self.state()
        if backup:
            result["backup"] = str(backup)
        return result

    def action(self, op, data):
        if op == "state":
            return self.state()
        if op == "save":
            return self.save(data)
        if op == "choose" and not self.demo:
            return choose_folder()
        if op.startswith("schedule-") and not self.demo:
            from . import schedule
            if op == "schedule-status":
                return schedule.status()
            if op == "schedule-off":
                return schedule.disable(self.path)
            if op == "schedule-on":
                return schedule.enable(self.path, at=data["at"], mode=data["mode"],
                                       expected_revision=data["revision"])
        raw, revision = self.checked(data)
        if not revision:
            raise ValueError("请先保存配置")
        cfg = self.validated(raw)
        if op == "plan":
            unfinished = pending(cfg)
            if unfinished:
                raise ValueError("有未完成批次，须先按恢复指南处理 " + ", ".join(unfinished))
            return preview(cfg)
        if op == "apply":
            return apply(cfg, plan_id=data["plan_id"])
        if op in ("check", "undo"):
            return restore(cfg, data["batch"], check_only=op == "check")
        if op in ("space", "clean"):
            from . import space
            if op == "space":
                return space.report(cfg)
            if not self.demo:
                return space.clean(cfg, plan_id=data["plan_id"])
        raise ValueError("此操作不可用")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send_body(self, status, data, kind="application/json"):
        if kind == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            self.send_body(404, {})
            return
        name, kind = ASSETS[self.path]
        self.send_body(200, (Path(__file__).parent / "web" / name).read_bytes(), kind)

    def do_POST(self):
        srv = self.server
        if (self.path != "/api" or self.headers.get("Host") != srv.host
                or self.headers.get("Origin") != "http://" + srv.host
                or self.headers.get_content_type() != "application/json"
                or not hmac.compare_digest(self.headers.get("X-Panel-Key", "").encode(), srv.key.encode())):
            self.send_body(403, {"error": "会话无效，请重新打开面板"})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= LIMIT:
                raise ValueError("请求长度无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or not isinstance(data.get("op"), str):
                raise ValueError("请求无效")
            with srv.lock:
                srv.touched = time.monotonic()
                if data["op"] == "quit":
                    srv.finished = True
                    result = {}
                else:
                    result = srv.panel.action(data["op"], data)
                srv.touched = time.monotonic()
        except (ValueError, OSError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as err:
            self.send_body(400, {"error": str(err)})
            return
        self.send_body(200, result)


class LocalServer(ThreadingHTTPServer):
    # Do not tear down an in-progress file operation on exit.
    daemon_threads = False

    def server_bind(self):
        # HTTPServer normally performs a blocking reverse lookup. The panel
        # only advertises its numeric loopback address, even when offline.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(self, panel):
        super().__init__(("127.0.0.1", 0), Handler)
        self.panel = panel
        self.host = f"{self.server_name}:{self.server_port}"
        self.key = secrets.token_urlsafe(32)
        self.touched = time.monotonic()
        self.lock = threading.Lock()
        self.finished = False
        self.timeout = 0.5


def demo_config(home):
    inbox = home / "收件箱"
    inbox.mkdir()
    sample = b"illustrative STEP placeholder\n" * 5200
    for name, data in (("海风_外壳.step", sample), ("海风_外壳副本.stp", sample),
                       ("萤火_灯板.dxf", b"test drawing"), ("待核对.txt", b"keep")):
        (inbox / name).write_bytes(data)
    raw = defaults_for_user()
    raw.update(downloads=str(inbox), archive=str(home / "工作项目"),
               recovery=str(home / "恢复区"), min_age=0, retention_days=0, rules=[
                   dict(pattern="*海风*", project="01 海风", category="01 结构设计", topic="外壳数模"),
                   dict(pattern="*萤火*", project="02 萤火", category="02 光源选型", topic="灯板图纸")])
    path = home / "config.json"
    publish(path, raw)
    return path


def run(path, *, demo=False, browser=True):
    with tempfile.TemporaryDirectory(prefix="afm-") if demo else nullcontext() as temp:
        if demo:
            path = demo_config(Path(temp).resolve())
        with LocalServer(Panel(path, demo)) as srv:
            url = "http://" + srv.host + "/#" + srv.key
            print("面板仅限本机使用，请勿分享会话地址。按 Ctrl+C 关闭。", flush=True)
            print(url, flush=True)
            if browser:
                webbrowser.open(url, new=2)
            try:
                while not srv.finished and (srv.lock.locked() or time.monotonic() - srv.touched < 1800):
                    srv.handle_request()
            except KeyboardInterrupt:
                pass
    return 0
