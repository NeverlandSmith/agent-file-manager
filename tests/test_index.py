"""Index checks use fictional paths only. No browser or network required."""

import csv
import io
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from agent_file_manager.index import HEADERS, read_rows, render_csv, render_html


class Links(HTMLParser):
    def __init__(self, data):
        super().__init__()
        self.links = []
        self.items = []
        self.feed(data.decode("utf-8"))

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs)["href"])
        if tag == "li":
            self.items.append(dict(attrs))


class IndexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.archive = Path(folder.name).resolve() / "归档"
        self.recovery = self.archive.parent / "恢复"
        self.csv_path = self.archive.parent / "sample.csv"
        self.row = [
            "01 示例", "03 手绘模型", "数模", "模型 #1.stp", "下载", "01-03 02:00",
            "按项目归类", "", "", "", "22", "a" * 64, "", "250103 桌面摆件",
        ]
        r = self.row
        self.file = self.archive / r[0] / r[1] / r[13] / r[3]
        r[8] = r[9] = str(self.file)

    def test_csv_is_reversible_and_does_not_emit_unquoted_formulas(self):
        rows = []
        for name in ["+1", "@test", "-2", "'=1+2", "  =2+2", "\t=4", "'''", '模型,\n"小号"']:
            row = self.row.copy()
            row[3] = name
            rows.append(row)
        self.assertEqual(read_rows(self.csv_path), [])
        data = render_csv(rows)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        raw = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(raw[0], HEADERS)
        self.assertEqual(len(HEADERS), 14)
        for row in raw[1:-1]:
            self.assertTrue(row[3].startswith("'"))
        self.csv_path.write_bytes(data)
        self.assertEqual(read_rows(self.csv_path), rows)

    def test_rejects_malformed_catalogue(self):
        for data in [b"", b"wrong header", render_csv([]) + b"short\r\n", render_csv([]) + b'"']:
            self.csv_path.write_bytes(data)
            with self.assertRaises(ValueError):
                read_rows(self.csv_path)
        link = self.csv_path.with_suffix(".link")
        link.symlink_to(self.csv_path)
        with self.assertRaises(ValueError):
            read_rows(link)
        with self.assertRaises(ValueError):
            render_csv([self.row[1:]])

    def test_original_and_archive_links_with_hidden_old_names(self):
        self.row[9] = str(self.archive.parent / "交付区" / self.row[3])
        rows = [self.row]
        for kind, name, target in [
            ("副本", "alpha.dat", self.row[9]),
            ("历史版本", "早期版.stp", self.row[8]),
        ]:
            old = self.row.copy()
            old[2], old[3], old[8], old[9] = kind, name, str(self.recovery / name), target
            rows.append(old)
        data = render_html(rows, self.archive, self.recovery)
        self.assertEqual(render_html(list(reversed(rows)), self.archive, self.recovery), data)
        page = Links(data)
        self.assertEqual(len(page.items), 1)
        self.assertIn("alpha.dat", page.items[0]["data-old"])
        self.assertIn("早期版.stp", page.items[0]["data-old"])
        self.assertEqual(page.items[0]["data-download"], "no")
        self.assertIn(Path(self.row[9]).as_uri(), page.links)
        self.assertIn(self.file.parent.as_uri(), page.links)
        self.assertNotIn(self.file.as_uri(), page.links)
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.recovery.exists())

    def test_escapes_text_and_restricts_link_protocols(self):
        self.row[12] = '"><script>bad()</script>'
        rows = [self.row]
        https = "https://example.invalid/item?a=1&b=2"
        for address in ["data:text/html,oops", "JAVASCRIPT:alert(0)", "//example.invalid", https]:
            row = self.row.copy()
            row[2], row[9] = "对话索引", address
            rows.append(row)
        data = render_html(rows, self.archive, self.recovery)
        self.assertNotIn(b"<script>bad()", data)
        page = Links(data)
        self.assertIn(https, page.links)
        self.assertTrue(all(link.startswith(("file:///", "https://")) for link in page.links))
        self.assertIn(self.file.as_uri(), page.links)
        self.assertEqual(sum(r["data-download"] == "yes" for r in page.items), 1)

    def test_empty_archive(self):
        self.assertEqual(Links(render_html([], self.archive, self.recovery)).items, [])


if __name__ == "__main__":
    unittest.main()
