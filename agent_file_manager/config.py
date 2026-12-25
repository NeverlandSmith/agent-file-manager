"""Resolve local policy before touching any user files."""
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    downloads: Path
    archive: Path
    recovery: Path
    originals: list
    min_age: int
    rules: list
    versions: list
    archive_unmatched: bool = False

    @property
    def csv(self):
        return self.archive / "00 归类与去重清单.csv"

    @property
    def html(self):
        return self.archive / "00 打开项目索引.html"


def component(value, numbered=False):
    if (not isinstance(value, str) or value in ("", ".", "..")
            or value != value.strip() or value.startswith(".")
            or re.search(r"[/\\:\x00-\x1f]", value)
            or len(value.encode()) > 230
            or (numbered and not re.fullmatch(r"[0-9]{2} \S.*", value))):
        raise ValueError(f"无效的目录名称或规则值 {value!r}")
    return value


def root(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("路径不能为空")
    p = Path(value).expanduser()
    if not p.is_absolute() or p == Path("/") or p.resolve() != p:
        raise ValueError(f"请使用无符号链接的绝对目录 {p}")
    if p.exists() and not p.is_dir():
        raise ValueError(f"需要目录 {p}")
    return p


def load(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    return validate(raw, path)


def _directory_key(path):
    # resolve() alone preserves spelling on case-insensitive APFS volumes.
    return Path(unicodedata.normalize("NFC", str(path)).casefold())


def validate(raw, path):
    """Use the same checks for an existing policy and before creating one."""
    expected = {"downloads", "archive", "recovery", "originals", "min_age", "rules", "versions"}
    if not isinstance(raw, dict) or set(raw) - {"archive_unmatched"} != expected:
        raise ValueError("配置字段不完整或未知，请与示例配置核对")
    archive_unmatched = raw.get("archive_unmatched", False)
    if type(archive_unmatched) is not bool:
        raise ValueError("archive_unmatched 应为 true 或 false")
    if any(not isinstance(raw[k], list) for k in ("originals", "rules", "versions")):
        raise ValueError("原件目录、分类规则和版本记录应为数组")
    if type(raw["min_age"]) is not int or raw["min_age"] < 0:
        raise ValueError("min_age 应为非负整数")
    d, a, r = [root(raw[k]) for k in ("downloads", "archive", "recovery")]
    originals = [root(p) for p in raw["originals"]]
    roots = [_directory_key(p) for p in (d, a, r, *originals)]
    config = _directory_key(path.resolve())
    home = _directory_key(Path.home())
    for i, p in enumerate(roots):
        if p == config or p in config.parents or config in p.parents:
            raise ValueError("配置文件应放在下载、归档、恢复和原件目录之外")
        if any(p == q or p in q.parents or q in p.parents for q in roots[:i]):
            raise ValueError("下载、归档、恢复和各原件目录必须互相独立")
        if p in (home, home / "documents"):
            raise ValueError("请指定专用目录，不能使用整个用户目录或文稿")
    for p in [d, *originals]:
        if not p.is_dir():
            raise ValueError(f"缺少输入目录 {p}")
    for item in raw["rules"]:
        if not isinstance(item, dict) or set(item) != {"pattern", "project", "category", "topic"}:
            raise ValueError("分类规则字段错误")
        for k, v in item.items():
            component(v, k in ("project", "category"))
    seen = set()
    for item in raw["versions"]:
        if not isinstance(item, dict) or set(item) != {"project", "category", "older", "final", "reason"}:
            raise ValueError("版本字段错误")
        for key in ("project", "category"):
            component(item[key], True)
        for key in ("older", "final"):
            if not isinstance(item[key], str) or not re.fullmatch("[0-9a-f]{64}", item[key]):
                raise ValueError("版本证据要求完整的 SHA-256")
        if not isinstance(item["reason"], str) or not item["reason"].strip() or item["older"] in seen:
            raise ValueError("缺少版本依据或出现重复判定")
        seen.add(item["older"])
    if seen.intersection(v["final"] for v in raw["versions"]):
        raise ValueError("版本冲突，请将每个旧版直接指向最终版")
    return Config(d, a, r, originals, raw["min_age"], raw["rules"], raw["versions"],
                  archive_unmatched)
