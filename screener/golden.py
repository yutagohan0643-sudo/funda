"""ゴールデン（上放れ前夜の銘柄探し）：値動きが煮詰まり、MACD がマイナス圏でゴールデンクロスしそうな銘柄を、
条件がどれだけ揃っているかの点数順に並べる。

点数（100点満点）。1・2 を重く見る
  1. EMA の収縮（30点）: EMA5・EMA20・EMA60 の幅。株価の3%以内で満点、6%で0点。10営業日前より広がっていたら7割
  2. ロウソク足の収縮（30点）: 直近5日の値幅（高値−安値）÷ 直近60日の平均。80%以下で満点、120%で0点。
     終値が EMA20 から離れているほど減らす（±3%以内はそのまま、±6%で0点）
  3. MACD（15点）: MACD・シグナルともマイナス圏で、あと3日以内にゴールデンクロスしそう（または2日以内にした直後）なら満点。
     差は縮んでいるがあと10日以内なら6割、縮み始めたばかりなら3割。プラス圏は0点
  4. ボリンジャーバンドの収縮（15点）: 幅（±2σ ÷ 20日線）が直近120日の中で下から20%以内で満点、60%で0点。5日前より広ければ8割
  5. 上向き（10点）: 終値が20日線より上で半分、EMA5 が前日より上がっていて半分
絞り込み（満たさない銘柄は並べない）
  - 出来高: 直近3か月（63営業日）に、1日の出来高が100万株を超えた日がある
  - 信用買残: 上場株数の10%以下（JPX の上場比）

流れ: Yahoo の spark で全銘柄の終値（1年分）をまとめて取り、終値だけで決まる点を出す →
ロウソク足の点が満点だったとしたときの点数の上位 400 銘柄だけ日足（高値・安値・出来高）を取り、残りの点と出来高を確かめる →
上位 50 銘柄を screener/ゴールデン.md に、点数のついた全銘柄を data/screener/golden_YYYYMMDD.csv に出す。
判定の基準値はこのファイルの上の方にまとめてある。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

# ---- 点の配分（合計100） ----
WEIGHTS = {"ema": 30, "candle": 30, "macd": 15, "bb": 15, "up": 10}

# ---- 1. EMA の収縮 ----
EMAS = (5, 20, 60)
EMA_FULL, EMA_ZERO = 0.03, 0.06  # EMA の幅が株価のこの割合以内で満点、ここで0点
EMA_NARROW_DAYS = 10  # この営業日数前より広がっていたら
EMA_WIDENING = 0.7  # 点をこの倍率にする

# ---- 2. ロウソク足の収縮 ----
CANDLE_FULL, CANDLE_ZERO = 0.80, 1.20  # 直近5日の値幅 ÷ 60日平均。ここ以下で満点、ここで0点
NEAR_FULL, NEAR_ZERO = 0.03, 0.06  # 終値と EMA20 の離れ。ここ以内はそのまま、ここで0点

# ---- 3. MACD ----
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
HIST_RISING = 3  # ヒストグラム（MACD − シグナル）がこの日数続けて上がっている
CROSS_WITHIN = 3  # あと何日以内にクロスしそうなら満点
CROSS_LATER = 10  # あと何日以内なら6割
CROSSED_WITHIN = 2  # 直近この日数以内にクロスしたものも満点（クロス直後）

# ---- 4. ボリンジャーバンドの収縮 ----
BB_PERIOD, BB_SIGMA = 20, 2.0
BB_LOOKBACK = 120  # 幅を比べる期間
BB_FULL, BB_ZERO = 0.20, 0.60  # 期間の中で下からこの順位以内で満点、ここで0点
BB_NARROW_DAYS = 5  # この営業日数前より広ければ
BB_WIDENING = 0.8  # 点をこの倍率にする

# ---- 絞り込み ----
VOLUME_DAYS = 63  # 直近3か月
VOLUME_MIN = 1_000_000  # この期間に1日の出来高がこれを超えた日がある
MAX_BUY_RATIO = 0.10  # 信用買残が上場株数のこの割合以下

PRE_N = 400  # 日足を取る銘柄数（ロウソク足が満点だったとしたときの点数の上位）
TOP = 50  # ゴールデン.md に載せる銘柄数
OUT = Path("screener/ゴールデン.md")
CLOSE_TIME = (15, 30)  # これより前に動かしたときは、まだ途中の当日の足を使わない（日本時間）


@dataclass
class Golden:
    code: str
    name: str
    close: float
    score: float
    parts: dict[str, float]  # 条件ごとの達成度（0〜1）
    ema_spread: float
    candle_ratio: float
    near_ema20: float  # 終値の EMA20 からの離れ
    macd_state: str
    bb_pctl: float  # 直近120日の中でのボリンジャーの幅の順位（0 = いちばん狭い）
    max_volume: float
    buy_ratio: float


def _lin(x: float, full: float, zero: float) -> float:
    """x が full 以下で1、zero 以上で0、その間はまっすぐ下がる。"""
    if x != x:
        return 0.0
    return float(np.clip((zero - x) / (zero - full), 0, 1))


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series]:
    fast = close.ewm(span=MACD_FAST, adjust=False).mean()
    slow = close.ewm(span=MACD_SLOW, adjust=False).mean()
    line = fast - slow
    return line, line.ewm(span=MACD_SIGNAL, adjust=False).mean()


def cross_state(line: pd.Series, sig: pd.Series, within: int = CROSS_WITHIN) -> tuple[str, float] | None:
    """マイナス圏でのゴールデンクロスの「前夜」（あと within 日以内）か「直後」なら (状態, 日数)。どちらでもなければ None。"""
    hist = line - sig
    if len(hist) < HIST_RISING + CROSSED_WITHIN + 2:
        return None
    if line.iloc[-1] >= 0 or sig.iloc[-1] >= 0:
        return None
    for k in range(1, CROSSED_WITHIN + 1):  # クロス直後: ヒストグラムがマイナスからプラスに変わった
        if hist.iloc[-k] > 0 and hist.iloc[-k - 1] <= 0 and (hist.iloc[-k:] > 0).all():
            return (f"{k - 1}日前にクロス" if k > 1 else "最新の日にクロス"), -(k - 1)
    if hist.iloc[-1] >= 0:
        return None
    steps = hist.diff().iloc[-HIST_RISING:]
    if not (steps > 0).all():
        return None
    days = -hist.iloc[-1] / steps.mean()
    if days > within:
        return None
    return f"あと約{max(1, math.ceil(days))}日でクロス", days


def macd_part(c: pd.Series) -> tuple[float, str]:
    line, sig = macd(c)
    if line.iloc[-1] >= 0 or sig.iloc[-1] >= 0:
        return 0.0, "プラス圏"
    st = cross_state(line, sig, CROSS_WITHIN)
    if st:
        return 1.0, st[0]
    st = cross_state(line, sig, CROSS_LATER)
    if st:
        return 0.6, st[0]
    hist = line - sig
    if hist.iloc[-1] < 0 and hist.iloc[-1] > hist.iloc[-2]:
        return 0.3, "マイナス圏で差が縮み始め"
    return 0.0, "マイナス圏で差が開いている"


def close_parts(c: pd.Series) -> dict | None:
    """終値だけで決まる点（①EMA・③MACD・④ボリンジャー・⑤上向き）と、②に使う EMA20 からの離れ。"""
    c = c.dropna()
    if len(c) < BB_LOOKBACK + BB_PERIOD:
        return None
    ema = {n: c.ewm(span=n, adjust=False).mean() for n in EMAS}
    both = pd.concat(ema.values(), axis=1)
    spread = (both.max(axis=1) - both.min(axis=1)) / c
    p_ema = _lin(spread.iloc[-1], EMA_FULL, EMA_ZERO)
    if not spread.iloc[-1] < spread.iloc[-1 - EMA_NARROW_DAYS]:
        p_ema *= EMA_WIDENING
    near = abs(c.iloc[-1] / ema[20].iloc[-1] - 1)
    p_macd, state = macd_part(c)
    ma = c.rolling(BB_PERIOD).mean()
    sd = c.rolling(BB_PERIOD).std(ddof=0)
    width = (2 * BB_SIGMA * sd / ma).dropna()
    pctl = float((width.tail(BB_LOOKBACK) < width.iloc[-1]).mean())
    p_bb = _lin(pctl, BB_FULL, BB_ZERO)
    if not width.iloc[-1] < width.iloc[-1 - BB_NARROW_DAYS]:
        p_bb *= BB_WIDENING
    p_up = 0.5 * (c.iloc[-1] > ma.iloc[-1]) + 0.5 * (ema[5].iloc[-1] > ema[5].iloc[-2])
    return dict(parts={"ema": p_ema, "macd": p_macd, "bb": p_bb, "up": float(p_up)},
                ema_spread=float(spread.iloc[-1]), near_ema20=float(c.iloc[-1] / ema[20].iloc[-1] - 1),
                near_part=_lin(near, NEAR_FULL, NEAR_ZERO), macd_state=state, bb_pctl=pctl)


def score(parts: dict[str, float]) -> float:
    return float(sum(WEIGHTS[k] * parts.get(k, 0.0) for k in WEIGHTS))


def upper_bound(r: dict) -> float:
    """ロウソク足の値幅が満点だったとしたときの点数（日足を取る銘柄を選ぶのに使う）。"""
    return score({**r["parts"], "candle": r["near_part"]})


def bar_parts(df: pd.DataFrame, near_part: float) -> dict | None:
    """日足で決まる②ロウソク足の点と、出来高の絞り込み。出来高が足りなければ None。"""
    df = df.dropna(subset=["High", "Low", "Close"])
    if len(df) < 60:
        return None
    max_vol = float(df["Volume"].tail(VOLUME_DAYS).max())
    if not max_vol > VOLUME_MIN:
        return None
    rng = (df["High"] - df["Low"]) / df["Close"]
    ratio = float(rng.tail(5).mean() / rng.tail(60).mean())
    return dict(candle=_lin(ratio, CANDLE_FULL, CANDLE_ZERO) * near_part, candle_ratio=ratio, max_volume=max_vol)


def mark(p: float) -> str:
    return "◎" if p >= 0.9 else "○" if p >= 0.6 else "△" if p > 0 else "×"


def build(ranked: list[Golden], now: pd.Timestamp, day: pd.Timestamp, scanned: int, top: int = TOP) -> str:
    full = sum(all(p >= 0.9 for p in g.parts.values()) for g in ranked)
    lines = [
        "# ゴールデン（上放れ前夜の銘柄）",
        "",
        f"更新: {now:%Y-%m-%d %H:%M}（日本時間）　{day:%Y-%m-%d} の終値まで。対象 {scanned:,} 銘柄（信用買残10%以下）から、"
        f"出来高の条件も満たす **{len(ranked)} 銘柄** に点数をつけ、上位 {min(top, len(ranked))} 銘柄を載せる。"
        f"5つの条件がすべて ◎ の銘柄は {full} 銘柄。",
        "",
        "値動き（ロウソク足・EMA・ボリンジャーバンド）が煮詰まり、MACD がマイナス圏でゴールデンクロスしそうな銘柄ほど点が高い。"
        "①EMA と ②ロウソク足の収縮を重く見る（各30点）。◎ 満たす・○ ほぼ満たす・△ 少し・× 満たさない。",
        "",
        "| 順位 | 銘柄 | 点 | ①EMA | ②ロウソク足 | ③MACD | ④ボリンジャー | ⑤上向き | EMA の幅 | 値幅の縮み | EMA20 から | MACD の状態 "
        "| ボリンジャーの幅（120日で下から） | 3か月の最大出来高 | 買残/上場 |",
        "|--:|---|--:|:-:|:-:|:-:|:-:|:-:|--:|--:|--:|---|--:|--:|--:|",
    ]
    for i, g in enumerate(ranked[:top], 1):
        p = g.parts
        lines.append(
            f"| {i} | {g.code} {g.name} | **{g.score:.0f}** | {mark(p['ema'])} | {mark(p['candle'])} | {mark(p['macd'])} "
            f"| {mark(p['bb'])} | {mark(p['up'])} | {g.ema_spread:.1%} | {g.candle_ratio:.0%} | {g.near_ema20:+.1%} "
            f"| {g.macd_state} | {g.bb_pctl:.0%} | {g.max_volume / 1e4:,.0f}万株 | {g.buy_ratio:.1%} |"
        )
    w = WEIGHTS
    lines += [
        "",
        "## 点数のつけ方（100点満点）",
        "",
        f"1. **EMA の収縮（{w['ema']}点）**: EMA5・EMA20・EMA60 の幅が株価の{EMA_FULL:.0%}以内で満点、{EMA_ZERO:.0%}で0点。"
        f"{EMA_NARROW_DAYS}営業日前より広がっていたら{EMA_WIDENING:.0%}",
        f"2. **ロウソク足の収縮（{w['candle']}点）**: 直近5日の値幅（高値−安値）が60日平均の{CANDLE_FULL:.0%}以下で満点、"
        f"{CANDLE_ZERO:.0%}で0点。終値が EMA20 から ±{NEAR_FULL:.0%}を超えて離れるほど減らす（±{NEAR_ZERO:.0%}で0点）",
        f"3. **MACD（{w['macd']}点）**: MACD（{MACD_FAST}・{MACD_SLOW}・{MACD_SIGNAL}）とシグナルがマイナス圏で、"
        f"あと{CROSS_WITHIN}日以内にゴールデンクロスしそう（または{CROSSED_WITHIN}日以内にした直後）なら満点。"
        f"差は縮んでいるがあと{CROSS_LATER}日以内なら6割、縮み始めたばかりなら3割。プラス圏は0点",
        f"4. **ボリンジャーバンドの収縮（{w['bb']}点）**: 幅（±{BB_SIGMA:g}σ ÷ 20日線）が直近{BB_LOOKBACK}日で下から"
        f"{BB_FULL:.0%}以内で満点、{BB_ZERO:.0%}で0点。{BB_NARROW_DAYS}営業日前より広ければ{BB_WIDENING:.0%}",
        f"5. **上向き（{w['up']}点）**: 終値が20日線より上で半分、EMA5 が前日より上がっていて半分",
        "",
        f"絞り込み: 直近3か月に1日の出来高が{VOLUME_MIN / 1e4:,.0f}万株を超えた日がある・信用買残が上場株数の{MAX_BUY_RATIO:.0%}以下。",
        "",
        "## 見方",
        "",
        "- 収縮のあとは上にも下にも大きく動きやすい。上抜け（ボリンジャーの +2σ 超え・出来高の増加）を確かめてから入るのが安全",
        "- 「あと約N日でクロス」は、直近3日のヒストグラムの縮み方が続いた場合の目安",
        "- 決算・開示の中身は見ていない。売られすぎランキングや、決算の候補と合わせて確かめる",
        "",
        "点数のついた全銘柄は `data/screener/golden_YYYYMMDD.csv`。基準値は `screener/golden.py` の上の方。",
        "",
    ]
    return "\n".join(lines)


def settled_day(now: pd.Timestamp) -> pd.Timestamp:
    """値が確定している最後の日。大引け（15:30）より前なら前日まで（当日の足はまだ途中）。"""
    today = now.normalize()
    return today if (now.hour, now.minute) >= CLOSE_TIME else today - pd.Timedelta(days=1)


def main() -> int:
    from . import names, store
    from .__main__ import fresh_bars, latest_day, log, spark_closes, universe

    now = pd.Timestamp.now(tz="Asia/Tokyo").tz_localize(None)
    _, uni = universe(store.DAILY_DIR)
    uni = uni[uni["buy_ratio"] <= MAX_BUY_RATIO]
    log(f"ゴールデン: 信用買残が{MAX_BUY_RATIO:.0%}以下の {len(uni):,} 銘柄を対象にする")
    closes = spark_closes(list(uni.index), rng="1y")
    cutoff = settled_day(now)
    closes = {k: c[c.index <= cutoff] for k, c in closes.items()}
    day = latest_day(closes)
    closes = {k: c[c.index <= day] for k, c in closes.items()}  # 全銘柄を同じ日までにそろえる
    first = {code: r for code, c in closes.items() if len(c) and c.index[-1] >= day and (r := close_parts(c))}
    pre = sorted(first, key=lambda k: -upper_bound(first[k]))[:PRE_N]
    log(f"ゴールデン: 終値で点をつけた {len(first):,} 銘柄のうち、上位 {len(pre)} 銘柄の日足を確かめる")
    bars = {k: df[df.index <= day] for k, df in fresh_bars(pre, day).items()}
    jp = names.get(pre, log=log)
    ranked = []
    for code in pre:
        df, r = bars.get(code), first[code]
        if df is None:
            continue
        b = bar_parts(df, r["near_part"])
        if b is None:
            continue
        parts = {**r["parts"], "candle": b["candle"]}
        ranked.append(Golden(code=code, name=jp.get(code, df.attrs.get("name", code)), close=float(df["Close"].iloc[-1]),
                             score=score(parts), parts=parts, ema_spread=r["ema_spread"], candle_ratio=b["candle_ratio"],
                             near_ema20=r["near_ema20"], macd_state=r["macd_state"], bb_pctl=r["bb_pctl"],
                             max_volume=b["max_volume"], buy_ratio=float(uni.loc[code, "buy_ratio"])))
    from .core import NOT_STOCK

    ranked = [g for g in ranked if not any(w in g.name for w in NOT_STOCK)]  # REIT・インフラファンドなど
    ranked.sort(key=lambda g: -g.score)
    OUT.write_text(build(ranked, now, day, len(closes)), encoding="utf-8")
    hist = Path("data/screener")
    hist.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"rank": i + 1, "code": g.code, "name": g.name, "close": g.close, "score": round(g.score, 1),
                   **{f"p_{k}": round(v, 2) for k, v in g.parts.items()}, "ema_spread": round(g.ema_spread, 4),
                   "candle_ratio": round(g.candle_ratio, 3), "near_ema20": round(g.near_ema20, 4), "macd_state": g.macd_state,
                   "bb_pctl": round(g.bb_pctl, 3), "max_volume": g.max_volume, "buy_ratio": g.buy_ratio}
                  for i, g in enumerate(ranked)]).to_csv(hist / f"golden_{day:%Y%m%d}.csv", index=False)
    log(f"ゴールデン: {len(ranked)} 銘柄に点数 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
