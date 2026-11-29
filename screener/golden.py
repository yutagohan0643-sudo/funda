"""ゴールデン（上放れ前夜の銘柄探し）：値動きが煮詰まり、MACD がマイナス圏でゴールデンクロスしそうな銘柄。

条件（すべて満たす銘柄だけ）
  1. EMA の収縮: EMA5・EMA20・EMA60 の幅（いちばん上と下の差）が株価の3%以内で、10営業日前より狭まっている
  2. ロウソク足の収縮: 直近5日の値幅（高値−安値）の平均が、直近60日の平均の80%以下。終値は EMA20 から ±3%以内
  3. MACD: MACD・シグナルとも0より下（マイナス圏）で、
       - クロス前: MACD がシグナルの下にいて、差（ヒストグラム）が3日続けて縮み、今のペースならあと3日以内に追いつく
       - クロス直後: 直近2日以内にゴールデンクロスした
  4. ボリンジャーバンドの収縮: 幅（+2σ と −2σ の差 ÷ 20日線）が、直近120日の中で下から20%以内で、5日前より狭い
  5. 上向きへの切り替わり: 終値が20日線（ボリンジャーの真ん中）より上で、EMA5 が前日より上がっている
  6. 出来高: 直近3か月（63営業日）に、1日の出来高が100万株を超えた日がある
  7. 信用買残: 上場株数の10%以下（JPX の上場比）

流れ: Yahoo の spark で全銘柄の終値（1年分）をまとめて取り、終値だけで決まる 1・3・4・5 でふるう →
残った銘柄の日足（高値・安値・出来高）を取り、2・6 と全条件を確かめる → screener/ゴールデン.md
判定の基準値はこのファイルの上の方にまとめてある。
"""

from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

EMAS = (5, 20, 60)
EMA_SPREAD = 0.03  # EMA5・20・60 の幅が株価のこの割合以内
EMA_NARROW_DAYS = 10  # この営業日数前より EMA の幅が狭まっている
CANDLE_SHRINK = 0.80  # 直近5日の値幅の平均が、直近60日の平均のこの倍率以下
CANDLE_NEAR = 0.90  # 「惜しい」: ロウソク足の収縮だけが足りない（この倍率以下）銘柄も別の表に出す
CLOSE_NEAR_EMA = 0.03  # 終値が EMA20 からこの割合以内
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
HIST_RISING = 3  # ヒストグラム（MACD − シグナル）がこの日数続けて上がっている
CROSS_WITHIN = 3  # 今のペースで、あと何日以内にクロスしそうなら拾うか
CROSSED_WITHIN = 2  # 直近この日数以内にクロスしたものも拾う（クロス直後）
BB_PERIOD, BB_SIGMA = 20, 2.0
BB_LOOKBACK = 120  # ボリンジャーの幅を比べる期間
BB_PCTL = 0.20  # 幅がこの期間の中で下からこの割合以内
BB_NARROW_DAYS = 5  # この営業日数前より幅が狭い
VOLUME_DAYS = 63  # 直近3か月
VOLUME_MIN = 1_000_000  # この期間に1日の出来高がこれを超えた日がある
MAX_BUY_RATIO = 0.10  # 信用買残が上場株数のこの割合以下
OUT = Path("screener/ゴールデン.md")


@dataclass
class Golden:
    code: str
    name: str
    close: float
    state: str  # 「あと約N日でクロス」「N日前にクロス」
    days: float  # クロスまでの日数（マイナスはクロス後の日数）
    macd: float
    signal: float
    ema_spread: float
    bb_width: float
    bb_pctl: float  # 直近120日の中での幅の順位（0 = いちばん狭い）
    candle_ratio: float  # 直近5日の値幅 ÷ 直近60日の値幅
    max_volume: float
    buy_ratio: float
    above_mid: float  # 終値の20日線からの位置


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series]:
    fast = close.ewm(span=MACD_FAST, adjust=False).mean()
    slow = close.ewm(span=MACD_SLOW, adjust=False).mean()
    line = fast - slow
    return line, line.ewm(span=MACD_SIGNAL, adjust=False).mean()


def cross_state(line: pd.Series, sig: pd.Series) -> tuple[str, float] | None:
    """マイナス圏でのゴールデンクロスの「前夜」か「直後」なら (状態, 日数)。どちらでもなければ None。"""
    hist = line - sig
    if len(hist) < HIST_RISING + CROSSED_WITHIN + 2:
        return None
    if line.iloc[-1] >= 0 or sig.iloc[-1] >= 0:
        return None
    # クロス直後: 直近 CROSSED_WITHIN 日以内に、ヒストグラムがマイナスからプラスに変わった
    for k in range(1, CROSSED_WITHIN + 1):
        if hist.iloc[-k] > 0 and hist.iloc[-k - 1] <= 0 and (hist.iloc[-k:] > 0).all():
            return f"{k - 1}日前にクロス" if k > 1 else "最新の日にクロス", -(k - 1)
    if hist.iloc[-1] >= 0:
        return None
    steps = hist.diff().iloc[-HIST_RISING:]
    if not (steps > 0).all():
        return None
    pace = steps.mean()
    days = -hist.iloc[-1] / pace
    if days > CROSS_WITHIN:
        return None
    return f"あと約{max(1, math.ceil(days))}日でクロス", days


def close_checks(c: pd.Series) -> dict | None:
    """終値だけで決まる条件（EMA の収縮・MACD・ボリンジャーの収縮・上向き）。満たさなければ None。"""
    c = c.dropna()
    if len(c) < BB_LOOKBACK + BB_PERIOD:
        return None
    ema = {n: c.ewm(span=n, adjust=False).mean() for n in EMAS}
    hi = pd.concat(ema.values(), axis=1).max(axis=1)
    lo = pd.concat(ema.values(), axis=1).min(axis=1)
    spread = (hi - lo) / c
    if not (spread.iloc[-1] <= EMA_SPREAD and spread.iloc[-1] < spread.iloc[-1 - EMA_NARROW_DAYS]):
        return None
    if abs(c.iloc[-1] / ema[20].iloc[-1] - 1) > CLOSE_NEAR_EMA:
        return None
    line, sig = macd(c)
    state = cross_state(line, sig)
    if state is None:
        return None
    ma = c.rolling(BB_PERIOD).mean()
    sd = c.rolling(BB_PERIOD).std(ddof=0)
    width = (2 * BB_SIGMA * sd / ma).dropna()
    recent = width.tail(BB_LOOKBACK)
    pctl = float((recent < width.iloc[-1]).mean())
    if not (pctl <= BB_PCTL and width.iloc[-1] < width.iloc[-1 - BB_NARROW_DAYS]):
        return None
    if not (c.iloc[-1] > ma.iloc[-1] and ema[5].iloc[-1] > ema[5].iloc[-2]):
        return None
    return dict(state=state[0], days=state[1], macd=float(line.iloc[-1]), signal=float(sig.iloc[-1]),
                ema_spread=float(spread.iloc[-1]), bb_width=float(width.iloc[-1]), bb_pctl=pctl,
                above_mid=float(c.iloc[-1] / ma.iloc[-1] - 1))


def bar_checks(df: pd.DataFrame, shrink: float = CANDLE_SHRINK) -> dict | None:
    """日足（高値・安値・出来高）で決まる条件（ロウソク足の収縮・出来高）。満たさなければ None。"""
    df = df.dropna(subset=["High", "Low", "Close"])
    if len(df) < 60:
        return None
    rng = (df["High"] - df["Low"]) / df["Close"]
    ratio = float(rng.tail(5).mean() / rng.tail(60).mean())
    if not ratio <= shrink:
        return None
    max_vol = float(df["Volume"].tail(VOLUME_DAYS).max())
    if not max_vol > VOLUME_MIN:
        return None
    return dict(candle_ratio=ratio, max_volume=max_vol)


def _table(rows: list[Golden]) -> list[str]:
    lines = [
        "| 銘柄 | 終値 | MACD | MACD / シグナル | EMA の幅 | ボリンジャーの幅（120日での順位） | 値幅の縮み | 20日線から | 3か月の最大出来高 | 買残/上場 |",
        "|---|--:|---|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for g in rows:
        lines.append(
            f"| {g.code} {g.name} | {g.close:,.0f} | {g.state} | {g.macd:,.1f} / {g.signal:,.1f} | {g.ema_spread:.1%} "
            f"| {g.bb_width:.1%}（下から{g.bb_pctl:.0%}） | {g.candle_ratio:.0%} | {g.above_mid:+.1%} "
            f"| {g.max_volume / 1e4:,.0f}万株 | {g.buy_ratio:.1%} |"
        )
    return lines


def build(found: list[Golden], now: pd.Timestamp, day: pd.Timestamp, scanned: int, passed_close: int,
          near: list[Golden] | None = None) -> str:
    lines = [
        "# ゴールデン（上放れ前夜の銘柄）",
        "",
        f"更新: {now:%Y-%m-%d %H:%M}（日本時間）　{day:%Y-%m-%d} の終値まで。対象 {scanned:,} 銘柄のうち、終値の条件を満たしたのは "
        f"{passed_close} 銘柄、日足・出来高・信用買残まで全部満たしたのは **{len(found)} 銘柄**。",
        "",
        "値動き（ロウソク足・EMA・ボリンジャーバンド）が煮詰まり、MACD がマイナス圏でゴールデンクロスしそうな（またはした直後の）銘柄。"
        "クロスに近い順。",
        "",
    ]
    lines += _table(found) if found else ["条件をすべて満たす銘柄はなし。"]
    if near:
        lines += ["", "## 惜しい銘柄（ロウソク足の収縮だけが足りない）", "",
                  f"ほかの条件（出来高・信用買残も含む）はすべて満たすが、直近5日の値幅が60日平均の{CANDLE_SHRINK:.0%}以下まで"
                  f"縮んでいない（{CANDLE_NEAR:.0%}以下）銘柄。値幅がもう少し縮めば候補に入る。", ""]
        lines += _table(near)
    lines += [
        "",
        "## 条件（すべて満たす銘柄だけ）",
        "",
        f"1. **EMA の収縮**: EMA5・EMA20・EMA60 の幅が株価の{EMA_SPREAD:.0%}以内で、{EMA_NARROW_DAYS}営業日前より狭い",
        f"2. **ロウソク足の収縮**: 直近5日の値幅（高値−安値）の平均が、直近60日の平均の{CANDLE_SHRINK:.0%}以下。"
        f"終値は EMA20 から ±{CLOSE_NEAR_EMA:.0%}以内",
        f"3. **MACD がマイナス圏でゴールデンクロスしそう**: MACD（{MACD_FAST}・{MACD_SLOW}・{MACD_SIGNAL}）とシグナルがともに0より下。"
        f"MACD がシグナルの下で、差が{HIST_RISING}日続けて縮み、今のペースならあと{CROSS_WITHIN}日以内に追いつく"
        f"（または直近{CROSSED_WITHIN}日以内にクロスした直後）",
        f"4. **ボリンジャーバンドの収縮**: 幅（±{BB_SIGMA:g}σ の差 ÷ 20日線）が直近{BB_LOOKBACK}日の中で下から{BB_PCTL:.0%}以内で、"
        f"{BB_NARROW_DAYS}営業日前より狭い",
        "5. **上向きへの切り替わり**: 終値が20日線（ボリンジャーの真ん中）より上で、EMA5 が前日より上がっている",
        f"6. **出来高**: 直近3か月に、1日の出来高が{VOLUME_MIN / 1e4:,.0f}万株を超えた日がある",
        f"7. **信用買残**: 上場株数の{MAX_BUY_RATIO:.0%}以下（JPX の上場比）",
        "",
        "## 見方",
        "",
        "- **MACD**: 「あと約N日でクロス」は、直近3日のヒストグラムの縮み方が続いた場合の目安。クロスせずに反落することもある",
        "- **ボリンジャーの幅**: 下からの順位が小さいほど、ここ半年でいちばん煮詰まっている",
        "- **値幅の縮み**: 直近5日の値幅が、ふだん（60日平均）の何%か。小さいほど値動きが小さくなっている",
        "- 収縮のあとは上にも下にも大きく動きやすい。上抜け（ボリンジャーの +2σ 超え・出来高の増加）を確かめてから入るのが安全",
        "- 決算・開示の中身は見ていない。売られすぎランキングや、決算の候補と合わせて確かめる",
        "",
        f"過去の結果は `data/screener/golden_YYYYMMDD.csv`。基準値は `screener/golden.py` の上の方。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    from . import store

    from . import names
    from .__main__ import daily_bars, log, spark_closes, universe

    now = pd.Timestamp.now(tz="Asia/Tokyo").tz_localize(None)
    _, uni = universe(store.DAILY_DIR)
    uni = uni[uni["buy_ratio"] <= MAX_BUY_RATIO]
    log(f"ゴールデン: 信用買残が{MAX_BUY_RATIO:.0%}以下の {len(uni):,} 銘柄を対象にする")
    closes = spark_closes(list(uni.index), rng="1y")
    day = max(c.index[-1] for c in closes.values() if len(c))
    first = {code: r for code, c in closes.items() if len(c) and c.index[-1] == day and (r := close_checks(c))}
    log(f"ゴールデン: 終値の条件を満たした {len(first)} 銘柄の日足を確かめる")
    bars = daily_bars(list(first))
    jp = names.get(list(first), log=log)
    found, near = [], []
    for code, r in first.items():
        df = bars.get(code)
        if df is None or df.empty or df.index[-1] < day:  # 日足が最新の日まで届かなければ判定しない
            continue
        b = bar_checks(df, CANDLE_NEAR)
        if b is None:
            continue
        item = Golden(code=code, name=jp.get(code, df.attrs.get("name", code)), close=float(df["Close"].iloc[-1]),
                      buy_ratio=float(uni.loc[code, "buy_ratio"]), **r, **b)
        (found if b["candle_ratio"] <= CANDLE_SHRINK else near).append(item)
    for rows in (found, near):
        rows.sort(key=lambda g: (g.days, g.bb_pctl))
    OUT.write_text(build(found, now, day, len(closes), len(first), near), encoding="utf-8")
    hist = Path("data/screener")
    hist.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([g.__dict__ for g in found]).to_csv(hist / f"golden_{day:%Y%m%d}.csv", index=False)
    log(f"ゴールデン: {len(found)} 銘柄 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
