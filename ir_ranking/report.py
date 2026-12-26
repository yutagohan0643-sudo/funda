"""銘柄ごとに材料をまとめて点数を出し、ランキングの Markdown を作る。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

import json
import re
from pathlib import Path

from .classify import ROUTINE_RE, Scored, finalize, is_unusual

# 種類ごとの過去の反応（research/evaluate.py が書き出す）。翌営業日の TOPIX との差
STATS_FILE = Path(__file__).parent / "kind_stats.json"
STATS = json.loads(STATS_FILE.read_text(encoding="utf-8"))["kinds"] if STATS_FILE.exists() else {}
STATS_MIN_N = 10  # これ未満の件数しかない種類は出さない
from .prices import Quote
from .tdnet import Disclosure

# ---- 時価総額の倍率（小さい会社ほど同じ材料でも株価が動きやすい） ----
BASE_CAP = 300e8  # 時価総額 300億円で倍率 1.0
CAP_POWER = 0.07  # 検証では時価総額 30億未満と 3000億超で反応の大きさの差は 1.4倍ほど
CAP_MIN, CAP_MAX = 0.85, 1.25
ORDER_POINTS_PER_PCT = 2.0  # 受注額が時価総額の 1% ごとに +2点
ORDER_MAX = 40
GOOD, BAD = 10, -10  # この点数以上を好材料、以下を悪材料として載せる
CONTEXT_DROP = -0.20  # 直前20日でこれ以上下げていたら
CONTEXT_CHEAP = 300  # 株価がこれ未満なら
CONTEXT_POINTS = 6  # それぞれの上乗せ（好材料か思惑があるときだけ。2つの期間で別々に確かめた）
CLOSE_TIME = "15:30"  # 東証の大引け。この時刻ちょうど以降の開示は翌営業日の材料


# 思惑の点数の時価総額による倍率（検証: 500億円未満は思惑系が平均 +9〜11%、500億円以上はほぼ動かない）
HYPE_CAPS = [(100e8, 1.2), (500e8, 1.0)]  # (この時価総額未満なら, 倍率)
HYPE_LARGE = 0.2  # 500億円以上


# 広めの思惑（前向きな事業の言葉だけ）は小型株でしか効いていなかった（100億円未満 +3.2%、100〜300億 +1.9%、それ以上はほぼ差なし）
BROAD_CAPS = [(100e8, 1.0), (300e8, 0.5)]


def hype_factor(market_cap: float, broad: bool = False) -> float:
    if broad:
        if market_cap is None or math.isnan(market_cap) or market_cap <= 0:
            return 0.5
        for limit, f in BROAD_CAPS:
            if market_cap < limit:
                return f
        return 0.0
    if market_cap is None or math.isnan(market_cap) or market_cap <= 0:
        return 1.0
    for limit, f in HYPE_CAPS:
        if market_cap < limit:
            return f
    return HYPE_LARGE


@dataclass
class Item:
    d: Disclosure
    s: Scored


@dataclass
class Stock:
    code: str
    name: str
    items: list[Item] = field(default_factory=list)
    quote: Quote = field(default_factory=Quote)

    @property
    def raw(self) -> float:
        """同じ種類の開示が複数（本体と説明資料など）あれば一番強いものだけ数える。"""
        best: dict[str, float] = {}
        for i in self.items:
            k = i.s.kind
            if abs(i.s.score) > abs(best.get(k, 0)):
                best[k] = i.s.score
        return sum(best.values())

    @property
    def cap_factor(self) -> float:
        mc = self.quote.market_cap
        if math.isnan(mc) or mc <= 0:
            return 1.0
        return min(CAP_MAX, max(CAP_MIN, (BASE_CAP / mc) ** CAP_POWER))

    @property
    def order_bonus(self) -> float:
        mc = self.quote.market_cap
        amt = sum(i.s.amount for i in self.items if not math.isnan(i.s.amount))
        if not amt or math.isnan(mc) or mc <= 0:
            return 0.0
        return min(ORDER_MAX, amt / mc * 100 * ORDER_POINTS_PER_PCT)

    @property
    def hype(self) -> float:
        """思惑の点数（同じ話題の開示が複数あっても一番大きいものだけ）。小型株ほど効き、大型株ではほとんど効かない。"""
        mc = self.quote.market_cap
        return max((i.s.hype * hype_factor(mc, bool(i.s.feat.get("hype_broad"))) for i in self.items), default=0.0)

    @property
    def total(self) -> float:
        tob = [i.s.score for i in self.items if i.s.kind.startswith("TOB・MBO") and not math.isnan(i.s.tob_price)]
        tob = tob or [i.s.score for i in self.items if i.s.kind.startswith("TOB・MBO") and not i.s.followup]
        if tob:  # TOB は買付価格に張り付くので、ほかの材料や規模では動かない
            return max(tob)
        return (self.raw + self.order_bonus) * self.cap_factor + self.hype + self.context

    @property
    def context(self) -> float:
        """株価の状態の上乗せ（好材料か思惑があるときだけ）。過去2つの期間のどちらでも、
        直前20日で20%以上下げていた銘柄と、株価300円未満の銘柄は、同じ材料でも翌日よく吹いた。"""
        if self.raw <= 0 and self.hype <= 0:
            return 0.0
        q = self.quote
        pre20, px = (q.pre20, q.close) if self.after_close else (q.pre20_prev, q.prev_close)
        if math.isnan(px):
            px = q.close
        pts = 0.0
        if not math.isnan(pre20) and pre20 <= CONTEXT_DROP:
            pts += CONTEXT_POINTS
        if not math.isnan(px) and px < CONTEXT_CHEAP:
            pts += CONTEXT_POINTS
        return pts

    def context_facts(self) -> list[str]:
        if not self.context:
            return []
        q = self.quote
        pre20, px = (q.pre20, q.close) if self.after_close else (q.pre20_prev, q.prev_close)
        px = q.close if math.isnan(px) else px
        out = []
        if not math.isnan(pre20) and pre20 <= CONTEXT_DROP:
            out.append(f"直前20日 {pre20:+.0%}（下げた後の好材料は吹きやすい）")
        if not math.isnan(px) and px < CONTEXT_CHEAP:
            out.append(f"株価 {px:,.0f}円（低位株は吹きやすい）")
        return out

    @property
    def slow(self) -> bool:
        """じわじわ上がりやすい開示（バイオの治験・承認・導出、優待の新設、新製品・承認・特許など）があるか。"""
        return any(i.s.feat.get("slow") for i in self.items) and self.total > BAD

    @property
    def style(self) -> str:
        if self.slow:
            return "じわじわ型"
        if self.total >= GOOD:
            return "翌日型"
        return ""

    @property
    def main(self) -> Item:
        return max(self.items, key=lambda i: abs(i.s.score + i.s.hype))

    @property
    def after_close(self) -> bool:
        """一番強い材料が大引け後（翌営業日の材料）か。"""
        return self.main.d.time >= CLOSE_TIME


def group(items: list[Item], quotes: dict[str, Quote] | None = None) -> list[Stock]:
    out: dict[str, Stock] = {}
    for it in items:
        st = out.setdefault(it.d.code, Stock(it.d.code, it.d.name))
        st.items.append(it)
    for code, q in (quotes or {}).items():
        if code in out:
            out[code].quote = q
            for it in out[code].items:
                finalize(it.s, q.close, q.shares)
    return list(out.values())


def _cap(v: float) -> str:
    if math.isnan(v):
        return "-"
    return f"{v / 1e12:.1f}兆" if v >= 1e12 else f"{v / 1e8:,.0f}億"


def _pct(v: float) -> str:
    return "-" if math.isnan(v) else f"{v:+.1%}"


def _stars(v: float) -> str:
    a = abs(v)
    n = 5 if a >= 70 else 4 if a >= 45 else 3 if a >= 25 else 2 if a >= 15 else 1
    return ("★" if v > 0 else "▼") * n


def _cell(s: str) -> str:
    return s.replace("|", "／").replace("\n", " ")


def _row(rank: int, st: Stock) -> str:
    m = st.main
    when = f"{m.d.time}" + ("（引け後）" if st.after_close else "（場中）")
    facts = []
    for it in sorted(st.items, key=lambda i: -abs(i.s.score + i.s.hype)):
        if it.s.score == 0 and not it.s.hype and it is not m:
            continue
        f = it.s.kind + (f"：{'・'.join(it.s.facts)}" if it.s.facts else "")
        facts.append(f"[{_cell(f)}]({it.d.pdf})" + _past(it.s))
    extra = len([i for i in st.items if i.s.score == 0 and not i.s.hype and i is not m])
    if extra:
        facts.append(f"ほか{extra}件")
    if not any(i.s.kind.startswith("TOB・MBO") for i in st.items):
        facts += [_cell(f) for f in st.context_facts()]
    if st.style == "じわじわ型":
        why = "・".join(dict.fromkeys(str(i.s.feat["slow"]) for i in st.items if i.s.feat.get("slow")))
        facts.insert(0, f"**じわじわ型**（{_cell(why)}）")
    elif st.style:
        facts.insert(0, f"**{st.style}**")
    react = _pct(st.quote.change) if not st.after_close else "翌日"
    if not st.after_close and not math.isnan(st.quote.high_change):
        react += f"<br>高値 {_pct(st.quote.high_change)}"
    return (f"| {rank} | {_stars(st.total)} {st.total:+.0f} | {st.code} | {_cell(st.name)} | {when} | "
            f"{'<br>'.join(facts)} | {_cap(st.quote.market_cap)} | {react} |")


def _past(s: Scored) -> str:
    """同じ種類の開示の過去の反応。好材料は爆発力（高値）、悪材料は終値で出す。"""
    st = STATS.get(s.kind)
    if s.followup or not st or st["n"] < STATS_MIN_N:
        return ""
    if s.score >= 0 and st.get("high") is not None:
        after = f"・その後10日 {st['after10']:+.1%}" if st.get("after10") is not None else ""
        return f" （過去: 高値 ふだん比 {st['high']:+.1%}・+5%以上吹いた {st['high_hit']:.0%}{after}・{st['n']}件）"
    return f" （過去: 終値 {st['mean']:+.1%}・下げた {1 - st['up']:.0%}・{st['n']}件）"


HEAD = "| 順位 | 材料度 | コード | 銘柄 | 時刻 | 材料（クリックで開示PDF） | 時価総額 | 当日の株価 |\n|---:|---|---|---|---|---|---:|---:|"


UNUSUAL_HEAD = "| コード | 銘柄 | 時刻 | 開示（クリックでPDF） | 時価総額 | 当日の株価 |\n|---|---|---|---|---:|---:|"


def _unusual_rows(stocks: list[Stock]) -> list[str]:
    rows = []
    for st in stocks:
        for it in st.items:
            if not is_unusual(it.s, it.d.title, it.d.name):
                continue
            after = it.d.time >= CLOSE_TIME
            when = f"{it.d.time}" + ("（引け後）" if after else "（場中）")
            react = "翌日" if after else _pct(st.quote.change)
            rows.append((it.d.time, f"| {st.code} | {_cell(st.name)} | {when} | [{_cell(it.d.title)}]({it.d.pdf}) | {_cap(st.quote.market_cap)} | {react} |"))
    return [r for _, r in sorted(rows)]


def build(day: date, stocks: list[Stock], all_items: list[Item], top: int = 50) -> str:
    good = sorted([s for s in stocks if s.total >= GOOD], key=lambda s: -s.total)
    bad = sorted([s for s in stocks if s.total <= BAD], key=lambda s: s.total)
    hyped = sorted([s for s in stocks if s.hype > 0], key=lambda s: -s.total)
    slow = sorted([s for s in stocks if s.slow], key=lambda s: -s.total)
    unusual = _unusual_rows(stocks)
    kinds = Counter(i.s.kind for i in all_items)
    out = [
        f"# IR 材料ランキング（{day:%Y年%m月%d日}の適時開示）",
        "",
        f"TDnet に出たその日の開示 **{len(all_items)}件** をすべて読み、好材料・悪材料の強さを点数にしたランキングです。"
        f"決算短信・決算説明資料・月次・ETF の開示は対象外（{kinds.get('決算・月次・ETFなど（対象外）', 0)}件）。",
        "",
        "点数は機械的な目安。材料の列から開示 PDF を開いて確かめること。15:30 以降の開示は翌営業日の材料。点数の見方は一番下",
        "",
        f"## 好材料（{len(good)}銘柄）",
        "",
        HEAD,
        *[_row(i + 1, s) for i, s in enumerate(good[:top])],
        "",
        f"## じわじわ上がりやすい開示（{len(slow)}銘柄）",
        "",
        "翌日よりも、その後の数日〜数週間で伸びやすかった種類の開示（バイオの治験・承認・導出、株主優待の新設、新製品・承認・特許、自社株価予約取引など）。"
        "点数に関係なく全部載せる。過去の検証では、翌日の終値から20日後までに TOPIX より平均 +7.5%（+10%以上伸びたのが 35%）。"
        "ほかの好材料（業績の上方修正・自社株買い・増配・M&A・提携の思惑など）は**翌日型**で、翌日の終値から20日後までは平均 -3.3% と少し戻った",
        "",
        HEAD,
        *[_row(i + 1, s) for i, s in enumerate(slow)],
        "",
        f"## 思惑の開示（{len(hyped)}銘柄）",
        "",
        "表題にテーマ（半導体・AI・データセンター・蓄電池・量子・宇宙・防衛など）・大手の相手先・提携や参入がある開示。"
        "点数に関係なく全部載せる。過去1か月では、テーマ＋提携・参入の小型株（時価総額100億円未満）は翌営業日の高値がふだんより平均 +10.6%、"
        "+10%以上吹いたのが 33%。大型株（500億円以上）はほぼ動かなかった",
        "",
        HEAD,
        *[_row(i + 1, s) for i, s in enumerate(hyped)],
        "",
        f"## 型にない開示（特別枠・{len(unusual)}件）",
        "",
        "どの型（決まった種類・思惑・じわじわ型）にも当てはまらず、点数を付けていない開示。機械では良し悪しを決めないので、表題を見て自分で判断する。"
        "監査法人の交代・報告書の提出・決算の補足資料・支配株主等に関する事項・REIT（投資法人）などの決まりきった書類は外している。時刻順",
        "",
        UNUSUAL_HEAD,
        *unusual,
        "",
        f"## 悪材料（{len(bad)}銘柄）",
        "",
        HEAD,
        *[_row(i + 1, s) for i, s in enumerate(bad[:top])],
        "",
        "## 開示の種類ごとの件数",
        "",
        "| 種類 | 件数 |",
        "|---|---:|",
        *[f"| {k} | {n} |" for k, n in kinds.most_common()],
        "",
        "<details><summary>点数の見方</summary>",
        "",
        "- **材料度**: プラスは**爆発力**（翌営業日に高値がふだんよりどこまで吹きやすいか。終値で伸びるとは限らない）、"
        "マイナスは翌営業日の終値で下げやすい悪材料。最大 ±100（TOB）。★/▼ の数は強さ",
        "- **点数の目安**（2026/10〜11 の実績。高値がふだんより何%上まで吹いたかの平均／+5%以上吹いた割合）: "
        "材料なし +1.0%／13%、10〜20点 +3.3%／29%、20〜30点 +4.3%／37%、30〜50点 +5.7%／41%、50点超 +12%／67%。"
        "-30点以下は終値の平均 -2.7%（68% が下げた）",
        "- **翌日型／じわじわ型**: 翌日型は翌営業日に吹いて、その後は少し戻りやすい（早めに利益確定）。"
        "じわじわ型は翌日の動きは小さくても、その後の数日〜数週間で伸びやすかった（過去2か月の検証。件数はまだ少ない）。"
        "「その後10日」は、同じ種類の開示の翌日の終値から10日目までの TOPIX との差の平均",
        "- **時刻**: 15:30 以降の開示は「引け後」＝翌営業日の材料。「場中」の開示は当日の株価に一部織り込み済み",
        "- 点数は表題と PDF の数字（修正率・取得割合・増配率・希薄化率・TOB の上昇余地・受注額など）から機械的に出した目安です。"
        "必ず開示 PDF を開いて確認してください",
        "- **過去**: 同じ種類の開示（2026/10〜11 の約6,400件）の翌営業日の反応。好材料は「高値がふだんの吹き上がりより何%上まで行ったか」の平均と +5% 以上吹いた割合、"
        "悪材料は TOPIX との差で見た終値の平均と下げた割合。検証は `research/README.md`",
        "- **当日の株価**: 場中の開示は、当日の終値と高値の前日比（高値でどこまで吹いたか）",
        "",
        "</details>",
        "",
        "<details><summary>点数の付け方</summary>",
        "",
        "1. 表題から種類を判定し、基本点を付ける（`ir_ranking/classify.py` の RULES）",
        "2. PDF を読み、数字の大きさで点数を変える",
        "   - 業績予想の修正: 15点 ＋ 営業利益（なければ経常・純利益）の修正率×40点。修正率は ±50% で頭打ち（最大 ±35）。3% 未満は 0点",
        "   - 配当: 5点 ＋ 増配率 1% ごとに 0.5点（最大 35）。未定→有配・復配は +20。減配・無配は 0（過去の検証では下げていなかった）",
        "   - 自社株買い: 10点 ＋ 発行済株式に対する割合 1% ごとに 3点（6% で頭打ち）。株式報酬の原資なら半分、大株主からの買い取りは 6割",
        "   - TOB・MBO: 40点 ＋ 開示日の終値から買付価格までの上昇余地 1% ごとに 1.5点（最大 100）。価格が読めなければ 80点",
        "   - MSワラント・公募: 希薄化率 1% ごとに -1.5点（最大 -60）。本文に率がなければ、増える株数 ÷ 発行済株式数で計算。"
        "第三者割当は高値では吹きやすい（平均 +3%）ので +15点（終値では伸びにくい）。ただし希薄化 50% 以上は悪材料 -30",
        "   - 基本点の主なもの: 優待の新設 +40、大口受注 +35、優待の拡充 +15、株式分割 +10、提携 +10、M&A・新製品 0（テーマの付くものは思惑の点数で拾う）。"
        "借入 -10、契約・提携の終了 -20、不祥事 -30、株式交換で完全子会社化される側 -30、MSワラント -35",
        "   - 言葉は悪く見えても中身が逆のもの: 新株予約権の取得・消却（新規の発行なし）+35、増資・売出しの中止 +20、"
        "監理・特別注意銘柄の指定解除 +25、上場維持基準への適合 0、受注損失引当金 -15、上場を維持する前提の TOB +20",
        "3'. 思惑の点数を種類とは別に足す（表題で判定）: テーマ＋提携・受注・参入 +50、大手の相手＋提携・参入 +20、テーマだけ +10、参入だけ +10。"
        "時価総額 100億円未満は 1.2倍、500億円以上は 0.2倍（大型株は思惑で動きにくい）。"
        "テーマ語が無くても、前向きな事業の言葉（拡大・開始・開発・締結・取得・承認・特許・増産・世界初など）があれば +15（100億円未満だけ満額、100〜300億円は半分、それ以上は 0）",
        "   - 売出し（大株主の放出）: 発行済株式に対する割合 1% ごとに -2点（最大 -40）",
        "   - 受注: 受注額が時価総額の 1% ごとに +2点（最大 40）",
        "3. 訂正・変更・経過・払込完了などの続報は 0.2倍",
        "4. 同じ銘柄の開示は合計し、時価総額で倍率をかける（300億円で 1.0倍、小さいほど大きく 最大1.25倍、大きいほど小さく 最小0.85倍）。TOB は倍率をかけない",
        "",
        "</details>",
        "",
    ]
    return "\n".join(out)


# ---- 全部の開示の一覧（毎日18時。ir/all/） ----

EXCLUDED = "決算・月次・ETFなど（対象外）"
SKIP_EXCLUDED = r"説明資料|補足|説明会|質疑|書き起こし|FAQ|ご質問|日々の開示|ETF|ETN|英文|English|REIT|投資法人|ファンド"


def skip_reason(it: Item) -> str:
    """一覧で省く理由（省かないなら空文字）。"""
    t, name, k = it.d.title, it.d.name, it.s.kind
    if "投資法人" in name or name.startswith(("Ｒ－", "R-")):
        return "REIT（投資法人）"
    if name.startswith(("Ｐ－", "P-")):
        return "TOKYO PRO Market（プロ向け市場）"
    if k == EXCLUDED:
        if re.search(SKIP_EXCLUDED, t) or not re.search(r"決算短信|月次|月度|月報|売上(?:高)?(?:速報|状況|報告)", t):
            return "決算の補足資料・ETF など"
        return ""
    if k == "その他" and not it.s.hype and not it.s.feat.get("slow") and re.search(ROUTINE_RE, t):
        return "決まりきった書類"
    return ""


ALL_MIN = 5  # 一覧の「点数の付いた開示」に載せる点数（絶対値）。これ未満は「点数の小さい開示」へ
# スマホで横にはみ出さないよう、列は3つにまとめる（銘柄・要点・開示）。時刻・種類・点は小さい字（<sub>）で
ALL_HEAD = "| 銘柄 | 要点 | 開示（PDF） |\n|---|---|---|"


def _all_row(it: Item, st: Stock | None) -> str:
    sc = it.s.score + it.s.hype
    facts = "・".join(it.s.facts)
    if st is not None and not math.isnan(st.quote.market_cap):
        facts = (facts + "・" if facts else "") + f"時価総額 {_cap(st.quote.market_cap)}"
    if it.s.feat.get("slow"):
        facts = "じわじわ型・" + facts if facts else "じわじわ型"
    head = f"**{sc:+.0f}** " if sc else ""
    stock = f"{it.d.code}<br>{_cell(it.d.name)}<br><sub>{it.d.time}</sub>"
    point = head + (_cell(facts) if facts else "") + f"<br><sub>{_cell(it.s.kind)}</sub>"
    return f"| {stock} | {point} | <sub>[{_cell(it.d.title)}]({it.d.pdf})</sub> |"


def build_all(day: date, stocks: list[Stock], all_items: list[Item]) -> str:
    by = {s.code: s for s in stocks}
    shown, skipped = [], []
    for it in all_items:
        (skipped if skip_reason(it) else shown).append(it)
    earn = [i for i in shown if i.s.kind == EXCLUDED and re.search(r"決算短信", i.d.title)]
    monthly = [i for i in shown if i.s.kind == EXCLUDED and i not in earn]
    rest = [i for i in shown if i.s.kind != EXCLUDED]
    material = sorted([i for i in rest if abs(i.s.score + i.s.hype) >= ALL_MIN or i.s.feat.get("slow")], key=lambda i: -abs(i.s.score + i.s.hype))
    unusual = [i for i in rest if is_unusual(i.s, i.d.title, i.d.name)]
    plain = [i for i in rest if i not in material and i not in unusual]
    plain.sort(key=lambda i: (i.s.kind, i.d.time))
    tm = lambda xs: sorted(xs, key=lambda i: i.d.time)
    reasons = Counter(skip_reason(i) for i in skipped)
    rows = lambda xs: [_all_row(i, by.get(i.d.code)) for i in xs]
    return "\n".join([
        f"# 適時開示の一覧（{day:%Y年%m月%d日}）",
        "",
        f"TDnet に出たその日の開示 **{len(all_items)}件** のうち、読む価値のある **{len(shown)}件** を並べた一覧（毎日18時ごろ更新）。"
        f"決算の補足資料・ETF・REIT・監査法人の交代のような決まりきった書類 {len(skipped)}件は、一番下に折りたたんでいる（5. の普段は動きにくい開示も折りたたみ）。"
        "点数は材料ランキング（`ir/README.md`）と同じ目安。15:30 以降は翌営業日の材料",
        "",
        f"## 1. 点数の付いた開示（{len(material)}件・強い順）",
        "",
        "好材料・悪材料・思惑・じわじわ型。プラスは翌日に吹きやすい、マイナスは下げやすい",
        "",
        ALL_HEAD, *rows(material), "",
        f"## 2. 型にない開示（{len(unusual)}件）",
        "",
        "どの型にも当てはまらず、点数を付けていない開示。自分で判断する",
        "",
        ALL_HEAD, *rows(tm(unusual)), "",
        f"## 3. 決算短信（{len(earn)}件）",
        "",
        "決算の数字は点数を付けていない（材料ランキングの対象外）。気になる銘柄は開いて確かめる",
        "",
        ALL_HEAD, *rows(tm(earn)), "",
        f"## 4. 月次（{len(monthly)}件）",
        "",
        ALL_HEAD, *rows(tm(monthly)), "",
        f"<details><summary>5. 点数が小さい・ゼロの決まった開示（{len(plain)}件・種類順）: 役員の異動・株式報酬・自社株買いの経過・続報や訂正など。普段は株価が動きにくい</summary>",
        "",
        ALL_HEAD, *rows(plain), "",
        "</details>",
        "",
        f"<details><summary>省いた開示（{len(skipped)}件: " + "・".join(f"{k} {n}件" for k, n in reasons.most_common()) + "）</summary>",
        "",
        ALL_HEAD, *rows(tm(skipped)), "",
        "</details>",
        "",
    ])

