"""
국내 머니마켓 · CD금리 ETF 일일 자동 수집 스크립트
- 종목별 독립 파싱 구조: 특정 운용사 페이지가 일시 실패해도 기존 검증 값을 보존하여 전체 보드가 비지 않도록 설계
- GitHub Actions에서 매일 오전 9시(KST) 자동 실행
"""
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

import requests
from bs4 import BeautifulSoup

SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "data" / "etf_snapshot.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}
TIMEOUT = 15


def fetch_text(url: str) -> Optional[str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "lxml")
        return soup.get_text(" ", strip=True)
    except Exception as exc:
        print(f"[WARN] Fetch failed for {url}: {exc}")
        return None


def extract_float(pattern: str, text: str) -> Optional[float]:
    m = re.search(pattern, text)
    if not m:
        return None
    raw = m.group(1).replace(",", "").strip()
    try:
        return float(raw)
    except ValueError:
        return None


def update_single_etf(etf: Dict[str, Any], today_str: str) -> Dict[str, Any]:
    updated = dict(etf)
    url = etf.get("officialUrl")
    if not url:
        return updated

    text = fetch_text(url)
    if not text:
        return updated

    # 운용사별 대표 패턴 추출 (실패 시 기존 값 유지)
    ytm = extract_float(r"YTM(?:\(연환산\))?\s*[:：]?\s*([0-9]+\.[0-9]+)\s*%?", text)
    dur = extract_float(r"듀레이션\s*[:：]?\s*([0-9]+\.[0-9]+)\s*(?:\(년\)|년)?", text)
    nav = extract_float(r"(?:NAV|기준가)\s*(?:\(원\))?\s*[:：]?\s*([0-9,]+(?:\.[0-9]+)?)", text)

    changed = False
    if etf["category"] == "mmf":
        if ytm is not None and 0.5 <= ytm <= 15.0:
            updated["ytm"] = ytm
            changed = True
        if dur is not None and 0.01 <= dur <= 5.0:
            updated["duration"] = dur
            changed = True
    elif etf["code"] == "491610" and ytm is not None and 0.5 <= ytm <= 15.0:
        updated["ytm"] = ytm
        changed = True

    if nav is not None and nav >= 1000:
        updated["nav"] = nav
        changed = True

    if changed:
        updated["asOf"] = today_str
        print(f"[OK] Updated {etf['name']} ({etf['code']}): YTM={updated['ytm']}, Dur={updated['duration']}, NAV={updated['nav']}")
    else:
        print(f"[KEEP] Preserved previous verified values for {etf['name']} ({etf['code']})")

    return updated


def update_kofr(rates: Dict[str, Any], today_str: str) -> Dict[str, Any]:
    updated = dict(rates)
    text = fetch_text("https://www.kofr.kr/rate/rate.jsp")
    if not text:
        return updated
    val = extract_float(r"KOFR\s*(?:금리)?\s*[:：]?\s*([0-9]+\.[0-9]{2,3})\s*%?", text)
    if val is not None and 0.5 <= val <= 10.0:
        updated["kofr"] = val
        updated["kofrDate"] = today_str
        print(f"[OK] Updated KOFR: {val}%")
    return updated


def main() -> None:
    if not SNAPSHOT_PATH.exists():
        raise FileNotFoundError(f"Missing snapshot file: {SNAPSHOT_PATH}")

    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    kst = dt.timezone(dt.timedelta(hours=9))
    today_str = dt.datetime.now(kst).strftime("%Y.%m.%d")

    data["rates"] = update_kofr(data.get("rates", {}), today_str)
    data["etfs"] = [update_single_etf(item, today_str) for item in data.get("etfs", [])]
    data["updatedAt"] = today_str

    tmp_path = SNAPSHOT_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(SNAPSHOT_PATH)
    print(f"[DONE] Saved snapshot for {today_str} ({len(data['etfs'])} ETFs)")


if __name__ == "__main__":
    main()
