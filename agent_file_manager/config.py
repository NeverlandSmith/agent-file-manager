"""Resolve local policy before touching any user files."""
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path


DEFAULT_LAYOUT = "{project}/{category}/{date} {topic}"
DATES = ("%y%m%d", "%Y%m%d", "%Y-%m-%d", "%Y.%m.%d", "%y-%m-%d")
FIELDS = ("project", "category", "date", "topic")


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
    layout: str = DEFAULT_LAYOUT
    date_format: str = DATES[0]
    retention_days: int = 30

    def folders(self, project, category, topic, dt):
        return folders(self.layout, project, category, topic, dt.strftime(self.date_format))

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


def folders(layout, project, category, topic, date):
    """Substitute known fields once. Each result must be a single safe component."""
    values = dict(project=project, category=category, topic=topic, date=date)
    return tuple(component(re.sub(r"\{([a-z]+)\}", lambda m: values[m[1]], piece))
                 for piece in layout.split("/"))


def naming(raw):
    layout = raw.get("layout", DEFAULT_LAYOUT)
    date_format = raw.get("date_format", DATES[0])
    days = raw.get("retention_days", 30)
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError("retention_days 须为 0 到 3650 的整数")
    if date_format not in DATES:
        raise ValueError("不支持的日期格式")
    if not isinstance(layout, str) or not 2 <= len(layout.split("/")) <= 5:
        raise ValueError("目录模板需要 2 到 5 层，以 / 分隔")
    tokens = re.findall(r"\{([a-z]+)\}", layout)
    rest = re.sub(r"\{[a-z]+\}", "", layout)
    if (not layout.startswith("{project}/") or set(tokens) - set(FIELDS)
            or len(tokens) != len(set(tokens)) or not {"date", "topic"}.issubset(tokens)
            or "{" in rest or "}" in rest):
        raise ValueError("模板须以 {project}/ 开头，包含 {date}、{topic}，可选 {category}，各字段仅一次")
    folders(layout, "01 示例", "01 设计", "样机", "2026-01-01")
    return layout, date_format, days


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
    if not isinstance(raw, dict) or set(raw) - {"archive_unmatched", "layout", "date_format", "retention_days"} != expected:
        raise ValueError("配置字段不完整或未知，请与示例配置核对")
    layout, date_format, days = naming(raw)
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
    for target in (a, r):
        parent = next(p for p in (target, *target.parents) if p.exists())
        if not parent.is_dir() or parent.stat().st_dev != d.stat().st_dev:
            raise ValueError("来源、归档和恢复目录必须位于同一卷的可用目录中")
    for item in raw["rules"]:
        if not isinstance(item, dict) or set(item) != {"pattern", "project", "category", "topic"}:
            raise ValueError("分类规则字段错误")
        for k, v in item.items():
            component(v, k in ("project", "category"))
        folders(layout, item["project"], item["category"], item["topic"],
                date(2000, 1, 1).strftime(date_format))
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
                  archive_unmatched, layout, date_format, days)
