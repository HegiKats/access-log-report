import csv
import gzip
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import access_log_report as alr  # noqa: E402

JST = timezone(timedelta(hours=9))
COMBINED = ('192.0.2.1 - - [01/Dec/2026:10:15:30 +0900] "GET /search?q=a HTTP/1.1" 200 1234 '
            '"https://www.example.com/" "Mozilla/5.0 (X11; Linux x86_64)"')
COMMON = '198.51.100.7 - alice [01/Dec/2026:11:00:00 +0900] "POST /login HTTP/1.1" 302 -'


def make_line(ip="192.0.2.1", time="01/Dec/2026:10:00:00 +0900", req="GET / HTTP/1.1", status=200, size=100):
    return f'{ip} - - [{time}] "{req}" {status} {size} "-" "test-agent"'


class TestParseLine:
    def test_combined(self):
        e = alr.parse_line(COMBINED)
        assert e is not None
        assert e.ip == "192.0.2.1"
        assert e.time == datetime(2026, 12, 1, 10, 15, 30, tzinfo=JST)
        assert (e.method, e.path, e.protocol) == ("GET", "/search", "HTTP/1.1")
        assert (e.status, e.size) == (200, 1234)
        assert e.agent == "Mozilla/5.0 (X11; Linux x86_64)"

    def test_common_format_and_dash_size(self):
        e = alr.parse_line(COMMON)
        assert e is not None
        assert (e.method, e.status, e.size) == ("POST", 302, 0)
        assert e.agent == "-"

    def test_trailing_fields_are_ignored(self):
        # nginx で $request_time などを末尾に足しているログ
        e = alr.parse_line(COMBINED + " 0.123 upstream=10.0.0.1:8080")
        assert e is not None and e.status == 200

    def test_escaped_quote_in_user_agent(self):
        line = make_line().replace('"test-agent"', '"bad \\"agent\\""')
        e = alr.parse_line(line)
        assert e is not None and e.agent == 'bad \\"agent\\"'

    def test_malformed_request(self):
        e = alr.parse_line(make_line(req="-", status=400))
        assert e is not None and e.method == "-" and e.status == 400

    def test_ipv6(self):
        e = alr.parse_line(make_line(ip="2001:db8::1"))
        assert e is not None and e.ip == "2001:db8::1"

    @pytest.mark.parametrize("line", ["", "garbage", make_line(time="32/Foo/2026:99:00:00 +0900")])
    def test_invalid(self, line):
        assert alr.parse_line(line) is None


@pytest.mark.parametrize("target,expected", [
    ("/a?b=1", "/a"), ("/", "/"), ("/x/y#frag", "/x/y"), ("*", "*"), ("http://evil.example/", "http://evil.example/"),
])
def test_normalize_path(target, expected):
    assert alr.normalize_path(target) == expected


@pytest.mark.parametrize("path,expected", [
    ("/static/app.JS", True), ("/img/a.png", True), ("/api/items", False), ("/", False), ("/file.php", False),
])
def test_is_static(path, expected):
    assert alr.is_static(path) is expected


class TestBuildReport:
    def lines(self):
        return [
            make_line(time="01/Dec/2026:09:59:00 +0900", req="GET /a?x=1 HTTP/1.1"),
            make_line(time="01/Dec/2026:10:01:00 +0900", req="GET /a?x=2 HTTP/1.1", size=300),
            make_line(ip="192.0.2.2", time="01/Dec/2026:10:30:00 +0900", req="GET /missing HTTP/1.1",
                      status=404, size=10),
            make_line(ip="192.0.2.3", time="01/Dec/2026:11:00:00 +0900", req="GET /api HTTP/1.1", status=500),
            make_line(time="01/Dec/2026:11:05:00 +0900", req="GET /style.css HTTP/1.1"),
            "broken line",
            "",
        ]

    def test_counts(self):
        r = alr.build_report(self.lines())
        assert r.total == 5
        assert r.skipped_lines == 1
        assert r.unique_ips == 3
        assert r.total_bytes == 100 + 300 + 10 + 100 + 100
        assert r.by_status == {200: 3, 404: 1, 500: 1}
        assert r.by_status_class == {"2xx": 3, "4xx": 1, "5xx": 1}
        assert r.by_path["/a"] == 2  # クエリ違いは同じ URL
        assert r.by_hour == {"2026-12-01 09:00": 1, "2026-12-01 10:00": 2, "2026-12-01 11:00": 2}
        assert r.not_found_paths == {"/missing": 1}
        assert r.server_error_paths == {"/api": 1}
        assert r.error_rate == pytest.approx(20.0)
        assert r.first_time.hour == 9 and r.last_time.minute == 5

    def test_since_until(self):
        r = alr.build_report(self.lines(), since=datetime(2026, 12, 1, 10, 0, tzinfo=JST),
                             until=datetime(2026, 12, 1, 11, 0, tzinfo=JST))
        assert r.total == 2
        assert r.filtered_out == 3

    def test_since_with_other_timezone(self):
        # 10:00 JST = 01:00 UTC
        r = alr.build_report(self.lines(), since=datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc))
        assert r.total == 4

    def test_exclude_static(self):
        r = alr.build_report(self.lines(), exclude_static=True)
        assert r.total == 4 and r.filtered_out == 1

    def test_top_limits_rankings(self):
        lines = [make_line(req=f"GET /p{i} HTTP/1.1") for i in range(30)]
        r = alr.build_report(lines, top=3)
        path_table = next(t for t in r.tables() if t[0] == "path")
        assert len(path_table[3]) == 3

    def test_empty(self):
        r = alr.build_report([])
        assert r.total == 0 and r.error_rate == 0.0
        assert "該当なし" in alr.render_markdown(r, ["x"])


@pytest.mark.parametrize("n,expected", [(0, "0 B"), (1023, "1,023 B"), (1024, "1.0 KB"), (5 * 1024**3, "5.0 GB")])
def test_human_bytes(n, expected):
    assert alr.human_bytes(n) == expected


def test_markdown_escapes_pipe():
    r = alr.build_report([make_line().replace('"test-agent"', '"a|b"')])
    assert "a\\|b" in alr.render_markdown(r, ["x"])


class TestCli:
    def write_log(self, tmp_path, name="access.log"):
        lines = [make_line(), make_line(req="GET /x HTTP/1.1", status=404)]
        p = tmp_path / name
        if name.endswith(".gz"):
            with gzip.open(p, "wt") as f:
                f.write("\n".join(lines) + "\n")
        else:
            p.write_text("\n".join(lines) + "\n")
        return p

    def test_markdown_stdout(self, tmp_path, capsys):
        log = self.write_log(tmp_path)
        assert alr.main([str(log)]) == 0
        out = capsys.readouterr().out
        assert "# アクセスログ集計レポート" in out
        assert "| 404 | 1 | 50.0% |" in out

    def test_gzip_and_multiple_files(self, tmp_path, capsys):
        a = self.write_log(tmp_path, "a.log")
        b = self.write_log(tmp_path, "b.log.gz")
        assert alr.main([str(a), str(b), "-f", "json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["summary"]["total"] == 4

    def test_csv_output(self, tmp_path, capsys):
        log = self.write_log(tmp_path)
        out_dir = tmp_path / "report"
        assert alr.main([str(log), "-f", "csv", "--output-dir", str(out_dir)]) == 0
        assert (out_dir / "summary.csv").exists()
        with (out_dir / "status.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        assert rows[0] == ["status", "count", "ratio"]
        assert ["404", "1", "50.0%"] in rows

    def test_output_file(self, tmp_path):
        log = self.write_log(tmp_path)
        out = tmp_path / "r.md"
        assert alr.main([str(log), "-o", str(out)]) == 0
        assert "## 概要" in out.read_text(encoding="utf-8")

    def test_missing_file(self, tmp_path, capsys):
        assert alr.main([str(tmp_path / "nope.log")]) == 2
        assert "見つかりません" in capsys.readouterr().err

    def test_bad_top(self, tmp_path):
        assert alr.main([str(self.write_log(tmp_path)), "--top", "0"]) == 2

    def test_bad_since(self, tmp_path):
        with pytest.raises(SystemExit):
            alr.main([str(self.write_log(tmp_path)), "--since", "yesterday"])


def test_sample_log_matches_generator():
    """samples/access.log が生成スクリプトの出力と一致すること (サンプルの取り違え防止)."""
    import subprocess
    out = subprocess.run([sys.executable, str(ROOT / "samples" / "generate_sample.py")],
                         capture_output=True, text=True, check=True).stdout
    assert out == (ROOT / "samples" / "access.log").read_text()
