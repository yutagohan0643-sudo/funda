"""決算の予習の点と、決算のあとの株価の反応を、1社1行でためていく（2026/12/20 にユーザーが決めた）。

復習を次の予習に生かすための記録。復習のたびに行を足し、型・総合点・確度・展望ごとの平均の反応を出し直して、
予習の「点の付け方」の型の点を、すべての回の数字で決め直す。

記録: kessan/答え合わせ.csv（1行 = 1社の1回の決算）
  code, name, date（決算の日）, time（発表の時刻。TDnet）, kind（本決算・1Q など）, yoshu（予習ファイル）,
  kakudo（確度）, sogo（総合点）, eikyo（株価への影響の点）, kata（型）, tenbo（展望）, per,
  ret_3m, ret_1y（決算の前日までの3か月・1年の騰落）, pre_1m（決算の前1か月の騰落の対TOPIX）,
  react_day（反応を見た日）, react（その日の騰落）, topix（その日の TOPIX の騰落。1306.T）, rel（対TOPIX）,
  kangen（同じ日に増配・配当・自社株買い・優待を出した）, shusei（同じ日に業績予想の修正を出した）,
  kekka（結果の良し悪し。上振れ／予想どおり／下振れ。手で書く）, memo（手で書く）

使い方（リポジトリの一番上で）:
  python tools/kotae.py add --from kessan/2026-12-12_決算の予習.md --to 2026-12-18
      予習に載っていて、決算の日が --to までの会社のうち、まだ記録にない会社を足す（反応が出ていない会社は足さない）
  python tools/kotae.py stats            型・総合点・確度・展望ごとの平均の反応を表（Markdown）で出す

反応を見る日: 15:30 より前の発表はその日、15:30 以降は次の営業日。
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "kessan" / "答え合わせ.csv"
TDNET_DIR = ROOT / "data" / "tdnet"
TOPIX = "1306.T"
CLOSE_TIME = "15:30"
COLS = ["code", "name", "date", "time", "kind", "yoshu", "kakudo", "sogo", "eikyo", "kata", "tenbo", "per",
        "ret_3m", "ret_1y", "pre_1m", "react_day", "react", "topix", "rel", "kangen", "shusei", "kekka", "memo"]
LINE = re.compile(r"^\*\*(?P<name>.+?)（(?P<code>[0-9A-Z]{4})）\*\* (?P<md>\d{1,2}/\d{1,2})・(?P<kind>[^｜]+)｜確度 (?P<kakudo>[^｜]*)｜総合 (?P<sogo>[^｜]*)｜(?P<rest>.*)$")
KANGEN = re.compile(r"増配|配当|自己株式|自社株|株主優待|株主還元")
SHUSEI = re.compile(r"業績予想.*修正|予想と実績|実績.*差異")
KESSAN = re.compile(r"決算短信")


def parse_yoshu(path: Path, year: int) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = LINE.match(line)
        if not m:
            continue
        mo, da = (int(x) for x in m["md"].split("/"))
        fm = re.search(r"\d{4}-(\d{2})-", path.name)
        y = year + 1 if fm and mo < int(fm.group(1)) - 6 else year  # 12月の予習に載る 1月の決算は翌年
        rest = m["rest"]
        eikyo = re.search(r"株価への影響 ([+\-−]?\d+)（([^・）]+(?:（[^）]*）)?)", rest)
        tenbo = re.search(r"展望 ([+\-−]?\d+)", rest)
        per = re.search(r"PER ([\d.]+)倍", rest)
        sogo = re.match(r"\s*([+\-−]?\d+)", m["sogo"])
        kata = eikyo.group(2) if eikyo else ("読めない" if "読めない" in rest else "")
        rows.append({
            "code": m["code"], "name": m["name"].replace("　", " "), "date": f"{y}-{mo:02d}-{da:02d}",
            "kind": m["kind"].strip(), "yoshu": path.name,
            "kakudo": re.sub(r"\*|（.*", "", m["kakudo"]).strip(),
            "sogo": _num(sogo.group(1)) if sogo else None,
            "eikyo": _num(eikyo.group(1)) if eikyo else None,
            "kata": re.sub(r"（.*", "", kata).strip(),
            "tenbo": _num(tenbo.group(1)) if tenbo else None,
            "per": float(per.group(1)) if per else None,
        })
    return rows


def _num(s: str) -> int:
    return int(s.replace("−", "-").replace("+", ""))


def tdnet_info(code: str, day: str) -> tuple[str, bool, bool]:
    f = TDNET_DIR / f"{day.replace('-', '')}.csv"
    if not f.exists():
        return "", False, False
    df = pd.read_csv(f, dtype=str).fillna("")
    df = df[df["code"] == code]
    k = df[df["title"].str.contains(KESSAN)]
    time = (k["time"].min() if len(k) else (df["time"].min() if len(df) else ""))
    return time, bool(df["title"].str.contains(KANGEN).any()), bool(df["title"].str.contains(SHUSEI).any())


def closes(ticker: str, start: str, end: str) -> pd.Series:
    h = yf.Ticker(ticker).history(start=start, end=end, auto_adjust=False)
    if h.empty:
        return pd.Series(dtype=float)
    s = h["Close"]
    s.index = s.index.tz_localize(None).normalize()
    return s


def reaction(code: str, day: str, time: str, topix: pd.Series) -> dict | None:
    d = pd.Timestamp(day)
    s = closes(f"{code}.T", (d - pd.Timedelta(days=400)).strftime("%Y-%m-%d"), (d + pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
    if s.empty:
        return None
    s = s.dropna()
    after = s[s.index >= d] if (time and time < CLOSE_TIME) else s[s.index > d]
    if after.empty:
        return None
    rd = after.index[0]
    before = s[s.index < rd]
    if before.empty:
        return None
    base = before.iloc[-1]
    r = after.iloc[0] / base - 1
    if not -0.8 < r < 3:  # 株価のデータがおかしい（上場廃止・分割の取りこぼしなど）
        return None
    tb, ta = topix[topix.index < rd], topix[topix.index <= rd]
    if tb.empty or ta.empty or ta.index[-1] != rd:
        return None
    t = ta.iloc[-1] / tb.iloc[-1] - 1

    def back(days: int) -> float | None:
        p = before[before.index <= before.index[-1] - pd.Timedelta(days=days)]
        return round(base / p.iloc[-1] - 1, 4) if len(p) else None

    p1 = before[before.index <= before.index[-1] - pd.Timedelta(days=30)]
    t1 = tb[tb.index <= tb.index[-1] - pd.Timedelta(days=30)]
    pre = (base / p1.iloc[-1] - 1) - (tb.iloc[-1] / t1.iloc[-1] - 1) if len(p1) and len(t1) else None
    return {"ret_3m": back(91), "ret_1y": back(365), "pre_1m": round(pre, 4) if pre is not None else None,
            "react_day": rd.strftime("%Y-%m-%d"), "react": round(r, 4), "topix": round(t, 4), "rel": round(r - t, 4)}


def load() -> pd.DataFrame:
    if CSV.exists():
        return pd.read_csv(CSV, dtype={"code": str, "kekka": str, "memo": str, "time": str}).reindex(columns=COLS)
    return pd.DataFrame(columns=COLS)


def add(yoshu: Path, to: str) -> None:
    old = load()
    have = set(zip(old["code"], old["date"]))
    year = int(re.search(r"(\d{4})-", yoshu.name).group(1))
    rows = [r for r in parse_yoshu(yoshu, year) if r["date"] <= to and (r["code"], r["date"]) not in have]
    if not rows:
        print("足す会社はない")
        return
    first = min(r["date"] for r in rows)
    topix = closes(TOPIX, (pd.Timestamp(first) - pd.Timedelta(days=60)).strftime("%Y-%m-%d"),
                   (pd.Timestamp(to) + pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
    new = []
    for r in rows:
        time, kangen, shusei = tdnet_info(r["code"], r["date"])
        x = reaction(r["code"], r["date"], time, topix)
        if x is None:
            print(f"  {r['code']} {r['name']} {r['date']}: 反応が取れない（まだ出ていない・株価のデータがおかしい）。あとで足す")
            continue
        new.append({**r, "time": time, **x, "kangen": int(kangen), "shusei": int(shusei), "kekka": "", "memo": ""})
        print(f"  {r['code']} {r['name']} {r['date']} {time} → {x['react_day']} 対TOPIX {x['rel']:+.1%}")
    out = pd.concat([old, pd.DataFrame(new, columns=COLS)], ignore_index=True) if len(old) else pd.DataFrame(new, columns=COLS)
    out = out.sort_values(["date", "code"]).reset_index(drop=True)
    out.to_csv(CSV, index=False)
    print(f"{len(new)} 社を足した（記録は全部で {len(out)} 社）")


def _band(v) -> str:
    if v != v or v is None:
        return "点なし"
    v = int(v)
    return "+4 以上" if v >= 4 else ("+1〜+3" if v >= 1 else ("0" if v == 0 else "−1 以下"))


def _table(df: pd.DataFrame, key: str, title: str, order: list[str] | None = None) -> str:
    g = df.groupby(key)["rel"].agg(["count", "mean", "median", lambda s: (s > 0).mean()])
    g.columns = ["n", "mean", "median", "win"]
    if order:
        g = g.reindex([o for o in order if o in g.index] + [i for i in g.index if i not in order])
    lines = [f"| {title} | 社数 | 平均（対TOPIX） | 中央値 | TOPIX に勝った割合 |", "|---|--:|--:|--:|--:|"]
    for k, r in g.iterrows():
        lines.append(f"| {k} | {int(r.n)} | {r['mean']:+.1%} | {r['median']:+.1%} | {r.win:.0%} |")
    return "\n".join(lines)


def _rank_corr(a: pd.Series, b: pd.Series) -> float:
    return a.rank().corr(b.rank())


def stats() -> None:
    df = load().dropna(subset=["rel"])
    df["rel"] = df["rel"].astype(float)
    df["総合点"] = df["sogo"].map(_band)
    df["型"] = df["kata"].fillna("").replace("", "点なし")
    df["確度"] = df["kakudo"].fillna("").replace({"": "—", "本業外あり": "本業外あり（外した）"})
    df["展望"] = df["tenbo"].map(lambda v: "点なし" if v != v else f"{int(v):+d}")
    df["同じ日に"] = df.apply(lambda r: "還元あり" if r.kangen == 1 else ("修正あり（還元なし）" if r.shusei == 1 else "どちらもなし"), axis=1)
    print(f"全部 {len(df)} 社（{df['date'].min()}〜{df['date'].max()} の決算）。平均 {df.rel.mean():+.1%}・中央値 {df.rel.median():+.1%}\n")
    print(_table(df, "型", "型（予習の見立て）", ["見直し", "素直に上げ", "出尽くし", "出尽くし寄り", "材料なし", "崩れの途中", "失望", "織り込み済み", "読めない", "点なし"]))
    print()
    print(_table(df, "総合点", "総合点", ["+4 以上", "+1〜+3", "0", "−1 以下", "点なし"]))
    print()
    print(_table(df, "確度", "上振れの確度", ["A", "B", "様子見", "避ける", "—"]))
    print()
    print(_table(df, "展望", "展望", ["+2", "+1", "+0", "-1", "-2", "点なし"]))
    print()
    print(_table(df, "同じ日に", "同じ日の開示", ["還元あり", "修正あり（還元なし）", "どちらもなし"]))
    k = df[df["kekka"].isin(["上振れ", "予想どおり", "下振れ"])].copy()
    if len(k):
        print(f"\n### 結果（実際の決算）がわかっている {len(k)} 社\n")
        print(_table(k, "kekka", "実際の決算", ["上振れ", "予想どおり", "下振れ"]))
        t = k.dropna(subset=["tenbo"])
        sign = lambda v: "上" if v > 0 else ("下" if v < 0 else "中")
        real = {"上振れ": "上", "予想どおり": "中", "下振れ": "下"}
        hit = (t["tenbo"].map(sign) == t["kekka"].map(real))
        print(f"\n展望（予習の見立て）の当たり: {hit.sum()}/{len(t)} 社（{hit.mean():.0%}）")
        for lab, sub in (("上振れと見た", t[t.tenbo > 0]), ("予想どおりと見た", t[t.tenbo == 0]), ("下振れと見た", t[t.tenbo < 0])):
            if len(sub):
                vc = sub["kekka"].value_counts()
                print(f"- {lab} {len(sub)} 社 → 上振れ {vc.get('上振れ', 0)}・予想どおり {vc.get('予想どおり', 0)}・下振れ {vc.get('下振れ', 0)}")
        def shape(r):
            if r.ret_1y == r.ret_1y and r.ret_1y >= 0.5:
                return "1年 +50% 以上"
            if r.ret_3m != r.ret_3m:
                return "不明"
            return "3か月 −15% 以下" if r.ret_3m <= -0.15 else ("3か月 0〜−15%" if r.ret_3m < 0 else "3か月 上げ")
        k["株価の形"] = k.apply(shape, axis=1)
        k["形×結果"] = k["株価の形"] + " × " + k["kekka"]
        print()
        print(_table(k, "形×結果", "株価の形 × 実際の決算（型を事後に当てはめたもの）"))
    c = df.dropna(subset=["eikyo"])
    if len(c) > 5:
        print(f"\n株価への影響の点と反応の順位相関: {_rank_corr(c['eikyo'].astype(float), c['rel']):+.2f}（{len(c)} 社。+ なら点の高い順に上がった）")
        s = df.dropna(subset=["sogo"])
        print(f"総合点と反応の順位相関: {_rank_corr(s['sogo'].astype(float), s['rel']):+.2f}（{len(s)} 社）")


def prune(yoshu: Path, today: str | None = None, keep_days: int = 7) -> None:
    """決算が済んだ会社を予習ファイルから消す（2026/12/26 にユーザーが決めた）。

    消すのは、答え合わせ.csv に記録ずみの会社と、決算の日から keep_days 日以上たっても反応が取れない会社
    （上場廃止・TOB など）。会社の欄・表の行・結論のリンク、会社が残っていない日付の節と目次のリンクを消す。
    会社が1社も残らなければファイルごと消す。
    """
    old = load()
    have = set(zip(old["code"], old["date"]))
    year = int(re.search(r"(\d{4})-", yoshu.name).group(1))
    today = today or pd.Timestamp.now(tz="Asia/Tokyo").strftime("%Y-%m-%d")
    limit = (pd.Timestamp(today) - pd.Timedelta(days=keep_days)).strftime("%Y-%m-%d")
    rows = parse_yoshu(yoshu, year)
    gone = {r["code"] for r in rows if (r["code"], r["date"]) in have or r["date"] < limit}
    left = [r for r in rows if r["code"] not in gone]
    if not gone:
        print("消す会社はない")
        return
    if not left:
        yoshu.unlink()
        print(f"{len(gone)} 社を消し、残りがないのでファイルごと消した: {yoshu.name}")
        return
    s = yoshu.read_text(encoding="utf-8")
    for c in gone:
        a = s.find(f'<a id="c{c}"></a>')
        if a >= 0:
            b = s.find("<a id=", a + 10)
            s = s[:a] + (s[b:] if b >= 0 else "")
        s = "\n".join(l for l in s.split("\n") if not (l.startswith("|") and f"(#c{c})" in l))
        # 結論などの「・」で区切った並びのリンク
        s = re.sub(rf"・?\[[^\]\n]+\]\(#c{c}\)[^・\n]*", "", s)
    s = re.sub(r"(：)・", r"\1", s)
    # 会社が残っていない日付の節を消す
    drop = []
    for m in re.finditer(r'<a id="(t-d\d{4})"></a>\n', s):
        a = m.start()
        b = s.find('<a id="t-', m.end())
        b = b if b >= 0 else len(s)
        if '<a id="c' not in s[a:b] and "点はまだ" not in s[a:b]:
            drop.append((a, b, m.group(1)))
    for a, b, _ in drop[::-1]:
        s = s[:a] + s[b:]
    for _, _, sid in drop:
        s = re.sub(rf"・?\[[^\]\n]+\]\(#{sid}\)", "", s)
    s = re.sub(r"(日にち順：)・", r"\1", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    yoshu.write_text(s, encoding="utf-8")
    print(f"{len(gone)} 社を消した（残り {len(left)} 社）: {yoshu.name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--from", dest="src", required=True)
    a.add_argument("--to", required=True)
    sub.add_parser("stats")
    pr = sub.add_parser("prune", help="決算が済んで答え合わせに足した会社を予習ファイルから消す")
    pr.add_argument("--from", dest="src", required=True)
    pr.add_argument("--today")
    args = ap.parse_args()
    if args.cmd == "add":
        add(ROOT / args.src if not Path(args.src).is_absolute() else Path(args.src), args.to)
    elif args.cmd == "prune":
        prune(ROOT / args.src if not Path(args.src).is_absolute() else Path(args.src), args.today)
    else:
        stats()


if __name__ == "__main__":
    main()
