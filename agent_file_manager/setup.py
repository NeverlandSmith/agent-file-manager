"""First run only creates a private config. It never scans or organizes files."""
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import component, validate


def _ask(message):
    print(message, end=" ", file=sys.stderr, flush=True)
    return input().strip()


def _field(message, numbered=False):
    while True:
        try:
            return component(_ask(message), numbered)
        except ValueError as error:
            print(error, file=sys.stderr)


def _customize(raw):
    print("Agent 文件自动化管理 · 首次配置\n"
          "仅创建配置。请使用互相独立的绝对目录，按回车采用方括号内的默认值。",
          file=sys.stderr)
    for key, label in (("downloads", "已有下载目录"), ("archive", "归档目录"),
                       ("recovery", "恢复目录")):
        raw[key] = _ask(f"{label} [{raw[key]}]") or raw[key]
    print("仅整理恰好匹配一条规则的文件。可稍后编辑配置添加规则。", file=sys.stderr)
    while True:
        pattern = _ask("文件名匹配规则（例如 *海风*，直接回车结束配置）")
        if not pattern:
            return
        try:
            component(pattern)
        except ValueError as error:
            print(error, file=sys.stderr)
            continue
        raw["rules"].append({
            "pattern": pattern,
            "project": _field("项目（两位编号和名称，例如 01 海风）", numbered=True),
            "category": _field("分类（例如 01 机械设计）", numbered=True),
            "topic": _field("文件内容简述（例如 样机总成，日期自动添加）"),
        })


def init_config(path, *, defaults=False):
    """Validate the full policy before publishing it without overwriting a file."""
    path = Path(path).expanduser().absolute()
    if os.path.lexists(path):
        raise FileExistsError(f"配置位置已被占用，未覆盖 {path}")
    raw = defaults_for_user()
    if not defaults:
        try:
            _customize(raw)
        except (EOFError, KeyboardInterrupt):
            raise ValueError("已取消，未创建配置") from None
    validate(raw, path)
    publish(path, raw)
    return {"config": str(path), "rules": len(raw["rules"]), "archive_unmatched": False}


def defaults_for_user():
    return {"downloads": "~/Downloads", "archive": "~/Documents/Agent File Manager",
           "recovery": "~/Documents/Agent File Manager Recovery", "archive_unmatched": False,
           "originals": [], "min_age": 180, "rules": [], "versions": []}


def publish(path, raw, *, replace=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The temporary file is private (0600) and on the same volume. Linking it
    # atomically refuses a second writer that appeared during the prompts.
    temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temp:
            json.dump(raw, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        if replace:
            os.replace(temp.name, path)
        else:
            os.link(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
