"""Read-only inventory. Duplicate groups and revision hints never authorize a move."""

import csv
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

_BLOCK = 1024 * 1024
_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)
_LEDGER = "00 归类与去重清单.csv"
_INDEX = "00 打开项目索引.html"
_PARTS = {".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload",
          ".filepart", ".icloud", ".webloc", ".inetloc", ".alias", ".lnk"}
_PACKAGES = {".app", ".photoslibrary", ".photolibrary", ".bundle", ".framework",
             ".pkg", ".pages", ".key", ".numbers", ".download", ".xcodeproj",
             ".xcworkspace", ".sparsebundle", ".imovielibrary", ".logicx", ".rtfd"}
_PROJECT_MARKERS = {".git", ".hg", ".svn", "package.json", "pyproject.toml"}


def _stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


@contextmanager
def _reader(path):
    """Check both the pathname and open descriptor around every read."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_flags", 0) & _DATALESS:
        raise OSError(f"非常规文件或云端占位符 {path}")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        state = _stamp(before)
        if _stamp(os.fstat(stream.fileno())) != state:
            raise OSError(f"读取前文件变化 {path}")
        yield stream
        if _stamp(os.fstat(stream.fileno())) != state or _stamp(path.lstat()) != state:
            raise OSError(f"读取期间文件变化 {path}")


def digest(path: Path) -> str:
    with _reader(path) as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(_BLOCK), b""):
            result.update(block)
        return result.hexdigest()


def same_bytes(left: Path, right: Path) -> bool:
    with _reader(left) as a, _reader(right) as b:
        while True:
            block = a.read(_BLOCK)
            if block != b.read(_BLOCK):
                return False
            if not block:
                return True


def _busy(paths):
    """Use device/inode IDs because lsof may report a different spelling of a path."""
    if not paths:
        return set()
    tool = next((p for p in ("/usr/sbin/lsof", "/usr/bin/lsof") if os.path.isfile(p)), None)
    if not tool and sys.platform.startswith("linux"):
        # The Linux fallback only detects descriptors visible to this user.
        targets = {(s.st_dev, s.st_ino) for s in (p.lstat() for p in paths)}
        result = set()
        for entry in Path("/proc").glob("[0-9]*/fd/*"):
            try:
                s = entry.stat()
                result.add((s.st_dev, s.st_ino))
            except OSError:
                continue
        return result & targets
    if not tool:
        raise OSError("无法检测占用状态，缺少 lsof")
    busy = set()
    for start in range(0, len(paths), 64):
        proc = subprocess.run(
            [tool, "-nP", "-FDi", "--", *paths[start:start + 64]],
            capture_output=True, timeout=30,
        )
        # macOS also returns 1 when only some paths in this batch are open.
        if proc.returncode == 1 and not proc.stdout and not proc.stderr:
            continue
        matches = re.findall(rb"^D(0x[0-9a-fA-F]+)\ni(\d+)$", proc.stdout, re.M)
        if (proc.returncode not in (0, 1) or proc.stderr or not matches
                or len(matches) != proc.stdout.count(b"\nf")):
            raise OSError("无法可靠检测占用状态，已停止扫描")
        busy.update((int(dev, 16), int(ino)) for dev, ino in matches)
    return busy


def _controls(archive):
    """Keep legacy online shortcuts and per-topic chat indexes out of file groups."""
    ledger = archive / _LEDGER
    excluded = {ledger, archive / _INDEX}
    if os.path.lexists(ledger):
        with _reader(ledger) as stream:
            text = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
            try:
                reader = csv.DictReader(text, strict=True)
                if not {"类型", "归类位置或恢复位置"}.issubset(reader.fieldnames or []):
                    raise csv.Error("缺少归类清单字段")
                for row in reader:
                    if row.get("类型") in {"在线文稿", "对话索引", "工作台"}:
                        excluded.add(Path(row.get("归类位置或恢复位置") or ""))
            finally:
                text.detach()
    return excluded


def _family(path):
    # Preserve part labels, language, extension and dates. This is only a hint.
    stem = unicodedata.normalize("NFKC", path.stem).casefold()
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    stem = re.sub(
        r"(?<![a-z0-9])(?:rev(?:ision)?[ _.-]*(?:\d+(?:\.\d+)*|[a-z])|"
        r"v\d+(?:\.\d+)*|r\d+|final|draft)(?![a-z0-9])|最终版|终稿|定稿|初稿|草稿|修订版|副本|拷贝",
        " ", stem,
    )
    return re.sub(r"[\s_.()\-]+", " ", stem).strip(), path.suffix.casefold()


def _reason(path, info, scope, cutoff):
    if getattr(info, "st_flags", 0) & _DATALESS:
        return "云端占位符"
    if path.name.startswith((".", "~$", "~lock.")) or path.suffix.lower() in _PARTS:
        return "隐藏、临时或快捷方式文件"
    if stat.S_ISDIR(info.st_mode):
        if scope == "downloads":
            return "下载子目录，保持整体"
        if path.suffix.lower() in _PACKAGES or path.name in {"node_modules", "__pycache__"}:
            return "工程包或依赖目录"
        return None
    if not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1:
        return "特殊文件、空文件或硬链接"
    if info.st_mtime_ns > cutoff:
        return "最近写入"
    return None


def scan(downloads: Path, archive: Path, originals: list[Path], min_age: int = 180) -> dict:
    """Collect stable inputs. Only immediate children of downloads are eligible."""
    if min_age < 0:
        raise ValueError("min_age 不能为负数")
    report = {key: [] for key in (
        "files", "links", "broken_links", "skipped", "duplicates", "version_hints", "issues"
    )}
    cutoff = time.time_ns() - min_age * 1_000_000_000
    pending = {}
    roots = [("downloads", downloads.absolute()), ("archive", archive.absolute())]
    roots.extend(("original", p.absolute()) for p in originals)

    def skip(path, reason):
        report["skipped"].append({"path": str(path), "reason": reason})

    def visit(folder, scope):
        try:
            entries = sorted(folder.iterdir())
            if any(p.name in _PROJECT_MARKERS or p.suffix.lower() in {".kicad_pro", ".sln"}
                   for p in entries):
                skip(folder, "工程目录，保持整体")
                return
        except OSError as exc:
            report["issues"].append(str(exc))
            return
        for path in entries:
            try:
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode):
                    if not path.exists():
                        report["broken_links"].append(str(path))
                    else:
                        report["links"].append({"path": str(path), "target": str(path.resolve())})
                    continue
                if path.name in {".DS_Store", ".localized"} or (scope == "archive" and path in controls):
                    continue
                reason = _reason(path, info, scope, cutoff)
                if reason:
                    skip(path, reason)
                elif stat.S_ISDIR(info.st_mode):
                    visit(path, scope)
                else:
                    pending[path] = scope, info
            except OSError as exc:
                report["issues"].append(str(exc))

    try:
        seen = []
        for scope, folder in roots:
            real = folder.resolve()
            if folder.is_symlink() or any(
                real == other or real in other.parents or other in real.parents for other in seen
            ):
                raise OSError(f"根目录重叠或为链接 {folder}")
            seen.append(real)
            if scope == "archive" and not os.path.lexists(folder):
                continue
            if (not folder.is_dir() or folder.suffix.lower() in _PACKAGES
                    or getattr(folder.lstat(), "st_flags", 0) & _DATALESS):
                raise OSError(f"根目录不可用 {folder}")
        controls = _controls(archive.absolute())
        for scope, folder in roots:
            if folder.is_dir():
                visit(folder, scope)
        busy = _busy(list(pending))
    except (OSError, RuntimeError, UnicodeError, csv.Error, subprocess.TimeoutExpired) as exc:
        report["issues"].append(str(exc))
        return report

    groups = defaultdict(list)
    families = defaultdict(list)
    for path, (scope, info) in pending.items():
        dev, ino, size, mtime, ctime = _stamp(info)
        if (dev, ino) in busy:
            skip(path, "文件正在使用")
            continue
        try:
            value = digest(path)
            if _stamp(info) != _stamp(path.lstat()):
                raise OSError(f"文件在扫描时变化 {path}")
        except OSError as exc:
            report["issues"].append(str(exc))
            continue
        report["files"].append(dict(
            path=str(path), scope=scope, size=size, sha256=value, mtime_ns=mtime,
            dev=dev, ino=ino, ctime_ns=ctime,
        ))
        groups[size, value].append(path)
        key = _family(path)
        if key[0]:
            families[key].append((str(path), value))

    for group in groups.values():
        if len(group) < 2:
            continue
        try:
            if not all(same_bytes(group[0], path) for path in group[1:]):
                raise OSError(f"摘要相同但字节不同 {group[0]}")
            if any(_stamp(p.lstat()) != _stamp(pending[p][1]) for p in group):
                raise OSError(f"比对期间文件变化 {group[0]}")
            report["duplicates"].append(list(map(str, group)))
        except OSError as exc:
            report["issues"].append(str(exc))
    for family in families.values():
        if len({value for _, value in family}) > 1:
            report["version_hints"].append([name for name, _ in family])
    return report
