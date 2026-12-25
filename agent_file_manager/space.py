"""Measure physical entries once, then verify recoverable duplicate copies separately."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import uuid
from collections import defaultdict, namedtuple
from dataclasses import asdict
from pathlib import Path

from .index import read_rows
from .plan import inspect, kind
from .recovery import _BATCH, _intents, _read, _unfinished, pending
from .scan import _DATALESS, _busy, _reader, _stamp, same_bytes
from .transaction import check_file, check_link, exclusive, require, save, stable


_Proof = namedtuple("_Proof", "keeper source sha info master link")


def _inventory(root, warnings, targets):
    """Report logical file sizes without counting links or walking linked directories."""
    if not os.path.lexists(root):
        return
    seen = set()

    def walk(folder):
        try:
            require(folder.resolve() == folder and folder.is_dir(), folder)
            if getattr(folder.lstat(), "st_flags", 0) & _DATALESS:
                raise OSError(f"跳过云端目录 {folder}")
            for p in sorted(folder.iterdir()):
                info = p.lstat()
                if stat.S_ISLNK(info.st_mode):
                    targets.add(p.resolve())
                elif stat.S_ISDIR(info.st_mode):
                    yield from walk(p)
                elif stat.S_ISREG(info.st_mode) and _stamp(info)[:2] not in seen:
                    seen.add(_stamp(info)[:2])
                    yield p, info
        except (OSError, RuntimeError) as error:
            warnings.append(str(error))

    yield from walk(root)


def _evidence(folder):
    """Read a completed batch once, even when it contains many duplicate copies."""
    if (_unfinished(folder) or any(os.path.lexists(folder / name)
            for name in ("restored.json", "rolled-back.json", "undo-started.json"))):
        raise ValueError("该批次未完成或已撤回")
    receipt = _read(folder / "receipt.json")
    if not receipt or _intents(folder) != receipt:
        raise ValueError("操作收据与记录不一致")
    actions = _read(folder / "plan.json")["actions"]
    copies = {e["path"]: e for e in actions if e["op"] in ("duplicate", "reference")}
    moves = {e["to"]: e for e in receipt if e["op"] == "move"}
    links = {e["path"]: e for e in receipt if e["op"] == "link"}
    return moves, links, copies


def _photo(p):
    # Cover renamed files with common image signatures in addition to known extensions.
    if kind(p) == "原图" or p.suffix.lower() in {
            ".heif", ".hif", ".tif", ".tiff", ".gif", ".webp", ".bmp", ".avif",
            ".jxl", ".nef", ".nrw", ".cr2", ".cr3", ".raf", ".arw", ".rw2", ".orf",
            ".pef", ".srw", ".dng", ".raw", ".3fr", ".rwl", ".x3f", ".iiq", ".dcr"}:
        return True
    with _reader(p) as stream:
        head = stream.read(16)
    return (head.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"II*\x00", b"MM\x00*",
                             b"FUJIFILMCCD-RAW", b"BM")) or head[4:8] == b"ftyp"
            or head[8:12] == b"WEBP")


def _verify(copy, keeper, source, sha, info, master, link):
    """Pin both ends and the existing shortcut before each transfer."""
    check_link(source, link)
    require(source.resolve(strict=True) == keeper, source)
    stable(keeper, master)
    require(_stamp(check_file(copy, sha, info.st_ino)) == _stamp(info), copy)
    require(same_bytes(copy, keeper), copy)


def _assess(cfg, path, info, rows, files, targets, busy, evidence):
    source = cfg.downloads / path.name
    moves, links, copies = evidence
    move, link, action = moves[str(path)], links[str(source)], copies[str(source)]
    sha = action["sha256"]
    keeper = Path(action["keeper"])
    master = files[keeper]
    matches = rows[path]
    if (move["path"] != str(source) or move["sha"] != sha or move["ino"] != info.st_ino
            or master["scope"] not in ("archive", "original") or master["sha256"] != sha
            or len(matches) != 1 or matches[0][7] != str(source)
            or matches[0][9] != str(keeper) or matches[0][11] != sha):
        raise ValueError("清单、原件或批次记录不符")
    if path in targets:
        raise ValueError("存在指向副本的链接")
    if _stamp(info)[:2] in busy:
        raise ValueError("副本正在使用")
    if _photo(path) or _photo(keeper):
        raise ValueError("保留照片和图像文件")
    _verify(path, keeper, source, sha, info, master, link)
    return _Proof(keeper, source, sha, info, master, link)


def _review(cfg):
    usage = shutil.disk_usage(cfg.downloads)
    scan = inspect(cfg)
    warnings = list(scan["issues"])
    files = {Path(f["path"]): f for f in scan["files"]}
    targets = {Path(link["target"]) for link in scan["links"]}
    days = cfg.retention_days
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError("保留天数必须为 0 至 3650 的整数")
    # Only redundant downloads are counted. Trusted masters are never candidates.
    groups = potential = 0
    for group in scan["duplicates"]:
        count = min(len(group) - 1, sum(files[Path(n)]["scope"] == "downloads" for n in group))
        if count:
            groups += 1
            potential += files[Path(group[0])]["size"] * count

    archive = sum(s.st_size for _, s in _inventory(cfg.archive, warnings, targets))
    copies = {}
    old = other = 0
    for p, info in _inventory(cfg.recovery, warnings, targets):
        parts = p.relative_to(cfg.recovery).parts
        if len(parts) == 3 and parts[1] == "重复副本":
            copies[p] = info
        elif len(parts) >= 3 and parts[1] == "已替换旧版":
            old += info.st_size
        else:
            other += info.st_size
    rows = defaultdict(list)
    busy = set()
    if copies and not warnings:
        try:
            if pending(cfg):
                warnings.append("请先恢复中断批次")
            for row in read_rows(cfg.csv):
                if row[2] == "副本":
                    rows[Path(row[8])].append(row)
            busy = _busy([p for p, s in copies.items() if not getattr(s, "st_flags", 0) & _DATALESS])
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            warnings.append(str(error))

    items, actions, cache = [], {}, {}
    cutoff = time.time() - days * 86400
    for p, info in copies.items():
        batch = p.parent.parent
        item = dict(path=str(p), batch=batch.name, size=info.st_size, keeper="",
                    eligible=False, reason="")
        if warnings:
            item["reason"] = "扫描存在异常，暂停清理"
        elif not _BATCH.fullmatch(batch.name):
            item["reason"] = "非归档批次"
        elif info.st_nlink != 1 or getattr(info, "st_flags", 0) & _DATALESS:
            item["reason"] = "保留硬链接和云端占位符"
        else:
            try:
                if (batch / "receipt.json").lstat().st_mtime > cutoff:
                    raise ValueError("批次仍在保留期内")
                if batch not in cache:
                    cache[batch] = _evidence(batch)
                actions[p] = _assess(cfg, p, info, rows, files, targets, busy, cache[batch])
                item.update(keeper=str(actions[p].keeper), eligible=True, reason="保留期已满，逐字节核对一致")
            except (KeyError, TypeError, IndexError, AttributeError):
                item["reason"] = "记录不全，或原件缺失、占用、未通过扫描"
            except (OSError, ValueError, RuntimeError) as error:
                item["reason"] = str(error)
        items.append(item)

    # Free space may fluctuate independently and must never invalidate a plan.
    proofs = [(str(p), str(keeper), sha, _stamp(info), master, link)
              for p, (keeper, _, sha, info, master, link) in actions.items()]
    wire = json.dumps(["trash-v1", asdict(cfg), proofs], sort_keys=True, default=str)
    plan_id = hashlib.sha256(wire.encode()).hexdigest()
    duplicate = sum(s.st_size for s in copies.values())
    return dict(total_bytes=usage.total, free_bytes=usage.free, archive_bytes=archive,
                duplicate_bytes=duplicate, history_bytes=old, other_bytes=other,
                recovery_bytes=duplicate + old + other, retention_days=days,
                duplicate_groups=groups, potential_bytes=potential,
                eligible_bytes=sum(copies[p].st_size for p in actions),
                eligible_count=len(actions), protected_count=len(items) - len(actions),
                items=items, warnings=warnings, plan_id=plan_id), actions


def report(cfg):
    """Return a read-only inventory and a confirmation token for eligible copies."""
    return _review(cfg)[0]


_TRASH_SCRIPT = """
use framework "Foundation"
on verifyFile(manager, filePath, device, inode, fileSize)
  set {attrs, err} to manager's attributesOfItemAtPath:filePath |error|:(reference)
  if attrs is missing value then error (err's localizedDescription() as text)
  if (attrs's objectForKey:"NSFileType") as text is not "NSFileTypeRegular" then error "非普通文件"
  if (attrs's objectForKey:"NSFileSystemNumber")'s stringValue() as text is not device then error "卷已变更"
  if (attrs's objectForKey:"NSFileSystemFileNumber")'s stringValue() as text is not inode then error "文件已替换"
  if (attrs's objectForKey:"NSFileSize")'s stringValue() as text is not fileSize then error "大小已变更"
  if (attrs's objectForKey:"NSFileReferenceCount")'s stringValue() as text is not "1" then error "链接已变更"
end verifyFile

on run argv
  set manager to current application's NSFileManager's defaultManager()
  my verifyFile(manager, item 1 of argv, item 2 of argv, item 3 of argv, item 4 of argv)
  my verifyFile(manager, item 5 of argv, item 6 of argv, item 7 of argv, item 8 of argv)
  if not (manager's contentsEqualAtPath:(item 1 of argv) andPath:(item 5 of argv)) as boolean then error "文件内容已变更"
  set itemURL to current application's NSURL's fileURLWithPath:(item 1 of argv)
  set {ok, dest, err} to manager's trashItemAtURL:itemURL resultingItemURL:(reference) |error|:(reference)
  if ok as boolean then return dest's |path|() as text
  error (err's localizedDescription() as text)
end run
"""


def _trash(path, proof):
    # Use the native operation so the OS chooses the correct volume's Trash.
    if sys.platform != "darwin":
        raise RuntimeError("移入废纸篓需要 macOS")
    # Pass names only as arguments. Recheck identities in the child process
    # because other applications can change files during its startup.
    info, master = proof.info, proof.master
    args = [path, info.st_dev, info.st_ino, info.st_size,
            proof.keeper, master["dev"], master["ino"], master["size"]]
    result = subprocess.run(["/usr/bin/osascript", "-e", _TRASH_SCRIPT, *map(str, args)],
                            capture_output=True, text=True, timeout=120)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError(result.stderr.strip() or "无法核实废纸篓位置")
    return result.stdout.rstrip("\n")


def clean(cfg, *, plan_id):
    """Move only the reviewed copies to Trash. Never empty Trash or auto-retry."""
    with exclusive(cfg.downloads):
        review, actions = _review(cfg)
        require(plan_id == review["plan_id"], "清理计划已变化，请重新预览")
        require(not review["warnings"], "请先处理扫描异常")
        moved, size = [], 0
        operation = uuid.uuid4().hex
        # An interrupted transfer is reconciled by the next read-only inventory.
        # The original path is recorded first, including when the OS renames it.
        by_batch = defaultdict(list)
        for path, (keeper, _, sha, info, _, _) in actions.items():
            by_batch[path.parent.parent].append(dict(path=str(path), keeper=str(keeper),
                                                     sha256=sha, inode=info.st_ino))
        for batch, entries in by_batch.items():
            save(batch / f"trash-{operation}.json", entries)
        try:
            for path, proof in actions.items():
                require(not _busy([path, proof.keeper]), path)
                _verify(path, *proof)
                dest = _trash(path, proof)
                require(not os.path.lexists(path), path)
                moved.append(dest)
                size += proof.info.st_size
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"已确认转移 {len(moved)} 份，清理中断。请检查废纸篓并重新预览。{error}") from error
        return dict(moved_count=len(moved), moved_bytes=size, trash=moved,
                    status="已移入废纸篓，未清空" if moved else "没有符合条件的副本")
