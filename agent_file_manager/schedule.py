"""Opt-in per-user launchd job. No registration, scanning or writes on import."""
import hashlib
import json
import os
import plistlib
import re
import secrets
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.parsers.expat import ExpatError

from . import __version__
from .archive import apply, preview
from .config import validate
from .recovery import pending
from .scan import _reader
from .transaction import ensure_dir, exclusive

LABEL = "io.github.neverlandsmith.agent-file-manager"
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_MODES = ("preview", "apply")


def _agent():
    return Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def _summary():
    return Path.home() / ".local/state/agent-file-manager/daily.json"


def _launcher():
    return Path.home() / ".local/bin/afm"


def _installed():
    target = Path.home() / "Library/Application Support/Agent File Manager/afm"
    try:
        if (_launcher().resolve(strict=True) != target or not os.access(target, os.X_OK)
                or target.lstat().st_uid != os.getuid() or target.lstat().st_mode & 0o022):
            return False
        with _reader(target) as file:
            file.readline()
            return file.readline().strip() == b"# Agent File Manager CLI"
    except (OSError, RuntimeError):
        return False


def _read(path):
    if path.parent.resolve() != path.parent:
        raise ValueError("定时任务路径不能经过符号链接")
    with _reader(path) as stream:
        return stream.read()


def _fingerprint(config, mode, at, nonce, raw):
    # Approval covers these exact bytes and this version of the organizer.
    policy = [str(config), mode, at, __version__, nonce]
    return nonce + hashlib.sha256(json.dumps(policy).encode() + raw).hexdigest()


def _spec(config, at, mode, token):
    if not isinstance(at, str) or not _TIME.fullmatch(at) or mode not in _MODES:
        raise ValueError("请选择 HH:MM 格式的本地时间及 preview 或 apply 模式")
    hour, minute = map(int, at.split(":"))
    return {"Label": LABEL,
            "ProgramArguments": [str(_launcher()), "schedule-tick", "--config", str(config),
                                  "--confirm", token],
            "EnvironmentVariables": {"AFM_DAILY_MODE": mode},
            "StartCalendarInterval": {"Hour": hour, "Minute": minute},
            "ProcessType": "Background", "Umask": 0o077}


def _job():
    """Accept only a private, intact plist in our exact format."""
    path = _agent()
    try:
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise ValueError
        data = _read(path)
        obj = plistlib.loads(data)
        args = obj["ProgramArguments"]
        config, token = Path(args[3]), args[5]
        mode = obj["EnvironmentVariables"]["AFM_DAILY_MODE"]
        when = obj["StartCalendarInterval"]
        at = f'{when["Hour"]:02d}:{when["Minute"]:02d}'
        if (not config.is_absolute() or not re.fullmatch("[0-9a-f]{96}", token)
                or data != plistlib.dumps(_spec(config, at, mode, token))):
            raise ValueError
        return config, at, mode, token
    except (ValueError, KeyError, OSError, TypeError, IndexError, OverflowError,
            ExpatError, plistlib.InvalidFileException):
        raise ValueError("未找到本程序创建的有效定时任务，拒绝操作") from None


def _current(job):
    config, at, mode, token = job
    raw = _read(config)
    if token != _fingerprint(config, mode, at, token[:32], raw):
        return None
    return validate(json.loads(raw.decode("utf-8")), config)


def status():
    """Read configuration only. Never contact launchd to render settings."""
    result = dict(enabled=False, installed=_installed(), conflict=False, paused=False,
                  config="", at="09:00", mode="preview", last=None)
    if not os.path.lexists(_agent()):
        return result
    try:
        job = _job()
    except (RuntimeError, ValueError):
        return dict(result, conflict=True)
    config, at, mode, token = job
    result.update(enabled=True, config=str(config), at=at, mode=mode)
    try:
        result["paused"] = not result["installed"] or _current(job) is None
    except (OSError, RuntimeError, TypeError, ValueError):
        result["paused"] = True
    try:
        saved = json.loads(_read(_summary()))
        if saved["id"] == token[:32]:
            result["last"] = saved["result"]
    except (OSError, RuntimeError, KeyError, TypeError, ValueError):
        pass
    return result


def _launch(operation):
    if sys.platform != "darwin":
        raise RuntimeError("本机定时任务只支持 macOS")
    cmd = ["/bin/launchctl", operation, f"gui/{os.getuid()}", str(_agent())]
    proc = subprocess.run(cmd, capture_output=True, timeout=20)
    if proc.returncode:
        raise RuntimeError(f"launchctl {operation} 未完成，错误码 {proc.returncode}")


def enable(config_path, *, at, mode="preview", expected_revision=None):
    config = Path(config_path).expanduser().absolute()
    if not _installed():
        raise RuntimeError("请先使用 install.command 完成用户级安装")
    raw = _read(config)
    if expected_revision is not None and hashlib.sha256(raw).hexdigest() != expected_revision:
        raise ValueError("配置已变更，请重新核对后再启用")
    validate(json.loads(raw.decode("utf-8")), config)
    token = _fingerprint(config, mode, at, secrets.token_hex(16), raw)
    data = plistlib.dumps(_spec(config, at, mode, token))
    path = _agent()
    ensure_dir(_summary().parent)
    with exclusive(_summary().parent):
        ensure_dir(path.parent)
        with NamedTemporaryFile(dir=path.parent, prefix=".afm-") as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                raise FileExistsError("定时任务位置已占用，请先核对或停用原任务") from None
        try:
            _launch("bootstrap")
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            if _job() == (config, at, mode, token):
                path.unlink()
            raise
    return status()


def disable(config_path=None):
    if not os.path.lexists(_agent()):
        return status()
    ensure_dir(_summary().parent)
    with exclusive(_summary().parent):
        job = _job()
        if config_path is not None and Path(config_path).expanduser().absolute() != job[0]:
            raise ValueError("该任务属于其他配置")
        _launch("bootout")
        if _job() != job:
            raise RuntimeError("定时任务配置已被替换，保留文件")
        _agent().unlink()
    return status()


def _record(summary, token):
    path = _summary()
    if os.path.lexists(path):
        saved = json.loads(_read(path))
        if not isinstance(saved, dict) or saved.get("owner") != LABEL:
            raise ValueError("定时任务摘要位置已被占用")
    # Put only a complete, private summary at the well-known path.
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(json.dumps({"owner": LABEL, "id": token[:32], "result": summary},
                                 ensure_ascii=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)
    return summary


def tick(config_path, *, token):
    """Run only a still-authorized job. Never clean recovery storage."""
    job = _job()
    if Path(config_path).expanduser().absolute() != job[0] or token != job[3]:
        raise ValueError("定时任务授权与配置不符")
    with exclusive(_summary().parent):
        if _job() != job:
            raise ValueError("定时任务已变更")
        result = dict(time=datetime.now().astimezone().isoformat(timespec="seconds"),
                      mode=job[2], status="检查中", files=0, skipped=0, warnings=0, batch=None)
        _record(result, token)
        try:
            cfg = _current(job)
            if cfg is None or not _installed():
                result["status"] = "配置或程序已变更，请重新启用"
            elif pending(cfg):
                result["status"] = "存在未完成批次，暂停整理"
            else:
                _run(job, cfg, result)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
            result["status"] = "未完成，请手动检查预览和未完成批次"
            _record(result, token)
            raise RuntimeError(result["status"]) from None
        return _record(result, token)


def _run(job, cfg, result):
    # Daily jobs never move files with ambiguous or missing classification.
    cfg = replace(cfg, archive_unmatched=False)
    plan = preview(cfg)
    actions = plan["actions"]
    result.update(files=sum(a["op"] != "root" for a in actions),
                  skipped=len(plan["skipped"]),
                  warnings=sum(len(plan[k]) for k in ("warnings", "broken_links", "version_hints")))
    if result["mode"] == "preview":
        result["status"] = "只读预览完成"
    elif result["warnings"] or any(a["op"] not in ("root", "archive", "reference", "duplicate")
                                  for a in actions):
        result["status"] = "存在提醒或版本变更，请手动核对"
    elif not actions:
        result["status"] = "无需整理"
    elif _job() != job or _current(job) is None:
        result["status"] = "配置已变更，暂停整理"
    else:
        result["batch"] = apply(cfg, plan_id=plan["plan_id"])["batch"]
        result["status"] = "已按规则整理"
