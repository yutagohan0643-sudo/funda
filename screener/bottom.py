"""大底の異常：下げ続けていた銘柄に起きた「いつもと違う動き」を3つの型で探す。

大底の型（2027/1/1 にユーザーが決めた。どちらも「下げすぎていた」銘柄）
  - 探す元: 終値が1年の高値から20%以上下で、60日線が下向き
  - 下げすぎ: 底（直近60日の安値）の安値が週足13週線から25%以上下（必須。2027/1/2 にユーザーが決めた）。−35% より深いと ★
  - A. 底を固めて、安値が切り上がっている: 底が直近20営業日以内で、そのあと安値の切り上げ（下の「安値の切り上げ」）
  - B. 今まさに戻り始めて勢いがある: 底が直近20営業日以内で、直近3日が続けて陽線（終値 > 始値）
  - 時価総額300億円以下。両方に当てはまれば両方の表に出る

以下の A・B・C の説明は、2027/1/1 までの古い型（関数とテストだけ残してある。安値の切り上げは今の A でも使う）

下げ続けている（型に共通。2027/1/1 に A・B を少し緩めた：高値から25%→20%・A の離れ30%→25%・戻し10%→8%・B の底15→20営業日・ピーク比70%→80%・中央値1.2→1.0倍）
  終値が1年の高値から20%以上下にあり、60日線が下向き（20営業日前より低い）。1年の安値の近くである必要はない

A. 週足の移動平均から離れすぎて戻し始めた（模範: 2026/12 のジーニー 6562）
  - 週足の13週・26週・52週の指数平滑移動平均（EMA。証券会社のアプリの週足と同じ）を使う
  - 離れすぎ: 直近8週の安値をつけた週の安値が、その週の13週線より25%以上下
  - 戻し始め: 今の終値が底の安値から8%以上上で、今週（最新の週）の終値が先週より上。底の週は今週ではない
  - まだ戻る余地: 今の終値が13週線より下（戻りの目安は13週線・26週線）

B. 売り枯れからの底打ち（模範: 2026/12 のツバキ・ナカシマ 6464）
  - 底打ち: 直近60日の安値をつけたのが直近20営業日以内で、今の終値はその安値より上
  - 陽線が出始めた: 直近5日のうち陽線（終値 > 始値）が3日以上で、最新の日も陽線。その前の10日は陽線が半分以下
  - 出来高は枯れつつも維持: 直近5日の平均出来高が
      ・売りのピーク（直近60日でいちばん出来高が多かった5日間。その間に株価が5%以上下げていた）の80%以下（枯れつつある）
      ・1年の1日の出来高の中央値の1.0倍以上（冷めきらず、少ない量でも集められている）

C. 出来高だけ急増（値動きは変わらないのに、出来高が急に増えた）… 2027/1/1 にやめた。表には出さない
  - 直近3日のどこかで、出来高が直前20日の平均の3倍以上
  - 値動きは変わらない: 直近3日の騰落が ±3%以内で、出来高が増えた日の値幅が直前20日の平均の1.5倍以下、実体が株価の2%以下
  → 大きな売り買いがぶつかっているのに値が動いていない。大口の買い集め（または売り抜け）の可能性

安値の切り上げ（A・B に共通）
  - 底のあと、日足の押し安値（前の日より安値が下がり、次の日は割らなかった日の安値）が2回以上、すべて前より高い
  - 今もいちばん新しい押し安値を割っていない（陽線が出ただけ・戻しただけでは入れない）
  - または、押さずに一直線に戻している銘柄は、直近2日続けて安値が前の日より高い（2026/12/19 に足した。日本MDM・ツバキ・ナカシマの形）

規模と需給（2026/12/19 にユーザーが「時価総額・浮動株・出来高が大事」と決めた）
  - 表と銘柄ごとの欄に、時価総額・浮動株（株数・上場株数の何%・時価）・最新の日の出来高（20日平均の何倍・浮動株の何%）を出し、CSV にも残す
  - 株数・浮動株は Yahoo Finance（data/screener/shares.json に30日保存）。出来高は日足から

絞り込み: 直近60日の平均売買代金が500万円以上（売買がほぼない銘柄は外す）

流れ: Yahoo の spark で全銘柄の終値（1年分）をまとめて取り、下げ続けている銘柄だけ日足（始値・高値・安値・出来高）を取って A・B・C を確かめる（型の名前は 2026/12/19 に入れ替えた。それより前の CSV・コメントでは A＝売り枯れ・B＝出来高だけ急増・C＝週足の移動平均）。
結果は screener/大底の異常.md と data/screener/bottom_YYYYMMDD.csv。判定の基準値はこのファイルの上の方にまとめてある。
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

# ---- A. 週足の移動平均から離れすぎて戻し始めた ----
A_EMA = (13, 26, 52)  # 週足の指数平滑移動平均（短期・中期・長期）
A_MIN_WEEKS = 60  # 週足がこれだけないと見ない
A_LOW_WEEKS = 8  # 底はこの週数以内
A_GAP = -0.25  # 底の週の安値が、その週の13週線からこの割合以上下（離れすぎ。模範のジーニーは −40%。2027/1/1 に −30% から緩めた）
A_REBOUND = 0.08  # 今の終値が底の安値からこの割合以上上（戻し始め。2027/1/1 に 10% から緩めた）
A_HISTORY_DAYS = 1100  # 52週線を落ち着かせるため、日足を約3年分取る

# ---- 安値の切り上げ（A・B の共通の条件。2026/12/16 にユーザーが決めた「陽線だけでなく、実際に安値が切り上がり始めた」）----
HL_MIN = 2  # 底のあと、押し安値（いったん下げて止まった日の安値）がこの回数以上、続けて切り上がっている
HL_RUN = 2  # または、押せずに一直線に戻している場合: 直近この日数続けて、安値が前の日より高い（2026/12/19。日本MDM のように毎日安値が上がる形も入れる。同じ日に「2日でもよい」とユーザーが決めた）

# ---- 大底の型（2027/1/1 にユーザーが決めた）----
# A 底を固めて、安値が切り上がっている ／ B 今まさに戻り始めて勢いがある（陽線が3日連続）。どちらも「下げすぎていた」銘柄
S_LOW_DAYS = 60  # この期間の安値を「底」とする
S_LOW_RECENT = 20  # B: 底をつけたのがこの営業日数以内
S_UP_DAYS = 3  # B: 直近この日数、続けて陽線（終値 > 始値）
S_BASE_RECENT = 20  # A: 底をつけたのがこの営業日数以内（2027/1/2 にユーザーが40→20にした）
# 下げすぎ（底の時点で、どれか1つに当てはまればよい。ユーザーは「3つのどれでもよい」）
S_GAP_W = -0.25  # 底の安値が、その週の週足13週線（指数平滑移動平均）からこの割合以上下
S_GAP_H = -0.40  # 底の安値が、その前1年の高値からこの割合以上下
S_GAP_D = -0.20  # 底の安値が、その日の日足25日線からこの割合以上下（参考に出すだけ）
S_GAP_DEEP = -0.35  # 週足13週線からこれより深く離れた銘柄に ★（過去1年半の検証で −35〜−45% がいちばん戻った）
# 2027/1/2 にユーザーが決めた：下げすぎは「週足13週線から −25% 以上下」を必ず満たすこと（A・B とも）。
# 全銘柄の 2025/8〜2026/12 の検証で、日足25日線だけ・1年の高値だけで入った銘柄は戻りが弱かった（A の日足だけ：勝率35%・最大の上げ中央値 +7%。週足あり：47%・+12%）

# ---- 下げ続けている ----
YEAR = 250  # 1年（営業日）
FROM_HIGH = 0.20  # 1年の高値からこの割合以上下（2027/1/1 に 25% から緩めた）
MA_DAYS = 60  # この日数の移動平均（60日線）が
MA_SLOPE_DAYS = 20  # この営業日数前より下がっている（下向き）

# ---- B. 売り枯れからの底打ち ----
B_LOW_DAYS = 60  # この期間の安値を「底」とする
B_LOW_RECENT = 20  # 底をつけたのがこの営業日数以内（最近底を打った。2027/1/1 に 15 から緩めた）
B_UP_WINDOW = 5  # 直近この日数のうち
B_UP_MIN = 3  # 陽線がこの日数以上（最新の日も陽線）
B_PRIOR_WINDOW = 10  # その前のこの日数は
B_PRIOR_UP_MAX = 0.5  # 陽線がこの割合以下（陽線が「出始めた」）
B_PEAK_DAYS = 5  # 売りのピーク: 直近60日で、この日数の平均出来高がいちばん多かった期間
B_PEAK_DROP = -0.05  # 売りのピークの間に、株価がこの割合以上下げている（出来高が膨らんだのは売り）
B_FROM_PEAK = 0.80  # 直近5日の平均出来高が、売りのピークのこの倍率以下（枯れつつある。2027/1/1 に 0.70 から緩めた）
B_KEEP_VOL = 1.0  # 直近5日の平均出来高が、1年の1日の出来高の中央値のこの倍率以上（冷めきっていない。2027/1/1 に 1.2 から緩めた）

# ---- C. 出来高だけ急増（2027/1/1 にユーザーが「C はなしでいい」と決め、表に出さなくなった。関数とテストだけ残す）----
C_RECENT = 3  # 直近の期間
C_BASE = 20  # 比べる期間
C_SPIKE = 3.0  # 直近のどこかの日の出来高が、比べる期間の平均のこの倍率以上
C_MOVE = 0.03  # 直近の騰落がこの割合以内
C_RANGE = 1.5  # 出来高が増えた日の値幅が、比べる期間の平均値幅のこの倍率以下
C_BODY = 0.02  # 出来高が増えた日の実体が株価のこの割合以下

MIN_TURNOVER = 5_000_000  # 直近60日の平均売買代金（円）
MAX_MCAP = 300e8  # 時価総額（円）がこれを超える銘柄は外す（2027/1/1 にユーザーが「200億以下で」と決め、同じ日に「300億」に上げた。株数が分からない銘柄は残す）
OUT = Path("screener/大底の異常.md")
COMMENTS = Path("screener/大底のコメント.json")  # 銘柄ごとの手書きのファンダ分析とコメント（定期実行で Claude が書く）
COMMENT_OLD_DAYS = 30  # これより古いコメントには「古い」と書く
FUNDA_FETCH = 30  # 1回の実行で決算データを取り直す銘柄数の上限（大底の銘柄は少ないので多め）


@dataclass
class Hit:
    kind: str  # "A" / "B" / "C"
    code: str
    name: str
    close: float
    ma_slope: float  # 60日線の、20営業日前からの変化
    from_high: float  # 1年の高値からの位置
    detail: dict
    buy_ratio: float
    turnover: float
    shares: float = float("nan")  # 発行済み株数（Yahoo）
    float_shares: float = float("nan")  # 浮動株（Yahoo。大株主・役員などの固定の株を除いた、市場で売り買いされる株）
    vol: float = float("nan")  # 最新の日の出来高（株）
    vol20: float = float("nan")  # 直近20日の平均出来高（株）

    @property
    def mcap(self) -> float:
        return self.close * self.shares


def _oku(v: float) -> str:
    return "-" if v != v else (f"{v / 1e8:,.0f}億円" if v >= 1e9 else f"{v / 1e8:,.1f}億円")


def _shares_text(v: float) -> str:
    if v != v:
        return "-"
    return f"{v / 1e8:,.2f}億株" if v >= 1e8 else f"{v / 1e4:,.0f}万株" if v >= 1e5 else f"{v / 1e4:,.1f}万株" if v >= 1e4 else f"{v:,.0f}株"


def _size_cells(h: "Hit") -> str:
    """表の「下がった背景」の右に置く「規模と需給」の列：時価総額・浮動株・出来高（2026/12/19 にユーザーが「下がった背景の右に」と決めた）。"""
    if h.float_shares == h.float_shares and h.shares == h.shares and h.shares > 0:
        fl = f"{_shares_text(h.float_shares)}（{h.float_shares / h.shares:.0%}・{_oku(h.float_shares * h.close)}）"
    else:
        fl = "-"
    if h.vol == h.vol:
        v = f"{_shares_text(h.vol)}（20日平均の{h.vol / h.vol20:.1f}倍" if h.vol20 > 0 else f"{_shares_text(h.vol)}（"
        v += f"・浮動株の{h.vol / h.float_shares:.2%}）" if h.float_shares == h.float_shares and h.float_shares > 0 else "）"
        v = v.replace("（）", "")
    else:
        v = "-"
    return f"{_oku(h.mcap)} | {fl} | {v}"


def _tail_cells(h: "Hit") -> str:
    return f"{h.turnover / 1e8:,.2f}億円 | {_ratio(h.buy_ratio)}"


SIZE_HEAD = "時価総額 | 浮動株（上場株数の何%・時価） | 出来高（最新の日。20日平均の何倍・浮動株の何%）"
SIZE_ALIGN = "--:|--:|--:|"
TAIL_HEAD = "| 売買代金（60日平均） | 買残/上場 |"
TAIL_ALIGN = "--:|--:|"
SHARES_CACHE = Path("data/screener/shares.json")  # 株数・浮動株（Yahoo）の保存先
SHARES_REFRESH_DAYS = 30  # 保存してからこの日数以内なら問い合わせない


def share_info(codes: list[str], now: pd.Timestamp, path: Path = SHARES_CACHE, log=print) -> dict:
    """銘柄ごとの発行済み株数と浮動株（Yahoo Finance）。{コード: {"shares", "float", "date"}}。取れなければ入れない。"""
    import json
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [c for c in codes if c not in cache or (now - pd.Timestamp(cache[c]["date"])).days > SHARES_REFRESH_DAYS]
    if todo:
        try:
            import yfinance as yf
            for code in todo:
                try:
                    info = yf.Ticker(f"{code}.T").info
                except Exception as e:  # 1銘柄の失敗で止めない
                    log(f"大底の異常: {code} の株数が取れなかった: {e}")
                    continue
                sh, fl = info.get("sharesOutstanding"), info.get("floatShares")
                if sh or fl:
                    cache[code] = {"shares": sh, "float": fl, "date": f"{now:%Y-%m-%d}"}
        except ImportError:
            log("大底の異常: yfinance がないので浮動株を取れない")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return {c: cache[c] for c in codes if c in cache}


def fill_size(hits: list["Hit"], info: dict, funda: dict | None = None) -> None:
    """株数・浮動株を Hit に入れる（Yahoo の info が無ければ決算データの株数）。"""
    for h in hits:
        i = info.get(h.code, {})
        sh = i.get("shares")
        if not sh and funda and funda.get(h.code) is not None and funda[h.code].market_cap == funda[h.code].market_cap:
            sh = funda[h.code].market_cap / funda[h.code].close
        h.shares = float(sh) if sh else float("nan")
        h.float_shares = float(i["float"]) if i.get("float") else float("nan")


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
    """B. 売り枯れからの底打ちなら、その中身。"""
    df = _frame(df)
    if len(df) < B_LOW_DAYS + B_UP_WINDOW + B_PRIOR_WINDOW:
        return None
    # 底打ち
    window = df.tail(B_LOW_DAYS)
    low_day = window["Low"].idxmin()
    low = float(window["Low"].min())
    if window.index.get_loc(low_day) < B_LOW_DAYS - B_LOW_RECENT or not df["Close"].iloc[-1] > low:
        return None
    # 陽線が出始めた
    up = (df["Close"] > df["Open"]).to_numpy()
    recent_up = int(up[-B_UP_WINDOW:].sum())
    prior_up = float(up[-B_UP_WINDOW - B_PRIOR_WINDOW:-B_UP_WINDOW].mean())
    if not (up[-1] and recent_up >= B_UP_MIN and prior_up <= B_PRIOR_UP_MAX):
        return None
    # 出来高は枯れつつも維持
    roll = df["Volume"].tail(B_LOW_DAYS).rolling(B_PEAK_DAYS).mean()
    peak, peak_end = float(roll.max()), roll.idxmax()
    end_i = df.index.get_loc(peak_end)
    if end_i >= len(df) - B_UP_WINDOW:  # ピークが直近5日にかかっている（まだ減っていない）
        return None
    peak_move = df["Close"].iloc[end_i] / df["Close"].iloc[max(end_i - B_PEAK_DAYS, 0)] - 1
    if peak_move > B_PEAK_DROP:  # ピークは売りではない
        return None
    recent_vol = float(df["Volume"].tail(B_UP_WINDOW).mean())
    year_med = float(df["Volume"].tail(YEAR).median())
    from_peak = recent_vol / peak if peak > 0 else float("inf")
    vs_year = recent_vol / year_med if year_med > 0 else 0.0
    if not (from_peak <= B_FROM_PEAK and vs_year >= B_KEEP_VOL):
        return None
    lows = rising_lows(df, low_day)
    if lows is None:  # 陽線だけで、安値はまだ切り上がっていない
        return None
    return dict(lows=lows, up_days=recent_up, gain=float(df["Close"].iloc[-1] / df["Close"].iloc[-B_UP_WINDOW - 1] - 1),
                bottom_day=low_day, from_bottom=float(df["Close"].iloc[-1] / low - 1), peak_day=peak_end,
                peak_move=float(peak_move), from_peak=float(from_peak), vs_year=float(vs_year))


def silent_volume(df: pd.DataFrame) -> dict | None:
    """C. 出来高だけ急増なら、その中身。"""
    df = _frame(df)
    if len(df) < C_RECENT + C_BASE + 1:
        return None
    recent, base = df.iloc[-C_RECENT:], df.iloc[-C_RECENT - C_BASE:-C_RECENT]
    base_vol, base_range = base["Volume"].mean(), base["range"].mean()
    if not base_vol > 0:
        return None
    spike_day = recent["Volume"].idxmax()
    spike = recent.loc[spike_day, "Volume"] / base_vol
    if spike < C_SPIKE:
        return None
    move = df["Close"].iloc[-1] / df["Close"].iloc[-C_RECENT - 1] - 1
    if abs(move) > C_MOVE:
        return None
    if not (recent.loc[spike_day, "range"] <= C_RANGE * base_range and recent.loc[spike_day, "body"] <= C_BODY):
        return None
    return dict(spike=float(spike), spike_day=spike_day, move=float(move),
                spike_range=float(recent.loc[spike_day, "range"] / base_range), spike_body=float(recent.loc[spike_day, "body"]))


def weekly(df: pd.DataFrame) -> pd.DataFrame:
    """日足を週足に（金曜締め。今週の途中までの分も1本にする。アプリの週足と同じ）。"""
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    w = df.resample("W-FRI").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
    return w.dropna(subset=["Close"])


def rising_lows(df: pd.DataFrame, bottom_day) -> list[tuple[pd.Timestamp, float]] | None:
    """底のあと安値が切り上がっていれば、その安値の並び（表に出す）。切り上がっていなければ None。

    次のどちらか（どちらも、底 → 押し安値 … がすべて前より高く、今もいちばん新しい押し安値を割っていないこと）:
      1. 押し安値が HL_MIN 回以上続けて切り上がっている。押し安値は、前の日より安値が下がり、次の日は安値を
         割らなかった日（いったん下げて止まった日）の安値
      2. 押さずに一直線に戻している: 直近 HL_RUN 日続けて、安値が前の日より高い（毎日、安値が切り上がっている）
    """
    low = df["Low"]
    start = df.index.get_loc(bottom_day)
    bottom = float(low.iloc[start])
    pivots = []
    for i in range(start + 1, len(df) - 1):
        if low.iloc[i] < low.iloc[i - 1] and low.iloc[i] <= low.iloc[i + 1]:
            pivots.append((df.index[i], float(low.iloc[i])))
    seq = [bottom] + [v for _, v in pivots]
    if any(b <= a for a, b in zip(seq, seq[1:])):  # 押し安値が前を割った
        return None
    if pivots and float(low.loc[pivots[-1][0]:].iloc[1:].min()) <= pivots[-1][1]:  # いちばん新しい押し安値を割った
        return None
    if len(pivots) >= HL_MIN:
        return pivots
    # 一直線に戻している（毎日、安値が前の日より高い）
    after = low.iloc[start:]
    run = 0
    for a, b in zip(after.iloc[::-1].iloc[1:], after.iloc[::-1]):
        if b > a:
            run += 1
        else:
            break
    if run >= HL_RUN and len(pivots) < HL_MIN:
        days = after.iloc[-run:]
        return pivots + [(d, float(v)) for d, v in days.items()]
    return pivots if HL_MIN == 0 else None


def ema_rebound(df: pd.DataFrame) -> dict | None:
    """A. 週足の移動平均から離れすぎて戻し始めたなら、その中身。"""
    w = weekly(df)
    if len(w) < A_MIN_WEEKS:
        return None
    c = w["Close"]
    s, m, l = (c.ewm(span=n, adjust=False).mean() for n in A_EMA)
    recent = w.tail(A_LOW_WEEKS)
    low_week = recent["Low"].idxmin()
    if low_week == w.index[-1]:  # 今週が底（まだ戻していない）
        return None
    low = float(w.loc[low_week, "Low"])
    gap = low / float(s.loc[low_week]) - 1
    close = float(c.iloc[-1])
    rebound = close / low - 1
    if gap > A_GAP or rebound < A_REBOUND or not close > float(c.iloc[-2]) or not close < float(s.iloc[-1]):
        return None
    d = df.dropna(subset=["Open", "High", "Low", "Close"])
    wk = d.loc[(d.index > low_week - pd.Timedelta(days=7)) & (d.index <= low_week)]
    lows = rising_lows(d, wk["Low"].idxmin()) if len(wk) else None
    if lows is None:  # 戻しているだけで、安値はまだ切り上がっていない
        return None
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    hist = macd - macd.ewm(span=9, adjust=False).mean()
    after = c.loc[low_week:]
    up_weeks = int((after.diff().iloc[1:] > 0).sum())
    return dict(lows=lows, low_week=low_week, low=low, gap=float(gap), rebound=float(rebound), up_weeks=up_weeks,
                to_s=float(s.iloc[-1] / close - 1), to_m=float(m.iloc[-1] / close - 1), to_l=float(l.iloc[-1] / close - 1),
                ema_s=float(s.iloc[-1]), ema_m=float(m.iloc[-1]), ema_l=float(l.iloc[-1]),
                hist_up=bool(hist.iloc[-1] > hist.iloc[-2]), macd=float(macd.iloc[-1]))


def _oversold(d: pd.DataFrame, low_day, low: float) -> dict:
    """底の時点で下げすぎていたか（3つの物差しのどれか）。"""
    w = weekly(d.loc[:low_day])
    ema13 = w["Close"].ewm(span=A_EMA[0], adjust=False).mean()
    gap_w = low / float(ema13.iloc[-1]) - 1 if len(w) >= A_EMA[0] else float("nan")
    i = d.index.get_loc(low_day)
    gap_h = low / float(d["High"].iloc[max(0, i - YEAR):i + 1].max()) - 1
    ma25 = d["Close"].rolling(25).mean().iloc[i]
    gap_d = low / float(ma25) - 1 if ma25 == ma25 else float("nan")
    why = [name for name, v, t in (("週足13週線から", gap_w, S_GAP_W), ("1年の高値から", gap_h, S_GAP_H), ("日足25日線から", gap_d, S_GAP_D))
           if v == v and v <= t]
    return dict(gap_w=gap_w, gap_h=gap_h, gap_d=gap_d, why="・".join(why))


def _streak(d: pd.DataFrame) -> int:
    n = 0
    for v in (d["Close"] > d["Open"]).to_numpy()[::-1]:
        if not v:
            break
        n += 1
    return n


def _path(d: pd.DataFrame, low_day, low: float, most: int = 10) -> list[float]:
    """底の安値から今までの終値の推移（2027/1/2 にユーザーが「底からの株価の推移も」と決めた）。長いときは間を飛ばして most 個まで（最後は必ず今日）。"""
    c = [float(v) for v in d.loc[low_day:, "Close"].iloc[1:]]
    if len(c) > most - 1:
        step = len(c) / (most - 1)
        c = [c[min(len(c) - 1, round((i + 1) * step) - 1)] for i in range(most - 1)]
    return [low] + c


def _common(d: pd.DataFrame, low_day, low: float) -> dict | None:
    o = _oversold(d, low_day, low)
    if not (o["gap_w"] == o["gap_w"] and o["gap_w"] <= S_GAP_W):  # 週足13週線から離れていることが必須
        return None
    close = float(d["Close"].iloc[-1])
    vol3 = float(d["Volume"].tail(S_UP_DAYS).mean())
    vol20 = float(d["Volume"].iloc[-S_UP_DAYS - 20:-S_UP_DAYS].mean())
    return dict(bottom_day=low_day, low=low, from_bottom=close / low - 1, streak=_streak(d), vols3=[float(v) for v in d["Volume"].tail(3)], path=_path(d, low_day, low),
                gain3=close / float(d["Close"].iloc[-S_UP_DAYS - 1]) - 1, vol_up=vol3 / vol20 if vol20 > 0 else float("nan"), **o)


def base_firming(df: pd.DataFrame) -> dict | None:
    """A. 下げすぎていた銘柄が底を固めて、安値が切り上がっているなら、その中身。"""
    d = _frame(df)
    if len(d) < YEAR:
        return None
    window = d.tail(S_LOW_DAYS)
    low_day, low = window["Low"].idxmin(), float(window["Low"].min())
    if window.index.get_loc(low_day) < S_LOW_DAYS - S_BASE_RECENT or not float(d["Close"].iloc[-1]) > low:
        return None
    lows = rising_lows(d, low_day)
    if lows is None:
        return None
    r = _common(d, low_day, low)
    if r is None:
        return None
    return {**r, "lows": lows}


def oversold_rebound(df: pd.DataFrame) -> dict | None:
    """B. 下げすぎていた銘柄が底打ちして、陽線が3日連続で出ているなら、その中身。"""
    d = _frame(df)
    if len(d) < YEAR:
        return None
    window = d.tail(S_LOW_DAYS)
    low_day, low = window["Low"].idxmin(), float(window["Low"].min())
    if window.index.get_loc(low_day) < S_LOW_DAYS - S_LOW_RECENT or not float(d["Close"].iloc[-1]) > low:
        return None
    if _streak(d) < S_UP_DAYS:
        return None
    return _common(d, low_day, low)


def _s_table(rows: list[Hit], comments: dict | None = None, lows: bool = False) -> list[str]:
    """A・B の表。列は 2027/1/2 にユーザーが決めた：発行株式数・直近3営業日の出来高・陽線の連続・底からの上昇率（浮動株などはやめた）。"""
    comments = comments or {}
    lines = ["| 銘柄 | 見立て | 下がった背景 | 時価総額 | 発行株式数 | 出来高（直近3営業日。古い→新しい） | 信用買残（株数・上場株数の何%） | 陽線の連続 | 底から | 底からの株価（底の安値→終値。長いと間を飛ばす） |",
             "|---|:-:|---|--:|--:|---|--:|--:|--:|---|"]
    for h in rows:
        d = h.detail
        vols = " → ".join(_shares_text(v) for v in d.get("vols3", [])) or "-"
        star = " ★" if d["gap_w"] == d["gap_w"] and d["gap_w"] <= S_GAP_DEEP else ""
        lines.append(f"| {_name_cells(h, comments).replace(') | [', ')' + star + ' | [', 1)} | {_why(comments.get(h.code))} | {_oku(h.mcap)} "
                     f"| {_shares_text(h.shares)} | {vols} | {_shares_text(d.get("buy", float("nan")))}（{_ratio(h.buy_ratio)}） | {d['streak']}日 | {d['from_bottom']:+.1%} | {"→".join(f"{v:,.0f}" for v in d.get("path", [])) or "-"} |")
    return lines


def _anchor(code: str) -> str:
    return f"b-{code.lower()}"


def _name_cells(h: Hit, comments: dict) -> str:
    """表の「銘柄」（下の説明へのリンク）と「見立て」（コメントの ○△✕）。"""
    c = comments.get(h.code)
    m = re.match(r"[○△✕](?:→[○△✕])?", c["text"].strip()) if c else None
    mark = m.group(0) if m else ("あり" if c else "まだ")
    return f"[{h.code} {h.name}](#{_anchor(h.code)}) | [{mark}](#{_anchor(h.code)})"


def _b_table(rows: list[Hit], comments: dict | None = None) -> list[str]:
    comments = comments or {}
    lines = ["| 銘柄 | 見立て | 下がった背景 | " + SIZE_HEAD + " | 終値 | 安値の切り上げ（底→押し安値） | 直近5日の陽線 | 5日の騰落 | 底の日 | 底から | 売りのピーク（その間の騰落） "
             "| 直近5日の出来高（ピーク比） | 直近5日の出来高（1年の中央値比） | 1年の高値から " + TAIL_HEAD,
             "|---|:-:|---|" + SIZE_ALIGN + "--:|---|--:|--:|---|--:|---|--:|--:|--:|" + TAIL_ALIGN]
    for h in rows:
        d = h.detail
        lines.append(f"| {_name_cells(h, comments)} | {_why(comments.get(h.code))} | {_size_cells(h)} | {h.close:,.0f} | {_lows_text(d['lows'], h.close / (1 + d['from_bottom']))} | {d['up_days']}日 | {d['gain']:+.1%} | {d['bottom_day']:%m/%d} "
                     f"| {d['from_bottom']:+.1%} | {d['peak_day']:%m/%d}まで（{d['peak_move']:+.0%}） | {d['from_peak']:.0%} "
                     f"| {d['vs_year']:.1f}倍 | {h.from_high:+.0%} | {_tail_cells(h)} |")
    return lines


def _lows_text(lows: list, bottom: float | None = None) -> str:
    """押し安値の並び（底 → 押し安値1 → 押し安値2 …）。"""
    vals = ([f"{bottom:,.0f}"] if bottom is not None else []) + [f"{v:,.0f}" for _, v in lows]
    return "→".join(vals)


def _why(c: dict | None) -> str:
    """コメントの「背景：」の最初の一文（表に出す下がった理由）。"""
    if not c or "背景：" not in c["text"]:
        return "まだ"
    parts = [re.sub(r"（(?!推定）)[^）]*）", "", x) for x in c["text"].split("背景：", 1)[1].split("。")]  # 表では（）の中を省く
    t = parts[0]
    if len(t) < 25 and len(parts) > 1 and parts[1]:  # 「11月の急落」だけでは分からないので、次の一文（業績の向き）も出す
        t += "。" + parts[1]
    return (t[:90] + "…" if len(t) > 90 else t).replace("|", "／")


def _a_table(rows: list[Hit], comments: dict | None = None) -> list[str]:
    comments = comments or {}
    lines = ["| 銘柄 | 見立て | 下がった背景 | " + SIZE_HEAD + " | 終値 | 安値の切り上げ（底→押し安値） | 底の週 | 底の安値（13週線から） | 底から | 戻した週 | 13週線まで | 26週線まで | 52週線まで "
             "| 週足MACD | 1年の高値から " + TAIL_HEAD,
             "|---|:-:|---|" + SIZE_ALIGN + "--:|---|---|--:|--:|--:|--:|--:|--:|---|--:|" + TAIL_ALIGN]
    for h in rows:
        d = h.detail
        lines.append(f"| {_name_cells(h, comments)} | {_why(comments.get(h.code))} | {_size_cells(h)} | {h.close:,.0f} | {_lows_text(d['lows'], d['low'])} | {d['low_week']:%m/%d}の週 | {d['low']:,.0f}（{d['gap']:+.0%}） "
                     f"| {d['rebound']:+.0%} | {d['up_weeks']}週 | {d['to_s']:+.0%}（{d['ema_s']:,.0f}） | {d['to_m']:+.0%}（{d['ema_m']:,.0f}） "
                     f"| {d['to_l']:+.0%}（{d['ema_l']:,.0f}） | {'下げが縮む' if d['hist_up'] else '下げが広がる'} "
                     f"| {h.from_high:+.0%} | {_tail_cells(h)} |")
    return lines


def _by_mcap(h: "Hit") -> tuple:
    """時価総額の小さい順（分からない銘柄は最後）。"""
    m = h.mcap
    return (m != m, m if m == m else 0.0)


def build(a: list[Hit], b: list[Hit], now: pd.Timestamp, day: pd.Timestamp, scanned: int, bottoms: int,
          funda: dict | None = None, news: dict | None = None, comments: dict | None = None,
          c: list[Hit] | None = None, excluded: dict | None = None) -> str:
    a, b, c = (sorted(x or [], key=_by_mcap) for x in (a, b, c))  # どの型も時価総額の小さい順（2026/12/19 にユーザーが決めた）
    b_codes = {h.code for h in b}
    ab = [h for h in a if h.code in b_codes]  # 両方に当てはまる（A の中身で出す。陽線の連続は A の計算にも入っている）
    lines = [
        "# 大底の異常",
        "",
        f"更新: {now:%Y-%m-%d %H:%M}（日本時間）　{day:%Y-%m-%d} の終値まで。対象 {scanned:,} 銘柄のうち、下げ続けている（1年の高値から"
        f"{FROM_HIGH:.0%}以上下・60日線が下向き）のは {bottoms:,} 銘柄。そのうち、下げすぎから底を固めた（A）・戻り始めた（B）もの。",
        "",
        "いちばん上の表は [A・B の両方に当てはまる銘柄](#t-ab)。**銘柄名か「見立て」を押すと、下の[銘柄ごとのファンダとコメント](#each)に飛ぶ**。見立ては決算短信・開示を読んだコメントの評価"
        "（○ 業績は崩れていない・下げすぎ／△ どちらとも／✕ 業績が悪くなっている途中。推定）。「まだ」はコメントをまだ書いていない銘柄。",
        "",
        '<a id="t-ab"></a>',
        "",
        f"## A・B の両方に当てはまる（{len(ab)} 銘柄）",
        "",
        "★ は週足13週線から −35% より深く下げていた銘柄。底を固めて安値が切り上がり（A）、しかも今まさに陽線が続いて戻り始めている（B）。いちばん形がそろった銘柄（2027/1/1 にユーザーが決めた）。A・B の表にも出る。",
        "",
    ]
    lines += _s_table(ab, comments, lows=True) if ab else ["なし"]
    lines += [
        "",
        '<a id="t-a"></a>',
        "",
        f"## A. 底を固めて、安値が切り上がっている（{len(a)} 銘柄）",
        "",
        f"週足13週線から急に下げすぎていた銘柄が、直近{S_BASE_RECENT}営業日以内に底をつけ、そのあと押し安値が前より高く続いている（今もいちばん新しい押し安値を割っていない）。"
        "押し目で陰線が出ても残る。",
        "",
    ]
    lines += _s_table(a, comments, lows=True) if a else ["なし"]
    lines += [
        "",
        '<a id="t-b"></a>',
        "",
        f"## B. 今まさに戻り始めて勢いがある（陽線が{S_UP_DAYS}日連続。{len(b)} 銘柄）",
        "",
        f"下げすぎていた銘柄が、直近{S_LOW_RECENT}営業日以内に底をつけ、陽線（終値 > 始値）が{S_UP_DAYS}日以上続いている。陰線が1本出ると外れる。",
        "",
    ]
    lines += _s_table(b, comments) if b else ["なし"]
    lines += [
        "",
        f"下げすぎは A・B とも「底の安値が週足13週線から{-S_GAP_W:.0%}以上下」（2027/1/2 にユーザーが決めた）。**★ は{-S_GAP_DEEP:.0%}より深く離れた銘柄**（過去1年半の検証で、−35〜−45% がいちばん戻った：勝率53%・20日以内の最大の上げの中央値 +16%）。"
        f"時価総額{MAX_MCAP / 1e8:,.0f}億円以下の小さい順（2027/1/1 にユーザーが決めた）。両方に当てはまる銘柄は両方の表に出る。",
    ]
    if c:  # C は 2027/1/1 にやめた（テストなどで渡されたときだけ出す）
        lines += [
            "",
            '<a id="t-c"></a>',
            "",
            f"## C. 出来高だけ急増（{len(c)} 銘柄）",
            "",
            "値動きは変わらないのに、出来高だけが急に増えた。大きな売り買いがぶつかって値が動いていない。大口の買い集め（または売り抜け）の可能性。"
            "時価総額の小さい順。",
            "",
        ]
        if c:
            lines += ["| 銘柄 | 見立て | 下がった背景 | " + SIZE_HEAD + " | 終値 | 出来高が増えた日 | 出来高（直前20日比） | 直近3日の騰落 | その日の値幅（ふだん比） | その日の実体 "
                      "| 60日線の傾き（20日で） | 1年の高値から " + TAIL_HEAD,
                      "|---|:-:|---|" + SIZE_ALIGN + "--:|---|--:|--:|--:|--:|--:|--:|" + TAIL_ALIGN]
            cm = comments or {}
            for h in c:
                d = h.detail
                lines.append(f"| {_name_cells(h, cm)} | {_why(cm.get(h.code))} | {_size_cells(h)} | {h.close:,.0f} | {d['spike_day']:%m/%d} | {d['spike']:.1f}倍 | {d['move']:+.1%} "
                             f"| {d['spike_range']:.1f}倍 | {d['spike_body']:.1%} | {h.ma_slope:+.1%} | {h.from_high:+.0%} "
                             f"| {_tail_cells(h)} |")
        else:
            lines.append("なし")
    lines += _each(a + b + c, day, funda or {}, news or {}, comments or {})
    lines += _excluded_section(excluded or {})
    lines += [
        "",
        "## 条件",
        "",
        f"- **下げ続けている**: 終値が1年の高値から{FROM_HIGH:.0%}以上下で、{MA_DAYS}日線が{MA_SLOPE_DAYS}営業日前より低い（下向き）。"
        "1年の安値の近くである必要はない",
        f"- **下げすぎ（A・B 共通）**: 直近{S_LOW_DAYS}日の安値を底とし、底の安値が、その週の週足13週線（指数平滑移動平均）から{-S_GAP_W:.0%}以上下（必須。2027/1/2）。"
        f"1年の高値から・日足25日線からの下げは参考に出すだけ。★ は{-S_GAP_DEEP:.0%}より深い。今の終値は底より上",
        f"- **A. 底を固めて、安値が切り上がっている**: 下げすぎは週足13週線か日足25日線の物差しに当てはまること（1年の高値からの下げだけでは入れない）。底が直近{S_BASE_RECENT}営業日以内。底のあと、日足の押し安値（前の日より安値が下がり、次の日は割らなかった日の安値）が"
        f"{HL_MIN}回以上、底 → 押し安値1 → 押し安値2 … とすべて前より高く、今もいちばん新しい押し安値を割っていない。または、押さずに戻している銘柄は直近{HL_RUN}日続けて安値が前の日より高い",
        f"- **B. 今まさに戻り始めて勢いがある**: 底が直近{S_LOW_RECENT}営業日以内で、直近{S_UP_DAYS}日が続けて陽線（終値 > 始値）",
        f"- 時価総額が{MAX_MCAP / 1e8:,.0f}億円を超える銘柄は外す（2027/1/1 にユーザーが決めた。株数が取れない銘柄は残す）",
        f"- 直近60日の平均売買代金が{MIN_TURNOVER / 1e4:,.0f}万円未満の銘柄は外す",
        "- **リスクが大きい銘柄は、型の条件に合っていても外す**（2027/1/1 にユーザーが決めた）: JPX の監理・整理銘柄、上場廃止基準の猶予期間、"
        "改善期間（上場維持基準に合っていない）、特別注意銘柄。直近1年の開示の表題とTDnet の直近30日の表題に、継続企業の前提・債務超過・"
        "不正や不適切な会計の調査・決算や報告書の提出の延期・MS ワラント（行使価額が下がっていく新株予約権など。表題になければ第三者割当の本文を読む）。いちばん新しい決算短信に、継続企業の前提に関する注記・重要事象等がある。"
        "外した銘柄と理由は[外した銘柄](#excluded)に出す。中身は `screener/risk.py`",
        "",
        "## 見方",
        "",
        "- どちらも「何かが起きている」サインで、上がるとは限らない。C は売り抜けのこともある",
        "- 時価総額が小さく浮動株が少ないほど、少しの買いでも大きく動く（軽い）。出来高が浮動株の何%かは、浮いている株がどれだけ回っているかの目安"
        "（浮動株は Yahoo Finance の値で、大株主の売り買いで変わる。決算短信・大株主の開示で確かめる）",
        "- 理由は TDnet の開示・大株主の変化・信用残の動き（信用残ウォッチ）で確かめる",
        "",
        "過去の結果は `data/screener/bottom_YYYYMMDD.csv`。基準値は `screener/bottom.py` の上の方。",
        "",
    ]
    return "\n".join(lines)


def _excluded_section(excluded: dict) -> list[str]:
    lines = ["", '<a id="excluded"></a>', "", f"## 外した銘柄（上場廃止の心配など、リスクが大きい。{len(excluded)} 銘柄）", ""]
    if not excluded:
        return lines + ["なし"]
    lines += ["型の条件には合ったが、リスクが大きいので表に入れなかった銘柄。", "",
              "| 銘柄 | 型 | 外した理由 |", "|---|:-:|---|"]
    for code, (hits, why) in sorted(excluded.items(), key=lambda kv: _by_mcap(kv[1][0][0])):
        h = hits[0]
        kinds = "・".join(dict.fromkeys(x.kind for x in hits))
        lines.append(f"| {h.name}（{code}） | {kinds} | {'、'.join(why)} |")
    return lines


def _funda_line(f) -> str:
    if f is None or f.quarters is None or f.quarters.empty:
        return "決算データが取れなかった"
    parts = []
    parts.append(f"PER {f.per:.1f}倍" if f.per == f.per else "PER なし（直近1年が赤字）")
    if f.pbr == f.pbr:
        parts.append(f"PBR {f.pbr:.2f}倍")
    if f.market_cap == f.market_cap:
        parts.append(f"時価総額 {f.market_cap / 1e8:,.0f}億円")
    s = "・".join(parts)
    q = []
    if f.verdict:
        q.append(f.verdict)
    if f.rev_yoy == f.rev_yoy:
        q.append(f"売上 {f.rev_yoy:+.0%}")
    if f.op_yoy == f.op_yoy:
        q.append(f"営業利益 {f.op_yoy:+.0%}")
    if q:
        s += f"。直近の四半期（{f.period}）は " + "・".join(q) + "（前年同期比）"
    if f.positives:
        s += "。良い点：" + "、".join(f.positives)
    if f.concerns:
        s += "。懸念：" + "、".join(f.concerns)
    return s


def _size_line(h: "Hit") -> str:
    parts = [f"時価総額 {_oku(h.mcap)}"]
    if h.float_shares == h.float_shares:
        r = f"・上場株数の{h.float_shares / h.shares:.0%}" if h.shares == h.shares and h.shares > 0 else ""
        parts.append(f"浮動株 {_shares_text(h.float_shares)}（時価 {_oku(h.float_shares * h.close)}{r}）")
    else:
        parts.append("浮動株 不明")
    if h.vol == h.vol:
        v = f"出来高 {_shares_text(h.vol)}（最新の日）・20日平均 {_shares_text(h.vol20)}"
        if h.float_shares == h.float_shares and h.float_shares > 0:
            v += f"（1日に浮動株の{h.vol20 / h.float_shares:.2%}が売り買いされる）"
        parts.append(v)
    parts.append(f"売買代金 {h.turnover / 1e8:,.2f}億円（60日平均）")
    if h.buy_ratio == h.buy_ratio:
        parts.append(f"信用買残 上場株数の{h.buy_ratio:.1%}")
    return "・".join(parts)


def previous_day(path: Path | None = None) -> pd.Timestamp | None:
    """今の表が何日の終値までで作られているか（表の2行目の「YYYY-MM-DD の終値まで」）。"""
    path = path or OUT
    if not path.exists():
        return None
    m = re.search(r"(\d{4}-\d{2}-\d{2}) の終値まで", path.read_text(encoding="utf-8")[:500])
    return pd.Timestamp(m.group(1)) if m else None


def _each(hits: list[Hit], day: pd.Timestamp, funda: dict, news: dict, comments: dict) -> list[str]:
    if not hits:
        return []
    lines = ["", '<a id="each"></a>', "", "## 銘柄ごとのファンダとコメント", "",
             "**ファンダ（自動）**は Yahoo Finance の四半期決算から毎日計算（小型株は誤りや遅れがあり得る）。**開示（自動）**は直近30日の TDnet の表題から。"
             "**コメント**は決算短信・開示を読んで書いたファンダ分析と見立て（推定）。新しく出た銘柄のコメントは、次にコメントを書くときに足す。", ""]
    label = {"A": "A 底を固めて安値が切り上がっている", "B": "B 戻り始め（陽線の連続）", "C": "C 出来高だけ急増"}
    kinds: dict[str, list[str]] = {}
    for h in hits:
        kinds.setdefault(h.code, []).append(h.kind)
    seen = set()
    for h in hits:
        if h.code in seen:
            continue
        seen.add(h.code)
        lines.append(f'<a id="{_anchor(h.code)}"></a>')
        lines.append("")
        lines.append(f"### {h.code} {h.name}（{'・'.join(label[k] for k in kinds[h.code])}）")
        lines.append("")
        lines.append(f"- 規模と需給（自動）：{_size_line(h)}")
        lines.append(f"- ファンダ（自動）：{_funda_line(funda.get(h.code))}")
        n = news.get(h.code)
        if n is not None:
            items = ([f"好材料 {x}" for x in n.good] + [f"悪材料 {x}" for x in n.bad])
            e = f"直近の決算 {n.earnings:%m/%d}" if n.earnings is not None else ""
            lines.append("- 開示（自動）：" + ("・".join(([e] if e else []) + items) or "直近30日に目立つ開示なし"))
        c = comments.get(h.code)
        if c:
            old = (day - pd.Timestamp(c["date"])).days > COMMENT_OLD_DAYS
            lines.append(f"- **コメント（{pd.Timestamp(c['date']):%m/%d}{'・古い' if old else ''}）**：{c['text']}")
        else:
            lines.append("- コメント：まだ")
        lines.append("")
        lines.append("・".join(f"[↑ {k} の表へ](#t-{k.lower()})" for k in kinds[h.code]))
        lines.append("")
    return lines


def load_comments(path: Path = COMMENTS) -> dict:
    import json
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def volumes(df: pd.DataFrame) -> dict:
    return dict(vol=float(df["Volume"].iloc[-1]), vol20=float(df["Volume"].tail(20).mean()))


def _round(v: float):
    return None if v != v else round(v)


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
    prev = previous_day()
    if prev is not None and day < prev:
        # Yahoo は夜中に、ほとんどの銘柄を前の営業日までしか返さないことがある（2026/12/22 0時台に 12/21 → 12/18 に戻った）。
        # 表を古い日に戻さないよう、何も書かずに終える
        log(f"大底の異常: Yahoo の終値が {day:%Y-%m-%d} までしかなく、今の表（{prev:%Y-%m-%d} まで）より古いので作り直さない")
        return 0
    closes = {k: c[c.index <= day] for k, c in closes.items()}  # 全銘柄を同じ日までにそろえる
    bottoms = {k: r for k, c in closes.items() if len(c) and c.index[-1] >= day and (r := is_bottom(c))}
    log(f"大底の異常: 下げ続けている {len(bottoms):,} 銘柄の日足を確かめる")
    bars = {k: df[df.index <= day] for k, df in fresh_bars(list(bottoms), day, days=A_HISTORY_DAYS).items()}
    a, b, c = [], [], []  # A 週足の移動平均・B 売り枯れ・C 出来高だけ急増
    for code, df in bars.items():
        turnover = float((df["Close"] * df["Volume"]).tail(60).mean())
        if turnover < MIN_TURNOVER:
            continue
        for kind, fn, out in (("A", base_firming, a), ("B", oversold_rebound, b)):  # 2027/1/1 にユーザーが決めた A・B
            d = fn(df)
            if d:
                d["buy"] = float(uni.loc[code, "buy"]) if "buy" in uni.columns else float("nan")  # 信用買残（株。JPX の週の信用残）
                out.append(Hit(kind, code, df.attrs.get("name", code), float(df["Close"].iloc[-1]), *bottoms[code], d,
                               float(uni.loc[code, "buy_ratio"]), turnover, **volumes(df)))
    jp = names.get([h.code for h in a + b + c], log=log)
    for h in a + b + c:
        h.name = jp.get(h.code, h.name)
    from .core import NOT_STOCK

    a, b, c = ([h for h in rows if not any(w in h.name for w in NOT_STOCK)] for rows in (a, b, c))  # REIT など
    funda, news, disclosures = {}, {}, None
    try:
        from . import tdnet
        disclosures = tdnet.load(now, log=log)
    except Exception as e:
        log(f"大底の異常: 開示の取得に失敗: {e}")
    excluded: dict = {}  # 上場廃止の心配などリスクが大きいので外した銘柄 {コード: (Hit の並び, 理由)}（2027/1/1 にユーザーが決めた）
    try:
        from . import risk
        bad = risk.check(sorted({h.code for h in a + b + c}), now, disclosures, log=log)
        for h in a + b + c:
            if h.code in bad:
                excluded.setdefault(h.code, ([], bad[h.code]))[0].append(h)
        a, b, c = ([h for h in rows if h.code not in bad] for rows in (a, b, c))
        log(f"大底の異常: リスクが大きいので {len(excluded)} 銘柄を外した")
    except Exception as e:
        log(f"大底の異常: リスクの確認に失敗: {e}")
    try:
        from . import fundamentals as fm
        fm.MAX_FETCH_PER_RUN = max(fm.MAX_FETCH_PER_RUN, FUNDA_FETCH)
        qs = fm.get_all([h.code for h in a + b + c], log=log)
        funda = {h.code: fm.evaluate(qs[h.code], h.close) for h in a + b + c if qs.get(h.code) is not None}
    except Exception as e:  # ファンダが取れなくても一覧は出す
        log(f"大底の異常: ファンダの取得に失敗: {e}")
    if disclosures is not None:
        news = {h.code: tdnet.classify(disclosures, h.code) for h in a + b + c}
    try:
        fill_size(a + b + c, share_info(sorted({h.code for h in a + b + c}), now, log=log), funda)
    except Exception as e:
        log(f"大底の異常: 株数・浮動株の取得に失敗: {e}")
    big = {h.code for h in a + b + c if h.mcap == h.mcap and h.mcap > MAX_MCAP}  # 時価総額が大きすぎる銘柄は外す（分からない銘柄は残す）
    a, b, c = ([h for h in rows if h.code not in big] for rows in (a, b, c))
    log(f"大底の異常: 時価総額が{MAX_MCAP / 1e8:,.0f}億円を超える {len(big)} 銘柄を外した")
    OUT.write_text(build(a, b, now, day, len(closes), len(bottoms), funda, news, load_comments(), c, excluded), encoding="utf-8")
    hist = Path("data/screener")
    hist.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"kind": h.kind, "code": h.code, "name": h.name, "close": h.close, "ma_slope": round(h.ma_slope, 4),
                   "from_high": round(h.from_high, 4), "buy_ratio": h.buy_ratio, "turnover": round(h.turnover),
                   "market_cap": _round(h.mcap), "shares": _round(h.shares), "float_shares": _round(h.float_shares),
                   "float_ratio": round(h.float_shares / h.shares, 4) if h.shares > 0 and h.float_shares == h.float_shares else None,
                   "volume": _round(h.vol), "volume20": _round(h.vol20),
                   **{k: (v.date() if isinstance(v, pd.Timestamp) else v if isinstance(v, (str, bool)) else _lows_text(v)
                         if k == "lows" else "→".join(f"{x:.0f}" for x in v) if isinstance(v, list) else round(v, 4))
                      for k, v in h.detail.items()}}
                  for h in a + b + c]).to_csv(hist / f"bottom_{day:%Y%m%d}.csv", index=False)
    log(f"大底の異常: A 底を固めて安値が切り上がっている {len(a)} 銘柄・B 戻り始め（陽線の連続） {len(b)} 銘柄 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
