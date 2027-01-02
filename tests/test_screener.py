import numpy as np
import pandas as pd

from screener import core
from screener.report import build


def _bars(n=60, crash=True, vol=1_000_000):
    idx = pd.bdate_range("2026-08-01", periods=n)
    rng = np.random.default_rng(0)
    close = 1000 + rng.normal(0, 5, n).cumsum()
    if crash:
        close[-1] = close[-2] * 0.80  # 最終日に急落
    df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                       "Volume": float(vol)}, index=idx)
    df.attrs["name"] = "テスト"
    return df


def _quarters(**over):
    idx = pd.to_datetime(["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"])
    q = pd.DataFrame({"revenue": [100, 100, 100, 100, 110], "op": [10, 10, 10, 10, 12], "net": [7, 7, 7, 7, 8],
                      "equity": [500] * 5, "shares": [1e6] * 5, "cash": [200] * 5, "debt": [50] * 5}, index=idx, dtype=float)
    for k, v in over.items():
        q[k] = v
    return q


def test_touch_detected_after_crash():
    t = core.find_touch("1234", _bars())
    assert t is not None and t.low_sigma <= -3 and t.date == _bars().index[-1]


def test_no_touch_without_crash_and_illiquid_skipped():
    assert core.find_touch("1234", _bars(crash=False)) is None
    assert core.find_touch("1234", _bars(vol=10)) is None  # 売買代金が少ない
    fund = _bars()
    fund.attrs["name"] = "Canadian Solar Infrastructure Fund, Inc."
    assert core.find_touch("9284", fund) is None


def test_pre_screen_uses_close_only():
    assert core.pre_screen({"A": _bars()["Close"], "B": _bars(crash=False)["Close"]}) == ["A"]


def test_judge_passes_healthy_company():
    f, fatal, _ = core.judge(_quarters(), 900, pd.Timestamp("2026-11-20"))
    assert f is not None and fatal == [] and f.verdict == "増収増益"


def test_judge_flags_fatal():
    now = pd.Timestamp("2026-11-20")
    assert "債務超過" in core.judge(_quarters(equity=[-1.0] * 5), 900, now)[1]
    _, fatal, _ = core.judge(_quarters(op=[-10, -10, -10, -10, -20], cash=[30.0] * 5), 900, now)
    assert any(x.startswith("資金繰り") for x in fatal) and "営業赤字が1年続き、拡大中" in fatal
    assert any(x.startswith("大幅な希薄化") for x in core.judge(_quarters(shares=[1e6, 1e6, 1e6, 1e6, 1.2e6]), 900, now)[1])
    assert any(x.startswith("売上の急減") for x in core.judge(_quarters(revenue=[100, 100, 100, 100, 60.0]), 900, now)[1])
    assert core.judge(None, 900, now)[0] is None


def test_report_sections():
    t = core.find_touch("1234", _bars())
    good = core.Result(t, *core.judge(_quarters(), t.close, pd.Timestamp("2026-11-20")))
    bad = core.Result(t, *core.judge(_quarters(equity=[-1.0] * 5), t.close, pd.Timestamp("2026-11-20")))
    unknown = core.Result(t, None)
    uni = pd.DataFrame({"buy_ratio": [0.12]}, index=["1234"])
    md = build([good, bad, unknown], uni, pd.Timestamp("2026-11-20 17:00"), 3.0, 1, 3700, 1e7)
    assert "致命的なファンダの問題がない **1 銘柄**" in md
    assert "債務超過" in md and "ファンダ未確認" in md and "12.0% ⚠" in md


def test_sub_report_links_and_title():
    t = core.find_touch("1234", _bars(), sigma=2.0)
    r = core.Result(t, *core.judge(_quarters(), t.close, pd.Timestamp("2026-11-20")))
    uni = pd.DataFrame({"buy_ratio": [0.01]}, index=["1234"])
    sub_md = build([r], uni, pd.Timestamp("2026-11-20 17:00"), 2.0, 1, 3700, 1e7, upper=3.0)
    assert "-2σ にタッチし、-3σ には届かなかった" in sub_md and "[README.md](README.md)" in sub_md
    main_md = build([], uni, pd.Timestamp("2026-11-20 17:00"), 3.0, 1, 3700, 1e7, sub=(2.0, 1))
    assert "[2sigma.md](2sigma.md)" in main_md


def test_names_cache_only_fetches_missing(tmp_path, monkeypatch):
    from screener import names

    path = tmp_path / "names.csv"
    names.save({"3551": "ダイニック"}, path)
    asked = []
    monkeypatch.setattr(names, "fetch_one", lambda code, s: asked.append(code) or "帝国通信工業")
    monkeypatch.setattr(names, "INTERVAL", 0)
    assert names.get(["3551", "6763"], path) == {"3551": "ダイニック", "6763": "帝国通信工業"}
    assert asked == ["6763"] and names.load(path)["6763"] == "帝国通信工業"


def _stock_and_index(event=False, market_fall=False, n=200):
    idx = pd.bdate_range("2026-02-02", periods=n)
    rng = np.random.default_rng(1)
    m = 0.01 * rng.normal(size=n)
    s = 1.0 * m + 0.003 * rng.normal(size=n)
    if market_fall:
        m[-5:] = -0.03
        s[-5:] = -0.03
    else:
        s[-5:] = -0.03
    mc, sc = 1000 * np.cumprod(1 + m), 1000 * np.cumprod(1 + s)
    vol = np.full(n, 1e6)
    op = sc.copy()
    if event:
        op[-1] = sc[-2] * 0.90
        sc[-1] = sc[-2] * 0.88
        vol[-1] = 5e6
    stock = pd.DataFrame({"Open": op, "High": np.maximum(op, sc) * 1.01, "Low": np.minimum(op, sc) * 0.99,
                          "Close": sc, "Volume": vol}, index=idx)
    index = pd.DataFrame({"Close": mc}, index=idx)
    return stock, {"TOPIX": index}


def _result(stock):
    from screener import core as c
    t = c.find_touch("1234", stock, sigma=2.0) or c.find_touch("1234", _bars(), sigma=2.0)
    return c.Result(t, *c.judge(_quarters(), t.close, pd.Timestamp("2026-11-20")))


def test_judge_drop_bad_news_is_justified():
    from screener import rank, tdnet
    stock, idx = _stock_and_index(market_fall=True)
    verdict, reasons, *_ = rank.judge_drop(_result(stock), tdnet.News(bad=["11/14 下方修正"]), stock, idx, stock.index[-1])
    assert verdict == rank.JUSTIFIED and reasons == ["11/14 下方修正"]


def test_judge_drop_market_is_unjustified_and_event_is_unclear():
    from screener import rank, tdnet
    stock, idx = _stock_and_index(market_fall=True)
    verdict, reasons, r5, share = rank.judge_drop(_result(stock), tdnet.News(), stock, idx, stock.index[-1])
    assert verdict == rank.UNJUSTIFIED and share >= 0.5 and reasons[0].startswith("地合い")
    stock, idx = _stock_and_index(event=True)
    verdict, *_ = rank.judge_drop(_result(stock), tdnet.News(), stock, idx, stock.index[-1])
    assert verdict == rank.UNCLEAR


def test_tdnet_parse_and_classify():
    from screener import tdnet
    page = ('<td class="oddnew-L kjTime" noWrap>15:00</td>\n<td class="oddnew-M kjCode" noWrap>35510</td>\n'
            '<td class="oddnew-M kjName" noWrap>ダイニック </td>\n<td class="oddnew-M kjTitle" align="left">'
            '<a href="x.pdf">通期業績予想の下方修正に関するお知らせ</a></td>\n'
            '<td class="evennew-L kjTime" noWrap>15:00</td>\n<td class="evennew-M kjCode" noWrap>35510</td>\n'
            '<td class="evennew-M kjName" noWrap>ダイニック </td>\n<td class="evennew-M kjTitle" align="left">'
            '<a href="y.pdf">自己株式の取得に係る事項の決定に関するお知らせ</a></td>')
    df = tdnet.parse(page)
    assert list(df["code"]) == ["3551", "3551"]
    df.insert(0, "date", pd.Timestamp("2026-11-14"))
    n = tdnet.classify(df, "3551")
    assert n.bad == ["11/14 下方修正"] and n.good == ["11/14 自社株買い"]


def test_adjust_splits_multiplies_shares_before_split():
    q = _quarters()
    adj = core.adjust_splits(q, [(pd.Timestamp("2026-11-01"), 2.0)])
    assert (adj["shares"] == 2e6).all() and (q["shares"] == 1e6).all()
    assert core.adjust_splits(q, []) is q


def test_ranking_splits_by_average_volume():
    from screener import rank
    from screener.report import build_ranking

    def ranked(code, vol):
        t = core.find_touch(code, _bars(vol=vol))
        r = core.Result(t, *core.judge(_quarters(), t.close, pd.Timestamp("2026-11-20")))
        return rank.Ranked(r, 70, 30, 20, 20, rank.UNJUSTIFIED, ["地合い"])

    md = build_ranking([ranked("1111", 2_000_000), ranked("2222", 50_000)], pd.Timestamp("2026-11-20 17:00"), 3.0, 1, 30)
    big, small = md.split("## 平均出来高 50万株未満")[:2]
    assert "1111" in big.split("## 平均出来高 50万株以上")[1] and "2222" not in big
    assert "2222" in small and "1111" not in small


def _prow(**kw):
    base = {"code": "1111", "name": "テスト", "close": 1000.0, "low_sigma": -3.0, "avg_volume": 100000, "total": 70,
            "fund": 30, "hope": 20, "rebound": 20, "verdict": "不当な下げ", "fund_verdict": "増収増益", "per": 9.0,
            "pbr": 0.8, "market_cap": 5e10, "buy_ratio": 0.03, "concerns": "", "reasons": "地合い", "good_news": ""}
    base.update(kw)
    return base


def test_promote_filters_and_sorts():
    from screener import promote

    rows = [
        _prow(code="A", total=70),
        _prow(code="B", total=80),
        _prow(code="C", verdict="然るべき下げ"),
        _prow(code="D", total=60),
        _prow(code="E", fund_verdict="増収減益"),
        _prow(code="F", per=20.0),
        _prow(code="G", per=None),
        _prow(code="H", buy_ratio=0.15),
        _prow(code="I", buy_ratio=None, fund_verdict="営業黒字に転換"),
    ]
    assert [r["code"] for r in promote.pick(rows)] == ["B", "A", "I"]


def test_promote_report():
    import pandas as pd
    from screener import promote

    md = promote.build([_prow(code="8508", name="Ｊトラスト", total=78)], pd.Timestamp("2026-11-28 07:00"), 826)
    assert "826 銘柄から" in md and "**1 銘柄**" in md and "| 8508 Ｊトラスト | 1,000 |" in md
    assert "60点以上なら監視を続け" in md
    assert "基準を満たす銘柄なし" in promote.build([], pd.Timestamp("2026-11-28"), 10)


def test_golden_cross_state_before_and_after():
    from screener import golden

    idx = pd.bdate_range("2026-01-01", periods=10)
    sig = pd.Series(-10.0, index=idx)
    # MACD がシグナルの下から近づいている（差 -4, -3, -2, -1 → あと1日）
    line = pd.Series([-20, -20, -20, -20, -20, -20, -14, -13, -12, -11.0], index=idx)
    state, days = golden.cross_state(line, sig)
    assert state == "あと約1日でクロス" and 0 < days <= 1
    # 差が縮んでいなければ拾わない
    assert golden.cross_state(pd.Series(-14.0, index=idx), sig) is None
    # 昨日クロスした直後
    line2 = pd.Series([-20, -20, -20, -20, -20, -20, -13, -12, -9, -8.0], index=idx)
    assert golden.cross_state(line2, sig)[0] == "1日前にクロス"
    # プラス圏のクロスは拾わない
    assert golden.cross_state(line2 + 30, sig + 30) is None


def test_golden_bar_parts_volume_and_candles():
    from screener import golden

    idx = pd.bdate_range("2026-06-01", periods=80)
    close = pd.Series(1000.0, index=idx)
    rng = np.r_[np.full(75, 40.0), np.full(5, 10.0)]  # 直近5日だけ値幅が小さい
    df = pd.DataFrame({"High": close + rng / 2, "Low": close - rng / 2, "Close": close, "Volume": 300_000.0}, index=idx)
    assert golden.bar_parts(df, 1.0) is None  # 100万株を超えた日がない
    df.iloc[-30, df.columns.get_loc("Volume")] = 1_500_000.0
    r = golden.bar_parts(df, 1.0)
    assert r["candle"] == 1.0 and r["candle_ratio"] < 0.8 and r["max_volume"] == 1_500_000.0
    assert golden.bar_parts(df, 0.5)["candle"] == 0.5  # 終値が EMA20 から離れていれば減る


def test_golden_score_weights_and_partial_credit():
    from screener import golden

    assert golden.score({k: 1.0 for k in golden.WEIGHTS}) == 100
    assert golden.score({"ema": 1.0, "candle": 1.0}) == 60  # ①② が重い
    assert golden._lin(0.03, 0.03, 0.06) == 1 and golden._lin(0.045, 0.03, 0.06) == 0.5 and golden._lin(0.07, 0.03, 0.06) == 0
    assert [golden.mark(p) for p in (1, 0.7, 0.2, 0)] == ["◎", "○", "△", "×"]

def test_fresh_bars_refetches_then_drops_stale(monkeypatch):
    import screener.__main__ as m

    day = pd.Timestamp("2026-11-24")
    good = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-11-20", "2026-11-24"]))
    old = pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime(["2026-11-20"]))
    calls = []

    def fake(codes, days=400):
        calls.append(list(codes))
        # A は2回目で最新になる。B はずっと古いまま
        return {c: (good if c == "A" and len(calls) > 1 else (good if c == "C" else old)) for c in codes}

    monkeypatch.setattr(m, "daily_bars", fake)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    bars = m.fresh_bars(["A", "B", "C"], day, retries=2)
    assert sorted(bars) == ["A", "C"]
    assert calls[1] == ["A", "B"] and calls[2] == ["B"]


def test_golden_settled_day_skips_intraday_bar():
    from screener import golden

    assert golden.settled_day(pd.Timestamp("2026-11-30 12:33")) == pd.Timestamp("2026-11-29")
    assert golden.settled_day(pd.Timestamp("2026-11-30 19:00")) == pd.Timestamp("2026-11-30")


def _bottom_bars(n=300):
    """1年で半分まで下げ、直近は安値近くで出来高も値動きも小さい日足。"""
    idx = pd.bdate_range("2025-09-01", periods=n)
    close = np.r_[np.linspace(2000, 1000, n - 40), np.full(40, 1000.0)]
    df = pd.DataFrame({"Open": close * 0.999, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                       "Volume": np.r_[np.full(n - 40, 1_000_000.0), np.full(40, 300_000.0)]}, index=idx)
    return df


def test_bottom_is_bottom():
    from screener import bottom

    df = _bottom_bars()
    assert bottom.is_bottom(df["Close"]) is not None
    assert bottom.is_bottom(pd.Series(np.linspace(1000, 2000, 300))) is None  # 上げてきた銘柄は大底ではない
    # 1年の安値から離れていても、高値から25%以上下で60日線が下向きなら対象
    mid = pd.Series(np.linspace(2000, 1300, 300))
    mid.iloc[50] = 900.0  # 1年の安値は前の急落の日（今は安値から+44%）
    assert bottom.is_bottom(mid) is not None
    # 戻してきて60日線が上向きなら対象外
    back = pd.Series(np.r_[np.linspace(2000, 800, 200), np.linspace(800, 1300, 100)])
    assert bottom.is_bottom(back) is None


def test_bottom_silent_volume():
    from screener import bottom

    df = _bottom_bars()
    assert bottom.silent_volume(df) is None
    df.iloc[-2, df.columns.get_loc("Volume")] = 1_500_000.0  # 5倍に増えたが値は動かない
    r = bottom.silent_volume(df)
    assert r is not None and r["spike"] >= 3 and abs(r["move"]) <= 0.03
    df.iloc[-1, df.columns.get_loc("Close")] = 1100.0  # 値も動いたら C ではない
    assert bottom.silent_volume(df) is None


def test_latest_day_uses_day_most_stocks_have():
    from screener.__main__ import latest_day

    old = pd.Series([1.0], index=pd.to_datetime(["2026-11-30"]))
    new = pd.Series([1.0], index=pd.to_datetime(["2026-12-01"]))
    assert latest_day({"a": old, "b": old, "c": old, "d": new}) == pd.Timestamp("2026-11-30")
    assert latest_day({"a": old, "b": new, "c": new}) == pd.Timestamp("2026-12-01")


def _tsubaki():
    from pathlib import Path

    return pd.read_csv(Path(__file__).with_name("data_6464_tsubaki.csv"), index_col=0, parse_dates=True)


def test_bottom_tsubaki_nakashima_is_model_sell_exhaustion(monkeypatch):
    """売り枯れの模範（2026/12 のツバキ・ナカシマ 6464）を B で拾う。

    11/16 から約3週間で 280円 → 145円（-48%）、出来高はふだんの4〜5倍に膨らんだあと、
    底で売りのピークの約3分の2に細りつつ、ふだんの2倍以上は保ち、12/8〜12/10 に陽線が出始めた。
    """
    from screener import bottom

    df = _tsubaki()
    assert bottom.is_bottom(df["Close"]) is not None  # 下げ続けている
    # 底（12/8 の 136円）のあと 142→148 と2日続けて安値が切り上がった
    r = bottom.rally_after_bottom(df)
    assert r is not None and [v for _, v in r["lows"]] == [142.0, 148.0]
    assert r is not None and r["up_days"] == 3
    assert r["from_peak"] <= 0.7 and r["vs_year"] >= 1.2  # 枯れつつも、冷めきっていない
    assert r["peak_move"] <= -0.05  # 出来高のピークは急落の売り
    assert bottom.rally_after_bottom(df.loc[:"2026-12-04"]) is None  # 12/4 は陰線（まだ陽線が出始めていない）


def test_bottom_sell_exhaustion_rejects_other_shapes(monkeypatch):
    from screener import bottom

    monkeypatch.setattr(bottom, "HL_MIN", 0)

    vol, op = _tsubaki().columns.get_loc("Volume"), _tsubaki().columns.get_loc("Open")
    dead = _tsubaki()
    dead.iloc[-5:, vol] = 200_000.0  # 出来高が完全に枯れて冷めきった（1年の中央値の6割）
    assert bottom.rally_after_bottom(dead) is None
    busy = _tsubaki()
    busy.iloc[-5:, vol] = 1_500_000.0  # 出来高が減っていない
    assert bottom.rally_after_bottom(busy) is None
    red = _tsubaki()
    red.iloc[-1, op] = red["Close"].iloc[-1] + 5  # 最新の日が陰線
    assert bottom.rally_after_bottom(red) is None
    already = _tsubaki()
    for i in range(6, 16):  # その前の10日も陽線ばかり（「出始め」ではない）
        already.iloc[-i, op] = already["Close"].iloc[-i] - 1
    assert bottom.rally_after_bottom(already) is None


def test_bottom_build_comments_section():
    from screener import bottom
    now = pd.Timestamp("2026-12-16 19:00")
    hit = bottom.Hit("C", "1234", "テスト", 500.0, -0.05, -0.4,
                     {"spike": 4.0, "spike_day": now, "move": 0.0, "spike_range": 0.5, "spike_body": 0.0}, 0.01, 1e7)
    old = bottom.Hit("C", "5678", "古い", 300.0, -0.05, -0.4,
                     {"spike": 3.5, "spike_day": now, "move": 0.0, "spike_range": 0.5, "spike_body": 0.0}, 0.01, 1e7)
    comments = {"1234": {"date": "2026-12-16", "text": "○ 本業は好調（推定）"},
                "5678": {"date": "2026-10-01", "text": "前のコメント"}}
    md = bottom.build([], [], now, now, 100, 10, {}, {}, comments, [hit, old])
    assert "## 銘柄ごとのファンダとコメント" in md
    assert "### 1234 テスト" in md and "○ 本業は好調（推定）" in md
    assert "コメント（10/01・古い）" in md
    assert "| [1234 テスト](#b-1234) | [○](#b-1234) |" in md and '<a id="b-1234"></a>' in md


def _weekly_drop_frame(rebound_weeks=(0.12, 0.08, 0.10), drop=0.55):
    """横ばい→急落→戻しの日足（金曜締めで週足にすると、ジーニーのような形）。"""
    import numpy as np

    days = pd.bdate_range("2024-01-01", periods=600)
    price = np.full(len(days), 1000.0)
    n = len(days)
    k = n - 5 * (len(rebound_weeks) + 3)
    price[k:k + 10] = np.linspace(1000, 1000 * (1 - drop), 10)
    p = 1000 * (1 - drop)
    price[k + 10:k + 15] = p
    i = k + 15
    for r in rebound_weeks:
        p *= 1 + r
        price[i:i + 5] = np.linspace(price[i - 1], p, 5)
        i += 5
    price[i:] = p
    return pd.DataFrame({"Open": price, "High": price * 1.01, "Low": price * 0.99, "Close": price, "Volume": 1000.0}, index=days)


def test_ema_rebound_finds_drop_and_bounce(monkeypatch):
    from screener import bottom
    from screener.bottom import ema_rebound

    monkeypatch.setattr(bottom, "HL_MIN", 0)  # 合成データは一直線なので押し安値がない

    d = ema_rebound(_weekly_drop_frame())
    assert d is not None
    assert d["gap"] <= -0.30 and d["rebound"] >= 0.10 and d["to_s"] > 0
    # 戻しすぎて13週線を超えたら外れる
    assert ema_rebound(_weekly_drop_frame(rebound_weeks=(0.4, 0.4, 0.4))) is None
    # 浅い下げは外れる
    assert ema_rebound(_weekly_drop_frame(drop=0.15)) is None


def _oversold_frame(up_days=3, drop=0.45):
    """横ばい → 急落 → 底 → 陽線が続く日足。"""
    import numpy as np

    days = pd.bdate_range("2025-10-01", periods=320)
    close = np.full(len(days), 1000.0)
    n = len(days)
    close[n - 20:n - 10] = np.linspace(1000, 1000 * (1 - drop), 10)
    close[n - 10:] = 1000 * (1 - drop)
    df = pd.DataFrame({"Open": close + 2, "High": close + 5, "Low": close - 5, "Close": close, "Volume": 10000.0}, index=days)
    for k in range(up_days):  # 最後の up_days 日を陽線に（少しずつ上げる）
        i = n - up_days + k
        df.iloc[i, df.columns.get_loc("Close")] = df["Close"].iloc[i - 1] + 10
        df.iloc[i, df.columns.get_loc("Open")] = df["Close"].iloc[i - 1] + 2
        df.iloc[i, df.columns.get_loc("High")] = df["Close"].iloc[i] + 3
        df.iloc[i, df.columns.get_loc("Low")] = df["Close"].iloc[i - 1]
    return df


def test_bottom_oversold_rebound():
    from screener import bottom as bt

    r = bt.oversold_rebound(_oversold_frame())
    assert r is not None and r["streak"] == 3 and "1年の高値から" in r["why"]
    assert bt.oversold_rebound(_oversold_frame(up_days=2)) is None  # 陽線が2日だけ
    assert bt.oversold_rebound(_oversold_frame(drop=0.10)) is None  # 下げすぎていない
    h = bt.Hit("B", "6562", "ジーニー", 600.0, -0.05, -0.4, r, 0.01, 1e7)
    md = bt.build([], [h], pd.Timestamp("2027-01-04 19:00"), pd.Timestamp("2027-01-04"), 10, 5, {}, {}, {})
    assert '<a id="t-b"></a>' in md and "## B. 今まさに戻り始めて勢いがある（陽線が3日連続。1 銘柄）" in md
    assert "[6562 ジーニー](#b-6562)" in md and "[↑ B の表へ](#t-b)" in md
    assert "## A. 底を固めて、安値が切り上がっている（0 銘柄）" in md


def test_bottom_base_firming():
    from screener import bottom as bt

    df = _oversold_frame(up_days=0)
    n = len(df)
    # 底のあと、押し安値が 560 → 580 と切り上がる（陰線もまじる）
    lows = [550, 570, 560, 590, 580, 600, 610]
    for k, v in enumerate(lows):
        i = n - len(lows) + k
        df.iloc[i, df.columns.get_loc("Low")] = v
        df.iloc[i, df.columns.get_loc("Close")] = v + 8
        df.iloc[i, df.columns.get_loc("Open")] = v + 10  # 陰線
        df.iloc[i, df.columns.get_loc("High")] = v + 15
    df.iloc[n - 8, df.columns.get_loc("Low")] = 540  # 底
    r = bt.base_firming(df)
    assert r is not None and [v for _, v in r["lows"]][:2] == [560.0, 580.0] and r["streak"] == 0
    assert bt.oversold_rebound(df) is None  # 陽線は続いていないので B には入らない
    h = bt.Hit("A", "1234", "テスト", 618.0, -0.05, -0.4, r, 0.01, 1e7)
    md = bt.build([h], [], pd.Timestamp("2027-01-04 19:00"), pd.Timestamp("2027-01-04"), 10, 5, {}, {}, {})
    assert "出来高（直近3営業日。古い→新しい）" in md and "[↑ A の表へ](#t-a)" in md
    assert "## A・B の両方に当てはまる（0 銘柄）" in md
    md2 = bt.build([h], [bt.Hit("B", "1234", "テスト", 618.0, -0.05, -0.4, r, 0.01, 1e7)], pd.Timestamp("2027-01-04 19:00"),
                   pd.Timestamp("2027-01-04"), 10, 5, {}, {}, {})
    assert "## A・B の両方に当てはまる（1 銘柄）" in md2 and md2.index('id="t-ab"') < md2.index('id="t-a"')


def test_rising_lows_geniee():
    """ジーニー（6562）の 2026/11〜12 の日足の安値。底 477円（11/26）→ 押し安値 478（11/30）→ 535（12/9）→ 563（12/11）と切り上がる。"""
    from screener import bottom

    days = pd.to_datetime(["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02",
                           "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
                           "2026-12-14", "2026-12-15"])
    low = [521, 483, 477, 489, 478, 480, 501, 525, 556, 546, 535, 557, 575, 563, 596, 629]
    df = pd.DataFrame({"Low": [float(x) for x in low]}, index=days)
    r = bottom.rising_lows(df, pd.Timestamp("2026-11-26"))
    assert r is not None and [v for _, v in r] == [478.0, 535.0, 563.0]
    # 押し安値が前を割ったら（535 → 530）切り上がっていない
    broken = df.copy()
    broken.loc["2026-12-11", "Low"] = 530.0
    assert bottom.rising_lows(broken, pd.Timestamp("2026-11-26")) is None
    # いちばん新しい押し安値（563）を今日割ったら外れる
    fell = df.copy()
    fell.loc["2026-12-15", "Low"] = 560.0
    assert bottom.rising_lows(fell, pd.Timestamp("2026-11-26")) is None
    # 底のあと押し安値がなく、安値の切り上げが1日だけ（まだ足りない）は外れる。2日続けば入る
    up = pd.DataFrame({"Low": [500.0, 477.0, 490.0]}, index=days[:3])
    assert bottom.rising_lows(up, days[1]) is None
    up2 = pd.DataFrame({"Low": [500.0, 477.0, 490.0, 510.0]}, index=days[:4])
    assert [v for _, v in bottom.rising_lows(up2, days[1])] == [490.0, 510.0]


def test_rising_lows_straight_run_mdm():
    """日本MDM（7600）の 2026/12 の日足の安値。底 217円（12/11）のあと押さずに 219→223→229→242→250 と毎日切り上がった。"""
    from screener import bottom

    days = pd.to_datetime(["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17",
                           "2026-12-18"])
    df = pd.DataFrame({"Low": [226.0, 226.0, 217.0, 219.0, 223.0, 229.0, 242.0, 250.0]}, index=days)
    r = bottom.rising_lows(df, pd.Timestamp("2026-12-11"))
    assert r is not None and [v for _, v in r] == [219.0, 223.0, 229.0, 242.0, 250.0]
    # 今日の安値が前の日を割ったら（一直線が途切れ、押し安値もまだ1つ）外れる
    df.loc["2026-12-18", "Low"] = 240.0
    assert bottom.rising_lows(df, pd.Timestamp("2026-12-11")) is None


def test_bottom_size_cells_and_line():
    from screener import bottom as bt
    h = bt.Hit("A", "7600", "日本MDM", 260.0, -0.05, -0.4, {}, 0.02, 1e8,
               shares=26_353_536, float_shares=14_892_647, vol=500_000, vol20=250_000)
    cells = bt._size_cells(h)
    assert cells == "69億円 | 1,489万株（57%・39億円） | 50万株（20日平均の2.0倍・浮動株の3.36%）"
    assert "浮動株 1,489万株" in bt._size_line(h)
    blank = bt.Hit("B", "1234", "x", 100.0, 0, 0, {}, float("nan"), 1e7)
    assert bt._size_cells(blank) == "- | - | -"
    assert "浮動株 不明" in bt._size_line(blank)


def test_bottom_build_sorts_by_market_cap():
    from screener import bottom as bt
    now = pd.Timestamp("2026-12-16 19:00")
    d = {"spike": 4.0, "spike_day": now, "move": 0.0, "spike_range": 0.5, "spike_body": 0.0}
    big = bt.Hit("C", "1111", "大きい", 1000.0, 0, -0.4, d, 0.01, 1e7, shares=1e8)
    small = bt.Hit("C", "2222", "小さい", 100.0, 0, -0.4, d, 0.01, 1e7, shares=1e6)
    unknown = bt.Hit("C", "3333", "不明", 100.0, 0, -0.4, d, 0.01, 1e7)
    md = bt.build([], [], now, now, 10, 5, {}, {}, {}, [unknown, big, small])
    assert md.index("[2222 小さい]") < md.index("[1111 大きい]") < md.index("[3333 不明]")


def test_bottom_previous_day(tmp_path):
    from screener import bottom as bt
    p = tmp_path / "t.md"
    assert bt.previous_day(p) is None
    p.write_text("# 大底の異常\n\n更新: 2026-12-21 23:38（日本時間）　2026-12-21 の終値まで。対象 3,754 銘柄\n", encoding="utf-8")
    assert bt.previous_day(p) == pd.Timestamp("2026-12-21")


def test_risk_going_concern():
    from screener.risk import going_concern

    toc = "（４）継続企業の前提に関する重要事象等 …………………… 3\n（継続企業の前提に関する注記） ……………… 9\n"
    none = toc + "（継続企業の前提に関する注記）\n該当事項はありません。\n"
    assert going_concern(none) == []
    gc = toc + "（４）継続企業の前提に関する重要事象等\n当社グループは、前連結会計年度において20期連続の営業損失を計上し…\n（継続企業の前提に関する注記）\n該当事項はありません。\n"
    assert going_concern(gc) == ["継続企業の前提に関する重要事象等"]
    note = toc + "（継続企業の前提に関する注記）\n当社は債務超過となっており、継続企業の前提に重要な疑義を生じさせるような状況が存在しております。\n"
    assert going_concern(note) == ["継続企業の前提に関する注記"]


def test_risk_titles():
    from screener.risk import title_reasons

    assert title_reasons("2026年３月期決算発表の延期に関するお知らせ") == ["決算・報告書の提出の延期"]
    assert title_reasons("特別調査委員会設置に関するお知らせ") == ["不正・不適切な会計の調査"]
    assert title_reasons("継続企業の前提に関する注記についてのお知らせ") == ["継続企業の前提の注記・重要事象"]
    assert title_reasons("3D Investment Partnersからの第三者委員会設置に関する書簡の受領") == []
    assert title_reasons("決算説明会の開催に関するお知らせ") == []
    assert title_reasons("連結子会社の債務超過の解消に関するお知らせ") == []


def test_risk_ms_warrant():
    from screener.risk import title_reasons

    ms = "MS ワラント（行使価額が下がっていく新株予約権など）"
    assert title_reasons("第三者割当による第12回新株予約権（行使価額修正条項付）の発行に関するお知らせ") == [ms]
    assert title_reasons("行使価額修正条項付新株予約権の月間行使状況に関するお知らせ") == [ms]
    assert title_reasons("ストックオプション（新株予約権）の発行に関するお知らせ") == []


def test_risk_delay_titles():
    from screener.risk import title_reasons

    d = ["決算・報告書の提出の延期"]
    assert title_reasons("2027年３月期第２四半期決算短信の開示の延期に関するお知らせ") == d
    assert title_reasons("2026年８月期有価証券報告書の提出期限延長申請に係る承認のお知らせ") == d
    assert title_reasons("【上場企業向け「決算短信英訳支援プログラム」のお知らせ】決算短信の英訳3か月無料を全上場企業に拡大") == []
