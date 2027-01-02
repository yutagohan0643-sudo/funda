"""決算の予習に「アナリストの予想とその動き」を書き込む（2027/1/2 にユーザーが決めた）。

  python tools/analyst.py kessan/YYYY-MM-DD_決算の予習.md

Yahoo Finance のアナリスト予想（quoteSummary の earningsTrend・financialData）から、会社ごとに
- 決算の四半期（今の四半期＝0q）の1株利益の予想の平均・人数・去年の同じ四半期との差
- その予想の動き（90日前・30日前・7日前 → 今。上げた人・下げた人の数）
- 今期（0y）の1株利益の予想と、会社の予想（PER と株価から逆算した概算）との差
- 目標株価の平均と今の株価の差
を会社の欄の「アナリストの予想」の行に書き、日ごとの表に「アナリスト（30日の動き）」の列を入れる。
予想が上がり続けていればハードルが上がっている、下がり続けていればハードルが下がっている。
何度流しても同じ形になる。予習を作る・直すたびに流す。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{}.T"
COL = "アナリスト（30日の動き）"


def session() -> tuple[requests.Session, str]:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    try:
        s.get("https://fc.yahoo.com", timeout=20)
    except requests.RequestException:
        pass
    crumb = s.get("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=20).text.strip()
    return s, crumb


def raw(d: dict, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    if isinstance(d, dict):
        return d.get("raw")
    return d


def fetch(s: requests.Session, crumb: str, code: str) -> dict | None:
    for _ in range(3):
        r = s.get(URL.format(code), params={"modules": "earningsTrend,financialData,price", "crumb": crumb}, timeout=20)
        if r.status_code == 200:
            res = (r.json().get("quoteSummary") or {}).get("result") or []
            return res[0] if res else None
        if r.status_code in (401, 429):
            time.sleep(3)
            continue
        return None
    return None


def pct(a, b):
    """率。赤字をはさむときや元が小さすぎるときは出さない。"""
    if a is None or b is None or b <= 0 or a < 0:
        return None
    return a / b - 1


def summarize(d: dict, price: float | None, per: float | None, live: float | None) -> tuple[str, str]:
    trend = {t.get("period"): t for t in (d.get("earningsTrend") or {}).get("trend", [])}
    fd = d.get("financialData") or {}
    parts, cell = [], "なし"
    q = trend.get("0q") or {}
    qn = raw(q, "earningsEstimate", "numberOfAnalysts")
    if qn:
        avg, ya = raw(q, "earningsEstimate", "avg"), raw(q, "earningsEstimate", "yearAgoEps")
        et = q.get("epsTrend") or {}
        cur, d7, d30, d90 = (raw(et, k) for k in ("current", "7daysAgo", "30daysAgo", "90daysAgo"))
        up30, dn30 = raw(q, "epsRevisions", "upLast30days") or 0, raw(q, "epsRevisions", "downLast30days") or 0
        s = f"今の四半期（〜{q.get('endDate', '')[:7]}）の1株利益 {avg:,.1f}円（{qn}人"
        if ya and pct(avg, ya) is not None:
            s += f"、去年 {ya:,.1f}円の {pct(avg, ya):+.0%}"
        s += "）"
        moves = [f"{lab} {v:,.1f}" for lab, v in (("90日前", d90), ("30日前", d30), ("7日前", d7)) if v]
        if moves and cur:
            s += "。予想の動き：" + " → ".join(moves) + f" → 今 {cur:,.1f}円"
            m30 = pct(cur, d30)
            if m30 is not None:
                s += f"（30日で {m30:+.1%}、上げた人 {up30}・下げた人 {dn30}）"
                cell = f"{'↑' if m30 > 0.005 else '↓' if m30 < -0.005 else '→'}{m30:+.0%}（{qn}人）"
        parts.append(s)
    y = trend.get("0y") or {}
    yn = raw(y, "earningsEstimate", "numberOfAnalysts")
    if yn:
        yavg = raw(y, "earningsEstimate", "avg")
        s = f"今期の1株利益 {yavg:,.1f}円（{yn}人）"
        if price and per:
            ce = price / per
            r = pct(yavg, ce)
            if r is not None:
                s += f"。会社の予想（約 {ce:,.0f}円。予習の株価と PER から逆算した概算）を {r:+.0%}"
        et = y.get("epsTrend") or {}
        m90 = pct(raw(et, "current"), raw(et, "90daysAgo"))
        if m90 is not None:
            s += f"、90日で {m90:+.1%}"
        parts.append(s)
        if cell == "なし":
            m30 = pct(raw(et, "current"), raw(et, "30daysAgo"))
            if m30 is not None:
                cell = f"今期 {'↑' if m30 > 0.005 else '↓' if m30 < -0.005 else '→'}{m30:+.0%}（{yn}人）"
    tp, tn = raw(fd, "targetMeanPrice"), raw(fd, "numberOfAnalystOpinions")
    if tp and tn and live:
        parts.append(f"目標株価の平均 {tp:,.0f}円（{tn}人、今の株価 {live:,.0f}円の {pct(tp, live):+.0%}）")
    if not parts:
        return "アナリストの予想はない（Yahoo）", "なし"
    return "。".join(parts), cell


def main(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pat = re.compile(r'<a id="c(\w{4})"></a>\n(.*?)(?=\n<a id=|\n## |\Z)', re.S)
    info = {}
    for m in pat.finditer(text):
        body = m.group(2)
        pm = re.search(r"株価（[^）]*?終値 ([\d,]+)円）", body)
        pe = re.search(r"PER ([\d.]+)倍", body)
        info[m.group(1)] = (float(pm.group(1).replace(",", "")) if pm else None, float(pe.group(1)) if pe else None)
    s, crumb = session()
    res, day = {}, time.strftime("%m/%d")
    for c, (price, per) in info.items():
        d = fetch(s, crumb, c)
        if d is None:
            continue
        p = raw(d, "price", "regularMarketPrice") or price
        res[c] = summarize(d, price, per, p)
        print(c, res[c][1], flush=True)
        time.sleep(0.4)

    def fix(m: re.Match) -> str:
        c, body = m.group(1), m.group(2)
        body = re.sub(r"\n- \*\*アナリストの予想\*\*[^\n]*", "", body)
        if c in res:
            line = f"\n- **アナリストの予想**（Yahoo、{day} 時点）：{res[c][0]}"
            k = body.find("\n- 株価")
            body = body[:k] + line + body[k:] if k >= 0 else body + line
        return f'<a id="c{c}"></a>\n{body}'

    text = pat.sub(fix, text)
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("| 銘柄 | 何の会社 |") and "総合点" in l:
            head = l.split(" | ")
            has = COL in l
            k = [j for j, h in enumerate(head) if h.startswith("前回決算から") or h.startswith("総合点")][-1]
            if not has:
                head.insert(k + 1, COL)
                sep = lines[i + 1].split("|")
                sep.insert(k + 2, "---")
                out += [" | ".join(head), "|".join(sep)]
            else:
                k = head.index(COL) - 1
                out += [l, lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].startswith("| ["):
                cells = lines[i].split(" | ")
                c = re.search(r"（(\w{4})）\]\(#c", cells[0]).group(1)
                v = res.get(c, ("", "なし"))[1]
                if has:
                    cells[k + 1] = v
                else:
                    cells.insert(k + 1, v)
                out.append(" | ".join(cells))
                i += 1
            continue
        out.append(l)
        i += 1
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"{len(res)}社を取った（予想があるのは {sum(1 for v in res.values() if v[1] != 'なし')}社）")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
