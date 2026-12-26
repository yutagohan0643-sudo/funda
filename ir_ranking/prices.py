"""時価総額と、開示日の株価の動き（Yahoo Finance）。"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import date

import pandas as pd
import requests

SHARES_URL = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}"


@dataclass
class Quote:
    close: float = math.nan  # 開示日（またはその直前）の終値
    change: float = math.nan  # 開示日の前日比
    high_change: float = math.nan  # 開示日の高値の前日比（場中にどこまで吹いたか）
    market_cap: float = math.nan  # 円
    shares: float = math.nan  # 発行済株式数
    pre20: float = math.nan  # 開示日の終値の、20営業日前からの騰落（引け後の開示用）
    pre20_prev: float = math.nan  # 開示日の前日の終値の、その20営業日前からの騰落（場中・寄り前の開示用）
    prev_close: float = math.nan  # 開示日の前日の終値


def shares(code: str, session: requests.Session) -> float:
    from backtest.data import to_symbol

    start = int((pd.Timestamp.now() - pd.DateOffset(years=2)).timestamp())
    params = {"type": "quarterlyOrdinarySharesNumber,annualOrdinarySharesNumber", "period1": start, "period2": int(time.time()) + 86400}
    for wait in (10, 30, None):  # 429（問い合わせが多すぎる）なら間をおいて取り直す
        r = session.get(SHARES_URL.format(symbol=to_symbol(code)), params=params, timeout=30)
        if r.status_code != 429 or wait is None:
            break
        time.sleep(wait)
    r.raise_for_status()
    vals = []
    for res in r.json()["timeseries"]["result"] or []:
        t = res["meta"]["type"][0]
        vals += [(v["asOfDate"], float(v["reportedValue"]["raw"])) for v in res.get(t) or [] if v]
    return max(vals)[1] if vals else math.nan


def quote(code: str, day: date, session: requests.Session | None = None) -> Quote:
    from backtest.data import fetch_yahoo

    s = session or requests.Session()
    s.headers.setdefault("User-Agent", "Mozilla/5.0")
    q = Quote()
    try:
        px = fetch_yahoo(code, pd.Timestamp(day) - pd.Timedelta(days=45), day)
        px = px[px.index <= pd.Timestamp(day)]
        if len(px):
            q.close = float(px["Close"].iloc[-1])
            c = px["Close"].astype(float)
            if len(c) >= 21:
                q.pre20 = c.iloc[-1] / c.iloc[-21] - 1
            prev = c[c.index < pd.Timestamp(day)]
            if len(prev):
                q.prev_close = float(prev.iloc[-1])
                if len(prev) >= 21:
                    q.pre20_prev = prev.iloc[-1] / prev.iloc[-21] - 1
            if len(px) >= 2 and px.index[-1] == pd.Timestamp(day):
                q.change = q.close / float(px["Close"].iloc[-2]) - 1
                q.high_change = float(px["High"].iloc[-1]) / float(px["Close"].iloc[-2]) - 1
    except Exception:
        return q
    try:
        q.shares = shares(code, s)
        q.market_cap = q.close * q.shares
    except Exception:
        pass
    return q
