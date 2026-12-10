"""大底の異常：下げ続けていた銘柄に起きた「いつもと違う動き」を2つの型で探す。

下げ続けている（両方の型に共通）
  終値が1年の高値から25%以上下にあり、60日線が下向き（20営業日前より低い）。1年の安値の近くである必要はない

A. 売り枯れからの底打ち（模範: 2026/12 のツバキ・ナカシマ 6464）
  - 底打ち: 直近60日の安値をつけたのが直近15営業日以内で、今の終値はその安値より上
  - 陽線が出始めた: 直近5日のうち陽線（終値 > 始値）が3日以上で、最新の日も陽線。その前の10日は陽線が半分以下
  - 出来高は枯れつつも維持: 直近5日の平均出来高が
      ・売りのピーク（直近60日でいちばん出来高が多かった5日間。その間に株価が5%以上下げていた）の70%以下（枯れつつある）
      ・1年の1日の出来高の中央値の1.2倍以上（冷めきらず、少ない量でも集められている）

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
import math
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

# ---- 下げ続けている ----
YEAR = 250  # 1年（営業日）
FROM_HIGH = 0.25  # 1年の高値からこの割合以上下
MA_DAYS = 60  # この日数の移動平均（60日線）が
MA_SLOPE_DAYS = 20  # この営業日数前より下がっている（下向き）

# ---- A. 売り枯れからの底打ち ----
A_LOW_DAYS = 60  # この期間の安値を「底」とする
A_LOW_RECENT = 15  # 底をつけたのがこの営業日数以内（最近底を打った）
A_UP_WINDOW = 5  # 直近この日数のうち
A_UP_MIN = 3  # 陽線がこの日数以上（最新の日も陽線）
A_PRIOR_WINDOW = 10  # その前のこの日数は
A_PRIOR_UP_MAX = 0.5  # 陽線がこの割合以下（陽線が「出始めた」）
A_PEAK_DAYS = 5  # 売りのピーク: 直近60日で、この日数の平均出来高がいちばん多かった期間
A_PEAK_DROP = -0.05  # 売りのピークの間に、株価がこの割合以上下げている（出来高が膨らんだのは売り）
A_FROM_PEAK = 0.70  # 直近5日の平均出来高が、売りのピークのこの倍率以下（枯れつつある）
A_KEEP_VOL = 1.2  # 直近5日の平均出来高が、1年の1日の出来高の中央値のこの倍率以上（冷めきっていない）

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
    fund: object = None  # fundamentals.Fundamentals（決算データがなければ None）
    fatal: list = field(default_factory=list)  # 致命的なファンダの問題
    concerns: list = field(default_factory=list)  # 致命的ではない懸念
    news: object = None  # tdnet.News（直近30日の開示）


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
    """A. 売り枯れからの底打ちなら、その中身。"""
    df = _frame(df)
    if len(df) < A_LOW_DAYS + A_UP_WINDOW + A_PRIOR_WINDOW:
        return None
    # 底打ち
    window = df.tail(A_LOW_DAYS)
    low_day = window["Low"].idxmin()
    low = float(window["Low"].min())
    if window.index.get_loc(low_day) < A_LOW_DAYS - A_LOW_RECENT or not df["Close"].iloc[-1] > low:
        return None
    # 陽線が出始めた
    up = (df["Close"] > df["Open"]).to_numpy()
    recent_up = int(up[-A_UP_WINDOW:].sum())
    prior_up = float(up[-A_UP_WINDOW - A_PRIOR_WINDOW:-A_UP_WINDOW].mean())
    if not (up[-1] and recent_up >= A_UP_MIN and prior_up <= A_PRIOR_UP_MAX):
        return None
    # 出来高は枯れつつも維持
    roll = df["Volume"].tail(A_LOW_DAYS).rolling(A_PEAK_DAYS).mean()
    peak, peak_end = float(roll.max()), roll.idxmax()
    end_i = df.index.get_loc(peak_end)
    if end_i >= len(df) - A_UP_WINDOW:  # ピークが直近5日にかかっている（まだ減っていない）
        return None
    peak_move = df["Close"].iloc[end_i] / df["Close"].iloc[max(end_i - A_PEAK_DAYS, 0)] - 1
    if peak_move > A_PEAK_DROP:  # ピークは売りではない
        return None
    recent_vol = float(df["Volume"].tail(A_UP_WINDOW).mean())
    year_med = float(df["Volume"].tail(YEAR).median())
    from_peak = recent_vol / peak if peak > 0 else float("inf")
    vs_year = recent_vol / year_med if year_med > 0 else 0.0
    if not (from_peak <= A_FROM_PEAK and vs_year >= A_KEEP_VOL):
        return None
    return dict(up_days=recent_up, gain=float(df["Close"].iloc[-1] / df["Close"].iloc[-A_UP_WINDOW - 1] - 1),
                bottom_day=low_day, from_bottom=float(df["Close"].iloc[-1] / low - 1), peak_day=peak_end,
                peak_move=float(peak_move), from_peak=float(from_peak), vs_year=float(vs_year))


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


KIND = {"A": "A. 売り枯れからの底打ち", "B": "B. 出来高だけ急増"}


def _link(h: Hit) -> str:
    """表の銘柄名。クリックすると下のファンダに飛ぶ。"""
    return f"[{h.code} {h.name}](#f{h.code})"


def _verdict(h: Hit) -> str:
    if h.fund is None:
        return "データなし"
    return (h.fund.verdict or "-") + (" ⚠" if h.fatal else "")


def _p(x: float, fmt: str = "+.0%") -> str:
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else format(x, fmt)


def _oku(x: float) -> str:
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x / 1e8:,.1f}"


def fund_block(h: Hit, kinds: list[str]) -> list[str]:
    """1銘柄のファンダのまとめ（表から飛んでくる先）。"""
    lines = [f'<a id="f{h.code}"></a>', "", f"### {h.code} {h.name}（{'・'.join(KIND[k] for k in kinds)}）", ""]
    f = h.fund
    if f is None:
        lines += ["- 決算データが取れなかった。決算短信で確かめる"]
    else:
        lines += [
            f"- **直近の決算（{f.period}）**: {f.verdict or '-'}。売上 {_p(f.rev_yoy)}・営業利益 {_p(f.op_yoy)}（前年同期比）、"
            f"営業利益率 {_p(f.margin, '.1%')}",
            f"- **値段**: PER {_p(f.per, '.1f')}倍・PBR {_p(f.pbr, '.2f')}倍・時価総額 {_oku(f.market_cap)}億円",
            f"- **良い点**: {' / '.join(f.positives) or 'なし'}",
            f"- **懸念**: {' / '.join(h.concerns) or 'なし'}",
            f"- **致命的な問題**: {'⚠ ' + ' / '.join(h.fatal) if h.fatal else 'なし'}",
        ]
    n = h.news
    if n is not None:
        parts = []
        if n.earnings is not None:
            parts.append(f"決算発表 {n.earnings:%m/%d}")
        if n.bad:
            parts.append("悪材料 " + "・".join(n.bad))
        if n.good:
            parts.append("好材料 " + "・".join(n.good))
        if n.revision is not None:
            parts.append(f"業績予想の修正 {n.revision:%m/%d}（上か下かは開示で確認）")
        lines.append(f"- **直近30日の開示（TDnet）**: {' / '.join(parts) or 'なし'}")
    if f is not None and not f.quarters.empty:
        q = f.quarters.tail(5)
        lines += ["", "| 決算期末 | 売上（億円） | 営業利益（億円） | 純利益（億円） |", "|---|--:|--:|--:|"]
        for day, r in q.iterrows():
            lines.append(f"| {day:%Y/%m} | {_oku(r.get('revenue'))} | {_oku(r.get('op'))} | {_oku(r.get('net'))} |")
    back = "list-a" if "A" in kinds else "list-b"
    lines += ["", f"[↑ 表に戻る](#{back})", ""]
    return lines


def _a_table(rows: list[Hit]) -> list[str]:
    lines = ["| 銘柄（クリックでファンダ） | 決算 | 終値 | 直近5日の陽線 | 5日の騰落 | 底の日 | 底から | 売りのピーク（その間の騰落） "
             "| 直近5日の出来高（ピーク比） | 直近5日の出来高（1年の中央値比） | 1年の高値から | 売買代金（60日平均） | 買残/上場 |",
             "|---|---|--:|--:|--:|---|--:|---|--:|--:|--:|--:|--:|"]
    for h in rows:
        d = h.detail
        lines.append(f"| {_link(h)} | {_verdict(h)} | {h.close:,.0f} | {d['up_days']}日 | {d['gain']:+.1%} | {d['bottom_day']:%m/%d} "
                     f"| {d['from_bottom']:+.1%} | {d['peak_day']:%m/%d}まで（{d['peak_move']:+.0%}） | {d['from_peak']:.0%} "
                     f"| {d['vs_year']:.1f}倍 | {h.from_high:+.0%} | {h.turnover / 1e8:,.2f}億円 | {_ratio(h.buy_ratio)} |")
    return lines


def build(a: list[Hit], b: list[Hit], now: pd.Timestamp, day: pd.Timestamp, scanned: int, bottoms: int) -> str:
    lines = [
        "# 大底の異常",
        "",
        f"更新: {now:%Y-%m-%d %H:%M}（日本時間）　{day:%Y-%m-%d} の終値まで。対象 {scanned:,} 銘柄のうち、下げ続けている（1年の高値から"
        f"{FROM_HIGH:.0%}以上下・60日線が下向き）のは {bottoms:,} 銘柄。そのうち、いつもと違う動きが出たもの。",
        "",
        '<a id="list-a"></a>',
        "",
        f"## A. 売り枯れからの底打ち（{len(a)} 銘柄）",
        "",
        "急落の売りで膨らんだ出来高が細り、最近底をつけて陽線が出始めた。出来高は冷めきらず、少ない量でも集められている。"
        "模範は 2026/12 のツバキ・ナカシマ（6464）。5日の騰落のマイナスが大きい順。",
        "",
    ]
    lines += _a_table(a) if a else ["なし"]
    lines += [
        "",
        '<a id="list-b"></a>',
        "",
        f"## B. 出来高だけ急増（{len(b)} 銘柄）",
        "",
        "値動きは変わらないのに、出来高だけが急に増えた。大きな売り買いがぶつかって値が動いていない。大口の買い集め（または売り抜け）の可能性。"
        "出来高の増え方が大きい順。",
        "",
    ]
    if b:
        lines += ["| 銘柄（クリックでファンダ） | 決算 | 終値 | 出来高が増えた日 | 出来高（直前20日比） | 直近3日の騰落 | その日の値幅（ふだん比） | その日の実体 "
                  "| 60日線の傾き（20日で） | 1年の高値から | 売買代金（60日平均） | 買残/上場 |",
                  "|---|---|--:|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
        for h in b:
            d = h.detail
            lines.append(f"| {_link(h)} | {_verdict(h)} | {h.close:,.0f} | {d['spike_day']:%m/%d} | {d['spike']:.1f}倍 | {d['move']:+.1%} "
                         f"| {d['spike_range']:.1f}倍 | {d['spike_body']:.1%} | {h.ma_slope:+.1%} | {h.from_high:+.0%} "
                         f"| {h.turnover / 1e8:,.2f}億円 | {_ratio(h.buy_ratio)} |")
    else:
        lines.append("なし")
    lines += [
        "",
        "## ファンダ（表の銘柄名をクリックすると、ここに飛ぶ）",
        "",
        "決算は Yahoo Finance の四半期決算（前年同期と比べた評価・PER・PBR は最新の株価で計算）、開示は TDnet の直近30日の表題から。"
        "小型株は数字の誤りや反映の遅れがあるので、決算短信で確かめる。",
        "",
    ]
    order = list(dict.fromkeys(h.code for h in a + b))
    by_code = {h.code: h for h in a + b}
    for code in order:
        kinds = [k for k, rows in (("A", a), ("B", b)) if any(h.code == code for h in rows)]
        lines += fund_block(by_code[code], kinds)
    lines += [
        "## 条件",
        "",
        f"- **下げ続けている**: 終値が1年の高値から{FROM_HIGH:.0%}以上下で、{MA_DAYS}日線が{MA_SLOPE_DAYS}営業日前より低い（下向き）。"
        "1年の安値の近くである必要はない",
        f"- **A. 売り枯れからの底打ち**: 直近{A_LOW_DAYS}日の安値をつけたのが直近{A_LOW_RECENT}営業日以内で、今の終値はその安値より上（底打ち）。"
        f"直近{A_UP_WINDOW}日のうち陽線が{A_UP_MIN}日以上で最新の日も陽線、その前の{A_PRIOR_WINDOW}日は陽線が{A_PRIOR_UP_MAX:.0%}以下（陽線が出始めた）。"
        f"直近{A_UP_WINDOW}日の平均出来高が、売りのピーク（直近{A_LOW_DAYS}日でいちばん出来高が多かった{A_PEAK_DAYS}日間で、その間に株価が"
        f"{-A_PEAK_DROP:.0%}以上下げていた）の{A_FROM_PEAK:.0%}以下（枯れつつある）で、1年の1日の出来高の中央値の{A_KEEP_VOL:g}倍以上"
        "（冷めきっていない）",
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


def attach_fundamentals(hits: list[Hit], bars: dict, now: pd.Timestamp, log=print) -> None:
    """銘柄ごとに決算データ（分割を補正）と直近30日の開示を付ける。"""
    from . import core, tdnet
    from .__main__ import get_funds

    codes = list(dict.fromkeys(h.code for h in hits))
    funds = get_funds(codes, now)
    disclosures = tdnet.load(now, log=log)
    for h in hits:
        q = core.adjust_splits(funds.get(h.code), bars[h.code].attrs.get("splits", []))
        h.fund, h.fatal, h.concerns = core.judge(q, h.close, now)
        h.news = tdnet.classify(disclosures, h.code)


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
    a.sort(key=lambda h: h.detail["gain"])  # 5日の騰落のマイナスが大きい順
    attach_fundamentals(a + b, bars, now, log)
    b.sort(key=lambda h: -h.detail["spike"])
    OUT.write_text(build(a, b, now, day, len(closes), len(bottoms)), encoding="utf-8")
    hist = Path("data/screener")
    hist.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"kind": h.kind, "code": h.code, "name": h.name, "close": h.close, "ma_slope": round(h.ma_slope, 4),
                   "from_high": round(h.from_high, 4), "buy_ratio": h.buy_ratio, "turnover": round(h.turnover),
                   **{k: (v.date() if isinstance(v, pd.Timestamp) else v if isinstance(v, str) else round(v, 4))
                      for k, v in h.detail.items()}}
                  for h in a + b]).to_csv(hist / f"bottom_{day:%Y%m%d}.csv", index=False)
    log(f"大底の異常: A 売り枯れからの底打ち {len(a)} 銘柄・B 出来高だけ急増 {len(b)} 銘柄 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
