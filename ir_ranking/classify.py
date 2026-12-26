"""開示の種類分けと「材料度」の点数づけ。

点数はプラスが好材料、マイナスが悪材料。目安は ±100 が最大（TOB など）。
1. 表題から種類を決める（RULES の上から順に、最初に当てはまったもの）
2. PDF の本文から数字を読み、大きさで点数を調整する（修正率・取得割合・プレミアム・希薄化率など）
3. 時価総額が小さいほど効きやすいので、あとで report 側で倍率をかける
判定の基準値・点数はこのファイルにまとめてある。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# ---- 表題の判定 ----
# 訂正・変更・経過・補足などは「中身の続報」なので点数を小さくする
FOLLOWUP_RE = re.compile(r"^[（(【](?:訂正|変更|追加|開示事項|経過|補足)|一部訂正|の訂正|補足説明|説明資料|に関するご説明|質問と回答|^補足|払込完了|割当完了|確定に関する|発行条件等の決定|条件決定")
FOLLOWUP_FACTOR = 0.2

# 決算短信・説明資料など（このツールの対象外。数だけ数える）
EARNINGS_RE = re.compile(r"決算短信|決算説明|決算補足|決算情報|決算に関する|月次|月度|月報|速報|収益分配|ETF|ＥＴＦ|iFree|上場ＥＴＦ|上場ETF|NEXT FUNDS|投資口価格|分配金")


@dataclass
class Rule:
    kind: str  # 種類（レポートに出す名前）
    pattern: str  # 表題の正規表現
    score: float  # 基本点
    read: bool = True  # PDF を読んで数字を拾うか
    pages: int = 3  # 読むページ数


RULES: list[Rule] = [
    # 悪材料の強いもの（先に判定）
    # 言葉は悪材料でも、中身は逆のもの（解除・中止・消却など）を先に判定する（2026/11 の誤判定の洗い出しから）
    Rule("監理・特別注意銘柄の指定解除", r"(?:監理銘柄|特別注意銘柄|整理銘柄)[^。]{0,20}(?:指定)?解除|指定解除", 25, False),
    Rule("上場維持基準への適合", r"上場維持基準(?:へ|に)の?適合(?!に向けた|の?ため|に係る計画)", 0, False),
    Rule("新株予約権の取得・消却（重しが取れる）", r"^(?!.*(?:の発行|発行及び|発行並びに|発行に関する|を発行|行使状況)).*新株予約権[^。]{0,30}(?:取得及び消却|取得・消却|の消却|消却の完了|取得の完了|行使停止|行使の停止)", 35, False),
    Rule("増資・売出しの中止", r"(?:新株式発行|株式の?売出し|公募|第三者割当)[^。]{0,20}(?:中止|撤回|取りやめ)", 20, False),
    Rule("他社の自社株TOBへの応募（売る側）", r"自己株式の公開買付け?(?:へ|に)の?応募|公開買付けへの応募(?:及び|に伴う)", 0, False),
    Rule("受注損失・引当金", r"受注損失|損失引当金", -15, False),
    Rule("上場廃止・監理/整理銘柄", r"(?<!子会社)(?<!となった子会社)上場廃止(?!.*(?:公開買付|株式併合|株式交換|スクイーズ|子会社))|監理銘柄|整理銘柄|特別注意銘柄|上場契約違約金", -30, False),
    Rule("不正・不祥事・事故", r"不正(?:アクセス|行為|会計|な)|不適切(?:な)?(?:会計|取引|処理)|第三者委員会|特別調査委員会|調査委員会|課徴金|業務停止|行政処分|逮捕|ランサムウェア|サイバー攻撃|情報漏えい|情報漏洩|個人情報.*(?:流出|漏)|リコール|火災|爆発", -30, False),
    Rule("継続企業の注記・債務超過", r"継続企業の前提|債務超過|破産|民事再生|会社更生|事業再生|私的整理", -35, False),
    # TOB・MBO（買われる側）
    Rule("TOB・MBO（買付けの対象）", r"(?:公開買付け?|ＴＯＢ|TOB|ＭＢＯ|MBO).*(?:賛同|意見表明|応募)|(?:賛同|意見表明).*(?:公開買付|ＭＢＯ|MBO)", 80, True, 12),
    # 「A社による B社株式に対する公開買付けの開始」: 開示した銘柄が B なら買われる側、A なら買う側（score で判定）
    Rule("TOB（開始のお知らせ）", r"に対する公開買付け?の(?:開始|実施)|公開買付けの開始予定", 0, True, 6),
    Rule("大株主の買い集め", r"買集め行為|買い集め行為|大規模買付行為", 10, False),
    Rule("株式交換・完全子会社化（される側）", r"株式交換.*(?:完全子会社|完全親会社)|完全子会社化.*株式交換", -30, False),
    Rule("経営統合・合併", r"経営統合|共同持株会社|株式移転", 15, False),
    # 業績・配当
    Rule("子会社の業績修正（親会社の開示）", r"(?:連結)?子会社の業績予想", 0, False),
    Rule("業績予想の修正", r"業績予想|業績見通し|業績計画|業績予想値|通期予想|運用状況.*予想の修正", 0, True, 3),
    Rule("配当（増配・復配など）", r"増配|復配|記念配当|特別配当|配当予想|剰余金の配当|配当方針|株主還元|配当性向|累進配当|DOE|ＤＯＥ", 0, True, 2),
    # 株主還元
    Rule("自社株買い（決定）", r"自己株式(?:の)?取得に係る事項の決定|自己株式の取得及び|自己株式取得に係る事項の(?:一部)?変更|取得枠の拡大|自己株式の公開買付け|自己株式立会外買付取引.*による自己株式の買付け", 20, True, 2),
    Rule("自社株買い（経過・結果）", r"自己株式の取得状況|自己株式の取得結果|取得終了|取得結果", 0, False),
    Rule("自己株式の消却", r"自己株式の消却|自己投資口の消却", 5, False),
    Rule("株式分割", r"株式分割(?!.*(?:併合))", 10, True, 1),
    Rule("株主優待", r"株主優待", 0, True, 1),
    # 増資・希薄化（悪材料）
    Rule("新株予約権の大量行使", r"大量行使|行使状況", 0, False),
    Rule("新株予約権の行使完了", r"行使完了|全部行使|消却完了", 3, False),
    Rule("株式報酬・持株会（影響小）", r"譲渡制限付株式|ストック・オプション|ストックオプション|株式報酬|持株会|株式付与|信託型", 0, False),
    Rule("MSワラント・行使価額修正条項付", r"行使価額修正条項付|ＭＳワラント|MSワラント|行使価額の修正", -35, True, 8),
    Rule("優先株などの取得価額の修正", r"取得価額の修正|取得価額に関する", -3, False),
    Rule("公募増資", r"公募|^(?!.*第三者割当).*新株式発行(?:及び|並びに)(?:株式の)?売出", -25, True, 4),
    Rule("売出し（大株主の放出）", r"売出し|株式の売出", -15, True, 2),
    Rule("第三者割当・新株予約権", r"第三者割当|新株予約権(?!.*(?:ストック|株式報酬|役職員|従業員|取締役))|転換社債|新株予約権付社債", 15, True, 8),
    # 事業の材料（終了・解消は先に判定して、受注・提携と取り違えない）
    Rule("契約・提携の終了", r"(?:契約|提携|協業|共同研究|ライセンス|取引|合意)[^。]{0,20}(?:の)?(?:終了|解消|解除|中止|撤回|打ち切り|見直し)|(?:終了|解消|解除|中止)[^。]{0,6}(?:契約|提携)", -20, False),
    Rule("大口受注・契約", r"大口受注|受注(?:の)?(?:お知らせ|に関する|獲得|決定)|大型案件|受注|納入|導入決定|採用決定|ライセンス契約|独占(?:販売)?契約|供給契約", 35, True, 2),
    Rule("資本業務提携・業務提携", r"資本(?:・)?業務提携|業務提携|業務連携|資本提携|戦略的提携|協業|共同開発|共同研究|パートナーシップ|基本合意|ＭＯＵ|MOU", 10, False),
    Rule("M&A（子会社化・事業譲受）", r"子会社化|株式(?:等)?の取得|事業(?:の)?譲受|グループ会社化|買収", 0, False),
    Rule("新製品・新事業・承認・特許", r"承認取得|承認申請|治験|臨床試験|特許(?:取得|査定)|新製品|新サービス|新事業|発売|提供開始|サービス開始|事業開始|上市|採択|認定|量産|助成", 0, False),
    Rule("特別利益（売却益など）", r"特別利益|譲渡益|売却益|固定資産(?:の)?譲渡|投資有価証券(?:の)?売却|政策保有株式", 0, False),
    Rule("特別損失・減損", r"特別損失|減損|貸倒引当|評価損|損失(?:の)?計上|繰延税金資産.*取崩|法人税等調整額（損）", -15, False),
    Rule("子会社・事業の売却/撤退", r"株式譲渡|事業(?:の)?譲渡|撤退|閉鎖|解散|清算|事業(?:の)?終了|営業(?:の)?終了|生産(?:の)?終了", -5, False),
    Rule("市場区分・指数", r"市場区分(?:の)?変更|市場変更|プライム市場への|上場市場の変更|本則市場", 0, False),
    Rule("主要株主・大株主の異動", r"主要株主|大株主|筆頭株主|親会社(?:の)?異動|その他の関係会社(?:の)?異動", 0, False),
    Rule("訴訟・係争", r"訴訟|提訴|仲裁|判決|損害賠償|更正処分", -8, False),
    Rule("役員・人事・組織", r"役員|人事|代表取締役|社長交代|執行役員|監査役|取締役|組織(?:の)?変更|委員会の設置", 0, False),
    Rule("定款・総会・手続き", r"定款|株主総会|基準日|本店移転|商号|単元株|株式併合|資本金の額の減少|資本準備金", 0, False),
    Rule("資金の借入・社債", r"借入|社債|コミットメントライン|金銭消費貸借|シンジケート", -10, False),
]

# ---- 数字の大きさで点数を変える基準 ----
# 2026/10/13〜11/20 の開示約6,400件と翌営業日の株価で検証して決めた（research/README.md）
# 好材料は「爆発力」（翌営業日の高値が、その銘柄のふだんの吹き上がりより何%上まで行ったか）に合わせ、
# 悪材料は翌営業日の終値で下げやすいものに合わせている。点数と実績の対応は research/README.md
FORECAST_BASE = 15  # 業績修正: 15点 ＋ 修正率×40点。修正率は ±50% で頭打ち
FORECAST_SLOPE = 40
FORECAST_CAP = 0.5
FORECAST_SMALL = 0.03  # 修正率 3% 未満は「ほぼ据え置き」
FORECAST_ALT_MIN = 0.10  # 営業利益が動かないとき、経常・純利益がこれ以上動けば数える
BUYBACK_BASE = 10  # 自社株買い: 10点 ＋ 発行済株式に対する割合 1% ごとに 3点（6% で頭打ち）。15点に上げると上位10件の爆発力が下がった
BUYBACK_POINTS_PER_PCT = 3
BUYBACK_CAP_PCT = 6
DIVIDEND_BASE = 5  # 増配: 5点 ＋ 増配率 1% ごとに 0.5点。減配・無配は 0（検証では下げていなかった）。15点に上げると上位10件の爆発力が下がった
DIVIDEND_POINTS_PER_PCT = 0.5  # 増配率 1% ごとに 0.5点（例: 20%増配で +10）
DIVIDEND_MAX = 35
DILUTION_POINTS_PER_PCT = 1.5  # 希薄化 1% ごとに -1.5点
DILUTION_MAX = 60
BIG_DILUTION = 50  # 第三者割当でも、希薄化がこの % 以上なら悪材料（オーナーの判断。データは8件で結論が出なかった）
BIG_DILUTION_SCORE = -30


@dataclass
class Scored:
    kind: str
    score: float  # 時価総額の倍率をかける前
    facts: list[str] = field(default_factory=list)  # 本文から読んだ数字など（レポートに出す）
    followup: bool = False
    needs_pdf: bool = False
    pages: int = 3
    amount: float = math.nan  # 受注額など（円）。時価総額と比べる
    tob_price: float = math.nan  # TOB の買付価格（円）
    new_shares: float = math.nan  # 増える株数（増資・新株予約権）または売り出される株数
    dilution: float = math.nan  # 本文に書かれた希薄化率（%）
    feat: dict = field(default_factory=dict)  # 検証用の数字（修正率・取得割合など）
    hype: float = 0.0  # 思惑の点数（表題のテーマ・大手の相手・参入から。種類の点数とは別に足す）


# ---- 思惑（パッと見でわかる話題性）----
# 表題に「流行りのテーマ」「大手の相手先」「提携・受注・参入」があるかで、種類とは別に点数を足す。
# 2026/10〜11 の検証では、テーマ語が表題にある開示は翌営業日の高値がふだんより平均 +4.0%（前半 +3.6%・後半 +4.3%）、
# テーマ語＋提携・受注は +7.2%、時価総額 500億円未満なら思惑系は +9〜11%、500億円以上はほぼ動かなかった。
THEME_RE = re.compile(
    r"半導体|(?<![A-Za-z])(?:AI|GPU|SMR|IOWN)(?![A-Za-z])|ＡＩ|ＧＰＵ|人工知能|生成ＡＩ|データセンター|量子|宇宙|衛星|ロケット|防衛|ドローン|"
    r"核融合|原子力|小型原子炉|ペロブスカイト|全固体|蓄電池|蓄電所|光電融合|自動運転|ロボット|ヒューマノイド|レアアース|ガリウム|"
    r"ブロックチェーン|暗号資産|ビットコイン|ステーブルコイン|Web3|再生医療|iPS|ｉＰＳ|創薬|治験|臨床(?:第|試験)|研究開発パイプライン|パイプライン|承認取得|細胞シート|軟骨|細胞治療|遺伝子治療|サイバーセキュリティ|"
    r"EV|ＥＶ|水素|アンモニア|半導体製造装置|パワー半導体|フィジカルAI|AIエージェント")
PARTNER_RE = re.compile(
    r"NVIDIA|ＮＶＩＤＩＡ|エヌビディア|ソフトバンク|トヨタ|ソニー|マイクロソフト|Microsoft|Google|グーグル|Amazon|アマゾン|AWS|OpenAI|"
    r"オープンAI|Meta|Apple|アップル|TSMC|ラピダス|Rapidus|東京エレクトロン|日立|ＮＴＴ|NTT|ＫＤＤＩ|KDDI|三菱商事|三井物産|住友商事|"
    r"伊藤忠|丸紅|パナソニック|デンソー|ホンダ|本田技研|日産|防衛省|ＪＡＸＡ|JAXA|NASA|経済産業省|ＮＥＤＯ|NEDO|楽天|富士通|ＮＥＣ|"
    r"日本電気|ファナック|アドバンテスト|ルネサス|キオクシア|IBM|インテル|Intel|AMD|クアルコム|サムスン|鴻海|Foxconn|テスラ|Tesla|SpaceX|"
    r"関西電力|東京電力|中部電力")
ALLY_RE = re.compile(r"提携|協業|連携|共同開発|共同研究|基本合意|資本業務|ＭＯＵ|MOU|契約(?:の)?締結|採用|受注|導入決定|供給")
ENTRY_RE = re.compile(r"(?:製造|生産)(?:能力|体制)(?:の)?(?:拡大|増強|強化)|増産|生産能力|参入|新規事業|事業(?:の)?開始|本格始動|始動|進出|新会社|子会社(?:の)?設立|合弁|販売(?:の)?開始|量産(?:の)?開始|稼働(?:の)?開始|サービス(?:の)?開始|提供(?:の)?開始")
STOP_RE = re.compile(r"終了|解消|解除|中止|撤回|打ち切り|撤退|延期|遅延")  # これがある表題には思惑を付けない
HYPE_THEME_DEAL = 50  # テーマ ＋ 提携・受注・参入（小型株で平均 +10.6%、+10%以上が 33%）
HYPE_THEME = 10  # テーマだけ（平均 +2% ほどで、ほかの開示と大差なし）
HYPE_PARTNER_DEAL = 20  # 大手の相手 ＋ 提携・受注・参入（テーマなし）
HYPE_ENTRY = 10  # 参入だけ（小・中型株で +3〜4%）
NO_HYPE_KINDS = ("決算", "TOB", "株式報酬", "役員", "定款", "自社株買い（経過", "配当（変化なし", "株主優待（継続")


# 広めの見方: 決まったテーマ語に当てはまらなくても、表題に「前向きな事業の言葉」があれば少し足す。
# 2026/10〜11 の検証: 今「その他」（0点）の開示のうち、この言葉がある時価総額100億円未満の株は
# 翌営業日の高値がふだんより平均 +3.2%（前半 +2.4%・後半 +3.7%）。言葉が無い同じ規模の株は +0.7%。
BROAD_RE = re.compile(
    r"拡大|強化|増強|開始|始動|開発|発売|販売|提供|締結|合意|取得|投資|設立|導入|承認|特許|採用|受注|提携|協業|連携|参入|"
    r"進出|新(?:製品|サービス|事業|工場|技術|会社|規)|共同|稼働|量産|増産|採択|認定|実証|成功|完成|世界初|国内初|業界初|日本初")
BROAD_NEG_RE = re.compile(
    r"終了|解消|解除|中止|撤回|撤退|延期|遅延|損失|減損|訂正|不正|違反|訴訟|下方|赤字|廃止|辞任|異動|借入|社債|株式報酬|"
    r"譲渡制限|自己株式|配当|決算|月次|定款|総会|役員|人事|基準日|行使|新株予約権|第三者割当|売出|公開買付")
HYPE_BROAD = 15  # 前向きな事業の言葉だけ（テーマ語なし）
BROAD_MAX_SCORE = 15  # 種類の点数がこれ未満の開示にだけ足す（上方修正・優待などに二重に足さない）


def hype(title: str, kind_score: float = 0.0) -> tuple[float, str]:
    """表題から思惑の点数と、そのラベル（例: 思惑: AI・データセンター×提携）。"""
    t = re.sub(r"^[（(【][^）)】]*[）)】]", "", title)  # 先頭の（訂正）などは除く
    if STOP_RE.search(t):
        return 0.0, ""
    themes = list(dict.fromkeys(THEME_RE.findall(t)))
    partner = PARTNER_RE.search(t)
    deal = ALLY_RE.search(t) or ENTRY_RE.search(t)
    if themes and deal:
        pts, why = HYPE_THEME_DEAL, f"{'・'.join(themes[:3])}×{deal.group(0)}"
    elif themes:
        pts, why = HYPE_THEME, "・".join(themes[:3])
    elif partner and deal:
        pts, why = HYPE_PARTNER_DEAL, f"{partner.group(0)}×{deal.group(0)}"
    elif ENTRY_RE.search(t):
        pts, why = HYPE_ENTRY, ENTRY_RE.search(t).group(0)
    elif kind_score < BROAD_MAX_SCORE and BROAD_RE.search(t) and not BROAD_NEG_RE.search(t):
        pts, why = HYPE_BROAD, f"前向きな事業の開示（{BROAD_RE.search(t).group(0)}）"
    else:
        return 0.0, ""
    if partner and themes and deal:
        why += f"（相手: {partner.group(0)}）"
    return float(pts), f"思惑: {why}"


def rule_for(title: str) -> Rule | None:
    for r in RULES:
        if re.search(r.pattern, title):
            return r
    return None


def is_earnings(title: str) -> bool:
    return bool(EARNINGS_RE.search(title)) and not re.search(r"修正|業績予想|配当予想", title)


# 「（開示事項の経過）」でも、中身が新しい受注・契約・承認なら続報として小さくしない（MWCC 2026/12/1 は PTS +13%）
NEW_FACT_RE = re.compile(r"受注|契約(?:の)?締結|承認(?:の)?取得|採択|合意書(?:の)?締結")


def classify(title: str) -> Scored:
    """表題だけで決まる部分（PDF を読む前）。"""
    if is_earnings(title):
        return Scored("決算・月次・ETFなど（対象外）", 0)
    r = rule_for(title)
    if r is None:
        return Scored("その他", 0, followup=bool(FOLLOWUP_RE.search(title)))
    followup = bool(FOLLOWUP_RE.search(title)) and not (
        re.match(r"^[（(【](?:開示事項の)?経過", title) and NEW_FACT_RE.search(title)
        and not re.search(r"借入|金銭消費貸借|ローン|譲渡", title))
    return Scored(r.kind, r.score, followup=followup, needs_pdf=r.read and not followup, pages=r.pages)


def score(title: str, text: str = "", code: str = "") -> Scored:
    """表題と本文から点数を出す。code は開示した銘柄（TOB で買う側か買われる側かの判定に使う）。"""
    s = classify(title)
    if s.kind == "TOB（開始のお知らせ）":
        _tob_side(s, title, code)
    if s.needs_pdf and text:
        f = BODY_SCORERS.get(s.kind)
        if f:
            f(s, title, _norm(text))
    if s.followup:
        s.score *= FOLLOWUP_FACTOR
        s.facts.insert(0, "続報・訂正")
    elif s.score > -20 and not s.kind.startswith(NO_HYPE_KINDS):
        h, why = hype(title, s.score)
        if h:
            s.hype = h
            s.feat["hype"] = h
            if why.startswith("思惑: 前向きな事業の開示"):
                s.feat["hype_broad"] = True  # 時価総額による倍率が違う（report.hype_factor）
            s.facts.append(why)
    if not s.followup and (why := is_slow(title, s.kind)):
        s.feat["slow"] = why
    return s


# じわじわ上がりやすい開示（research/README.md の7回目）。翌日より、その後10〜20日の伸びが大きかった。
# ほかの好材料の多くは翌日に上がって、その後は少し戻る（翌日型）
SLOW_KINDS = ("株主優待の新設", "新製品・新事業・承認・特許")
SLOW_RE = (r"治験|臨床|Phase|第[123IⅠⅡⅢ]+相|製造販売承認|承認取得|(?<!延長)承認申請|(?:独占的)?ライセンス契約|導出|FDA|BLA|NDA"
           r"|適応(?:症|拡大)|薬事|自社株価予約")
SLOW_NG = r"提出期限|延長|終了|解消|中止|中断|断念|取り下げ|取下げ|未達"


def is_slow(title: str, kind: str) -> str:
    """じわじわ型なら理由（種類か言葉）、違えば空文字。"""
    if re.search(SLOW_NG, title):
        return ""
    if kind in SLOW_KINDS:
        return kind
    m = re.search(SLOW_RE, title)
    return m.group(0) if m else ""


# ---- 本文の読み取り ----
NUM = r"[△▲\-－−]?\s*\d[\d,]*(?:\.\d+)?"


def _norm(text: str) -> str:
    t = text.translate(str.maketrans("０１２３４５６７８９．，％（）：ＡＢ", "0123456789.,%():AB"))
    return re.sub(r"[ \t　]+", " ", t)


def _num(s: str) -> float:
    s = s.replace(",", "").replace(" ", "")
    neg = s[:1] in "△▲-－−"
    s = s.lstrip("△▲-－−")
    try:
        v = float(s)
    except ValueError:
        return math.nan
    return -v if neg else v


def _nums(line: str) -> list[float]:
    return [_num(m) for m in re.findall(NUM, line)]


COLS = [("売上", r"売上|営業収益|経常収益|収益"), ("営業利益", r"営業利益|事業利益"), ("経常利益", r"経常利益|税引前|税金等調整前"),
        ("純利益", r"純利益|当期利益|帰属")]


def _columns(header: str) -> list[str]:
    """表の見出し（崩れた文字列）から列の並び。"""
    h = re.sub(r"\s", "", header)
    found = []
    for name, pat in COLS:
        m = re.search(pat, h)
        if m:
            found.append((m.start(), name))
    return [n for _, n in sorted(found)]


def forecast_changes(text: str) -> tuple[dict[str, float], str]:
    """業績予想の修正表から {項目: 修正率}。通期の表を優先。2つ目の返り値は表の種類（通期/中間など）。"""
    lines = text.splitlines()
    keys = [re.sub(r"\s", "", x) for x in lines]  # 「前 回 発 表 予 想」のような字間の空白を詰めて判定する
    tables = []
    for i, ln in enumerate(lines):
        if not re.search(r"前回(?:発表)?(?:予想|計画|見通し)", keys[i]):
            continue
        a = _nums(re.sub(r"\(\s*A\s*\)", "", ln))
        if len(a) < 2 and i + 1 < len(lines) and not re.search(r"今回|実績", keys[i + 1]):
            a = _nums(lines[i + 1])  # 数字が次の行に送られている表
        # 今回の行を探す
        b, rate = None, None
        for j in range(i + 1, min(i + 6, len(lines))):
            if b is None and re.search(r"今回(?:修正|発表)?(?:予想|計画|見通し)|実績値|^実績\(", keys[j]):
                b = _nums(re.sub(r"\(\s*B\s*\)", "", lines[j]))
            if re.search(r"増減(?:率|額\(%)", keys[j]):
                rate = _nums(lines[j])
                break
        header = "\n".join(lines[max(0, i - 8):i])
        cols = _columns(header)
        period = "通期" if re.search(r"通期|当期", header + lines[i - 9 if i >= 9 else 0]) else ("中間" if re.search(r"中間|第2四半期|四半期", header) else "")
        tables.append((period, cols, _clean_vals(a), _clean_vals(b or []), rate))
    if not tables:
        return {}, ""
    tables.sort(key=lambda t: t[0] != "通期")  # 通期を先に
    period, cols, a, b, rate = tables[0]
    out = {}
    n = len(cols) or 4
    cols = cols or ["売上", "営業利益", "経常利益", "純利益"]
    if len(a) >= n and len(b) >= n:
        for k, name in enumerate(cols):
            if not math.isnan(a[k]) and not math.isnan(b[k]) and a[k] != 0:
                out[name] = (b[k] - a[k]) / abs(a[k])
    elif rate:
        for k, name in enumerate(cols[: len(rate)]):
            if not math.isnan(rate[k]):
                out[name] = rate[k] / 100
    return out, period


def _clean_vals(v: list[float]) -> list[float]:
    # 「(A)」「2026年」などの混入を避けるため、年らしい 4桁 (2000-2100) が先頭なら落とす
    while v and 2000 <= abs(v[0]) <= 2100 and float(v[0]).is_integer():
        v = v[1:]
    return v


def _score_forecast(s: Scored, title: str, text: str) -> None:
    ch, period = forecast_changes(text)
    key = next((k for k in ("営業利益", "経常利益", "純利益", "売上") if k in ch), None)
    if key is None:
        # 数字が取れないときは表題・本文の言葉で
        if re.search(r"上方修正|上回る見込", title + text[:3000]):
            s.score, s.kind = 15, "業績予想の上方修正"
        elif re.search(r"下方修正|下回る見込", title + text[:3000]):
            s.score, s.kind = -15, "業績予想の下方修正"
        s.facts.append("修正率を読み取れず（本文の言葉で判定）")
        return
    r = ch[key]
    weak = 1.0
    if abs(r) < FORECAST_SMALL:
        # 本業の利益は変わらず、特別利益などで経常・純利益だけ大きく変わる修正（例: 引当金の戻し）。半分の重みで数える
        alt = max((ch[k] for k in ("経常利益", "純利益") if k in ch), key=abs, default=0.0)
        if abs(alt) >= FORECAST_ALT_MIN:
            key, r, weak = ("純利益" if ch.get("純利益") == alt else "経常利益"), alt, 0.5
    s.kind = "業績予想の上方修正" if r > 0 else "業績予想の下方修正" if r < 0 else "業績予想の修正"
    if abs(r) < FORECAST_SMALL:
        s.score = 0
    else:
        s.score = math.copysign(FORECAST_BASE + FORECAST_SLOPE * min(abs(r), FORECAST_CAP), r) * weak
    s.feat.update({"forecast_change": r, "forecast_item": key})
    s.facts.append(f"{period}{key} {r:+.0%}" + "".join(f"・{k} {v:+.0%}" for k, v in ch.items() if k != key and k != "経常利益"))
    if re.search(r"配当予想", title):
        _score_dividend(s, title, text, add=True)


YEN = r"(\d[\d,]*)\s*円(?:\s*(\d{1,2})\s*銭)?"


def _yen_list(seg: str) -> list[float]:
    return [float(a.replace(",", "")) + (float(b) / 100 if b else 0) for a, b in re.findall(YEN, seg)]


def dividend_change(text: str) -> tuple[float, float] | None:
    """配当予想の (前回の年間, 今回の年間)。読めなければ None。"""
    m = re.search(r"前回(?:発表)?予想(.{0,200}?)今回(?:修正)?予想(.{0,200}?)(?:当期実績|前期実績|ご参考|\(参考\)|修正の理由|理由|$)", text, re.S)
    if not m:
        return None
    # 「（普通配当45円00銭）（記念配当10円00銭）」のような内訳は合計と混ざるので外す
    inner = r"[（(][^（()）]{0,6}(?:普通|記念|特別)配当[^（()）]{0,20}[)）]"
    g1, g2 = re.sub(inner, "", m.group(1)), re.sub(inner, "", m.group(2))
    before, after = _yen_list(g1), _yen_list(g2)
    if not after:
        # 今回の数字が「今回修正予想」の見出しより上の行に出る表: 前回の部分の最後の数字の行を今回とみなす
        rows = [ln for ln in g1.splitlines() if _yen_list(ln)]
        if len(rows) >= 2:
            before, after = _yen_list("\n".join(rows[:-1])), _yen_list(rows[-1])
    if not after:
        return None
    if re.search(r"分割前換算", m.group(2)):
        # 「今回修正予想 80円 (株式分割前換算) (160円)」→ 換算後の値を使う
        conv = _yen_list(m.group(2).split("分割前換算", 1)[1])
        after = conv or after
    if not before:
        return (0.0, after[-1]) if re.search(r"未定|－|―", m.group(1)) else None
    return before[-1], after[-1]


def _score_dividend(s: Scored, title: str, text: str, add: bool = False) -> None:
    pts, fact = 0.0, ""
    if re.search(r"無配", title):
        pts, fact = 0, "無配（過去の検証では下げていない）"
    elif re.search(r"減配", title):
        pts, fact = 0, "減配（過去の検証では下げていない）"
    elif re.search(r"初配|復配|初の配当|配当(?:を)?開始", title):
        # 初めての配当・配当の再開。本文の表は「前回 無配／未定」で読み取れないことが多いので、表題で決める
        pts, fact = 20, "初配・復配"
    elif re.search(r"実質的な変更はあり?ません|実質的な変更はない", text):
        fact = "分割に合わせた修正（実質変更なし）"
    elif (d := dividend_change(text)) is not None:
        b, a = d
        if b == 0 and a > 0:
            pts, fact = 20, f"配当予想 未定→{a:g}円"
        elif b > 0:
            r = a / b - 1
            if abs(r) >= 0.01:
                pts = min(DIVIDEND_MAX, DIVIDEND_BASE + r * 100 * DIVIDEND_POINTS_PER_PCT) if r > 0 else 0.0
                fact = f"年間配当 {b:g}円→{a:g}円（{r:+.0%}）"
                s.feat["div_change"] = r
            else:
                fact = f"年間配当 {a:g}円（据え置き）"
    elif re.search(r"復配", title + text[:2000]):
        pts, fact = 20, "復配"
    elif re.search(r"増配|記念配当|特別配当", title + text[:3000]):
        pts, fact = 8, "増配（金額は本文で確認）"
    elif re.search(r"減配|無配", title + text[:3000]):
        pts, fact = 0, "減配・無配（過去の検証では下げていない）"
    if re.search(r"累進配当|総還元性向|配当性向|DOE", text[:4000]) and re.search(r"方針", title):
        pts, fact = max(pts, 12), fact or "株主還元方針の強化"
    if re.search(r"株主優待.*廃止", title):
        pts -= 15
        fact = (fact + "・" if fact else "") + "株主優待も廃止"
    if add:
        s.score += pts * 0.6  # 業績修正と同時なら上乗せは少なめ
        if fact:
            s.facts.append(fact)
        return
    s.score = pts
    if pts > 0:
        s.kind = "増配・株主還元の強化"
    elif pts < 0 or "減配" in fact or "無配" in fact:
        s.kind = "減配"
    else:
        s.kind = "配当（変化なし・確認用）"
    if fact:
        s.facts.append(fact)


def _score_buyback(s: Scored, title: str, text: str) -> None:
    m = re.search(r"割合\s*:?\s*(\d+(?:\.\d+)?)\s*%", text)
    amt = re.search(r"取得価額の総額\s*:?\s*([\d,]+(?:\.\d+)?)\s*(億|百万|千)?\s*円", text)
    if m:
        pct = float(m.group(1))
        s.score = BUYBACK_BASE + min(pct, BUYBACK_CAP_PCT) * BUYBACK_POINTS_PER_PCT
        s.facts.append(f"発行済株式の {pct:g}%")
        s.feat["buyback_pct"] = pct
    if amt:
        s.facts.append(f"上限 {_fmt_yen(amt.group(1), amt.group(2))}")
    if re.search(r"株式報酬|交付原資|譲渡制限付株式", text[:3000]):
        s.score *= 0.5
        s.facts.append("目的: 株式報酬の原資")
    if re.search(r"公開買付け|ToSTNeT-3|ＴｏＳＴＮｅＴ|特定の株主", title + text[:2000]):
        s.score *= 0.6
        s.facts.append("大株主からの買い取り（市場では買わない）")


def _fmt_yen(num: str, unit: str | None) -> str:
    v = float(num.replace(",", ""))
    v *= {"億": 1e8, "百万": 1e6, "千": 1e3}.get(unit or "", 1)
    return f"{v / 1e8:,.1f}億円" if v >= 1e8 else f"{v / 1e6:,.0f}百万円"


LISTING_KEPT = r"上場(?:を)?維持(?:する|の方針|を前提|前提)|上場維持前提|部分買付|上場(?:は|が)維持され|上場廃止を企図(?:するもの)?ではな"


def _score_tob(s: Scored, title: str, text: str) -> None:
    if re.search(LISTING_KEPT, title + text[:6000]) and not re.search(r"上場廃止(?:となる|の予定|される)(?!.*企図)", text[:6000]):
        # 上場を続ける前提の TOB は全部は買われない（多くは大株主からの買い取り）ので、株価が買付価格に張り付かない
        # （大黒屋 2026/11 は翌日 -22%。曙ブレーキ 2026/12/16 は市場より約44%安い価格で、支配株主が入れ替わるだけ）
        s.score, s.facts = 0, ["上場を維持する前提（全部は買われない）"]
        price = re.search(r"普通株式\s*1\s*株(?:当たり)?につき\s*[、,]?\s*(?:金)?\s*([\d,]+)\s*円", text)
        if price:
            s.facts.append(f"買付価格 {price.group(1)}円")
        if re.search(r"ディスカウント", text[:20000]):
            s.facts.append("市場価格より安い（ディスカウント）")
        return
    if re.search(r"反対", title):
        s.score, s.facts = 30, ["反対表明（対抗TOB・価格引き上げの思惑）"]
        return
    if re.search(r"中立", title):
        s.score = 55
        s.facts.append("応募は中立")
    prem = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%\s*(?:\(小数点以下[^)]*\)\s*)?の?プレミアム", text)]
    price = re.search(r"普通株式\s*1\s*株(?:当たり)?につき\s*[、,]?\s*(?:金)?\s*([\d,]+)\s*円", text) or re.search(
        r"買付(?:け)?(?:等)?(?:の)?価格[^\d]{0,30}?([\d,]+)\s*円", text)
    if price:
        s.tob_price = float(price.group(1).replace(",", ""))
        s.facts.append(f"買付価格 {price.group(1)}円")
    if prem:
        p = prem[0]  # 最初に出てくるのが前営業日終値に対するプレミアム
        s.facts.append(f"プレミアム {p:g}%")
        s.score = min(100, s.score + p / 5)
    if re.search(r"上場廃止", text) and not re.search(LISTING_KEPT, text[:20000]):
        s.facts.append("上場廃止予定")


def _tob_side(s: Scored, title: str, code: str) -> None:
    """「A による B（証券コード：XXXX）に対する公開買付け」の、開示した銘柄の立場。"""
    t = _norm(title)
    target = re.search(r"コード\s*:?\s*([0-9][0-9A-Z]{3})", t)
    if re.search(r"当社(?:株式|株券|の株券)", t) or (target and code and target.group(1) == code):
        s.kind, s.score = "TOB・MBO（買付けの対象）", 80
    elif target or re.search(r"による", t):
        s.kind, s.score, s.needs_pdf = "TOB（買う側）", 5, False
        s.facts.append("買付けをする側")


def _score_split(s: Scored, title: str, text: str) -> None:
    m = re.search(r"1株につき\s*(\d+(?:\.\d+)?)\s*株", text)
    if m:
        s.facts.append(f"1株→{m.group(1)}株")


def _score_yutai(s: Scored, title: str, text: str) -> None:
    t = title + text[:1500]
    if re.search(r"廃止", title):
        s.score, s.kind = -25, "株主優待の廃止"
    elif re.search(r"新設|導入|開始|記念", title) or re.search(r"新設|新たに導入|導入することといたしました", t):
        # 記念株主優待（周年など）はその年だけの新しい優待なので新設と同じ（グッドコムアセット 2026/12/1 は PTS +17%）
        s.score, s.kind = 40, "株主優待の新設"
    elif re.search(r"拡充|増額|充実|変更.*拡", t):
        s.score, s.kind = 15, "株主優待の拡充"
    elif re.search(r"縮小|変更", title):
        s.score, s.kind = -5, "株主優待の変更"
    else:
        s.score, s.kind = 0, "株主優待（継続・確認用）"
    m = re.search(r"([\d,]+)\s*円(?:相当|分)", text)
    if m:
        s.facts.append(f"{m.group(1)}円相当")


def dilution_pct(text: str) -> float | None:
    """希薄化率（%）。本文の「総議決権数に対する割合 xx%」などから。"""
    pats = [
        r"(?:総議決権数|議決権(?:の)?総数|議決権総数)[^%]{0,80}?(\d+(?:\.\d+)?)\s*%",
        r"希薄化(?:率)?[^%]{0,60}?(\d+(?:\.\d+)?)\s*%",
        r"発行済株式(?:総数)?[^%]{0,60}?に対する[^%]{0,40}?(\d+(?:\.\d+)?)\s*%",
    ]
    vals = []
    for p in pats:
        vals += [float(x) for x in re.findall(p, text) if 0 < float(x) < 1000]
    return max(vals) if vals else None


def _score_dilution(s: Scored, title: str, text: str) -> None:
    d = dilution_pct(text)
    amt = re.search(r"調達資金の額\s*:?\s*(?:総額)?\s*([\d,]+)\s*(億|百万|千)?\s*円", text)
    n = new_shares(text)
    if n:
        s.new_shares = n
    # 第三者割当は検証で平均がマイナスにならなかった（提携先・支援先への割当が多い）ので、希薄化で減点するのは MSワラントと公募だけ
    penalize = s.kind != "第三者割当・新株予約権"
    if not penalize and d is not None and d >= BIG_DILUTION:
        s.kind, s.score = "第三者割当（大きな希薄化）", BIG_DILUTION_SCORE
    if d is not None:
        s.dilution = d
        s.feat["dilution_pct"] = d
        if penalize:
            s.score = dilution_score(s.score, d)
        s.facts.append(f"希薄化 {d:g}%")
    if amt:
        s.facts.append(f"調達 {_fmt_yen(amt.group(1), amt.group(2))}")
    who = re.search(r"割当予定先\s*:?\s*\)?\s*(?:である)?\s*([^\s、。()]{2,30}(?:株式会社|リミテッド|Limited|LLC|Ltd|ファンド|証券|銀行|ホールディングス))", text)
    if who:
        s.facts.append(f"割当先 {who.group(1)}")
    if s.kind == "第三者割当・新株予約権":
        s.facts.append("希薄化あり（吹いても終値では伸びにくい）")
        if re.search(r"資本(?:・)?業務提携", title + text[:3000]):
            s.facts.append("提携先への割当")


def new_shares(text: str) -> float | None:
    """増える（売り出される）株数。"""
    pats = [r"潜在株式数\s*:?\s*(?:最大)?\s*([\d,]+)\s*株", r"最大\s*([\d,]+)\s*株の(?:新株式|当社普通株式)",
            r"(?:募集株式|発行新株式|売出株式|新株式)の?(?:種類及び)?数\s*:?\s*(?:当社)?(?:普通株式)?\s*([\d,]+)\s*株"]
    vals = []
    for p in pats:
        vals += [float(x.replace(",", "")) for x in re.findall(p, text)]
    return max(vals) if vals else None


def dilution_score(base: float, pct: float) -> float:
    return -min(DILUTION_MAX, abs(base) * 0.5 + pct * DILUTION_POINTS_PER_PCT)


def _score_sale(s: Scored, title: str, text: str) -> None:
    n = new_shares(text)
    if n:
        s.new_shares = n
    who = re.search(r"売出人\s*:?\s*(?![にはがのへ])([^\n]{2,40})", text)
    if who:
        s.facts.append(f"売出人 {who.group(1).strip()[:25]}")
    if re.search(r"オーバーアロットメント", text) and re.search(r"公募|新株式発行", text):
        s.kind, s.score = "公募増資", -35


# ---- 株価・発行済株数を使った最終調整 ----
TOB_BASE = 40  # TOB: 40点 ＋ 買付価格までの上昇余地 1% ごとに 1.5点（最大 100）
TOB_POINTS_PER_PCT = 1.5


def finalize(s: Scored, close: float, shares: float) -> None:
    """時価総額・株価がわかったときの調整（TOB の上昇余地、希薄化率、売出しの割合）。"""
    if s.followup:
        return
    if not math.isnan(s.tob_price) and close and not math.isnan(close):
        gap = s.tob_price / close - 1
        s.feat["tob_gap"] = gap
        s.score = max(-40.0, min(100.0, TOB_BASE + gap * 100 * TOB_POINTS_PER_PCT))
        s.facts.append(f"株価 {close:,.0f}円から {gap:+.0%}")
    if math.isnan(s.dilution) and not math.isnan(s.new_shares) and shares and not math.isnan(shares):
        pct = s.new_shares / shares * 100
        s.feat["new_shares_pct"] = pct
        if s.kind.startswith("売出し"):
            s.score = -min(40.0, 10 + pct * 2)
            s.facts.append(f"発行済株式の {pct:.1f}%")
        elif s.kind == "第三者割当・新株予約権" and pct >= BIG_DILUTION:
            s.kind, s.score = "第三者割当（大きな希薄化）", BIG_DILUTION_SCORE
            s.facts.append(f"希薄化 約{pct:.0f}%")
        elif s.kind in ("公募増資", "MSワラント・行使価額修正条項付") and s.score < 0:
            s.score = dilution_score(s.score, pct)
            s.facts.append(f"希薄化 約{pct:.0f}%")


def _score_order(s: Scored, title: str, text: str) -> None:
    m = re.search(r"(?:受注|契約|取引)金額\s*:?\s*(?:総額)?\s*(?:約)?\s*([\d,]+(?:\.\d+)?)\s*(億|百万|千)?\s*円", text)
    if m:
        v = float(m.group(1).replace(",", "")) * {"億": 1e8, "百万": 1e6, "千": 1e3}.get(m.group(2) or "", 1)
        s.facts.append(f"金額 {_fmt_yen(m.group(1), m.group(2))}")
        s.amount = v  # 時価総額と比べるために report 側で使う


BODY_SCORERS = {
    "TOB・MBO（買付けの対象）": _score_tob,
    "業績予想の修正": _score_forecast,
    "配当（増配・復配など）": _score_dividend,
    "自社株買い（決定）": _score_buyback,
    "株式分割": _score_split,
    "株主優待": _score_yutai,
    "MSワラント・行使価額修正条項付": _score_dilution,
    "公募増資": _score_dilution,
    "売出し（大株主の放出）": _score_sale,
    "第三者割当・新株予約権": _score_dilution,
    "大口受注・契約": _score_order,
}


# 型にない開示（特別枠）から外す、決まりきった書類
ROUTINE_RE = (r"公認会計士|会計監査人|支配株主等に関する事項|監査法人|監査等委員会|指名委員会|半期報告書|有価証券報告書|四半期報告書|内部統制報告書|"
              r"事業計画及び成長可能性|成長可能性に関する|決算(?:発表)?(?:資料|FAQ|説明)|FAQ|ご質問|質疑|日々の開示|ETF|ETN|"
              r"信託受益権|投資口|投資主|投資法人|資産運用会社|運用ガイドライン|前期実績(?:値)?との差異|法人税等調整額|"
              r"払込(?:み)?(?:の)?完了|本社.{0,4}移転|本店移転|コーポレート・?ガバナンス|完全子会社間|コーポレートサイト|ホームページ|"
              r"社名|商号|英文|English|説明会|株主総会|定時株主|基準日|資料の公開|訂正|上場維持基準への適合に向けた|"
              r"売出価格等の決定|発行価格|IRカレンダー|決算期|月次|月度|月報|投資資産残高|報告セグメント|統合報告書|サステナビリティ")


def is_unusual(s: Scored, title: str, name: str = "") -> bool:
    """どの型（種類・思惑・じわじわ型）にも当てはまらない、決まりきった書類でもない開示。オーナーが自分で判断する。"""
    if s.kind != "その他" or s.followup or s.hype or s.feat.get("slow"):
        return False
    return not re.search(ROUTINE_RE, title) and "投資法人" not in name and not name.startswith(("Ｒ－", "R-"))  # Ｒ－ は REIT

