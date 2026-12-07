#!/usr/bin/env python3
"""元サイト(公式JPA 028 PDF / cue-sports SLレポート)の変化を検知する。

変化があった場合のみ GitHub Actions の出力 changed=true を出し、
.watch/state.json を更新する。取得失敗時は「変化なし」として扱い、
状態は更新しない(次回チェックで再試行)。
"""
import hashlib
import json
import os
import re
import sys
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

DIVISION_CODE = "028"
BASE_URL = "http://www.poolplayers.jp"
STANDINGS_CANDIDATES = [
    f"{BASE_URL}/standings/",
    f"{BASE_URL}/standings/".replace("http://", "https://"),
    f"{BASE_URL}/standings/".replace("://www.", "://"),
    f"{BASE_URL}/standings/".replace("http://www.", "https://"),
    f"{BASE_URL}/standings/".replace("http://www.", "http://"),
]
SL_REPORT_URL = "https://cue-sports.com/jpa/sl_report.php"
STATE_PATH = ".watch/state.json"
RANKING_DATA_PATH = "ranking_data.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (jpa-ranking watcher)"}


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url, timeout=20):
    r = requests.get(url, timeout=timeout, headers=HEADERS)
    r.raise_for_status()
    return r


def latest_pdf_urls():
    """スタンディングページから028のS/R/P型PDF最新URLを取得する。"""
    soup = None
    page_url = None
    for url in STANDINGS_CANDIDATES:
        try:
            r = fetch(url, timeout=15)
            soup = BeautifulSoup(r.text, "html.parser")
            page_url = r.url
            break
        except Exception as e:
            print(f"standings fetch failed {url}: {e}")
    if soup is None:
        return None
    found = {}
    for a in soup.find_all("a", href=True):
        full = urljoin(page_url, a["href"])
        m = re.search(rf"([SRP]){DIVISION_CODE}(\d+)\.pdf", full, re.IGNORECASE)
        if not m:
            continue
        ptype, datestr = m.group(1).upper(), m.group(2)
        try:
            key = int(datestr[-2:] + datestr[:4]) if len(datestr) == 6 else int(datestr)
        except ValueError:
            key = 0
        if ptype not in found or key > found[ptype][0]:
            found[ptype] = (key, full)
    return {k: v[1] for k, v in found.items()}


def pdf_signature(pdf_urls):
    """PDF URLと内容ハッシュの署名を作る。"""
    sig = {}
    for ptype in sorted(pdf_urls):
        url = pdf_urls[ptype]
        try:
            content = fetch(url, timeout=30).content
            sig[ptype] = {"url": url, "sha256": sha256_hex(content)}
        except Exception as e:
            print(f"pdf fetch failed {url}: {e}")
            sig[ptype] = {"url": url, "sha256": None}
    return sig


def sl_signature():
    """cue-sports SLレポートの変動行だけを抜き出してハッシュ化する。"""
    try:
        html = fetch(SL_REPORT_URL, timeout=15).text
    except Exception as e:
        print(f"sl_report fetch failed: {e}")
        return None
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        joined = "|".join(cells)
        if re.search(r"20\d\d/\d\d/\d\d", joined):
            rows.append(re.sub(r"\s+", " ", joined))
    if not rows:
        print("sl_report: no dated rows found")
        return None
    return {"rows": len(rows), "sha256": sha256_hex("\n".join(rows).encode("utf-8"))}


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def current_ranking_source_pdf():
    try:
        with open(RANKING_DATA_PATH, encoding="utf-8") as f:
            return json.load(f).get("source_pdf")
    except Exception:
        return None


def main():
    pdf_urls = latest_pdf_urls()
    sl = sl_signature()

    if pdf_urls is None and sl is None:
        print("both sources unreachable; treat as no change")
        set_output(False)
        return

    new_state = {}
    if pdf_urls is not None:
        new_state["pdfs"] = pdf_signature(pdf_urls)
    if sl is not None:
        new_state["sl"] = sl

    old_state = load_state()
    changed = False
    reasons = []

    if "pdfs" in new_state:
        if old_state.get("pdfs") != new_state["pdfs"]:
            changed = True
            reasons.append("pdf")
        s_url = new_state["pdfs"].get("S", {}).get("url")
        cur = current_ranking_source_pdf()
        if s_url and cur and s_url.split("/")[-1] != cur.split("/")[-1]:
            changed = True
            reasons.append("pdf-vs-data")
    if "sl" in new_state and old_state.get("sl") != new_state["sl"]:
        changed = True
        reasons.append("sl")

    print(f"changed={changed} reasons={reasons}")
    print(json.dumps(new_state, ensure_ascii=False, indent=2))

    if changed:
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)
    set_output(changed)


def set_output(changed):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
