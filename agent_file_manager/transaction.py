"""No-clobber file operations and reversible, per-batch receipts."""
import ctypes
import fcntl
import json
import os
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

from .scan import _busy, _stamp, digest


def require(condition, item):
    if not condition:
        raise RuntimeError(f"路径、内容或使用状态有变化，已停止。{item}")


@contextmanager
def exclusive(downloads):
    fd = os.open(downloads, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def ensure_dir(folder):
    if not os.path.lexists(folder):
        ensure_dir(folder.parent)
        folder.mkdir(mode=0o700)
    require(folder.is_dir() and folder.resolve() == folder, folder)


def write_new(path, data):
    ensure_dir(path.parent)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def save(path, value):
    """Only publish complete records. A crash can leave an ignored temp file."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    write_new(tmp, json.dumps(value, indent=2, ensure_ascii=False).encode())
    move(tmp, path)


def move(src, dst, link=False):
    """Same-volume exclusive rename on macOS and Linux. No overwriting fallback."""
    require(src.parent.resolve() == src.parent and dst.parent.resolve() == dst.parent, dst)
    require(src.is_symlink() if link else src.is_file() and not src.is_symlink(), src)
    require(not os.path.lexists(dst), dst)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        code = libc.renamex_np(os.fsencode(src), os.fsencode(dst), 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        code = libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1)
    else:
        raise RuntimeError("此平台不支持安全移动，仅可预览")
    if code:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(dst))


def check_file(p, sha, ino=None):
    s = p.lstat()
    require(p.resolve() == p and stat.S_ISREG(s.st_mode) and s.st_nlink == 1, p)
    require(ino is None or s.st_ino == ino, p)
    require(digest(p) == sha, p)
    return s


def stable(path, entry):
    s = check_file(path, entry["sha256"], entry["ino"])
    require((s.st_dev, s.st_size, s.st_mtime_ns, s.st_ctime_ns) ==
            tuple(entry[k] for k in ("dev", "size", "mtime_ns", "ctime_ns")), path)


def check_link(p, event):
    require(p.is_symlink() and p.lstat().st_ino == event["ino"]
            and os.readlink(p) == event["to"], p)


class Journal:
    def __init__(self, folder):
        self.folder = folder
        self.events = []

    def _commit(self, src, dst, event):
        # A process may die on either side of the exclusive rename. The inode in
        # the durable intent identifies which side owns the object on restart.
        before = src.lstat()
        require(before.st_nlink == 1 and before.st_ino == event["ino"], src)
        save(self.folder / "steps" / f"{len(self.events) + 1:06d}.json", event)
        require(_stamp(src.lstat()) == _stamp(before), src)
        move(src, dst, link=event["op"] != "move")
        self.events.append(event)

    def transfer(self, src, dst, sha):
        ensure_dir(dst.parent)
        require(not _busy([src]), src)
        st = check_file(src, sha)
        self._commit(src, dst, dict(op="move", path=str(src), to=str(dst),
                                    sha=sha, ino=st.st_ino))
        check_file(dst, sha, st.st_ino)

    def link(self, p, target):
        ensure_dir(p.parent)
        require(target.resolve(strict=True) == target, target)
        ref = os.path.relpath(target, p.parent)
        # Stage the link outside user directories to know its inode before
        # publication. Undo returns it to exactly the same staging slot.
        staged = self.folder / ".staged" / str(len(self.events) + 1)
        ensure_dir(staged.parent)
        staged.symlink_to(ref)
        self._commit(staged, p, dict(op="link", path=str(p), to=ref,
                                     ino=staged.lstat().st_ino))
        require(p.resolve(strict=True) == target, p)

    def park(self, p, ino):
        # Keep the old link inode for reverse-order recovery of earlier batches.
        parked = self.folder / ".links" / p.name
        ensure_dir(parked.parent)
        require(p.is_symlink() and p.lstat().st_ino == ino, p)
        self._commit(p, parked, dict(op="park", path=str(p), to=os.readlink(p),
                                     ino=ino, saved=str(parked)))

    def publish(self, path, data, previous):
        incoming = self.folder / "生成" / path.name
        write_new(incoming, data)
        if previous:
            self.transfer(path, self.folder / "原索引" / path.name, previous)
        self.transfer(incoming, path, digest(incoming))


def endpoints(cfg, folder, event, index):
    """Resolve coordinates from an intent without following its final link."""
    op = event["op"]
    p = Path(event["path"])
    require(cfg.archive in p.parents or p.parent == cfg.downloads or folder in p.parents, p)
    if op == "link":
        src, dst = folder / ".staged" / str(index), p
    elif op == "park":
        src, dst = p, Path(event["saved"])
        require(src.parent == cfg.downloads and dst == folder / ".links" / p.name, p)
    else:
        src, dst = p, Path(event["to"])
        require(op == "move" and (folder in dst.parents or cfg.archive in dst.parents), dst)
    for path in (src, dst):
        require(path.is_absolute() and path.parent.is_dir()
                and path.parent.resolve() == path.parent, path)
    require(src != dst, src)
    return src, dst


def check_object(path, event):
    if event["op"] == "move":
        check_file(path, event["sha"], event["ino"])
    else:
        check_link(path, event)


def reverse(cfg, folder, events, check_only=False):
    """Validate the full inverse before making changes, including occupied names."""
    available = set()
    protected = set()
    inverse = []
    for i in range(len(events), 0, -1):
        item = events[i - 1]
        src, dst = endpoints(cfg, folder, item, i)
        require(dst not in protected, dst)
        require(src in available or not os.path.lexists(src), src)
        check_object(dst, item)
        available.discard(src)
        available.add(dst)
        protected.add(dst)
        inverse.append((dst, src, item))
    require(not _busy([p for p, _, e in inverse if e["op"] == "move"]), "有文件仍在使用")
    if check_only:
        return
    # If a later step fails, roll forward the already undone steps without
    # changing their inodes. After a process exit, the remaining prefix is
    # reconstructed from the original intents.
    reverted = []
    try:
        for src, dst, item in inverse:
            check_object(src, item)
            move(src, dst, link=item["op"] != "move")
            reverted.append((dst, src, item))
            check_object(dst, item)
    except BaseException:
        for src, dst, item in reversed(reverted):
            check_object(src, item)
            move(src, dst, link=item["op"] != "move")
        raise
