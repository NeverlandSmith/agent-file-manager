"""Local bridge for SKILL.md. Decisions are data for this scan, never saved rules."""
import argparse
import hashlib
import json
import os
import stat
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_file_manager import archive, config, recovery
from agent_file_manager.scan import _DATALESS
from agent_file_manager.setup import defaults_for_user


def policy(args):
    path = (args.config or Path.home() / ".config/agent-file-manager/config.json").expanduser().absolute()
    if args.config or os.path.lexists(path):
        if path.resolve() != path or not path.is_file():
            raise ValueError("配置文件位置异常")
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        raw = defaults_for_user()
    if args.original:
        raw["originals"] = raw["originals"] + args.original
    cfg = config.validate(raw, path)
    # An AI run always leaves uncertain files alone. Earlier revisions require opt-in.
    return replace(cfg, archive_unmatched=False, versions=cfg.versions if args.versions else [])


def project_tree(root, skipped):
    excluded = {item["path"] for item in skipped}

    def numbered(parent):
        if str(parent) in excluded or not parent.exists():
            return
        for p in sorted(parent.iterdir()):
            try:
                config.component(p.name, numbered=True)
            except ValueError:
                continue
            s = p.lstat()
            if (stat.S_ISDIR(s.st_mode) and str(p) not in excluded
                    and not getattr(s, "st_flags", 0) & _DATALESS):
                yield p

    return {p.name: [c.name for c in numbered(p)] for p in numbered(root)}


def file_id(entry):
    wire = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(wire).hexdigest()[:24]


def decisions(cfg, stream):
    choices = {}
    items = json.load(stream) if stream else []
    if not isinstance(items, list):
        raise ValueError("输入需要逐文件判断的 JSON 数组")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in choices:
            raise ValueError("每个文件需要独立且唯一的 id")
        if set(item) == {"id", "hold"} and item["hold"] is True:
            choices[item["id"]] = None
            continue
        if set(item) != {"id", "project", "category", "topic", "reason"}:
            raise ValueError("只接受 id、project、category、topic、reason 或 id、hold")
        project = config.component(item["project"], numbered=True)
        category = config.component(item["category"], numbered=True)
        topic = config.component(item["topic"])
        cfg.folders(project, category, topic, date.today())
        reason = item["reason"]
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 180:
            raise ValueError("每项需要简短的归属依据")
        choices[item["id"]] = (project, category, topic, "AI · " + reason.strip())
    return choices


class Resolve:
    """Run once per review, on the engine's checked file identities and live records."""

    def __init__(self, choices):
        self.choices = choices
        self.files = []
        self.duplicates = []

    def __call__(self, matches, entries, records, scan):
        ids = {file_id(entries[p]): p for p in matches}
        if len(ids) != len(matches) or self.choices.keys() - ids.keys():
            raise ValueError("文件变更或不在本次扫描中，请核对新计划")
        held = set()
        inferred = set()
        for token, choice in self.choices.items():
            p = ids[token]
            if choice is None:
                held.add(p)
                matches[p] = (None, None, "本轮保留", None)
            elif matches[p][0] or matches[p][2] != "未匹配分类规则":
                raise ValueError(f"已有规则或规则冲突，不能覆盖 {p.name}")
            else:
                matches[p] = choice

        # Only groups verified byte for byte by scan() can supply a missing match.
        for group in scan["duplicates"]:
            paths = [Path(s) for s in group if Path(s) in matches]
            if not paths:
                continue
            self.duplicates.append(group)
            sha = entries[paths[0]]["sha256"]
            evidence = {tuple(r[:2]) for r in records.get(sha, [])}
            evidence.update(matches[p][:2] for p in paths if matches[p][0])
            uncertain = any(p in held or (matches[p][0] is None and matches[p][2] == "多条规则匹配")
                            for p in paths)
            if uncertain or len(evidence) > 1 or any(p == "99 待归类" for p, _ in evidence):
                for p in paths:
                    matches[p] = (None, None, "同内容文件归属冲突或暂缓，整组保留", None)
            elif len(evidence) == 1:
                project, category = next(iter(evidence))
                topic = next((matches[p][2] for p in paths if matches[p][0]), "已归档同内容文件")
                for p in paths:
                    if not matches[p][0]:
                        inferred.add(p)
                        matches[p] = (project, category, topic, "同内容且项目和分类唯一")

        for token, p in ids.items():
            project, category, topic, basis = matches[p]
            self.files.append(dict(id=token, name=p.name, size=entries[p]["size"],
                                   project=project, category=category, topic=topic, basis=basis))
        return matches, inferred


def run(args):
    cfg = policy(args)
    if args.command == "scope":
        return dict(downloads=cfg.downloads, archive=cfg.archive, recovery=cfg.recovery,
                    originals=cfg.originals, rules=len(cfg.rules), versions=len(cfg.versions),
                    min_age=cfg.min_age, layout=cfg.layout, date_format=cfg.date_format)
    if args.command in ("check", "undo"):
        return recovery.restore(cfg, args.batch, check_only=args.command == "check")
    if recovery.pending(cfg):
        raise ValueError("存在未完成批次，先检查恢复记录")
    resolve = Resolve(decisions(cfg, sys.stdin if args.input else None))
    if args.command == "plan":
        plan = archive.preview(cfg, resolve_downloads=resolve)
        waiting = sum(f["project"] is None for f in resolve.files)
        protected = sum(Path(item["path"]).parent == cfg.downloads for item in plan["skipped"]) - waiting
        return dict(plan, files=resolve.files, duplicates=resolve.duplicates,
                    pending_classification=waiting, protected_downloads=protected,
                    projects=project_tree(cfg.archive, plan["skipped"]))
    result = archive.apply(cfg, plan_id=args.confirm, resolve_downloads=resolve, require_clean=True)
    batch = result["batch"]
    report = dict(batch=batch, counts=dict(Counter(a["op"] for a in result["actions"])))
    if batch:
        try:
            report["check"] = recovery.restore(cfg, batch, check_only=True)["status"]
        except (OSError, RuntimeError, ValueError) as error:
            raise RuntimeError(f"已执行批次 {batch}，撤回检查未通过 {error}") from error
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for cmd in ("scope", "plan", "apply", "check", "undo"):
        sub = commands.add_parser(cmd)
        sub.add_argument("--config", type=Path, help="Existing local policy file")
        sub.add_argument("--original", action="append", help="Authorized read-only originals folder")
        sub.add_argument("--versions", action="store_true", help="Use previously confirmed version pairs")
        if cmd in ("plan", "apply"):
            sub.add_argument("--input", action="store_true", help="Read per-file decisions on stdin")
        if cmd == "apply":
            sub.add_argument("--confirm", required=True, help="Reviewed plan_id")
        if cmd in ("check", "undo"):
            sub.add_argument("--batch", required=True)
    try:
        output = run(parser.parse_args())
    except (ValueError, RuntimeError, OSError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(output, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
