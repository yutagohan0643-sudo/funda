"""決算の予習に「前回の決算からの株価の上げ下げ」を書き込む（2027/1/2 にユーザーが決めた）。

  python tools/zenkai.py kessan/YYYY-MM-DD_決算の予習.md

会社ごとに、前回の決算短信の日（会社の欄の「数字（YYYY/MM/DD の決算短信…」の日付）の終値から、
いちばん新しい終値までの上げ下げ（%）と、同じ期間の TOPIX（1306.T）との差を出す。
決算短信は引けのあと（15:00 以降）に出る会社が多いので、前回の決算の日の終値＝前回の決算の反応の前の値段。
日ごとの表に「前回決算から」の列（総合点の右）を入れ、会社の欄に「前回の決算から」の行を入れる。
何度流しても同じ形になる（前の値は書き換える）。予習の手直しのたびに流す。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd
import yfinance as yf

TOPIX = "1306.T"
COL = "前回決算から（対TOPIX）"


def closes(tickers: list[str], start: str) -> pd.DataFrame:
    d = yf.download(tickers, start=start, progress=False, auto_adjust=False, group_by="column")["Close"]
    if isinstance(d, pd.Series):
        d = d.to_frame(tickers[0])
    return d.dropna(how="all")


def on_or_before(s: pd.Series, day: pd.Timestamp) -> float | None:
    s = s.dropna()
    s = s[s.index <= day]
    return float(s.iloc[-1]) if len(s) else None


def main(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    blocks = list(re.finditer(r'<a id="c(\w{4})"></a>\n(.*?)(?=\n<a id=|\n## |\Z)', text, re.S))
    dates = {}
    for m in blocks:
        d = re.search(r"(\d{4}/\d{2}/\d{2})[^\n]{0,6}の?決算短信|決算短信（(\d{4}/\d{2}/\d{2})）", m.group(2))
        if d:
            dates[m.group(1)] = pd.Timestamp((d.group(1) or d.group(2)).replace("/", "-"))
    if not dates:
        print("前回の決算の日が読めない")
        return
    start = (min(dates.values()) - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    px = closes([f"{c}.T" for c in dates] + [TOPIX], start)
    last_day = px.index.max()
    tp = px[TOPIX]
    tp_last = on_or_before(tp, last_day)
    res = {}
    for c, day in dates.items():
        s = px.get(f"{c}.T")
        if s is None or s.dropna().empty:
            continue
        a, b = on_or_before(s, day), float(s.dropna().iloc[-1])
        ta = on_or_before(tp, day)
        if not a or not ta:
            continue
        r, t = b / a - 1, tp_last / ta - 1
        res[c] = (day, a, b, r, r - t)

    def cell(c: str) -> str:
        if c not in res:
            return "不明"
        _, _, _, r, x = res[c]
        return f"{r:+.0%}（{x:+.0%}）"

    # 会社の欄の行
    def fix_block(m: re.Match) -> str:
        c, body = m.group(1), m.group(2)
        body = re.sub(r"\n- \*\*前回の決算から\*\*[^\n]*", "", body)
        if c in res:
            day, a, b, r, x = res[c]
            line = (f"\n- **前回の決算から**（{day:%m/%d} の終値 {a:,.0f}円 → {last_day:%m/%d} {b:,.0f}円）："
                    f"**{r:+.1%}**（TOPIX との差 {x:+.1%}）")
            k = body.find("\n- 株価")
            body = body[:k] + line + body[k:] if k >= 0 else body + line
        return f'<a id="c{c}"></a>\n{body}'

    text = re.sub(r'<a id="c(\w{4})"></a>\n(.*?)(?=\n<a id=|\n## |\Z)', fix_block, text, flags=re.S)

    # 日ごとの表の列（総合点の右）
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("| 銘柄 | 決算 | 確信 |"):  # いちばん上のサプライズの表
            head = l.split(" | ")
            has = COL in l
            if not has:
                head.insert(3, COL)
                sep = lines[i + 1].split("|")
                sep.insert(4, "--:")
                out += [" | ".join(head), "|".join(sep)]
            else:
                out += [l, lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].startswith("| ["):
                cells = lines[i].split(" | ")
                v = "／".join(cell(c) for c in re.findall(r"（(\w{4})）\]\(#c", cells[0]))
                if has:
                    cells[3] = v
                else:
                    cells.insert(3, v)
                out.append(" | ".join(cells))
                i += 1
            continue
        if l.startswith("| 銘柄 | 何の会社 |") and "総合点" in l:
            head = l.split(" | ")
            has = any(COL in h for h in head)
            if not has:
                k = [j for j, h in enumerate(head) if h.startswith("総合点")][0]
                head.insert(k + 1, COL)
                out.append(" | ".join(head))
                sep = lines[i + 1].split("|")
                sep.insert(k + 2, "--:")
                out.append("|".join(sep))
            else:
                k = [j for j, h in enumerate(head) if h.startswith("総合点")][0]
                out += [l, lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].startswith("| ["):
                cells = lines[i].split(" | ")
                c = re.search(r"（(\w{4})）\]\(#c", cells[0]).group(1)
                if has:
                    cells[k + 1] = cell(c)
                else:
                    cells.insert(k + 1, cell(c))
                out.append(" | ".join(cells))
                i += 1
            continue
        out.append(l)
        i += 1
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"{len(res)}社（{last_day:%Y-%m-%d} の終値まで）")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
