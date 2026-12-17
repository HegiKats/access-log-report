#!/usr/bin/env python3
"""テスト・デモ用のサンプルアクセスログを生成する (乱数の種を固定しているので毎回同じ内容).

IP アドレスはドキュメント用に予約された範囲 (RFC 5737) だけを使っています。
使い方: python3 samples/generate_sample.py > samples/access.log
"""
import random
from datetime import datetime, timedelta, timezone

random.seed(20261201)
JST = timezone(timedelta(hours=9))
IPS = [f"192.0.2.{i}" for i in range(1, 30)] + [f"198.51.100.{i}" for i in range(1, 15)]
PAGES = [("/", 200, 12000), ("/products", 200, 18000), ("/products/42", 200, 9000),
         ("/search?q=shoes", 200, 15000), ("/search?q=bag", 200, 14000), ("/cart", 200, 7000),
         ("/login", 200, 5000), ("/api/items", 200, 3000), ("/static/app.js", 200, 120000),
         ("/static/style.css", 200, 30000), ("/images/logo.png", 200, 45000)]
AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "curl/8.5.0",
]

# 時間帯ごとのアクセスの多さ (昼と夜にピーク、深夜は少ない)
HOUR_WEIGHTS = [3, 2, 1, 1, 1, 2, 4, 6, 8, 9, 8, 9, 12, 9, 8, 8, 9, 10, 12, 14, 15, 13, 9, 5]
start = datetime(2026, 12, 1, 0, 0, 0, tzinfo=JST)
lines = []
for _ in range(2000):
    hour = random.choices(range(24), weights=HOUR_WEIGHTS)[0]
    t = start + timedelta(hours=hour, seconds=random.randint(0, 3599))
    ip = random.choice(IPS)
    method = "GET"
    path, status, size = random.choice(PAGES)
    ua = random.choice(AGENTS[:3])
    r = random.random()
    if r < 0.03:
        path, status, size = random.choice(["/old-page", "/favicon.ico"]), 404, 150
    elif r < 0.05:
        path, status, size = "/api/items", 500, 80
    elif r < 0.08:
        method, path, status, size = "POST", "/login", 302, 0
    elif r < 0.10:
        status, size = 304, 0
    size = size + random.randint(0, 500) if size else 0
    lines.append((t, ip, method, path, status, size, ua))
# 3 時台に同じ IP から管理画面を探すアクセスがまとまって来た想定
for i in range(120):
    t = start + timedelta(hours=3, minutes=12, seconds=i * 2)
    path = random.choice(["/wp-login.php", "/admin/", "/.env", "/phpmyadmin/", "/xmlrpc.php"])
    lines.append((t, "203.0.113.66", "GET", path, 404, 150, AGENTS[3]))
lines.sort(key=lambda x: x[0])
for t, ip, method, path, status, size, ua in lines:
    print(f'{ip} - - [{t.strftime("%d/%b/%Y:%H:%M:%S %z")}] "{method} {path} HTTP/1.1" {status} {size or "-"} '
          f'"https://www.example.com/" "{ua}"')
# 解析できない行もわざと混ぜておく
print("this line is broken")
print('192.0.2.1 - - [01/Dec/2026:23:59:59 +0900] "-" 400 0 "-" "-"')
