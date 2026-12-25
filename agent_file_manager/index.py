"""Render the local archive catalogue. Only read_rows performs file I/O."""

import csv
import io
from collections import defaultdict
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

HEADERS = [
    "项目", "子类", "类型", "文件名或标题", "来源", "时间（北京时间）", "操作",
    "原路径或来源", "归类位置或恢复位置", "保留原件或打开地址", "字节数",
    "SHA-256", "备注", "四级文件夹",
]
_HIDDEN = {"副本", "历史版本"}


def _validate(row, number):
    if len(row) != len(HEADERS) or any(not isinstance(v, str) or "\0" in v for v in row):
        raise ValueError(f"归类清单第 {number} 条记录无效，应为 {len(HEADERS)} 个文本字段")


def _protect(value):
    # Prevent downloaded names from becoming spreadsheet formulas. Double an
    # initial apostrophe so our own CSV files can always be decoded losslessly.
    return value.startswith(("'", "\t", "\n", "\r")) or value.lstrip().startswith(("=", "+", "-", "@"))


def read_rows(path: Path) -> list[list[str]]:
    """Read an existing 14-column catalogue without the header. Fail closed."""
    if path.is_symlink():
        raise ValueError("清单路径为符号链接，请先核对位置")
    try:
        stream = path.open("r", encoding="utf-8-sig", newline="")
    except FileNotFoundError:
        return []
    rows = []
    try:
        with stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != HEADERS:
                raise ValueError("归类清单表头不匹配")
            for number, row in enumerate(reader, 2):
                _validate(row, number)
                rows.append([v[1:] if v.startswith("'") and _protect(v[1:]) else v for v in row])
    except csv.Error as exc:
        raise ValueError("归类清单 CSV 格式有误") from exc
    return rows


def render_csv(rows: list[list[str]]) -> bytes:
    """Encode a catalogue as UTF-8 with BOM for spreadsheet readers."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(HEADERS)
    for number, row in enumerate(rows, 2):
        _validate(row, number)
        writer.writerow(["'" + v if _protect(v) else v for v in row])
    return stream.getvalue().encode("utf-8-sig")


def _local(value):
    path = Path(value)
    return path.is_absolute() and not value.startswith("//") and ".." not in path.parts


def _url(value):
    if _local(value):
        return Path(value).as_uri()
    if "\\" in value or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and parts.username is None:
            return value
    except ValueError:
        pass
    return ""


def _item(row, archive, aliases):
    _, category, kind, title, source, date, _, origin, location, target, _, _, note, topic = row
    url = _url(target)
    name = escape(title)
    place = "local" if _local(target) else "online"
    in_archive = _local(location) and archive in Path(location).parents
    physical = "yes" if in_archive and location == target else "no"
    folder = ""
    if in_archive:
        uri = escape(Path(location).parent.as_uri())
        folder = (f'<a class="folder" href="{uri}" title="{escape(topic)}" '
                  f'aria-label="打开 {name} 所在目录">目录 ↗</a>')
    if url:
        label = (f'<a class="title" href="{escape(url)}" target="_blank" '
                 f'rel="noopener noreferrer">{name}</a>')
    else:
        label = f'<span class="title">{name}</span> <small>地址待核对</small>'
    old_names = aliases.get(target, set()) | aliases.get(location, set())
    if _local(origin) and Path(origin).name != title:
        old_names.add(Path(origin).name)
    old = escape(" · ".join(sorted(old_names)))
    detail = escape(" · ".join(v for v in [source, " › ".join(filter(None, [category, topic]))] if v))
    memo = f'<div class="note">{escape(note)}</div>' if note else ""
    return (f'<li data-kind="{escape(kind)}" data-place="{place}" data-download="{physical}" '
            f'data-old="{old}"><span class="badge">{escape(kind)}</span>'
            f'<div class="detail">{label}<div class="desc">{detail}</div>{memo}</div>'
            f'<time>{escape(date)}</time>{folder}</li>')


def render_html(rows: list[list[str]], archive: Path, recovery: Path) -> bytes:
    """Generate a deterministic offline index. No directory traversal required."""
    archive = archive.absolute()
    aliases = defaultdict(set)
    groups = defaultdict(list)
    kinds, digests = set(), set()
    models = remote = hidden = total = 0
    for number, row in enumerate(rows, 2):
        _validate(row, number)
        if row[2] in _HIDDEN:
            hidden += 1
            if row[9]:
                aliases[row[9]].add(row[3])
            continue
        groups[row[0]].append(row)
        kinds.add(row[2])
        if row[11]:
            digests.add(row[11])
        models += Path(row[8]).suffix.lower() in {".step", ".stp", ".dxf"}
        remote += row[2] == "对话索引"
        total += 1

    options, sections = [], []
    for key, project in enumerate(sorted(groups), 1):
        items = sorted(groups[project], key=lambda r: (r[1], r[13], r[3]))
        options.append(f'<option value="{key}">{escape(project)}</option>')
        sections.append(
            f'<section data-p="{key}"><h2><span>{escape(project)}</span>'
            f'<small>{len(items)} 项</small></h2><ul>'
            + "".join(_item(row, archive, aliases) for row in items)
            + "</ul></section>"
        )
    types = "".join(f'<option value="{escape(k)}">{escape(k)}</option>' for k in sorted(kinds))
    csv_uri = escape((archive / "00 归类与去重清单.csv").as_uri())
    recovery_uri = escape(recovery.absolute().as_uri())
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>工作项目索引</title><style>{_STYLE}</style></head>
<body><main><header><div><h1>工作项目索引</h1>
<p>点击名称打开原件，点击目录查看同批资料。</p></div>
<div class="links"><a href="{csv_uri}">归类与去重清单 ↗</a><a href="{recovery_uri}">恢复目录 ↗</a></div></header>
<div class="counts"><div><strong>{len(groups)}</strong>项目</div><div><strong>{len(digests)}</strong>已核对文件</div>
<div><strong>{models}</strong>STEP 与 DXF</div><div><strong>{remote}</strong>对话索引</div><div><strong>{hidden}</strong>副本与旧版</div></div>
<nav hidden aria-label="筛选">
<input id="q" aria-label="搜索" type="search" placeholder="搜索日期、项目、文件名或旧名称" autocomplete="off">
<select id="project" aria-label="项目"><option value="">全部项目</option>{''.join(options)}</select>
<select id="kind" aria-label="类型"><option value="">全部类型</option>{types}</select>
<select id="place" aria-label="位置"><option value="">全部位置</option><option value="local">本机文件与目录</option><option value="online">线上入口</option><option value="download">文稿归档实体</option></select>
<button id="clear">重置</button></nav>
<div class="status"><output aria-live="polite">共 {total} 项</output><span>输入旧名称可查找保留的文件。</span></div>
<p id="empty"{' hidden' if total else ''}>没有匹配的条目。</p>
{''.join(sections)}</main><script>{_SCRIPT}</script></body></html>
"""
    return page.encode("utf-8")


_SCRIPT = """
const find = s => document.querySelector(s);
const q = find('#q'), project = find('#project'), kind = find('#kind'), place = find('#place');
const normalize = s => s.normalize('NFKC').toLowerCase();
const sections = Array.from(document.querySelectorAll('section'), section => {
  const title = section.querySelector('h2 span').textContent;
  const items = Array.from(section.querySelectorAll('li'), el => ({
    el, text: normalize([title, el.textContent, el.dataset.old].join(' '))
  }));
  return {section, items, count: section.querySelector('small')};
});
function filter() {
  const words = normalize(q.value).trim().split(/\\s+/).filter(Boolean);
  let shown = 0, groups = 0;
  for (const {section, items, count} of sections) {
    const active = !project.value || project.value === section.dataset.p;
    let hits = 0;
    for (const {el, text} of items) {
      const matches = active && (!kind.value || kind.value === el.dataset.kind)
        && (!place.value || place.value === el.dataset.place ||
            (place.value === 'download' && el.dataset.download === 'yes'))
        && words.every(word => text.includes(word));
      el.hidden = !matches;
      if (matches) hits++;
    }
    section.hidden = !hits;
    count.textContent = hits + ' 项';
    if (hits) groups++;
    shown += hits;
  }
  find('output').textContent = groups + ' 个项目 · ' + shown + ' 项';
  find('#empty').hidden = shown > 0;
}
q.addEventListener('input', filter);
for (const el of [project, kind, place]) el.addEventListener('change', filter);
find('#clear').addEventListener('click', () => {
  for (const el of [q, project, kind, place]) el.value = '';
  filter();
  q.focus();
});
find('nav').hidden = false;
if (location.hash === '#models') kind.value = '数模';
if (location.hash === '#remote') kind.value = '对话索引';
filter();
"""

_STYLE = """
:root{--ink:#17333c;--muted:#536972;--accent:#056b60;--line:#dbe4e4;--tint:#e1f3ec}
*{box-sizing:border-box}
body{margin:0;background:#f6f8f8;color:var(--ink);font:14px/1.52 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1120px,94%);margin:auto;padding:36px 0 60px}
a{color:var(--accent);text-decoration:none;text-underline-offset:3px}
a:hover{text-decoration:underline}
:focus-visible{outline:3px solid #269886;outline-offset:3px}
header,.links,.status,h2{display:flex;align-items:center;justify-content:space-between;gap:12px}
header,.links,.status{flex-wrap:wrap}
h1{font-size:clamp(25px,3vw,33px);margin:0 0 3px;letter-spacing:.02em;font-weight:680}
p,.status,.desc,.note,time,small{margin:0;color:var(--muted);font-size:13px}
.links a{padding:8px 13px;border:1px solid #bcd4d0;border-radius:8px;font-weight:550;background:white}
.links a:first-child{background:var(--accent);color:white;border-color:var(--accent)}
.counts{display:grid;grid-template-columns:repeat(5,1fr);border-block:1px solid #c6d9d7;margin-top:24px;padding:17px 0;color:var(--muted);font-size:13px}
.counts div{padding-left:clamp(10px,2vw,30px);border-left:1px solid var(--line)}
.counts div:first-child{border:none;padding:0}
strong{font-size:26px;color:var(--ink);margin-right:10px;line-height:1.3}
nav{position:sticky;top:0;z-index:1;background:#f6f8f8;padding:16px 0 11px;display:grid;grid-template-columns:minmax(150px,1.6fr) minmax(130px,1.1fr) minmax(115px,.72fr) minmax(112px,.65fr) auto;gap:9px}
input,select,button{font:inherit;border:1px solid #cad8d9;border-radius:7px;color:var(--ink);padding:8px;background:white;min-width:0;max-width:100%;height:40px}
button,select{cursor:pointer}
button{padding-inline:13px;color:var(--accent);background:transparent}
button:hover,.folder:hover{background:var(--tint)}
output{font-weight:600;color:var(--accent)}
section{margin:25px 0 0}
h2{font-size:18px;line-height:1.4;margin:0 0 10px;border-left:4px solid var(--accent);padding:0 4px 0 10px;overflow-wrap:anywhere}
small{flex:none;font-weight:500}
ul{padding:0;margin:0;border:1px solid var(--line);border-radius:12px;background:white;overflow:hidden}
li{display:grid;grid-template-columns:72px minmax(0,1fr) 110px 68px;gap:14px;align-items:start;border-bottom:1px solid #e7edee;padding:14px 17px;overflow-wrap:anywhere}
li:last-child{border:none}li:hover{background:#f8fcfb}
.badge{color:#435962;background:#edf2f3;font-size:12px;text-align:center;line-height:24px;border-radius:5px;font-weight:550}
[data-kind="成果"] .badge,[data-kind="数模"] .badge{background:var(--tint);color:#086457}
[data-place="online"] .badge{background:#e8eeff;color:#344d96}
[data-kind="对话索引"] .badge{background:#fbefdc;color:#89511c}
.title{font-size:15px;line-height:1.5;font-weight:570;color:#173844}
.title:hover{color:var(--accent)}
.desc,.note{margin-top:3px}
time{padding-top:2px}
.folder{text-align:center;border-radius:6px;padding:3px;font-size:13px}
#empty{text-align:center;padding:40px 5px;font-size:16px}
[hidden]{display:none!important}
@media(max-width:860px){
main{padding-top:22px}
strong{display:block;margin:0}
nav{grid-template-columns:1fr 1fr auto;position:static}
input{grid-column:span 3}#project{grid-column:span 2}
li{grid-template-columns:66px minmax(0,1fr) auto;gap:6px 12px;padding:13px}
time{grid-column:2;grid-row:2}
.folder{grid-column:3;grid-row:1}
}
@media(max-width:570px){
main{width:92%}.counts{font-size:11px}.counts div{padding-left:5px}strong{font-size:22px}
#project{grid-column:1/-1}
li{grid-template-columns:auto minmax(0,1fr) auto;gap:8px 10px}
.badge{padding:0 8px}time{grid-column:2;grid-row:1}
.detail{grid-column:1/-1;grid-row:2}
.links a{font-size:13px;padding:7px 10px}
}
@media print{nav,.links,.folder{display:none}li{break-inside:avoid}body{background:white}main{width:100%}}
"""
