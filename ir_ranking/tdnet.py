"""TDnet（適時開示情報閲覧サービス）の一覧と PDF の取得。

一覧: https://www.release.tdnet.info/inbs/I_list_001_YYYYMMDD.html（100件ずつ、2ページ目以降は _002, _003 ...）
サイトには直近1か月分ほどしか置かれない。
"""

from __future__ import annotations

import html
import io
import re
import time
from dataclasses import dataclass
from datetime import date

import requests

BASE = "https://www.release.tdnet.info/inbs/"
USER_AGENT = "Mozilla/5.0 (personal IR ranking)"

ROW_RE = re.compile(r"<tr>\s*(<td[^>]*kjTime.*?)</tr>", re.S)
CELL_RE = re.compile(r'<td[^>]*class="[^"]*\b(kj\w+)"[^>]*>(.*?)</td>', re.S)
LINK_RE = re.compile(r'<a href="([^"]+\.pdf)"[^>]*>(.*?)</a>', re.S)
PAGE_RE = re.compile(r"I_list_(\d{3})_\d{8}\.html")
TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class Disclosure:
    time: str  # "15:30"
    code: str  # 4桁（例: 7203, 153A）
    name: str
    title: str
    pdf: str  # PDF の URL
    place: str = ""  # 上場取引所（東, 名 など）
    text: str = ""  # PDF の本文（読んだ場合）


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def _clean(s: str) -> str:
    return html.unescape(TAG_RE.sub("", s)).replace("　", " ").strip()


def parse_list(page: str) -> tuple[list[Disclosure], int]:
    """一覧ページ1枚から (開示の一覧, 全ページ数)。"""
    items = []
    for row in ROW_RE.findall(page):
        cells = {k: v for k, v in CELL_RE.findall(row)}
        m = LINK_RE.search(cells.get("kjTitle", ""))
        if not m:
            continue
        code = _clean(cells.get("kjCode", ""))
        items.append(Disclosure(
            time=_clean(cells.get("kjTime", "")),
            code=code[:4] if len(code) == 5 else code,
            name=_clean(cells.get("kjName", "")),
            title=_clean(m.group(2)),
            pdf=BASE + m.group(1),
            place=_clean(cells.get("kjPlace", "")),
        ))
    pages = max([int(p) for p in PAGE_RE.findall(page)] or [1])
    return items, pages


def list_day(day: date, session: requests.Session | None = None) -> list[Disclosure]:
    """その日の開示をすべて（新しい順）。開示がない日・置かれていない日は空。"""
    s = session or _session()
    out: list[Disclosure] = []
    n, pages = 1, 1
    while n <= pages:
        r = s.get(f"{BASE}I_list_{n:03d}_{day:%Y%m%d}.html", timeout=30)
        if r.status_code == 404:
            break
        r.raise_for_status()
        r.encoding = "utf-8"
        items, pages = parse_list(r.text)
        out += items
        n += 1
        time.sleep(1)
    return out


def pdf_text(url: str, session: requests.Session | None = None, max_pages: int = 4) -> str:
    """PDF の最初の数ページの文字。読めなければ空文字。"""
    import pdfplumber

    s = session or _session()
    try:
        r = s.get(url, timeout=60)
        r.raise_for_status()
        with pdfplumber.open(io.BytesIO(r.content)) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages[:max_pages])
    except Exception as e:  # 壊れた PDF・画像だけの PDF など
        return f"[PDF を読めませんでした: {type(e).__name__}]"
