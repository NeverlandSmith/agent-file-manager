"""Offline per-user installer. Dispatch the installed CLI without relying on cwd."""
import fcntl
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
HOME = Path.home().resolve()
APP = HOME / "Library/Application Support/Agent File Manager"
SCHEDULE = HOME / "Library/LaunchAgents/io.github.neverlandsmith.agent-file-manager.plist"
PANEL = "Agent File Manager.command"
CLI = HOME / ".local/bin/afm"
LINKS = {CLI: APP / "afm", HOME / "Applications" / PANEL: APP / PANEL}
MANIFEST = ".afm-install.json"
REQUIRED = {"afm", PANEL, "install.py", "LICENSE", "agent_file_manager/__main__.py",
            "agent_file_manager/__init__.py", "agent_file_manager/panel.py",
            "agent_file_manager/schedule.py", "agent_file_manager/space.py",
            "agent_file_manager/web/index.html", "agent_file_manager/web/app.js",
            "agent_file_manager/web/app.css"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def records(folder):
    """Directory entries count too. Even an empty user directory must survive."""
    result = {}
    for path in sorted(folder.rglob("*")):
        if path == folder / MANIFEST:
            continue
        s = path.lstat()
        entry = str(path.relative_to(folder))
        if stat.S_ISDIR(s.st_mode):
            result[entry] = "dir"
        else:
            require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f"发现不受管的文件 {path}")
            result[entry] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def verify(folder):
    marker = folder / MANIFEST
    require(folder.is_dir() and folder.resolve() == folder and marker.is_file()
            and not marker.is_symlink() and marker.stat().st_nlink == 1,
            f"安装位置不是本程序创建的目录 {folder}")
    files = records(folder)
    require(all(files.get(name) not in (None, "dir") for name in REQUIRED)
            and json.loads(marker.read_text(encoding="utf-8")) == files,
            f"安装目录含新增、缺失或已修改的文件，请先核对并备份 {folder}")


def check_paths(require_installed):
    for folder in [APP.parent, *(p.parent for p in LINKS)]:
        require(folder.resolve() == folder, f"入口路径包含链接 {folder}")
    present = os.path.lexists(APP)
    if present or require_installed:
        verify(APP)
    for entry, target in LINKS.items():
        if require_installed or os.path.lexists(entry):
            require(present and entry.is_symlink() and os.readlink(entry) == str(target),
                    f"入口缺失或已被占用 {entry}")
    return present


def launch(args):
    if SOURCE == APP:
        os.environ["AFM_COMMAND"] = str(CLI)
    sys.path.insert(0, str(SOURCE))
    sys.argv[1:] = args
    from agent_file_manager.__main__ import main
    return main()


def version(folder):
    proc = subprocess.run([sys.executable, "-IB", str(folder / "install.py"), "run", "--version"],
                          capture_output=True, text=True, check=True, timeout=30)
    return proc.stdout.strip()


def stage(folder):
    """Bundle only the application, its static resources and the MIT license."""
    folder.mkdir(mode=0o700)
    package = SOURCE / "agent_file_manager"
    require(package.is_dir() and not package.is_symlink(), "找不到程序包")
    for src in [SOURCE / "install.py", SOURCE / "LICENSE", *package.rglob("*")]:
        relative = src.relative_to(SOURCE)
        if "__pycache__" in relative.parts or src.name == ".DS_Store":
            continue
        require(not src.is_symlink(), f"源文件不允许使用符号链接 {src}")
        if src.is_dir():
            continue
        if relative.parts[0] == package.name and src.suffix != ".py" and "web" not in relative.parts:
            continue
        dst = folder / relative
        require(src.is_file(), f"源文件无效 {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    for name, args in (("afm", ["run"]), (PANEL, ["ui"])):
        path = folder / name
        cmd = shlex.join([sys.executable, "-IB", str(APP / "install.py"), *args])
        path.write_text('#!/bin/sh\n# Agent File Manager CLI\nexec ' + cmd + ' "$@"\n',
                        encoding="utf-8")
        path.chmod(0o700)
    (folder / MANIFEST).write_text(json.dumps(records(folder), ensure_ascii=False), encoding="utf-8")
    verify(folder)
    return version(folder)


def install():
    present = check_paths(False)
    for entry in LINKS:
        entry.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".afm-stage-", dir=APP.parent) as temp:
        staged = Path(temp) / "app"
        release = stage(staged)
        # Keep the previous copy outside automatic temporary-directory cleanup.
        backup = None
        created = []
        try:
            for entry, target in LINKS.items():
                if not os.path.lexists(entry):
                    entry.symlink_to(target)
                    created.append(entry)
            if present:
                verify(APP)
                backup = Path(tempfile.mkdtemp(prefix=".afm-prior-", dir=APP.parent))
                APP.rename(backup)
            staged.rename(APP)
            check_paths(True)
            result = subprocess.check_output([str(CLI), "--version"], text=True, timeout=30)
            require(result.strip() == release, "入口版本校验失败")
        except BaseException:
            if not staged.exists():
                verify(APP)
                APP.rename(staged)
            if backup and (backup / MANIFEST).is_file():
                backup.rename(APP)
            for entry in created:
                if entry.is_symlink() and os.readlink(entry) == str(LINKS[entry]):
                    entry.unlink()
            raise
        if backup:
            verify(backup)
            shutil.rmtree(backup)
    print(f"{release} 安装完成\n双击打开  {HOME / 'Applications' / PANEL}"
          f"\n终端打开  {shlex.quote(str(CLI))} ui\n未修改个人配置或定时任务。")


def uninstall(confirmed):
    def preflight():
        check_paths(True)
        require(not os.path.lexists(SCHEDULE), "请先运行 ~/.local/bin/afm schedule-off 停用定时任务")

    preflight()
    print(f"将移除程序目录 {APP} 和两个启动入口。配置、归档和恢复记录会保留。")
    if not confirmed and (not sys.stdin.isatty() or input("输入 UNINSTALL 确认卸载 ").strip() != "UNINSTALL"):
        raise ValueError("已取消。无交互卸载请加 --yes")
    preflight()
    for entry in LINKS:
        entry.unlink()
    shutil.rmtree(APP)
    print("已卸载。")


def main(args):
    require(sys.version_info >= (3, 9), "请使用 Python 3.9 或更高版本")
    if args in (["--help"], ["-h"]):
        print("用法  ./install.command [install | doctor | ui | uninstall [--yes]]")
        print("默认安装或升级当前用户的程序。doctor 校验安装，ui 启动本地面板。")
        return 0
    if args[:1] == ["run"]:
        args = args[1:]
        if args[:1] not in (["doctor"], ["uninstall"]):
            return launch(args)
    if args[:1] == ["ui"]:
        return launch(args)
    if args == ["doctor"]:
        check_paths(True)
        require(all(os.access(p, os.X_OK) for p in LINKS), "入口缺少执行权限")
        result = subprocess.check_output([str(CLI), "--version"], text=True, timeout=30)
        require(result.strip() == version(APP), "已安装的入口或 Python 环境无法运行")
        print(f"{result.strip()} · 入口与文件校验通过\nPython {sys.version.split()[0]}\n{APP}")
        return 0
    require(args in ([], ["install"], ["uninstall"], ["uninstall", "--yes"]),
            "用法  ./install.command [install | doctor | uninstall [--yes]]")
    require(APP.parent.resolve() == APP.parent, f"安装父目录包含链接 {APP.parent}")
    if args[:1] != ["uninstall"]:
        APP.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(APP.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args[:1] == ["uninstall"]:
            uninstall("--yes" in args)
        else:
            install()
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, EOFError) as exc:
        sys.exit(f"未完成。{exc}")
