"""Execute an in-memory plan and retain all copies and superseded revisions."""
import hashlib
import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import __version__
from .index import read_rows, render_csv, render_html
from .plan import CST, make_plan
from .recovery import finish, pending, restore
from .scan import digest, same_bytes
from .transaction import (Journal, check_file, ensure_dir, exclusive, require,
                          reverse, save, stable)


def controls(cfg):
    return {p: digest(p) if os.path.lexists(p) else None for p in (cfg.csv, cfg.html)}


def execute(cfg, tx, action, entries, rows):
    op = action["op"]
    p = Path(action["path"])
    if op == "root":
        ensure_dir(cfg.archive)
        tx.link(p, cfg.archive)
        return
    sha = action["sha256"]
    stable(p, entries[p])
    target = Path(action["keeper"])
    if op == "archive":
        tx.transfer(p, target, sha)
    else:
        check_file(target, action.get("final", sha))
        if op in ("duplicate", "reference"):
            require(same_bytes(p, target), p)
            if op == "reference":
                tx.link(Path(action["row"][8]), target)
            save_as = tx.folder / "重复副本" / p.name
        else:
            origin = p.relative_to(cfg.archive) if op == "retire" else Path(p.name)
            save_as = tx.folder / "已替换旧版" / origin
        if "alias" in action:
            alias = Path(action["alias"])
            require(alias.resolve() == p, alias)
            tx.park(alias, action["alias_ino"])
        stable(p, entries[p])
        tx.transfer(p, save_as, sha)
        if "alias" in action:
            tx.link(alias, save_as)
        old = op in ("retire", "old_download")
        if not old:
            require(same_bytes(save_as, target), target)
        if op == "retire":
            row = next(r for r in rows if r[8] == str(p))
            row[2], row[6] = "历史版本", "移出旧版"
            row[8], row[9], row[12] = str(save_as), str(target), action["reason"]
        else:
            base = action.get("row")
            name = "历史版本" if old else "副本"
            rows.append([base[0] if base else action["project"],
                         base[1] if base else action["category"], name, p.name, "下载",
                         base[5] if base else action["date"], "移出旧版" if old else "重复件暂存",
                         str(p), str(save_as), str(target), str(entries[p]["size"]), sha,
                         action.get("reason", "大小、SHA-256 和逐字节比对一致"), ""])
        if old:
            # Preserve access to the exact old contents without labelling them final.
            if op == "old_download":
                tx.link(p, save_as)
            return
    if "row" in action:
        rows.append(action["row"])
    tx.link(p, target)
    require(p.samefile(target) and digest(target) == sha, p)


def _review(cfg, resolve_downloads=None):
    """Bind review to the policy, file identities, indexes and complete action list."""
    before = controls(cfg)
    plan, rows, entries = make_plan(cfg, resolve_downloads=resolve_downloads)
    require(before == controls(cfg), "预览期间索引已变更")
    state = [__version__, asdict(cfg), list(before.values()), list(entries.values()), plan]
    wire = json.dumps(state, sort_keys=True, separators=(",", ":"), default=str)
    plan["plan_id"] = hashlib.sha256(wire.encode()).hexdigest()
    return plan, rows, entries, before


def preview(cfg, *, resolve_downloads=None):
    return _review(cfg, resolve_downloads)[0]


def apply(cfg, *, plan_id, resolve_downloads=None, require_clean=False):
    with exclusive(cfg.downloads):
        incomplete = pending(cfg)
        require(not incomplete, "请先检查未完成批次 " + str(incomplete))
        plan, rows, entries, before = _review(cfg, resolve_downloads)
        require(plan_id == plan["plan_id"], "计划编号不符，请重新预览并核对")
        if require_clean and (plan["warnings"] or plan["broken_links"]):
            raise ValueError("计划中有警告或失效链接，先核对再整理")
        if not plan["actions"]:
            return {**plan, "batch": None}
        ensure_dir(cfg.recovery)
        batch = cfg.recovery / datetime.now(CST).strftime("%Y-%m-%d_%H%M%S_%f")
        batch.mkdir(mode=0o700)
        tx = Journal(batch)
        save(batch / "plan.json", plan)
        try:
            for action in plan["actions"]:
                execute(cfg, tx, action, entries, rows)
            if any(item["op"] != "root" for item in plan["actions"]) or not cfg.csv.exists():
                for path, data in [(cfg.csv, render_csv(rows)),
                                   (cfg.html, render_html(rows, cfg.archive, cfg.recovery))]:
                    tx.publish(path, data, before[path])
                    require(path.read_bytes() == data, path)
                require(read_rows(cfg.csv) == rows, cfg.csv)
            reverse(cfg, batch, tx.events, check_only=True)
            save(batch / "receipt.json", tx.events)
        except BaseException:
            if not os.path.lexists(batch / "receipt.json"):
                finish(cfg, batch, check_only=False)
            raise
        return {**plan, "batch": batch.name}
