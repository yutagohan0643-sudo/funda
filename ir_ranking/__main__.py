"""使い方:
  python -m ir_ranking                 # 今日（なければ直近で開示があった日）の適時開示を全部読んでランキングを作る
  python -m ir_ranking --date 20261120 # 日付を指定（TDnet に残っている直近1か月ほど）
  python -m ir_ranking --no-prices     # 時価総額・株価を取らない（速い）
  python -m ir_ranking --all-list      # 全部の開示の一覧（ir/all/）も作る

出力: ir/README.md（最新）, ir/history/YYYYMMDD.md, ir/data/YYYYMMDD.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import classify, prices, tdnet
from .report import Item, build, build_all, group

JST = timezone(timedelta(hours=9))
QUOTE_MIN = 5  # この点数（絶対値）以上の銘柄だけ時価総額を取る


def pick_day(arg: str | None, session) -> tuple[date, list[tdnet.Disclosure]]:
    if arg:
        d = datetime.strptime(arg, "%Y%m%d").date()
        return d, tdnet.list_day(d, session)
    d = datetime.now(JST).date()
    for _ in range(8):
        items = tdnet.list_day(d, session)
        if items:
            return d, items
        d -= timedelta(days=1)
    raise SystemExit("直近1週間に開示が見つかりません")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="その日の適時開示を全部読んで材料ランキングを作る")
    ap.add_argument("--date", help="YYYYMMDD")
    ap.add_argument("--no-prices", action="store_true", help="時価総額・株価を取らない")
    ap.add_argument("--out", default="ir", help="出力先フォルダ")
    ap.add_argument("--all-list", action="store_true", help="全部の開示の一覧（ir/all/）も作る")
    ap.add_argument("--top", type=int, default=50, help="好材料・悪材料それぞれ何銘柄まで載せるか")
    a = ap.parse_args(argv)

    s = tdnet._session()
    day, ds = pick_day(a.date, s)
    print(f"{day}: 開示 {len(ds)}件", file=sys.stderr)

    items = []
    for n, d in enumerate(ds, 1):
        c = classify.classify(d.title)
        text = ""
        if c.needs_pdf:
            text = tdnet.pdf_text(d.pdf, s, c.pages)
            time.sleep(0.5)
        items.append(Item(d, classify.score(d.title, text, d.code)))
        if n % 50 == 0:
            print(f"  {n}/{len(ds)}", file=sys.stderr)

    quotes = {}
    if not a.no_prices:
        targets = sorted({i.d.code for i in items if abs(i.s.score) >= QUOTE_MIN or i.s.hype > 0
                           or i.s.feat.get("slow") or classify.is_unusual(i.s, i.d.title, i.d.name)})
        print(f"時価総額・株価の取得: {len(targets)}銘柄", file=sys.stderr)
        for code in targets:
            quotes[code] = prices.quote(code, day, s)
            time.sleep(0.3)

    stocks = group(items, quotes)
    md = build(day, stocks, items, a.top)
    out = Path(a.out)
    (out / "history").mkdir(parents=True, exist_ok=True)
    (out / "data").mkdir(parents=True, exist_ok=True)
    (out / "README.md").write_text(md, encoding="utf-8")
    (out / "history" / f"{day:%Y%m%d}.md").write_text(md, encoding="utf-8")
    with open(out / "data" / f"{day:%Y%m%d}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "code", "name", "kind", "score", "facts", "title", "pdf"])
        for i in items:
            w.writerow([i.d.time, i.d.code, i.d.name, i.s.kind, round(i.s.score, 1), " / ".join(i.s.facts), i.d.title, i.d.pdf])
    if a.all_list:
        al = build_all(day, stocks, items)
        (out / "all").mkdir(parents=True, exist_ok=True)
        (out / "all" / "README.md").write_text(al, encoding="utf-8")
        (out / "all" / f"{day:%Y%m%d}.md").write_text(al, encoding="utf-8")
        print(f"出力: {out / 'all' / 'README.md'}", file=sys.stderr)
    print(f"出力: {out / 'README.md'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
