"""Agent File Manager CLI. Only apply can start a new archive batch."""
import argparse
import json
import os
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

from . import __version__
from .archive import apply, preview
from .config import load
from .plan import inspect
from .recovery import pending, recover, restore
from .setup import init_config

BATCH = ("check", "undo", "recover-check", "recover")
LABEL = {"root": "建立归档入口", "archive": "归档并保留入口", "reference": "复用交付原件",
         "duplicate": "逐字节相同，副本暂存", "retire": "移出已确认旧版", "old_download": "暂存已确认旧版"}


def show(value):
    # Make line breaks and terminal control codes in filenames visible.
    return json.dumps(str(value), ensure_ascii=False)[1:-1]


def report(data, cfg, config):
    counts = Counter(a["op"] for a in data["actions"])
    total = sum(counts.values()) - counts["root"]
    print("Agent 文件自动化管理  ·  " + ("执行结果" if "batch" in data else "只读预览"))
    print(f'文件 {total}  ·  保持原位 {len(data["skipped"])}  ·  提醒 {len(data["warnings"])}'
          f'  ·  失效链接 {len(data["broken_links"])}')
    if total:
        print(f'归档 {counts["archive"]}  ·  复用交付件 {counts["reference"]}'
              f'  ·  暂存重复件 {counts["duplicate"]}  ·  移出旧版 {counts["retire"] + counts["old_download"]}')
    for a in data["actions"]:
        op = a["op"]
        print(f'  {LABEL[op]}  {show(a["path"])}')
        if "pattern" in a:
            print("    匹配规则 " + show(a["pattern"]) if a["pattern"] else "    已启用待归类处理")
        if op in ("old_download", "retire"):
            print(f'    → 恢复区 / 已替换旧版    终版 {show(a["keeper"])}')
            print("    依据 " + show(a["reason"]))
        else:
            print("    → " + show(a.get("keeper") or a["target"]))
        if op == "reference":
            print("    归档入口 " + show(a["row"][8]))
    for s in data["skipped"]:
        print(f'  保留  {show(s["path"])}  ·  {show(s["reason"])}')
    for key, title in [("warnings", "提醒"), ("broken_links", "失效链接"),
                       ("version_hints", "仅供核对的版本线索")]:
        for item in data[key]:
            print(f"  {title}  {show(item)}")
    if total:
        print(f"恢复区 {show(cfg.recovery)}  ·  暂存副本仍占用空间，通过链接编辑会修改原件。")
    if "batch" in data:
        print("批次 " + (data["batch"] or "无变更"))
    elif total:
        print("核对无误后执行")
        print(shlex.join(["python3", "-B", "-m", "agent_file_manager", "apply", "--config",
                          str(config), "--confirm", data["plan_id"]]))


def main():
    parser = argparse.ArgumentParser(prog="python3 -m agent_file_manager",
                                     description="Agent 文件自动化管理 · 按项目整理下载，默认仅预览")
    parser.add_argument("command", choices=("init", "scan", "plan", "apply", "pending", *BATCH),
                        default="plan", nargs="?")
    parser.add_argument("--version", action="version", version=f"Agent File Manager {__version__}")
    parser.add_argument("--config", type=Path, help="本机配置路径",
                        default=Path.home() / ".config/agent-file-manager/config.json")
    parser.add_argument("--defaults", action="store_true", help="init 使用默认目录和空规则")
    parser.add_argument("--json", action="store_true", help="预览与执行结果使用 JSON 输出")
    parser.add_argument("--confirm", help="apply 必须提供已核对的 plan_id")
    parser.add_argument("--batch", help="检查、撤回或恢复使用的批次名")
    args = parser.parse_args()
    cmd = args.command
    if (args.batch is not None) != (cmd in BATCH):
        parser.error("check、undo、recover-check 和 recover 必须且仅可使用 --batch 指定批次")
    if (args.confirm is not None) != (cmd == "apply"):
        parser.error("只有 apply 需要 --confirm，请先运行 plan 并核对计划")
    if args.defaults and cmd != "init":
        parser.error("--defaults 仅适用于 init")
    os.umask(0o077)
    try:
        config = args.config.expanduser().absolute()
        if cmd == "init":
            data = init_config(config, defaults=args.defaults)
        else:
            if not config.exists():
                raise ValueError("找不到配置，请先运行 init 或使用 --config 指定文件")
            cfg = load(config)
            if cmd == "scan":
                data = inspect(cfg)
            elif cmd == "plan":
                data = preview(cfg)
            elif cmd == "apply":
                data = apply(cfg, plan_id=args.confirm)
            elif cmd == "pending":
                data = {"batches": pending(cfg)}
            elif cmd in ("check", "undo"):
                data = restore(cfg, args.batch, check_only=cmd == "check")
            else:
                data = recover(cfg, args.batch, check_only=cmd == "recover-check")
        if cmd in ("plan", "apply") and not args.json:
            report(data, cfg, config)
        else:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        return 1 if data.get("issues") else 0
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as err:
        print("未完成。" + show(err), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
