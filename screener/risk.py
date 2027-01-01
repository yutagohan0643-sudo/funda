"""上場廃止の心配など、リスクが大きい銘柄を見つける（大底の表から外すため）。

2027/1/1 にユーザーが決めた：「上場廃止の懸念があるなど、リスクが大きい銘柄は、いくら条件に合っていても外す」。

外す理由（どれか1つでも当てはまれば外す）
  JPX の一覧（毎回取り直す）
    - 監理銘柄・整理銘柄（上場廃止になるかの審査中・上場廃止が決まった）
    - 上場廃止基準の猶予期間入り（債務超過など）
    - 改善期間（上場維持基準に合っていない。期間内に直らなければ監理・整理を経て上場廃止）
    - 特別注意銘柄（内部管理に問題があるとして東証が指定）
  その会社の開示（直近約1年の表題と、いちばん新しい決算短信の本文。7日ごとに見直して data/screener/risk.json に保存）
    - 継続企業の前提に関する注記（会社が続けられるか重大な疑いがあると監査人・会社が書いたもの）
    - 継続企業の前提に関する重要事象等（注記までは行かないが、続けられるかに疑いを生む事象があると会社が書いたもの）
    - 債務超過
    - 不適切な会計・不正の調査（第三者委員会・特別調査委員会）、決算発表・有価証券報告書の提出の延期
    - MS ワラント（行使価額修正条項付きの新株予約権・転換社債。表題になければ、第三者割当の新株予約権・転換社債の本文で行使価額の修正を探す）
  TDnet の直近30日の表題（大底の表の「開示」と同じもの）も同じ言葉で見る
"""
from __future__ import annotations

import html
import io
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

JPX = "https://www.jpx.co.jp"
SUPERVISION = JPX + "/listing/market-alerts/supervision/index.html"
GRACE = JPX + "/listing/market-alerts/grace-period/index.html"
IMPROVEMENT = JPX + "/listing/market-alerts/improvement-period/index.html"
ALERT = JPX + "/listing/measures/alert/index.html"
DISC = "https://www2.jpx.co.jp"
CACHE = Path("data/screener/risk.json")
VERSION = 2  # 外す理由を足したら上げる（保存した結果を見直す）。2 = MS ワラントを足した
RECHECK_DAYS = 7  # 会社ごとの開示はこの日数ごとに見直す
TITLE_DAYS = 365  # 開示の表題はこの日数（暦日）まで見る
UA = {"User-Agent": "Mozilla/5.0"}

# 開示の表題に含まれていたら外す（言葉 → 理由）
TITLE_WORDS = {  # 監理・整理・特別注意・上場廃止は、いまの状態を JPX の一覧で見るので、ここには入れない（解除ずみの古い開示で外さないため）
    "継続企業の前提": "継続企業の前提の注記・重要事象",
    "債務超過": "債務超過",
    "第三者委員会": "不正・不適切な会計の調査",
    "調査委員会": "不正・不適切な会計の調査",
    "不適切な会計": "不正・不適切な会計の調査",
    "不適切会計": "不正・不適切な会計の調査",
    "不正行為": "不正・不適切な会計の調査",
}
# MS ワラント（行使価額修正条項付きの新株予約権・転換社債。株価に合わせて行使価額が下がり、受けた証券会社などが行使してすぐ売るので、
# 株が増え続けて株価を押し下げやすい。2027/1/1 にユーザーが「MS ワラントも外す」と決めた）
MS = re.compile(r"行使価額修正条項|行使価額の修正条項|転換価額修正条項|MSワラント|ＭＳワラント|MSCB|ＭＳＣＢ|月間行使状況|大量行使")
WARRANT = re.compile(r"第三者割当.*(新株予約権|転換社債)|(新株予約権|転換社債).*第三者割当")  # 表題に MS と書いていない発行は本文を読む
NOT_WARRANT = ("固定", "ストックオプション", "ストック・オプション", "有償", "払込完了", "行使状況", "取得及び消却", "消却", "譲渡制限付", "訂正")
MS_BODY = re.compile(r"行使価額修正条項付|転換価額修正条項付|行使価額[^。]{0,40}修正(される|されます|する)|修正日")
MS_NOT = re.compile(r"修正(する)?(条項)?[^。]{0,15}(ありません|おりません|いません|されません|行いません|行われません|しない|されない|ございません)|固定行使価額")
DELAY = re.compile(r"(決算|四半期報告|半期報告書|有価証券報告書)[^。、]{0,20}(延期|提出期限(の)?延長|提出の遅延)")  # 「英訳の無料期間を延長」などは拾わない
# 言葉があっても、その会社のリスクではないもの（子会社のこと・TOB・解消ずみ・株主からの書簡や提案）
TITLE_OK = ("子会社", "公開買付け", "株式交換", "ＴＯＢ", "TOB", "解消", "解除", "書簡", "株主提案")


def _cells(row: str) -> list[str]:
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]


def _code(v: str) -> str | None:
    v = str(v).strip()
    return v[:4] if re.fullmatch(r"[0-9][0-9A-Z]{3}0?", v) else None


def jpx_lists(session: requests.Session | None = None, log=print) -> dict[str, str]:
    """JPX の一覧に載っている銘柄 {コード: 理由}。"""
    s = session or requests.Session()
    out: dict[str, str] = {}

    def page(url: str) -> str:
        r = s.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        return r.content.decode("utf-8", "ignore")

    try:  # 監理・整理：見出しごとに表が分かれている
        t = page(SUPERVISION)
        parts = re.split(r"<h[2-4][^>]*>(.*?)</h[2-4]>", t, flags=re.S)
        for head, body in zip(parts[1::2], parts[2::2]):
            head = re.sub(r"<[^>]+>", "", head).strip()
            if "監理" not in head and "整理" not in head:
                continue
            for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
                c = _cells(row)
                if len(c) >= 3 and (code := _code(c[2])):
                    out.setdefault(code, f"{head}（{c[0]} 指定）")
    except Exception as e:
        log(f"リスク: 監理・整理銘柄の一覧が取れない: {e}")
    try:  # 上場廃止基準の猶予期間
        for row in re.findall(r"<tr>(.*?)</tr>", page(GRACE), re.S):
            c = _cells(row)
            if len(c) >= 5 and (code := _code(c[1])):
                out.setdefault(code, f"上場廃止基準の猶予期間（{c[4]}）")
    except Exception as e:
        log(f"リスク: 猶予期間の一覧が取れない: {e}")
    try:  # 特別注意銘柄
        for row in re.findall(r"<tr>(.*?)</tr>", page(ALERT), re.S):
            c = _cells(row)
            if len(c) >= 4 and (code := _code(c[1])):
                out.setdefault(code, f"特別注意銘柄（{c[3]} 指定）")
    except Exception as e:
        log(f"リスク: 特別注意銘柄の一覧が取れない: {e}")
    try:  # 改善期間（上場維持基準に合っていない）。Excel で、合っていない基準の欄に改善期間の末日が入っている
        m = re.search(r'href="([^"]+ImprovementPeriod[^"]*\.xlsx)"', page(IMPROVEMENT))
        if m:
            r = s.get(JPX + m.group(1) if m.group(1).startswith("/") else m.group(1), headers=UA, timeout=60)
            r.raise_for_status()
            d = pd.read_excel(io.BytesIO(r.content), header=None)
            hdr = next(i for i in range(len(d)) if str(d.iat[i, 0]).strip() == "コード")
            names = [str(v).strip() for v in d.iloc[hdr]]
            for i in range(hdr + 1, len(d)):
                code = _code(d.iat[i, 0])
                if not code:
                    continue
                bad = []
                for j in range(2, d.shape[1]):
                    v = d.iat[i, j]
                    if isinstance(v, (pd.Timestamp,)) or (hasattr(v, "year") and not isinstance(v, str)):
                        name = next((names[k] for k in range(j, 1, -1) if names[k] not in ("nan", "")), "基準")
                        bad.append(f"{name}（{pd.Timestamp(v):%Y/%m/%d} まで）")
                out.setdefault(code, "改善期間：上場維持基準に合っていない" + (f"（{'・'.join(bad)}）" if bad else ""))
    except Exception as e:
        log(f"リスク: 改善期間の一覧が取れない: {e}")
    return out


def disclosure_rows(code: str) -> list[dict]:
    """JPX の上場会社情報の開示（日付・表題・PDF）。tools/kaiji.py の jpx_rows と同じ取り方。"""
    s = requests.Session()
    s.headers.update(UA)
    s.get(DISC + "/tseHpFront/JJK020010Action.do?Show=Show", timeout=60)
    s.post(DISC + "/tseHpFront/JJK020010Action.do", data={"ListShow": "ListShow", "dspSsuPd": "10", "eqMgrCd": code}, timeout=60)
    h = s.post(DISC + "/tseHpFront/JJK020030Action.do",
               data={"BaseJh": "BaseJh", "mgrCd": code + "0", "jjHisiFlg": "1", "sniMtGmnId": "JJK020030"},
               timeout=60).content.decode("utf-8", "ignore")
    out = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        pdf = re.findall(r'href="([^"]+\.pdf)"', r)
        if not pdf:
            continue
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r)).replace("&nbsp;", "").strip()
        m = re.match(r"(\d{4}/\d{2}/\d{2})\s+(.*)", t)
        if m:
            out.append({"date": m.group(1), "title": html.unescape(m.group(2).strip()), "pdf": DISC + pdf[0]})
    return out


def title_reasons(title: str) -> list[str]:
    ms = ["MS ワラント（行使価額が下がっていく新株予約権など）"] if MS.search(title) else []
    if any(w in title for w in TITLE_OK):
        return ms
    out = ms + [v for k, v in TITLE_WORDS.items() if k in title]
    if DELAY.search(title):
        out.append("決算・報告書の提出の延期")
    return list(dict.fromkeys(out))


def going_concern(text: str) -> list[str]:
    """決算短信の本文から、継続企業の前提の注記・重要事象があるか。

    目次（……が続く行）は飛ばし、見出しのあと、次の見出しまでに「該当事項はありません」などがなければ「ある」とみる。
    """
    t = re.sub(r"[ \t\u3000]+", " ", text)
    out = []
    for word, reason in (("継続企業の前提に関する注記", "継続企業の前提に関する注記"),
                         ("継続企業の前提に関する重要事象", "継続企業の前提に関する重要事象等")):
        seen = found = False
        for m in re.finditer(word, t):
            head, _, rest = t[m.end():m.end() + 300].partition("\n")
            if re.search(r"…|・・・|\.\.\.\.| \d+\s*$", head):
                continue  # 目次
            body = head
            for line in rest.split("\n"):  # 次の見出し（「（」「(」「２．」などで始まる行）の前まで
                if re.match(r"\s*([（(]|[0-9０-９]+[．.]|[①-⑳])", line):
                    break
                body += line
            seen = True
            # 重要事象等は「重要な不確実性は認められない」と書いてあっても、事象そのものはある（注記まで行かないだけ）ので、「該当なし」だけを見る
            if not re.search(r"該当事項は(ありません|ございません)|該当事項なし|該当なし|記載すべき事項はありません", body[:150]):
                found = True
        if seen and found:
            out.append(reason)
    return out


def pdf_text(url: str, pages: int = 15) -> str:  # 注記は決算短信の後ろの方（7〜12ページ目）にある
    import pdfplumber

    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages[:pages])


def company(code: str, today: pd.Timestamp, log=print) -> dict:
    """その会社の開示から見たリスク {"reasons": [...], "detail": [...], "tanshin": url}。"""
    rows = disclosure_rows(code)
    if not rows:  # 年末年始などのメンテナンス中は空が返る。保存せず次の実行で取り直す
        raise RuntimeError("開示の一覧が空（JPX のメンテナンス中など）")
    since = f"{today - pd.Timedelta(days=TITLE_DAYS):%Y/%m/%d}"
    reasons, detail = [], []
    for r in rows:
        if r["date"] < since:
            continue
        for v in title_reasons(r["title"]):
            reasons.append(v)
            detail.append(f"{r['date']} {r['title'][:50]}")
    ms = "MS ワラント（行使価額が下がっていく新株予約権など）"
    if ms not in reasons:  # 表題に MS と書いていない第三者割当の新株予約権・転換社債は、本文の最初の数ページで行使価額の修正を探す
        for r in rows:
            if r["date"] >= since and WARRANT.search(r["title"]) and not any(w in r["title"] for w in NOT_WARRANT):
                try:
                    # 見るのは最初の「募集の概要」だけ。後ろの「ほかの調達方法を検討した」節には、選ばなかった MSCB の説明が出てくるので見ない
                    body = re.sub(r"\s+", "", pdf_text(r["pdf"], pages=3))
                    body = re.split(r"他の資金調達方法|資金調達方法の選択|本資金調達方法を選択した理由|募集の目的", body)[0][:3000]
                    if re.search(r"(行使|転換)価額修正条項付", body) or (MS_BODY.search(body) and not MS_NOT.search(body)):
                        reasons.append(ms)
                        detail.append(f"{r['date']} {r['title'][:50]}（本文に行使価額の修正）")
                        break
                except Exception as e:
                    log(f"リスク: {code} の新株予約権の開示が読めない: {e}")
    tanshin = next((r for r in rows if "決算短信" in r["title"] and not any(w in r["title"] for w in ("Summary", "英文", "訂正"))), None)
    if tanshin:
        try:
            for v in going_concern(pdf_text(tanshin["pdf"])):
                reasons.append(v)
                detail.append(f"{tanshin['date']} の決算短信に「{v}」")
        except Exception as e:
            log(f"リスク: {code} の決算短信が読めない: {e}")
    return {"reasons": list(dict.fromkeys(reasons)), "detail": list(dict.fromkeys(detail)),
            "tanshin": tanshin["pdf"] if tanshin else None}


def check(codes: list[str], today: pd.Timestamp, disclosures: pd.DataFrame | None = None, path: Path = CACHE,
          log=print) -> dict[str, list[str]]:
    """外す銘柄 {コード: [理由…]}。"""
    today = today.normalize()
    out: dict[str, list[str]] = {}
    lists = jpx_lists(log=log)
    for code in codes:
        if code in lists:
            out.setdefault(code, []).append(lists[code])
    if disclosures is not None and len(disclosures):  # TDnet の直近30日（JPX の開示が取れない日も、ここで新しい開示は見られる）
        for _, r in disclosures[disclosures["code"].isin(codes)].iterrows():
            for v in title_reasons(str(r["title"])):
                out.setdefault(r["code"], []).append(f"{v}（{pd.Timestamp(r['date']):%Y/%m/%d} {str(r['title'])[:40]}）")
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for code in codes:
        c = cache.get(code)
        if not c or c.get("v") != VERSION or (today - pd.Timestamp(c["checked"])).days >= RECHECK_DAYS:
            try:
                c = {"checked": f"{today:%Y-%m-%d}", "v": VERSION, **company(code, today, log=log)}
                cache[code] = c
            except Exception as e:
                log(f"リスク: {code} の開示が取れない: {e}")
                continue
            time.sleep(1)
        if c["reasons"]:
            out.setdefault(code, []).extend(c["reasons"])
            out[code].extend(f"（{d}）" for d in c["detail"][:2])
    cutoff = today - pd.Timedelta(days=60)  # 60日より古い保存は消す
    cache = {k: v for k, v in cache.items() if pd.Timestamp(v["checked"]) >= cutoff}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}
