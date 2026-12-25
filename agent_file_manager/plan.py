"""Pure planning. A plan printed by the CLI is never accepted as executable input."""
import fnmatch
import json
import os
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .index import read_rows
from .scan import same_bytes, scan

CST = timezone(timedelta(hours=8))
HISTORY = ("副本", "历史版本")


def inspect(cfg):
    return scan(cfg.downloads, cfg.archive, cfg.originals, cfg.min_age)


def key(path):
    return unicodedata.normalize("NFC", str(path)).casefold()


def classify(cfg, path):
    name = key(path.name)
    choices = [r for r in cfg.rules if fnmatch.fnmatchcase(name, key(r["pattern"]))]
    if len(choices) == 1:
        r = choices[0]
        return r["project"], r["category"], r["topic"], r["pattern"]
    return None, None, "多条规则匹配" if choices else "未匹配分类规则", None


def kind(p):
    return {".step": "数模", ".stp": "数模", ".dxf": "数模", ".stl": "数模",
            ".jpg": "原图", ".jpeg": "原图", ".heic": "原图",
            ".png": "原图", ".dng": "原图", ".raw": "原图"}.get(p.suffix.lower(), "成果")


def file_time(p):
    st = p.stat()
    return datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_mtime), CST)


def check_index(cfg):
    for control in (cfg.csv, cfg.html):
        if control.is_symlink() or (control.exists() and not control.is_file()):
            raise ValueError(f"索引文件位置异常 {control}")
    if cfg.html.exists() and not cfg.csv.exists():
        raise ValueError("存在未配套的 HTML，请先核对原归档")
    return read_rows(cfg.csv)


def owned_link(cfg, row, link):
    """Require our previous receipt and the same link inode and target."""
    if str(link) != row[7] or not link.is_symlink() or link.parent != cfg.downloads:
        return False
    for folder in sorted(cfg.recovery.glob("????-??-??_??????_??????"), reverse=True):
        path = folder / "receipt.json"
        if folder.is_symlink() or path.is_symlink() or not path.is_file() or (folder / "restored.json").exists():
            continue
        items = json.loads(path.read_text(encoding="utf-8"))
        if any(e["op"] == "link" and e["path"] == str(link)
               and e["to"] == os.readlink(link) and e["ino"] == link.lstat().st_ino
               for e in items) and any(e["op"] == "move" and e["path"] == str(link)
               and e["to"] == row[8] and e["sha"] == row[11] for e in items):
            return True
    return False


def make_plan(cfg, *, resolve_downloads=None):
    result = inspect(cfg)
    if result["issues"]:
        raise ValueError("扫描异常，暂停写入 " + str(result["issues"]))
    rows = check_index(cfg)
    candidates = {Path(f["path"]): f for f in result["files"]}
    actions = []
    warnings = []
    records = defaultdict(list)
    used = set()
    blocked = set()

    for r in rows:
        if r[2] in HISTORY or not r[11]:
            continue
        p = Path(r[8])
        if cfg.archive not in p.parents or p.parent.resolve() != p.parent:
            raise ValueError(f"归档清单路径不在归档目录 {p}")
        used.add(key(p))
        target = Path(r[9])
        if not p.exists() or p.resolve() != target:
            warnings.append(f"原件位置需要核对 {p}")
            continue
        if (target not in candidates or candidates[target]["scope"] == "downloads"
                or candidates[target]["sha256"] != r[11]):
            if not p.is_symlink():
                warnings.append(f"文件已变更或暂时不可读 {p}")
            continue
        records[r[11]].append(r)

    # Unindexed physical files may be dependencies or manual additions.
    known = {r[8] for r in rows}
    for p, f in candidates.items():
        if f["scope"] == "archive" and str(p) not in known:
            warnings.append(f"清单外的归档文件，保留原位 {p}")
            blocked.add(f["sha256"])

    # Only a confirmed pair with the exact same project and category can retire a
    # file. Never replace an old shortcut with a different revision silently.
    versions = {}
    for rule in cfg.versions:
        pair = (rule["project"], rule["category"])
        finals = [r for r in records[rule["final"]] if tuple(r[:2]) == pair]
        if len(finals) != 1:
            warnings.append("缺少唯一且已核对的终版 " + rule["final"])
            continue
        final = finals[0]
        versions[(*pair, rule["older"])] = (final, rule["reason"])
        for r in list(records[rule["older"]]):
            if tuple(r[:2]) != pair:
                continue
            p = Path(r[8])
            links = [Path(item["path"]) for item in result["links"] if item["target"] == str(p)]
            if (r[2] in ("工程", "原图") or kind(p) == "原图" or p.is_symlink()
                    or r[6] != "移至文稿"
                    or any(x[9] == str(p) and x is not r for x in rows)
                    or any(not owned_link(cfg, r, link) for link in links)):
                warnings.append(f"保留已有依赖、原图或外部维护的旧件 {p}")
                continue
            actions.append({"op": "retire", "path": str(p), "sha256": r[11],
                            "keeper": final[9], "final": final[11], "reason": rule["reason"]})
            if links:
                link = links[0]
                actions[-1].update(alias=str(link), alias_ino=link.lstat().st_ino)
            records[r[11]].remove(r)

    originals = defaultdict(list)
    for p, f in candidates.items():
        if f["scope"] == "original":
            originals[f["sha256"]].append(p)
    keepers = {}
    for sha, matches in records.items():
        if matches:
            keepers[sha] = (Path(matches[0][9]), Path(matches[0][9]), matches[0])
    downloads = {p: classify(cfg, p) for p, f in candidates.items() if f["scope"] == "downloads"}
    inferred = set()
    if resolve_downloads is not None:
        # Resolve against this very scan, including the one repeated under the lock.
        downloads, inferred = resolve_downloads(downloads, candidates, records, result)
    # Prefer a known project and the original photo over an unclassified copy.

    def preference(p):
        # Retain useful model extensions when a renamed binary is identical.
        return kind(p) != "原图", downloads[p][0] is None, kind(p) != "数模", p in inferred, p

    for p in sorted(downloads, key=preference):
        f = candidates[p]
        sha = f["sha256"]
        project, category, topic, _ = downloads[p]
        matched = project is not None
        if not matched:
            if not cfg.archive_unmatched:
                result["skipped"].append({"path": str(p), "reason": topic})
                continue
            project, category = "99 待归类", "01 待核实"
            if topic == "未匹配分类规则":
                topic = "项目待确认"
        dt = file_time(p)
        date = dt.strftime("%m-%d %H:%M")
        final = versions.get((project, category, sha))
        if final and kind(p) != "原图" and matched:
            keeper, reason = final
            actions.append({"op": "old_download", "path": str(p), "sha256": sha,
                            "keeper": keeper[9], "final": keeper[11], "reason": reason,
                            "date": date, "project": project, "category": category})
            continue
        if sha in blocked:
            warnings.append(f"相同内容在清单外，等待核对 {p}")
            continue
        if sha in keepers:
            witness, target, row = keepers[sha]
            if matched and [project, category] != row[:2]:
                warnings.append(f"跨分类内容相同，保留原位待核实 {p}")
                continue
            if not same_bytes(p, witness):
                raise ValueError(f"同摘要但内容不一致 {p}")
            actions.append({"op": "duplicate", "path": str(p), "sha256": sha,
                            "keeper": str(target), "date": date, "project": row[0],
                            "category": row[1]})
            continue
        *parents, initial = cfg.folders(project, category, topic, dt)
        base = cfg.archive.joinpath(*parents)
        folder = initial
        counter = 1
        while True:
            dst = base / folder / p.name
            if dst.parent.resolve() != dst.parent:
                raise ValueError(f"归档路径包含目录链接 {dst.parent}")
            if key(dst) not in used and not os.path.lexists(dst):
                break
            counter += 1
            folder = f"{initial} ({counter})"
        used.add(key(dst))
        source = min(originals[sha], default=None)
        if source and not same_bytes(p, source):
            raise ValueError(f"同摘要但内容不一致 {p}")
        target = source or dst
        row = [project, category, kind(p), p.name, "下载", date,
               "链接原件" if source else "移至文稿", str(p), str(dst), str(target),
               str(f["size"]), sha, "" if matched else "待核实项目", folder]
        actions.append({"op": "reference" if source else "archive", "path": str(p),
                        "sha256": sha, "keeper": str(target), "row": row})
        keepers[sha] = (source or p, target, row)

    # A report-only run must not create even a shortcut or an empty archive.
    if actions:
        root_link = cfg.downloads / cfg.archive.name
        if not os.path.lexists(root_link):
            actions.insert(0, {"op": "root", "path": str(root_link), "target": str(cfg.archive)})
        elif not root_link.is_symlink() or root_link.resolve() != cfg.archive:
            raise ValueError(f"下载归档入口已被占用 {root_link}")

    for action in actions:
        path = Path(action["path"])
        if path in downloads:
            action["pattern"] = downloads[path][3]
    plan = {"actions": actions, "warnings": warnings, "broken_links": result["broken_links"],
            "skipped": result["skipped"], "version_hints": result["version_hints"]}
    return plan, rows, candidates
