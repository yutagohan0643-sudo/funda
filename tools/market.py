"""決算の予習のための「市場の情報」を、会社ごとに機械で集める（2026/12/16 にユーザーが決めた）。

会社自体の数字（決算短信・月次）だけでは、好決算の銘柄を拾いもらす。そこで市場の側から次の3つを見る:

  1. 業種の流れ   その会社の業種（TOPIX-17 の ETF）の 1か月・3か月の騰落（対TOPIX）
  2. 同業の決算   同じ33業種で、直近約1か月に決算短信を出した会社の、翌日の株価の反応（対TOPIX）の中央値と上下の例
                  → 同業がそろって好決算で上がっていれば、その業種には追い風が吹いている
  3. 期待の大きさ その会社の決算前1か月の騰落（対TOPIX）。先に上がっていると、良い決算でも上がりにくい
  4. 同じ業態・客先 kessan/peers.json に書いた会社ごとに、最新の四半期の営業益（前年同期比。Yahoo の決算データ）・
                  3か月の騰落（対TOPIX）・直近の決算の翌日の反応。33業種は広すぎる（小売業だけで200社）ので、ここが本命

業界の統計（月次・受注・物価・訪日客など）とニュースは、この道具では取れない。予習を作るときに Web で調べて足す。

使い方（リポジトリの一番上で）:
  python tools/market.py 2678 6905 7624 ...      # 会社コードを並べる → 表を標準出力に
  python tools/market.py --from kessan/2026-12-12_決算の予習.md --after 2026-12-17

データ: JPX の上場銘柄一覧（業種）、data/tdnet/（TDnet の開示一覧。大底の異常が毎日ためている）、Yahoo Finance（株価）
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
PEERS = ROOT / "kessan" / "peers.json"
TDNET_DIR = ROOT / "data" / "tdnet"
JPX_XLSX = ROOT / "cache" / "data_j.xlsx"
JPX_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xlsx"
TOPIX = "1306.T"
SECTOR_ETF = {str(i): f"{1616 + i}.T" for i in range(1, 18)}  # TOPIX-17 業種の ETF（NEXT FUNDS 1617〜1633）
EARNINGS = re.compile(r"決算短信")
SKIP = re.compile(r"訂正|英文|Summary|補足")


def jpx() -> pd.DataFrame:
    if not JPX_XLSX.exists():
        import urllib.request
        JPX_XLSX.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(JPX_URL, headers={"User-Agent": "Mozilla/5.0"})
        JPX_XLSX.write_bytes(urllib.request.urlopen(req, timeout=60).read())
    d = pd.read_excel(JPX_XLSX, dtype=str)
    return d.rename(columns={"コード": "code", "銘柄名": "name", "33業種区分": "s33", "17業種コード": "c17",
                             "17業種区分": "s17"})[["code", "name", "s33", "c17", "s17"]].set_index("code")


def earnings_list() -> pd.DataFrame:
    """data/tdnet/ にたまっている決算短信の一覧（1社1回、最初の発表）。"""
    rows = [pd.read_csv(p, dtype=str) for p in sorted(TDNET_DIR.glob("*.csv"))]
    if not rows:
        return pd.DataFrame(columns=["date", "time", "code", "name", "title"])
    d = pd.concat(rows)
    d = d[d["title"].str.contains(EARNINGS, na=False) & ~d["title"].str.contains(SKIP, na=False)]
    return d.sort_values(["date", "time"]).drop_duplicates("code")


def closes(codes: list[str], start: str) -> pd.DataFrame:
    tk = sorted({c if c.endswith(".T") else f"{c}.T" for c in codes} | {TOPIX})
    d = yf.download(tk, start=start, progress=False, auto_adjust=False, threads=True)["Close"]
    return d if isinstance(d, pd.DataFrame) else d.to_frame(tk[0])


def reaction(px: pd.DataFrame, code: str, day: str, hhmm: str) -> float | None:
    """開示の翌日の反応（対TOPIX）。15:00 より前の開示はその日の反応。"""
    t = f"{code}.T"
    if t not in px or px[t].dropna().empty:
        return None
    s, x = px[t].dropna(), px[TOPIX].dropna()
    d = pd.Timestamp(day)
    after = s.index[s.index > d] if hhmm >= "15:00" else s.index[s.index >= d]
    if len(after) == 0:
        return None
    i = s.index.get_loc(after[0])
    if i == 0:
        return None
    r = s.iloc[i] / s.iloc[i - 1] - 1
    j = x.index.get_indexer([s.index[i]])[0]
    if j <= 0:
        return None
    return float(r - (x.iloc[j] / x.iloc[j - 1] - 1))


def ret(px: pd.DataFrame, t: str, days: int) -> float | None:
    if t not in px:
        return None
    s, x = px[t].dropna(), px[TOPIX].dropna()
    if len(s) <= days or len(x) <= days:
        return None
    return float((s.iloc[-1] / s.iloc[-1 - days] - 1) - (x.iloc[-1] / x.iloc[-1 - days] - 1))


def quarter(code: str) -> str:
    """保存済みの Yahoo の決算データから、最新の四半期の営業益の前年同期比。"""
    import sys
    sys.path.insert(0, str(ROOT))
    from screener import fundamentals as fm
    path = fm.cache_path(code)
    if not path.exists():
        return "データなし"
    q = pd.read_csv(path, index_col=0, parse_dates=True)
    if q.empty or "op" not in q or len(q) < 5:
        return "データなし"
    last, prev = q.iloc[-1], q.iloc[-5]
    op, op0 = last.get("op"), prev.get("op")
    period = f"{q.index[-1] - pd.DateOffset(months=2):%Y/%m}〜{q.index[-1]:%m}月"
    if op != op or op0 != op0:
        return f"{period} 不明"
    if op0 <= 0:
        return f"{period} 営業益 {op / 1e8:,.1f}億（前年 {op0 / 1e8:,.1f}億）"
    return f"{period} 営業益 {op / op0 - 1:+.0%}"


def peer_detail(codes: list[str]) -> str:
    import json
    cfg = json.loads(PEERS.read_text(encoding="utf-8")) if PEERS.exists() else {}
    info = jpx()
    ev = earnings_list().set_index("code")
    allc = sorted({p for c in codes for k in ("peers", "clients") for p in cfg.get(c, {}).get(k, [])})
    start = (pd.Timestamp.now() - pd.Timedelta(days=120)).strftime("%Y-%m-%d")
    px = closes(allc + list(codes), start) if allc else pd.DataFrame()
    lines = []
    for c in codes:
        g = cfg.get(c)
        if not g:
            continue
        nm = info.loc[c, "name"] if c in info.index else c
        lines.append(f"### {nm}（{c}）― {g['desc']}")
        lines.append(f"- 自分：{quarter(c)}・3か月 {_p(ret(px, f'{c}.T', 63))}・1か月 {_p(ret(px, f'{c}.T', 21))}")
        for k, label in (("peers", "同業"), ("clients", "客先")):
            for p in g.get(k, []):
                pn = info.loc[p, "name"] if p in info.index else p
                r = ""
                if p in ev.index:
                    e = ev.loc[p]
                    v = reaction(px, p, e["date"], e["time"])
                    r = f"・決算 {e['date'][5:].replace('-', '/')} の翌日 {_p(v)}"
                lines.append(f"  - {label} {pn}（{p}）：{quarter(p)}・3か月 {_p(ret(px, f'{p}.T', 63))}{r}")
    return "\n".join(lines)


def collect(codes: list[str]) -> list[dict]:
    info = jpx()
    ev = earnings_list().merge(info[["s33"]], left_on="code", right_index=True, how="inner")
    peers_all = ev[~ev["code"].isin(codes)]
    start = (pd.Timestamp.now() - pd.Timedelta(days=120)).strftime("%Y-%m-%d")
    targets = [c for c in codes if c in info.index]
    need = set(targets) | set(peers_all[peers_all["s33"].isin(info.loc[targets, "s33"])]["code"])
    px = closes(list(need) + [SECTOR_ETF[info.loc[c, "c17"]] for c in targets if info.loc[c, "c17"] in SECTOR_ETF],
                start)
    out = []
    for c in codes:
        if c not in info.index:
            out.append({"code": c, "name": "?", "note": "JPX の一覧にない"})
            continue
        r = info.loc[c]
        etf = SECTOR_ETF.get(r["c17"])
        peers = peers_all[peers_all["s33"] == r["s33"]].copy()
        peers["react"] = [reaction(px, p.code, p.date, p.time) for p in peers.itertuples()]
        peers = peers.dropna(subset=["react"]).sort_values("react")
        out.append({
            "code": c, "name": r["name"], "s33": r["s33"], "s17": r["s17"],
            "sec1m": ret(px, etf, 21) if etf else None, "sec3m": ret(px, etf, 63) if etf else None,
            "own1m": ret(px, f"{c}.T", 21),
            "n_peers": len(peers), "peer_med": float(peers["react"].median()) if len(peers) else None,
            "peer_up": float((peers["react"] > 0).mean()) if len(peers) else None,
            "best": [(p.name, p.react) for p in peers.tail(3).iloc[::-1].itertuples()],
            "worst": [(p.name, p.react) for p in peers.head(2).itertuples()],
        })
    return out


def _p(x) -> str:
    return "—" if x is None or x != x else f"{x:+.1%}"


def table(rows: list[dict]) -> str:
    lines = ["| 銘柄 | 業種 | 業種の1か月（対TOPIX） | 業種の3か月 | 同業の決算の反応（中央値・上げた割合・社数） | 同業でよく上げた | 自分の決算前1か月 |",
             "|---|---|--:|--:|---|---|--:|"]
    for r in rows:
        if "s33" not in r:
            lines.append(f"| {r['code']} | {r.get('note', '')} | | | | | |")
            continue
        peer = (f"{_p(r['peer_med'])}・{r['peer_up']:.0%}・{r['n_peers']}社" if r["n_peers"] else "直近の決算なし")
        best = "、".join(f"{n} {_p(v)}" for n, v in r["best"])
        lines.append(f"| {r['name']}（{r['code']}） | {r['s33']} | {_p(r['sec1m'])} | {_p(r['sec3m'])} | {peer} | {best} | {_p(r['own1m'])} |")
    return "\n".join(lines)


def codes_from_prep(path: Path, after: str) -> list[str]:
    text = path.read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r"\*\*[^*]+（([0-9]{3}[0-9A-Z])）\*\* (\d+)/(\d+)", text):
        y = 2026 if int(m.group(2)) >= 10 else 2027
        if f"{y}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" >= after and m.group(1) not in out:
            out.append(m.group(1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--from", dest="prep", type=Path)
    ap.add_argument("--after", default="0000-00-00")
    a = ap.parse_args()
    codes = a.codes or (codes_from_prep(a.prep, a.after) if a.prep else [])
    print(table(collect(codes)))
    print()
    print(peer_detail(codes))


if __name__ == "__main__":
    main()
