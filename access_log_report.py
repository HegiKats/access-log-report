#!/usr/bin/env python3
"""Apache / Nginx のアクセスログを集計してレポートを出すスクリプト.

標準ライブラリだけで動きます (Python 3.9 以上)。

使い方の例:
    python3 access_log_report.py /var/log/nginx/access.log
    python3 access_log_report.py access.log access.log.1 access.log.2.gz --top 20
    python3 access_log_report.py access.log --format csv --output-dir report/
    python3 access_log_report.py access.log --since 2026-12-01T00:00 --exclude-static
    zcat access.log.*.gz | python3 access_log_report.py -

Copyright (c) 2026 HegiKats. All rights reserved.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

__version__ = "1.0.0"

# combined 形式 (Apache / Nginx の既定) と common 形式の両方に対応する。
# 末尾に追加フィールド (応答時間など) が付いていても読めるようにしている。
LOG_PATTERN = re.compile(
    r'^(?P<ip>\S+) \S+ (?P<user>\S+) \[(?P<time>[^\]]+)\] '
    r'"(?P<request>(?:[^"\\]|\\.)*)" (?P<status>\d{3}) (?P<size>\d+|-)'
    r'(?: "(?P<referer>(?:[^"\\]|\\.)*)" "(?P<agent>(?:[^"\\]|\\.)*)")?'
)
TIME_FORMAT = "%d/%b/%Y:%H:%M:%S %z"

STATIC_EXTENSIONS = frozenset(
    ".css .js .mjs .map .png .jpg .jpeg .gif .svg .ico .webp .avif "
    ".woff .woff2 .ttf .eot .otf .mp4 .webm .txt .xml".split()
)


@dataclass(frozen=True)
class LogEntry:
    """アクセスログ 1 行分."""

    ip: str
    time: datetime
    method: str
    path: str
    protocol: str
    status: int
    size: int
    referer: str
    agent: str


def parse_line(line: str) -> LogEntry | None:
    """1 行を解析する。形式が合わない行は None を返す."""
    m = LOG_PATTERN.match(line)
    if not m:
        return None
    try:
        time = datetime.strptime(m.group("time"), TIME_FORMAT)
    except ValueError:
        return None
    request = m.group("request")
    parts = request.split(" ")
    if len(parts) == 3:
        method, target, protocol = parts
    elif len(parts) == 2:  # HTTP/0.9 形式など
        method, target, protocol = parts[0], parts[1], ""
    else:  # "-" や不正なリクエスト
        method, target, protocol = "-", request or "-", ""
    size = m.group("size")
    return LogEntry(
        ip=m.group("ip"),
        time=time,
        method=method,
        path=normalize_path(target),
        protocol=protocol,
        status=int(m.group("status")),
        size=0 if size == "-" else int(size),
        referer=m.group("referer") or "-",
        agent=m.group("agent") or "-",
    )


def normalize_path(target: str) -> str:
    """クエリ文字列を除いたパスにする (/search?q=a と /search?q=b を同じ URL として数える)."""
    if not target.startswith("/"):
        return target
    return urlsplit(target).path or "/"


def is_static(path: str) -> bool:
    """画像・CSS・JS などの静的ファイルへのリクエストかどうか."""
    suffix = Path(path).suffix.lower()
    return suffix in STATIC_EXTENSIONS


def open_log(path: str) -> TextIO:
    """ログファイルを開く。.gz は自動で展開し、"-" は標準入力を読む."""
    if path == "-":
        return io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def read_lines(paths: Iterable[str]) -> Iterator[str]:
    for path in paths:
        with open_log(path) as f:
            yield from f


def parse_datetime_arg(value: str) -> datetime:
    """--since / --until の値を読む。タイムゾーン省略時はローカル時刻とみなす."""
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            f"日時の形式が不正です: {value} (例: 2026-12-01T09:00 / 2026-12-01T09:00+09:00)"
        ) from e
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


@dataclass
class Report:
    """集計結果."""

    top: int = 10
    total: int = 0
    skipped_lines: int = 0
    filtered_out: int = 0
    total_bytes: int = 0
    first_time: datetime | None = None
    last_time: datetime | None = None
    by_status: Counter = field(default_factory=Counter)
    by_status_class: Counter = field(default_factory=Counter)
    by_path: Counter = field(default_factory=Counter)
    by_hour: Counter = field(default_factory=Counter)
    by_ip: Counter = field(default_factory=Counter)
    by_method: Counter = field(default_factory=Counter)
    by_agent: Counter = field(default_factory=Counter)
    not_found_paths: Counter = field(default_factory=Counter)
    server_error_paths: Counter = field(default_factory=Counter)
    bytes_by_path: Counter = field(default_factory=Counter)

    def add(self, e: LogEntry) -> None:
        self.total += 1
        self.total_bytes += e.size
        if self.first_time is None or e.time < self.first_time:
            self.first_time = e.time
        if self.last_time is None or e.time > self.last_time:
            self.last_time = e.time
        self.by_status[e.status] += 1
        self.by_status_class[f"{e.status // 100}xx"] += 1
        self.by_path[e.path] += 1
        # ログに記録された時刻 (サーバーのタイムゾーン) のまま 1 時間単位で数える
        self.by_hour[e.time.strftime("%Y-%m-%d %H:00")] += 1
        self.by_ip[e.ip] += 1
        self.by_method[e.method] += 1
        self.by_agent[e.agent] += 1
        self.bytes_by_path[e.path] += e.size
        if e.status == 404:
            self.not_found_paths[e.path] += 1
        if e.status >= 500:
            self.server_error_paths[e.path] += 1

    @property
    def unique_ips(self) -> int:
        return len(self.by_ip)

    @property
    def error_rate(self) -> float:
        """5xx の割合 (%)."""
        if self.total == 0:
            return 0.0
        return self.by_status_class.get("5xx", 0) * 100.0 / self.total

    def summary_rows(self) -> list[tuple[str, str]]:
        fmt = "%Y-%m-%d %H:%M:%S %z"
        return [
            ("集計したリクエスト数", f"{self.total:,}"),
            ("期間 (最初)", self.first_time.strftime(fmt) if self.first_time else "-"),
            ("期間 (最後)", self.last_time.strftime(fmt) if self.last_time else "-"),
            ("ユニーク IP 数", f"{self.unique_ips:,}"),
            ("転送量", human_bytes(self.total_bytes)),
            ("5xx の割合", f"{self.error_rate:.2f}%"),
            ("4xx の件数", f"{self.by_status_class.get('4xx', 0):,}"),
            ("解析できなかった行", f"{self.skipped_lines:,}"),
            ("条件で除外した行", f"{self.filtered_out:,}"),
        ]

    def tables(self) -> list[tuple[str, str, list[str], list[list]]]:
        """(ファイル名, 見出し, 列名, 行) の一覧。CSV と Markdown の両方で使う."""

        def ratio(n: int) -> str:
            return f"{n * 100.0 / self.total:.1f}%" if self.total else "0.0%"

        def top_rows(counter: Counter) -> list[list]:
            return [[k, v, ratio(v)] for k, v in counter.most_common(self.top)]

        return [
            ("status", "ステータスコード別", ["status", "count", "ratio"],
             [[k, v, ratio(v)] for k, v in sorted(self.by_status.items())]),
            ("method", "メソッド別", ["method", "count", "ratio"], top_rows(self.by_method)),
            ("hourly", "時間帯別 (1 時間ごと)", ["hour", "count"],
             [[k, v] for k, v in sorted(self.by_hour.items())]),
            ("path", f"URL 別 上位 {self.top}", ["path", "count", "ratio"], top_rows(self.by_path)),
            ("bytes_by_path", f"転送量の多い URL 上位 {self.top}", ["path", "bytes", "human"],
             [[k, v, human_bytes(v)] for k, v in self.bytes_by_path.most_common(self.top)]),
            ("not_found", f"404 の多い URL 上位 {self.top}", ["path", "count"],
             [[k, v] for k, v in self.not_found_paths.most_common(self.top)]),
            ("server_error", f"5xx の多い URL 上位 {self.top}", ["path", "count"],
             [[k, v] for k, v in self.server_error_paths.most_common(self.top)]),
            ("ip", f"アクセスの多い IP 上位 {self.top}", ["ip", "count", "ratio"], top_rows(self.by_ip)),
            ("user_agent", f"User-Agent 上位 {self.top}", ["user_agent", "count", "ratio"],
             top_rows(self.by_agent)),
        ]


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n} B"  # pragma: no cover


def build_report(
    lines: Iterable[str],
    *,
    top: int = 10,
    since: datetime | None = None,
    until: datetime | None = None,
    exclude_static: bool = False,
) -> Report:
    report = Report(top=top)
    for line in lines:
        line = line.rstrip("\r\n")
        if not line.strip():
            continue
        entry = parse_line(line)
        if entry is None:
            report.skipped_lines += 1
            continue
        if (since and entry.time < since) or (until and entry.time >= until) or (
            exclude_static and is_static(entry.path)
        ):
            report.filtered_out += 1
            continue
        report.add(entry)
    return report


# ---------------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------------
def md_escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Report, sources: list[str]) -> str:
    out = ["# アクセスログ集計レポート", ""]
    out.append("対象: " + ", ".join(f"`{s}`" for s in sources))
    out.append("")
    out += ["## 概要", "", "| 項目 | 値 |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in report.summary_rows()]
    for _, title, header, rows in report.tables():
        out += ["", f"## {title}", ""]
        if not rows:
            out.append("該当なし")
            continue
        out.append("| " + " | ".join(header) + " |")
        out.append("|" + "|".join("---:" if h in ("count", "bytes", "ratio") else "---" for h in header) + "|")
        for row in rows:
            out.append("| " + " | ".join(md_escape(c) for c in row) + " |")
    out.append("")
    return "\n".join(out)


def write_csv(report: Report, output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    summary = output_dir / "summary.csv"
    with summary.open("w", newline="", encoding="utf-8-sig") as f:  # Excel で文字化けしないよう BOM 付き
        w = csv.writer(f)
        w.writerow(["item", "value"])
        w.writerows(report.summary_rows())
    written.append(summary)
    for name, _, header, rows in report.tables():
        path = output_dir / f"{name}.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        written.append(path)
    return written


def render_json(report: Report) -> str:
    data = {
        "summary": {
            "total": report.total,
            "unique_ips": report.unique_ips,
            "total_bytes": report.total_bytes,
            "error_rate_percent": round(report.error_rate, 4),
            "first_time": report.first_time.isoformat() if report.first_time else None,
            "last_time": report.last_time.isoformat() if report.last_time else None,
            "skipped_lines": report.skipped_lines,
            "filtered_out": report.filtered_out,
        },
        "tables": {
            name: [dict(zip(header, row)) for row in rows]
            for name, _, header, rows in report.tables()
        },
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Apache / Nginx のアクセスログ (combined / common 形式) を集計します。",
    )
    p.add_argument("logs", nargs="+", help="ログファイル (.gz 可)。- で標準入力")
    p.add_argument("-f", "--format", choices=["markdown", "csv", "json"], default="markdown",
                   help="出力形式 (既定: markdown)")
    p.add_argument("-o", "--output", help="markdown / json の出力先ファイル (省略時は標準出力)")
    p.add_argument("--output-dir", default="report", help="csv の出力先ディレクトリ (既定: report)")
    p.add_argument("-n", "--top", type=int, default=10, help="ランキングの件数 (既定: 10)")
    p.add_argument("--since", type=parse_datetime_arg, help="この日時以降だけ集計 (例: 2026-12-01T00:00)")
    p.add_argument("--until", type=parse_datetime_arg, help="この日時より前だけ集計")
    p.add_argument("--exclude-static", action="store_true",
                   help="画像・CSS・JS などの静的ファイルを除外する")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.top < 1:
        print("--top は 1 以上を指定してください", file=sys.stderr)
        return 2
    for path in args.logs:
        if path != "-" and not Path(path).is_file():
            print(f"ファイルが見つかりません: {path}", file=sys.stderr)
            return 2

    report = build_report(
        read_lines(args.logs),
        top=args.top,
        since=args.since,
        until=args.until,
        exclude_static=args.exclude_static,
    )
    if report.total == 0:
        print("集計対象の行がありませんでした (形式や --since/--until を確認してください)", file=sys.stderr)

    if args.format == "csv":
        for path in write_csv(report, Path(args.output_dir)):
            print(path)
        return 0

    text = render_markdown(report, args.logs) if args.format == "markdown" else render_json(report)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
