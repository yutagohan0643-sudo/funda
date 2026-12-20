"""開示を読む道具（大底のコメント・決算の復習の定期実行で使う）。

  python tools/kaiji.py list CODE [YYYY/MM/DD]      JPX の上場会社情報の開示の一覧（日付より後。定型の書類は省く）
  python tools/kaiji.py text CODE YYYY/MM/DD 言葉    JPX の開示 PDF の本文（その日の、表題に言葉を含むもの）
  python tools/kaiji.py tdnet YYYYMMDD CODE 言葉     TDnet の開示 PDF の本文（TDnet に残っている直近約30日だけ）

PDF は /tmp/funda_kaiji/ に保存する（リポジトリには入れない）。pdftotext（poppler-utils）が要る。
"""
from __future__ import annotations

import html
import http.cookiejar
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import requests

BASE = "https://www2.jpx.co.jp"
TMP = "/tmp/funda_kaiji"
SKIP = ["英文", "English", "招集", "株主総会", "説明資料", "コーポレート", "独立役員", "事業計画及び成長", "Summary",
        "有価証券報告", "内部統制報告", "定款"]


def _opener():
    o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    o.addheaders = [("User-Agent", "Mozilla/5.0")]
    return o


def _get(o, url, data=None, tries=3):
    for i in range(tries):
        try:
            return o.open(url, data=urllib.parse.urlencode(data).encode() if data else None, timeout=60).read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3)


def jpx_rows(code: str):
    """JPX の上場会社情報の開示（日付・表題・PDF）。"""
    o = _opener()
    _get(o, BASE + "/tseHpFront/JJK020010Action.do?Show=Show")
    _get(o, BASE + "/tseHpFront/JJK020010Action.do", {"ListShow": "ListShow", "dspSsuPd": "10", "eqMgrCd": code})
    h = _get(o, BASE + "/tseHpFront/JJK020030Action.do",
             {"BaseJh": "BaseJh", "mgrCd": code + "0", "jjHisiFlg": "1", "sniMtGmnId": "JJK020030"}).decode("utf-8", "ignore")
    out = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        pdf = re.findall(r'href="([^"]+\.pdf)"', r)
        if not pdf:
            continue
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r)).replace("&nbsp;", "").strip()
        m = re.match(r"(\d{4}/\d{2}/\d{2})\s+(.*)", t)
        if m:
            out.append({"date": m.group(1), "title": html.unescape(m.group(2).strip()), "pdf": BASE + pdf[0]})
    return o, out


def _pdftext(path: str, first=1, last=3) -> str:
    r = subprocess.run(["pdftotext", "-f", str(first), "-l", str(last), "-layout", path, "-"], capture_output=True)
    return r.stdout.decode("utf-8", "ignore")


def cmd_list(code: str, since: str = "0000/00/00"):
    _, rows = jpx_rows(code)
    for r in rows:
        if r["date"] >= since and not any(k in r["title"] for k in SKIP):
            print(r["date"], r["title"][:90])


def cmd_text(code: str, date: str, kw: str):
    o, rows = jpx_rows(code)
    hit = [r for r in rows if r["date"] == date and kw in r["title"]]
    if not hit:
        print("見つからない:", code, date, kw)
        return
    os.makedirs(TMP, exist_ok=True)
    fn = f"{TMP}/{hit[0]['pdf'].split('/')[-1]}"
    if not os.path.exists(fn):
        open(fn, "wb").write(_get(o, hit[0]["pdf"]))
    print("##", hit[0]["title"])
    print(_pdftext(fn))


def cmd_tdnet(day: str, code: str, kw: str):
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0"
    for p in range(1, 40):
        r = s.get(f"https://www.release.tdnet.info/inbs/I_list_{p:03d}_{day}.html", timeout=30)
        if r.status_code == 404:
            break
        t = r.content.decode("utf-8", "replace")
        for m in re.finditer(r'kjCode"[^>]*>([^<]*)</td>.*?kjTitle"[^>]*>\s*<a href="([^"]+)"[^>]*>([^<]*)', t, re.S):
            if m.group(1)[:4] == code and kw in html.unescape(m.group(3)):
                os.makedirs(TMP, exist_ok=True)
                fn = f"{TMP}/{code}_{day}_{m.group(2).split('/')[-1]}"
                open(fn, "wb").write(s.get("https://www.release.tdnet.info/inbs/" + m.group(2), timeout=60).content)
                print("##", html.unescape(m.group(3)))
                print(_pdftext(fn, 1, 5))
                return
        if "kjCode" not in t:
            break
        time.sleep(0.3)
    print("見つからない:", day, code, kw)


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["help"]
    {"list": cmd_list, "text": cmd_text, "tdnet": cmd_tdnet}.get(cmd, lambda *a: print(__doc__))(*args)
