import math

import pytest

from ir_ranking import classify, tdnet
from ir_ranking.prices import Quote
from ir_ranking.report import Item, build, group

# TDnet 一覧ページ（2026/11/20）の抜粋
LIST_HTML = """
<div class="kaijiSum">1～100件&nbsp;/&nbsp;全284件</div>
<div class="pager-O" onClick="pagerLink('I_list_001_20261120.html')">1</div><div class="pager-M" onClick="pagerLink('I_list_003_20261120.html')">3</div>
<table id="main-list-table">
<tr>
<td class="oddnew-L kjTime" noWrap>20:30</td>
<td class="oddnew-M kjCode" noWrap>26120</td>
<td class="oddnew-M kjName" noWrap>かどや製油               </td>
<td class="oddnew-M kjTitle" align="left"><a href="140120261120584380.pdf" target="_blank">（変更）公開買付けに関する賛同の意見表明及び応募推奨のお知らせ」の一部変更に関するお知らせ</a></td>
<td class="oddnew-M kjXbrl" noWrap align="center"> </td>
<td class="oddnew-M kjPlace" noWrap align="left">東                           </td>
<td class="oddnew-R kjHistroy" align="left">　　　　　</td>
</tr>
<tr>
<td class="evennew-L kjTime" noWrap>17:00</td>
<td class="evennew-M kjCode" noWrap>366A0</td>
<td class="evennew-M kjName" noWrap>Ｇ－ウェルネスＣ</td>
<td class="evennew-M kjTitle" align="left"><a href="140120261120584000.pdf" target="_blank">自己株式取得に係る事項の決定に関するお知らせ</a></td>
<td class="evennew-M kjXbrl" noWrap align="center"> </td>
<td class="evennew-M kjPlace" noWrap align="left">東</td>
<td class="evennew-R kjHistroy" align="left"></td>
</tr>
</table>
"""

FORECAST = """(２)2027年５月期 通期連結業績予想数値の修正（2026年６月１日～2027年５月31日）
親会社株主に
１株当たり
売上高 営業利益 経常利益 帰属する
当期純利益
当期純利益
百万円 百万円 百万円 百万円 円 銭
前回発表予想（Ａ） 115,000 2,350 2,700 1,900 238.36
今回修正予想（Ｂ） 124,000 3,000 3,400 2,300 288.44
増減額（Ｂ）－（Ａ） 9,000 650 700 400 －
増減率（％） 7.8 27.7 25.9 21.1 －
"""

# 前回の行が崩れて数字が取れず、増減率の行から読む例
FORECAST_BROKEN = """1. 通期連結業績計画の修正
売上高 営業利益 税金等調整前当期純利益 親会社株主に帰属する当期純利益
前回発表計画(A)
今回修正計画(B) 47,470 4,670 4,820 3,200
増 減 額 (B-A) △29,530 370 320 100
増 減 率 (%) △38.4％ 8.6％ 7.1％ 3.2％
"""

DIVIDEND = """２．配当予想の修正について
年間配当金
第２四半期末 期末 合計
前回予想
35円00銭 35円00銭 70円00銭
(2026年７月６日発表)
今回修正予想 45円00銭 45円00銭 90円00銭
（ご参考）前期実績
40円00銭 40円00銭 80円00銭
"""

BUYBACK = """（１） 取得対象株式の種類 普通株式
5,000,000株（上限）
（２） 取得し得る株式の総数
（発行済株式総数（自己株式を除く）に対する割合 2.50％）
（３） 株式の取得価額の総額 3,000,000,000円（上限）
（５） 取得方法 東京証券取引所における市場買付
"""


def test_parse_list_reads_rows_and_pages():
    items, pages = tdnet.parse_list(LIST_HTML)
    assert pages == 3
    assert [d.code for d in items] == ["2612", "366A"]
    assert items[0].time == "20:30" and items[0].name == "かどや製油"
    assert items[1].pdf == tdnet.BASE + "140120261120584000.pdf"


@pytest.mark.parametrize("title,kind", [
    ("2027年３月期 中間決算短信〔日本基準〕（連結）", "決算・月次・ETFなど（対象外）"),
    ("通期業績予想の修正に関するお知らせ", "業績予想の修正"),
    ("第22回新株予約権（行使価額修正条項付）の大量行使に関するお知らせ", "新株予約権の大量行使"),
    ("第三者割当による第31回新株予約権（行使価額修正条項付）の発行及び新株予約権買取契約の締結に関するお知らせ", "MSワラント・行使価額修正条項付"),
    ("有償ストック・オプション（新株予約権）の発行に関するお知らせ", "株式報酬・持株会（影響小）"),
    ("株式の売出しに関するお知らせ", "売出し（大株主の放出）"),
    ("自己株式の取得状況及び取得終了に関するお知らせ", "自社株買い（経過・結果）"),
    ("ＧＰＵサーバ販売事業に係る大口受注のお知らせ", "大口受注・契約"),
])
def test_classify_by_title(title, kind):
    assert classify.classify(title).kind == kind


def test_followup_is_damped():
    s = classify.score("（訂正）「株式会社BCJ-116による当社株式に対する公開買付けに関する賛同の意見表明及び応募推奨のお知らせ」の一部訂正について")
    assert s.followup and s.score == pytest.approx(80 * classify.FOLLOWUP_FACTOR)


def test_tob_side_target_or_bidder():
    t = "MP-2611株式会社による株式会社ワコム株式（証券コード：6727）に対する公開買付けの開始予定に関するお知らせ"
    assert classify.score(t, "", "6727").kind == "TOB・MBO（買付けの対象）"
    assert classify.score(t, "", "9999").kind == "TOB（買う側）"


def test_forecast_changes_from_rows():
    ch, period = classify.forecast_changes(classify._norm(FORECAST))
    assert period == "通期"
    assert ch["営業利益"] == pytest.approx(650 / 2350)
    s = classify.score("業績予想の修正に関するお知らせ", FORECAST)
    assert s.kind == "業績予想の上方修正"
    assert s.score == pytest.approx(classify.FORECAST_BASE + classify.FORECAST_SLOPE * 650 / 2350)


def test_forecast_changes_from_rate_row_when_rows_broken():
    ch, _ = classify.forecast_changes(classify._norm(FORECAST_BROKEN))
    assert ch["売上"] == pytest.approx(-0.384) and ch["営業利益"] == pytest.approx(0.086)


def test_dividend_change():
    assert classify.dividend_change(classify._norm(DIVIDEND)) == (70, 90)
    s = classify.score("配当予想の修正に関するお知らせ", DIVIDEND)
    assert s.kind == "増配・株主還元の強化" and "70円→90円" in s.facts[0]


def test_no_dividend_is_neutral_by_data():
    s = classify.score("2027年３月期期末配当予想の修正（無配）に関するお知らせ", "x")
    assert s.kind == "減配" and s.score == 0  # 過去の検証では減配・無配は下げていなかった


def test_big_dilution_allotment_is_bad():
    s = classify.score("第三者割当による自己株式の処分及び主要株主の異動に関するお知らせ", "総議決権数に対する割合 100.0%")
    assert s.kind == "第三者割当（大きな希薄化）" and s.score == classify.BIG_DILUTION_SCORE


def test_buyback_ratio():
    s = classify.score("自己株式取得に係る事項の決定に関するお知らせ", BUYBACK)
    assert s.score == pytest.approx(classify.BUYBACK_BASE + 2.5 * classify.BUYBACK_POINTS_PER_PCT)
    assert "上限 30.0億円" in s.facts


def test_tob_gap_from_price():
    s = classify.score("MBOの実施及び公開買付けの開始予定に関する意見表明並びに応募の推奨に関するお知らせ", "普通株式1株につき、金1,300円\n買付け等の価格")
    assert s.tob_price == 1300
    classify.finalize(s, 1000, 1e7)
    assert s.score == pytest.approx(classify.TOB_BASE + 30 * classify.TOB_POINTS_PER_PCT)


def test_dilution_from_new_shares():
    s = classify.score("第三者割当による第31回新株予約権（行使価額修正条項付）の発行に関するお知らせ", "最大4,600,000株の新株式が交付されるため")
    classify.finalize(s, 100, 18_400_000)
    assert "希薄化 約25%" in s.facts and s.score <= -50


def _item(code, title, text="", time="16:00"):
    return Item(tdnet.Disclosure(time, code, f"銘柄{code}", title, "https://x/" + code + ".pdf"), classify.score(title, text, code))


def test_group_dedupes_same_kind_and_scales_by_market_cap():
    items = [
        _item("1111", "自己株式取得に係る事項の決定に関するお知らせ", BUYBACK),
        _item("1111", "自己株式取得に係る事項の決定に関するお知らせ", BUYBACK),  # 説明資料などの重複
        _item("2222", "第三者割当による第31回新株予約権（行使価額修正条項付）の発行に関するお知らせ"),
    ]
    st = {s.code: s for s in group(items, {"1111": Quote(close=1000, change=0.01, market_cap=30e8, shares=3e6)})}
    one = items[0].s.score
    assert st["1111"].raw == pytest.approx(one)
    from ir_ranking import report

    assert st["1111"].cap_factor == pytest.approx(min(report.CAP_MAX, 10 ** report.CAP_POWER))
    md = build(__import__("datetime").date(2026, 11, 20), list(st.values()), items)
    assert "好材料（1銘柄）" in md and "悪材料（1銘柄）" in md and "| 1111 |" in md


def test_third_party_allotment_scored_for_spike_but_ms_warrant_is_bad():
    t3 = classify.score("第三者割当による新株式の発行に関するお知らせ", "総議決権数に対する割合 25.0%")
    ms = classify.score("第三者割当による第31回新株予約権（行使価額修正条項付）の発行に関するお知らせ", "総議決権数に対する割合 25.0%")
    assert t3.score == 15 and "希薄化 25%" in t3.facts
    assert ms.score < -40


def test_forecast_letter_spaced_and_next_line_numbers():
    text = """前 回 発 表 予 想 （ Ａ ）
31,500 800 600 500 58.56
今回修正予想（Ｂ） 32,300 1,700 1,400 1,000 117.15
増減額（%） 2.5 112.5 133.3 100.0
"""
    ch, _ = classify.forecast_changes(classify._norm("売上高 営業利益 経常利益 中間純利益\n" + text))
    assert ch["営業利益"] == pytest.approx(900 / 800)


def test_hype_theme_and_deal():
    from ir_ranking import classify as c

    s = c.score("AIデータセンター事業への参入に向けたCHECKMATE JAPAN株式会社との戦略的業務提携契約締結に関するお知らせ")
    assert s.hype == c.HYPE_THEME_DEAL and any("思惑" in f for f in s.facts)
    s = c.score("ソフトバンク株式会社とのAIデータセンター・GPU計算資源の相互販売に向けた業務連携に関するお知らせ")
    assert s.hype == c.HYPE_THEME_DEAL and "ソフトバンク" in s.facts[-1]
    assert c.score("役員の異動に関するお知らせ").hype == 0
    assert c.score("（訂正）「AIデータセンター事業の開始に関するお知らせ」の一部訂正").hype == 0  # 続報には付けない


def test_hype_scaled_by_market_cap():
    from ir_ranking.report import HYPE_LARGE, hype_factor

    assert hype_factor(50e8) == 1.2 and hype_factor(300e8) == 1.0 and hype_factor(2000e8) == HYPE_LARGE


def test_contract_termination_is_not_an_order():
    from ir_ranking import classify as c

    s = c.score("小野薬品工業株式会社との共同研究及びライセンス契約の終了に関するお知らせ")
    assert s.kind == "契約・提携の終了" and s.score < 0 and s.hype == 0
    assert c.score("ＧＰＵサーバ販売事業の本格始動に関するお知らせ").hype == c.HYPE_THEME_DEAL


@pytest.mark.parametrize("title,kind,sign", [
    ("上場維持基準への適合及び当社株式の監理銘柄（確認中）指定解除に関するお知らせ", "監理・特別注意銘柄の指定解除", 1),
    ("当社株式の監理銘柄（確認中）指定に関するお知らせ", "上場廃止・監理/整理銘柄", -1),
    ("第５回新株予約権（行使価額修正条項付）の取得及び消却に関するお知らせ", "新株予約権の取得・消却（重しが取れる）", 1),
    ("新株式発行及び株式売出しの中止に関するお知らせ", "増資・売出しの中止", 1),
    ("受注損失引当金の計上に関するお知らせ", "受注損失・引当金", -1),
    ("artience株式会社による自己株式の公開買付けへの応募及び本件応募に伴う利益計上に関するお知らせ", "他社の自社株TOBへの応募（売る側）", 0),
])
def test_reversed_meaning_titles(title, kind, sign):
    s = classify.score(title)
    assert s.kind == kind and (s.score > 0) - (s.score < 0) == sign


def test_listing_maintained_tob_is_small():
    s = classify.score("合同会社広大による当社株式に対する公開買付け（上場維持前提のMBOの実施）に関する意見表明", "上場維持前提")
    assert s.score == 0


def test_first_dividend_is_like_resumption():
    s = classify.score("配当方針の変更及び2027年２月期期末の配当予想の修正（初配）に関するお知らせ", "本文")
    assert s.kind == "増配・株主還元の強化" and s.score == 20 and "初配・復配" in s.facts


def test_fixes_20261201():
    assert classify.score("上場11周年記念株主優待の実施に関するお知らせ", "本文").kind == "株主優待の新設"
    s = classify.score("（開示事項の経過）リオティントとの共同開発に係る受注に関するお知らせ")
    assert not s.followup and s.kind == "大口受注・契約"
    assert classify.score("（開示事項の経過）販売用不動産の売却に関するお知らせ").followup
    assert classify.score("DFP-17729の臨床第2／3相比較試験の進捗状況に関するお知らせ").hype > 0
    assert classify.score("株式会社CUREDの研究開発パイプライン、今後の開発計画及び当社との新たな共同研究についてのお知らせ").hype == classify.HYPE_THEME_DEAL


def test_cell_sheet_capacity_expansion_is_hype():
    s = classify.score("同種軟骨細胞シートの製造能力拡大に向けた生産体制強化のお知らせ")
    assert s.hype == classify.HYPE_THEME_DEAL


def test_broad_positive_business_title():
    from ir_ranking.report import hype_factor

    s = classify.score("新製品の開発に成功したお知らせ")
    assert s.hype == classify.HYPE_BROAD and s.feat.get("hype_broad")
    assert classify.score("資金の借入に関するお知らせ").hype == 0
    assert hype_factor(50e8, broad=True) == 1.0 and hype_factor(200e8, broad=True) == 0.5 and hype_factor(1000e8, broad=True) == 0.0


def test_listing_kept_discount_tob():
    text = "なお、本公開買付けは、当社普通株式の上場廃止を企図するものではなく、上場は維持される予定です。普通株式１株につき、金64円 近時の市場価格よりディスカウントした価格"
    s = classify.score("マザーサン グローバル インベストメンツ ビーブイによる当社株券等に対する公開買付けの開始予定に係る賛同等", text, "7238")
    assert s.score == 0 and "上場廃止予定" not in s.facts and "買付価格 64円" in s.facts


def test_commemorative_dividend_table():
    # 今回の数字が見出しより上の行に出て、内訳（普通・記念）と当期実績 0円が並ぶ表
    text = ("1． 修正の内容\n第２四半期末 期 末 合 計\n前回予想 35円00銭 35円00銭\n55円00銭 55円00銭\n"
            "今回修正予想 （普通配当45円00銭） （普通配当45円00銭）\n（記念配当10円00銭） （記念配当10円00銭）\n"
            "当期実績 0円00銭\n前期実績\n0円00銭 32円00銭 32円00銭\n")
    assert classify.dividend_change(text) == (35.0, 55.0)


def test_forecast_net_profit_only():
    # 営業利益は据え置き、特別利益で純利益だけ良くなる修正 → 半分の重みで上方修正
    text = ("1. 当期の業績予想数値の修正について\n売 上 高 営 業 利 益 経 常 利 益 帰属する当期\n当 期 純 利 益\n"
            "百万円 百万円 百万円 百万円 円 銭\n前回発表予想（Ａ） 1,639 △124 △226 △290 △20.14\n"
            "今回修正予想（Ｂ） 1,639 △124 △221 △156 △10.83\n増 減 額（Ｂ－Ａ） 0 0 5 134 －\n")
    s = classify.score("業績予想の修正に関するお知らせ", text)
    assert s.kind == "業績予想の上方修正" and 0 < s.score < 25


def test_context_bonus_for_cheap_fallen_stock():
    d = tdnet.Disclosure("15:30", "1234", "例", "株主優待制度の新設に関するお知らせ", "")
    it = Item(d, classify.score(d.title, "本文"))
    st = group([it], {"1234": Quote(close=250, pre20=-0.25, market_cap=50e8, shares=2e7)})[0]
    assert st.context == 12 and len(st.context_facts()) == 2


def test_slow_type():
    assert classify.score("自社株価予約取引契約の締結及び第１回自社株価予約取引の申込に関するお知らせ").feat.get("slow") == "自社株価予約"
    assert classify.score("CBP501 欧州臨床第3相試験開始承認受領のお知らせ").feat.get("slow")
    assert not classify.score("第101期半期報告書の提出期限延長承認申請に関するお知らせ").feat.get("slow")
    assert not classify.score("小野薬品工業株式会社との共同研究及びライセンス契約の終了に関するお知らせ").feat.get("slow")
    d = tdnet.Disclosure("15:30", "1234", "例", "株主優待制度の新設に関するお知らせ", "")
    st = group([Item(d, classify.score(d.title, "本文"))], {"1234": Quote(close=1000, market_cap=50e8, shares=5e6)})[0]
    assert st.style == "じわじわ型"
    out = build(__import__("datetime").date(2026, 12, 1), [st], st.items)
    assert "じわじわ上がりやすい開示（1銘柄）" in out and "**じわじわ型**（株主優待の新設）" in out


def test_unusual_section():
    items = [Item(tdnet.Disclosure("16:00", "1111", "例", t, "https://x/1.pdf"), classify.score(t, "本文"))
             for t in ["連結総資産の増加に関するお知らせ", "公認会計士等の異動に関するお知らせ", "株主優待制度の新設に関するお知らせ"]]
    st = group(items, {})
    out = build(__import__("datetime").date(2026, 12, 15), st, items)
    sec = out.split("## 型にない開示")[1].split("## 悪材料")[0]
    assert "（特別枠・1件）" in sec and "連結総資産の増加" in sec and "公認会計士" not in sec and "株主優待" not in sec


def test_all_list():
    from ir_ranking.report import build_all

    titles = ["株主優待制度の新設に関するお知らせ", "連結総資産の増加に関するお知らせ", "公認会計士等の異動に関するお知らせ",
              "2026年10月期 決算短信〔日本基準〕（連結）", "2026年10月期決算説明資料", "役員の異動に関するお知らせ"]
    items = [Item(tdnet.Disclosure("16:00", f"{n}111", "例", t, "https://x/1.pdf"), classify.score(t, "本文")) for n, t in enumerate(titles, 1)]
    out = build_all(__import__("datetime").date(2026, 12, 15), group(items, {}), items)
    assert "**6件** のうち、読む価値のある **4件**" in out
    body = out.split("<details>")[0]
    assert "株主優待" in body.split("## 2.")[0] and "連結総資産" in body.split("## 3.")[0]
    assert "決算短信" in body.split("## 4.")[0]
    assert "役員の異動" in out.split("<summary>5.")[1].split("</details>")[0]
    assert "公認会計士" in out.split("省いた開示")[1] and "決算説明資料" in out.split("省いた開示")[1]
