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
        print(command(config, "apply", data["plan_id"]))


def command(config, action, plan_id):
    installed = str(Path.home() / ".local/bin/afm")
    prefix = ([installed] if os.environ.get("AFM_COMMAND") == installed else
              ["python3", "-B", "-m", "agent_file_manager"])
    return shlex.join([*prefix, action, "--config", str(config), "--confirm", plan_id])


def space_report(data, config):
    def size(n):
        for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
            if n < 1024 or unit == "TiB":
                return f"{n:.1f} {unit}"
            n /= 1024
    print(f'可用 {size(data["free_bytes"])} / {size(data["total_bytes"])}  ·  归档 {size(data["archive_bytes"])}')
    print(f'下载重复组 {data["duplicate_groups"]}  ·  潜在重复 {size(data["potential_bytes"])}')
    print(f'恢复区 {size(data["recovery_bytes"])}  ·  旧版 {size(data["history_bytes"])}')
    print(f'已保留至少 {data["retention_days"]} 天  ·  可移入废纸篓 {data["eligible_count"]} 件'
          f'（{size(data["eligible_bytes"])}）')
    for item in data["items"]:
        print("可移入" if item["eligible"] else "保护", show(item["path"]), show(item["reason"]))
    for warning in data["warnings"]:
        print("提醒", show(warning))
    if data["eligible_count"]:
        print("移入废纸篓后需放回副本才能整批撤回。清空后才可能释放空间，并会失去相关批次的完整撤回能力。")
        print("还可能影响更早批次的撤回。核实后执行")
        print(command(config, "clean", data["plan_id"]))


def main():
    parser = argparse.ArgumentParser(prog="python3 -m agent_file_manager",
                                     description="Agent 文件自动化管理 · 按项目整理下载，默认仅预览")
    parser.add_argument("command", choices=("init", "scan", "plan", "apply", "pending", "ui",
                                               "space", "clean", "schedule-status", "schedule-on",
                                               "schedule-off", "schedule-tick", *BATCH),
                        default="plan", nargs="?")
    parser.add_argument("--version", action="version", version=f"Agent File Manager {__version__}")
    parser.add_argument("--config", type=Path, help="本机配置路径")
    parser.add_argument("--defaults", action="store_true", help="init 使用默认目录和空规则")
    parser.add_argument("--json", action="store_true", help="预览与执行结果使用 JSON 输出")
    parser.add_argument("--confirm", help="apply 和 clean 需要核对过的计划编号")
    parser.add_argument("--demo", action="store_true", help="ui 使用隔离示例")
    parser.add_argument("--no-browser", action="store_true", help="ui 只打印面板地址")
    parser.add_argument("--at", help="schedule-on 的本地时间 HH:MM")
    parser.add_argument("--mode", choices=("preview", "apply"), help="定时任务默认只预览")
    parser.add_argument("--batch", help="检查、撤回或恢复使用的批次名")
    args = parser.parse_args()
    cmd = args.command
    if (args.batch is not None) != (cmd in BATCH):
        parser.error("check、undo、recover-check 和 recover 必须且仅可使用 --batch 指定批次")
    if (args.confirm is not None) != (cmd in ("apply", "clean", "schedule-tick")):
        parser.error("apply、clean、schedule-tick 需要 --confirm")
    if cmd != "ui" and (args.demo or args.no_browser):
        parser.error("--demo 和 --no-browser 仅适用于 ui")
    if cmd != "schedule-on" and (args.at is not None or args.mode is not None):
        parser.error("--at 和 --mode 仅适用于 schedule-on")
    if cmd == "schedule-on" and not args.at:
        parser.error("请通过 --at 指定时间")
    if args.defaults and cmd != "init":
        parser.error("--defaults 仅适用于 init")
    os.umask(0o077)
    try:
        config = (args.config or Path.home() / ".config/agent-file-manager/config.json").expanduser().absolute()
        if cmd == "ui":
            from .panel import run
            return run(config, demo=args.demo, browser=not args.no_browser)
        if cmd.startswith("schedule-"):
            from . import schedule
            if cmd == "schedule-on":
                data = schedule.enable(config, at=args.at, mode=args.mode or "preview")
            elif cmd == "schedule-off":
                data = schedule.disable(args.config)
            elif cmd == "schedule-tick":
                data = schedule.tick(config, token=args.confirm)
            else:
                data = schedule.status()
        elif cmd == "init":
            data = init_config(config, defaults=args.defaults)
        else:
            if not config.exists():
                raise ValueError("找不到配置，请先运行 init 或使用 --config 指定文件")
            cfg = load(config)
            if cmd in ("space", "clean"):
                from . import space
                data = space.report(cfg) if cmd == "space" else space.clean(cfg, plan_id=args.confirm)
            elif cmd == "scan":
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
        if cmd == "space" and not args.json:
            space_report(data, config)
        elif cmd in ("plan", "apply") and not args.json:
            report(data, cfg, config)
        else:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        return 1 if data.get("issues") else 0
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as err:
        print("未完成。" + show(err), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
