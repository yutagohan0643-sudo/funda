"""大底の異常：下げ続けていた銘柄に起きた「いつもと違う動き」を2つの型で探す。

下げ続けている（両方の型に共通）
  終値が1年の高値から25%以上下にあり、60日線が下向き（20営業日前より低い）。1年の安値の近くである必要はない

A. 底打ちして陽線連発
  - 底打ち: 直近60日の安値をつけたのが直近15営業日以内で、今の終値はその安値より上
  - 陽線連発: 最新の日まで陽線（終値 > 始値）が3日以上続いている
  - 出来高の枯渇（売り枯れ）: 次のどちらか
      1. 売りのピークから減った: 直近5日の平均出来高が、直近60日でいちばん多かった5日間の平均の70%以下で、
         そのピークは陽線が続き始める前で、ピークの5日間に株価が5%以上下げていた
         （急落の売りで膨らんだ出来高が、底で細ってきた。例: 2026/12 のツバキ・ナカシマ）
      2. もともと静か: 陽線が続き始める前の20日の平均出来高が、1年の1日の出来高の中央値の80%以下

B. 出来高だけ急増（値動きは変わらないのに、出来高が急に増えた）
  - 直近3日のどこかで、出来高が直前20日の平均の3倍以上
  - 値動きは変わらない: 直近3日の騰落が ±3%以内で、出来高が増えた日の値幅が直前20日の平均の1.5倍以下、実体が株価の2%以下
  → 大きな売り買いがぶつかっているのに値が動いていない。大口の買い集め（または売り抜け）の可能性

絞り込み: 直近60日の平均売買代金が500万円以上（売買がほぼない銘柄は外す）

流れ: Yahoo の spark で全銘柄の終値（1年分）をまとめて取り、下げ続けている銘柄だけ日足（始値・高値・安値・出来高）を取って A・B を確かめる。
結果は screener/大底の異常.md と data/screener/bottom_YYYYMMDD.csv。判定の基準値はこのファイルの上の方にまとめてある。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

# ---- 下げ続けている ----
YEAR = 250  # 1年（営業日）
FROM_HIGH = 0.25  # 1年の高値からこの割合以上下
MA_DAYS = 60  # この日数の移動平均（60日線）が
MA_SLOPE_DAYS = 20  # この営業日数前より下がっている（下向き）

# ---- A. 底打ちして陽線連発 ----
A_LOW_DAYS = 60  # この期間の安値を「底」とする
A_LOW_RECENT = 15  # 底をつけたのがこの営業日数以内（最近底を打った）
A_STREAK = 3  # 最新の日まで陽線がこの日数以上続く
A_DRY_DAYS = 20  # 陽線が続き始める前のこの日数の平均出来高が
A_DRY_VOL = 0.80  # 1年の1日の出来高の中央値のこの倍率以下（もともと静か）
A_PEAK_DAYS = 5  # 売りのピーク: 直近60日で、この日数の平均出来高がいちばん多かった期間
A_FROM_PEAK = 0.70  # 直近5日の平均出来高が、売りのピークのこの倍率以下（売りのピークから減った）
A_PEAK_DROP = -0.05  # 売りのピークの5日間に、株価がこの割合以上下げている（出来高が膨らんだのは売りで、急落していた）

# ---- B. 出来高だけ急増 ----
B_RECENT = 3  # 直近の期間
B_BASE = 20  # 比べる期間
B_SPIKE = 3.0  # 直近のどこかの日の出来高が、比べる期間の平均のこの倍率以上
B_MOVE = 0.03  # 直近の騰落がこの割合以内
B_RANGE = 1.5  # 出来高が増えた日の値幅が、比べる期間の平均値幅のこの倍率以下
B_BODY = 0.02  # 出来高が増えた日の実体が株価のこの割合以下

MIN_TURNOVER = 5_000_000  # 直近60日の平均売買代金（円）
OUT = Path("screener/大底の異常.md")


@dataclass
class Hit:
    kind: str  # "A" / "B"
    code: str
    name: str
    close: float
    ma_slope: float  # 60日線の、20営業日前からの変化
    from_high: float  # 1年の高値からの位置
    detail: dict
    buy_ratio: float
    turnover: float


def is_bottom(c: pd.Series) -> tuple[float, float] | None:
    """下げ続けているなら (60日線の20営業日前からの変化, 1年の高値からの位置)。"""
    y = c.dropna().tail(YEAR)
    if len(y) < MA_DAYS + MA_SLOPE_DAYS:
        return None
    ma = y.rolling(MA_DAYS).mean()
    slope = ma.iloc[-1] / ma.iloc[-1 - MA_SLOPE_DAYS] - 1
    from_high = y.iloc[-1] / y.max() - 1
    if from_high <= -FROM_HIGH and slope < 0:
        return float(slope), float(from_high)
    return None


def _frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    df["body"] = (df["Close"] - df["Open"]).abs() / df["Close"]
    df["range"] = (df["High"] - df["Low"]) / df["Close"]
    return df


def rally_after_bottom(df: pd.DataFrame) -> dict | None:
    """A. 底打ちして陽線連発なら、その中身。"""
    df = _frame(df)
    if len(df) < A_LOW_DAYS + 1:
        return None
    window = df.tail(A_LOW_DAYS)
    low_day = window["Low"].idxmin()
    low = float(window["Low"].min())
    if window.index.get_loc(low_day) < A_LOW_DAYS - A_LOW_RECENT:  # 底が古い
        return None
    if not df["Close"].iloc[-1] > low:
        return None
    up = (df["Close"] > df["Open"]).to_numpy()
    streak = 0
    for v in up[::-1]:
        if not v:
            break
        streak += 1
    if streak < A_STREAK:
        return None
    streak = min(streak, len(df) - A_DRY_DAYS - 1)
    before = df["Volume"].iloc[-streak - A_DRY_DAYS:-streak].mean()
    year_med = df["Volume"].tail(YEAR).median()
    quiet = year_med > 0 and before <= A_DRY_VOL * year_med  # もともと静か
    roll = df["Volume"].tail(A_LOW_DAYS).rolling(A_PEAK_DAYS).mean()
    peak, peak_end = roll.max(), roll.idxmax()
    recent = df["Volume"].tail(A_PEAK_DAYS).mean()
    from_peak = recent / peak if peak > 0 else float("inf")
    end_i = df.index.get_loc(peak_end)
    after_peak = end_i < len(df) - streak  # ピークは陽線が続き始める前
    peak_move = df["Close"].iloc[end_i] / df["Close"].iloc[max(end_i - A_PEAK_DAYS, 0)] - 1
    selling = peak_move <= A_PEAK_DROP  # ピークは売り（その5日間に急落していた）
    tapering = after_peak and selling and from_peak <= A_FROM_PEAK  # 売りのピークから減った
    if not (quiet or tapering):  # 出来高が枯れていない
        return None
    start = df["Close"].iloc[-streak - 1]
    return dict(streak=streak, gain=float(df["Close"].iloc[-1] / start - 1), bottom_day=low_day,
                from_bottom=float(df["Close"].iloc[-1] / low - 1), dry=float(before / year_med),
                from_peak=float(from_peak), dry_kind="ピークから減少" if tapering else "もともと静か",
                vol_ratio=float(df["Volume"].tail(streak).mean() / before) if before > 0 else float("inf"))


def silent_volume(df: pd.DataFrame) -> dict | None:
    """B. 出来高だけ急増なら、その中身。"""
    df = _frame(df)
    if len(df) < B_RECENT + B_BASE + 1:
        return None
    recent, base = df.iloc[-B_RECENT:], df.iloc[-B_RECENT - B_BASE:-B_RECENT]
    base_vol, base_range = base["Volume"].mean(), base["range"].mean()
    if not base_vol > 0:
        return None
    spike_day = recent["Volume"].idxmax()
    spike = recent.loc[spike_day, "Volume"] / base_vol
    if spike < B_SPIKE:
        return None
    move = df["Close"].iloc[-1] / df["Close"].iloc[-B_RECENT - 1] - 1
    if abs(move) > B_MOVE:
        return None
    if not (recent.loc[spike_day, "range"] <= B_RANGE * base_range and recent.loc[spike_day, "body"] <= B_BODY):
        return None
    return dict(spike=float(spike), spike_day=spike_day, move=float(move),
                spike_range=float(recent.loc[spike_day, "range"] / base_range), spike_body=float(recent.loc[spike_day, "body"]))


def _a_table(rows: list[Hit]) -> list[str]:
    lines = ["| 銘柄 | 終値 | 陽線の連続 | その間の上昇 | 底の日 | 底から | 売り枯れの型 | 直近5日の出来高（売りのピーク比） "
             "| 陽線の前20日の出来高（1年の中央値比） "
             "| 60日線の傾き（20日で） | 1年の高値から | 売買代金（60日平均） | 買残/上場 |",
             "|---|--:|--:|--:|---|--:|---|--:|--:|--:|--:|--:|--:|"]
    for h in rows:
        d = h.detail
        lines.append(f"| {h.code} {h.name} | {h.close:,.0f} | {d['streak']}日 | {d['gain']:+.1%} | {d['bottom_day']:%m/%d} "
                     f"| {d['from_bottom']:+.1%} | {d['dry_kind']} | {d['from_peak']:.0%} | {d['dry']:.0%} | {h.ma_slope:+.1%} | {h.from_high:+.0%} "
                     f"| {h.turnover / 1e8:,.2f}億円 | {_ratio(h.buy_ratio)} |")
    return lines


def build(a: list[Hit], b: list[Hit], now: pd.Timestamp, day: pd.Timestamp, scanned: int, bottoms: int) -> str:
    lines = [
        "# 大底の異常",
        "",
        f"更新: {now:%Y-%m-%d %H:%M}（日本時間）　{day:%Y-%m-%d} の終値まで。対象 {scanned:,} 銘柄のうち、下げ続けている（1年の高値から"
        f"{FROM_HIGH:.0%}以上下・60日線が下向き）のは {bottoms:,} 銘柄。そのうち、いつもと違う動きが出たもの。",
        "",
        f"## A. 底打ちして陽線連発（{len(a)} 銘柄）",
        "",
        "下げ続けて出来高も枯れたあと最近底をつけ、そこから陽線が続いている。陽線が長く続いている順。",
        "",
    ]
    lines += _a_table(a) if a else ["なし"]
    lines += [
        "",
        f"## B. 出来高だけ急増（{len(b)} 銘柄）",
        "",
        "値動きは変わらないのに、出来高だけが急に増えた。大きな売り買いがぶつかって値が動いていない。大口の買い集め（または売り抜け）の可能性。"
        "出来高の増え方が大きい順。",
        "",
    ]
    if b:
        lines += ["| 銘柄 | 終値 | 出来高が増えた日 | 出来高（直前20日比） | 直近3日の騰落 | その日の値幅（ふだん比） | その日の実体 "
                  "| 60日線の傾き（20日で） | 1年の高値から | 売買代金（60日平均） | 買残/上場 |",
                  "|---|--:|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
        for h in b:
            d = h.detail
            lines.append(f"| {h.code} {h.name} | {h.close:,.0f} | {d['spike_day']:%m/%d} | {d['spike']:.1f}倍 | {d['move']:+.1%} "
                         f"| {d['spike_range']:.1f}倍 | {d['spike_body']:.1%} | {h.ma_slope:+.1%} | {h.from_high:+.0%} "
                         f"| {h.turnover / 1e8:,.2f}億円 | {_ratio(h.buy_ratio)} |")
    else:
        lines.append("なし")
    lines += [
        "",
        "## 条件",
        "",
        f"- **下げ続けている**: 終値が1年の高値から{FROM_HIGH:.0%}以上下で、{MA_DAYS}日線が{MA_SLOPE_DAYS}営業日前より低い（下向き）。"
        "1年の安値の近くである必要はない",
        f"- **A. 底打ちして陽線連発**: 直近{A_LOW_DAYS}日の安値をつけたのが直近{A_LOW_RECENT}営業日以内で、今の終値はその安値より上（底打ち）。"
        f"最新の日まで陽線（終値 > 始値）が{A_STREAK}日以上続いている。出来高が枯れている（売り枯れ）: "
        f"直近{A_PEAK_DAYS}日の平均出来高が、直近{A_LOW_DAYS}日でいちばん多かった{A_PEAK_DAYS}日間（陽線より前で、その間に株価が"
        f"{-A_PEAK_DROP:.0%}以上下げていた）の{A_FROM_PEAK:.0%}以下（急落の売りで膨らんだ出来高が細ってきた）か、陽線が続き始める前の{A_DRY_DAYS}日の平均出来高が1年の1日の出来高の中央値の"
        f"{A_DRY_VOL:.0%}以下（もともと静か）",
        f"- **B. 出来高だけ急増**: 直近{B_RECENT}日のどこかで、出来高が直前{B_BASE}日の平均の{B_SPIKE:g}倍以上。"
        f"直近{B_RECENT}日の騰落は ±{B_MOVE:.0%}以内で、その日の値幅はふだんの{B_RANGE:g}倍以下・実体は{B_BODY:.0%}以下（値は動いていない）",
        f"- 直近60日の平均売買代金が{MIN_TURNOVER / 1e4:,.0f}万円未満の銘柄は外す",
        "",
        "## 見方",
        "",
        "- どちらも「何かが起きている」サインで、上がるとは限らない。B は売り抜けのこともある",
        "- 理由は TDnet の開示・大株主の変化・信用残の動き（信用残ウォッチ）で確かめる",
        "",
        "過去の結果は `data/screener/bottom_YYYYMMDD.csv`。基準値は `screener/bottom.py` の上の方。",
        "",
    ]
    return "\n".join(lines)


def _ratio(v: float) -> str:
    return "-" if v != v else f"{v:.1%}"


def main() -> int:
    from . import names, store
    from .__main__ import fresh_bars, latest_day, log, spark_closes, universe
    from .golden import settled_day

    now = pd.Timestamp.now(tz="Asia/Tokyo").tz_localize(None)
    _, uni = universe(store.DAILY_DIR)
    closes = spark_closes(list(uni.index), rng="1y")
    cutoff = settled_day(now)
    closes = {k: c[c.index <= cutoff] for k, c in closes.items()}
    day = latest_day(closes)
    closes = {k: c[c.index <= day] for k, c in closes.items()}  # 全銘柄を同じ日までにそろえる
    bottoms = {k: r for k, c in closes.items() if len(c) and c.index[-1] >= day and (r := is_bottom(c))}
    log(f"大底の異常: 下げ続けている {len(bottoms):,} 銘柄の日足を確かめる")
    bars = {k: df[df.index <= day] for k, df in fresh_bars(list(bottoms), day).items()}
    a, b = [], []
    for code, df in bars.items():
        turnover = float((df["Close"] * df["Volume"]).tail(60).mean())
        if turnover < MIN_TURNOVER:
            continue
        for kind, fn, out in (("A", rally_after_bottom, a), ("B", silent_volume, b)):
            d = fn(df)
            if d:
                out.append(Hit(kind, code, df.attrs.get("name", code), float(df["Close"].iloc[-1]), *bottoms[code], d,
                               float(uni.loc[code, "buy_ratio"]), turnover))
    jp = names.get([h.code for h in a + b], log=log)
    for h in a + b:
        h.name = jp.get(h.code, h.name)
    from .core import NOT_STOCK

    a, b = ([h for h in rows if not any(w in h.name for w in NOT_STOCK)] for rows in (a, b))  # REIT など
    a.sort(key=lambda h: (-h.detail["streak"], -h.detail["gain"]))
    b.sort(key=lambda h: -h.detail["spike"])
    OUT.write_text(build(a, b, now, day, len(closes), len(bottoms)), encoding="utf-8")
    hist = Path("data/screener")
    hist.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"kind": h.kind, "code": h.code, "name": h.name, "close": h.close, "ma_slope": round(h.ma_slope, 4),
                   "from_high": round(h.from_high, 4), "buy_ratio": h.buy_ratio, "turnover": round(h.turnover),
                   **{k: (v.date() if isinstance(v, pd.Timestamp) else v if isinstance(v, str) else round(v, 4))
                      for k, v in h.detail.items()}}
                  for h in a + b]).to_csv(hist / f"bottom_{day:%Y%m%d}.csv", index=False)
    log(f"大底の異常: A 底打ちして陽線連発 {len(a)} 銘柄・B 出来高だけ急増 {len(b)} 銘柄 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
