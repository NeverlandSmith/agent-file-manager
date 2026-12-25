"""Inspect write-ahead intents and reverse only the still-applied prefix."""
import json
import os
import re
from pathlib import Path

from .transaction import check_object, endpoints, exclusive, require, reverse, save

_BATCH = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}_[0-9]{6}")


def _folder(cfg, batch):
    if not _BATCH.fullmatch(batch):
        raise ValueError("需要本程序输出的批次名")
    folder = cfg.recovery / batch
    require(folder.is_dir() and folder.resolve() == folder, folder)
    return folder


def _present(path):
    if not os.path.lexists(path):
        return False
    require(path.resolve() == path and path.is_file(), path)
    return True


def _read(path):
    require(_present(path), path)
    return json.loads(path.read_text(encoding="utf-8"))


def _unfinished(folder):
    if _present(folder / "restored.json") or _present(folder / "rolled-back.json"):
        return False
    return not _present(folder / "receipt.json") or _present(folder / "undo-started.json")


def pending(cfg):
    if not os.path.lexists(cfg.recovery):
        return []
    require(cfg.recovery.resolve() == cfg.recovery, cfg.recovery)
    return sorted(p.name for p in cfg.recovery.iterdir()
                  if _BATCH.fullmatch(p.name) and _unfinished(_folder(cfg, p.name)))


def _intents(folder):
    steps = folder / "steps"
    if not os.path.lexists(steps):
        return []
    require(steps.resolve() == steps and steps.is_dir(), steps)
    paths = sorted(steps.glob("*.json"))
    events = []
    for index, path in enumerate(paths, 1):
        require(path.name == f"{index:06d}.json", path)
        events.append(_read(path))
    return events


def _active(cfg, folder, events):
    # Each inode moves only once in the forward direction. Undo processes
    # intents in reverse order. Any other state needs manual review.
    active = []
    for index, event in enumerate(events, 1):
        src, dst = endpoints(cfg, folder, event, index)
        at_src = os.path.lexists(src) and src.lstat().st_ino == event["ino"]
        if at_src:
            check_object(src, event)
        else:
            require(len(active) == index - 1, dst)
            active.append(event)
    return active


def finish(cfg, folder, check_only):
    """Caller must hold the downloads lock, including on exception rollback."""
    require(_unfinished(folder), "该批次没有中断记录")
    undoing = _present(folder / "undo-started.json")
    events = _intents(folder)
    if undoing:
        require(events == _read(folder / "receipt.json"), "批次记录不一致")
    active = _active(cfg, folder, events)
    reverse(cfg, folder, active, check_only)
    status = "可继续撤回" if undoing else "可回滚"
    if not check_only:
        status = "已撤回" if undoing else "已回滚"
        save(folder / ("restored.json" if undoing else "rolled-back.json"), {"status": status})
    return {"batch": folder.name, "status": status, "steps": len(active)}


def recover(cfg, batch, check_only=True):
    """Validate or roll back an interrupted apply, undo or recovery."""
    with exclusive(cfg.downloads):
        return finish(cfg, _folder(cfg, batch), check_only)


def restore(cfg, batch, check_only=True):
    """Validate a completed batch before making the undo durable and resumable."""
    with exclusive(cfg.downloads):
        folder = _folder(cfg, batch)
        require(not _present(folder / "restored.json"), "该批次已经撤回")
        events = _read(folder / "receipt.json")
        incomplete = pending(cfg)
        require(not incomplete or incomplete == [batch], "请先检查未完成批次 " + str(incomplete))
        if _present(folder / "undo-started.json"):
            return finish(cfg, folder, check_only)
        require(events == _intents(folder), "批次记录不一致")
        # Trash only holds verified duplicates. Reinstating the same file at
        # the recorded path lets the original inverse checks run unchanged.
        if any(folder.glob("trash-*.json")):
            for event in events:
                if event["op"] == "move":
                    saved = Path(event["to"])
                    if saved.parent == folder / "重复副本" and not os.path.lexists(saved):
                        raise RuntimeError(f"请先从废纸篓放回批次副本，再检查撤回。{saved}")
        reverse(cfg, folder, events, check_only=True)
        if not check_only:
            save(folder / "undo-started.json", {"status": "撤回中"})
            reverse(cfg, folder, events)
            save(folder / "restored.json", {"status": "已撤回"})
        return {"batch": batch, "status": "可撤回" if check_only else "已撤回"}
