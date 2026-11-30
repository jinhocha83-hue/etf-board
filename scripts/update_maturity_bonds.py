"""
국내 상장 만기매칭형 채권 ETF 일일 자동 수집 및 신규상장·상폐 자동 동기화 스크립트
1. 네이버 금융 전체 ETF 공개 API에서 'YY-MM + 채권 유형' 패턴의 고정 만기매칭형 ETF 전종목 조회
2. 신규 상장 종목 자동 분류(만기연도·채권유형·신용등급·운용사) 및 보드 자동 추가 (isNew=True)
3. 상장폐지·만기 도래로 거래소 목록에서 사라진 종목 자동 제외
4. 기존 등록된 공식 페이지에서 YTM·듀레이션 개별 파싱 (실패 시 기존 검증 수치 보존)
"""
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

SNAPSHOT_PATH = Path(__file__).resolve().parent.parent / "data" / "maturity_bonds.json"
NAVER_ETF_API = "https://finance.naver.com/api/sise/etfItemList.nhn"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9",
}
TIMEOUT = 15

MATURITY_RE = re.compile(r"\b(\d{2})-(\d{2})\s*.*?(회사채|금융채|은행채|특수채|국고채|통안채|채권)")
BRAND_ISSUER = {
    "KODEX": "삼성자산운용",
    "TIGER": "미래에셋자산운용",
    "RISE": "KB자산운용",
    "ACE": "한국투자신탁운용",
    "SOL": "신한자산운용",
    "HANARO": "NH-Amundi자산운용",
    "PLUS": "한화자산운용",
    "KIWOOM": "키움투자자산운용",
    "1Q": "하나자산운용",
    "WON": "우리자산운용",
    "HK": "흥국자산운용",
    "BNK": "BNK자산운용",
}


def detect_issuer(name: str) -> str:
    prefix = name.split()[0].upper()
    return BRAND_ISSUER.get(prefix, prefix)


def detect_rating(name: str, bond_type: str) -> str:
    if bond_type == "국고채":
        return "국고채(무위험)"
    for r in ("AAA이상", "AA+이상", "AA-이상", "A+이상", "AA0이상"):
        if r.replace("이상", "") in name:
            return r
    return "등급 미표기"


def fetch_naver_maturity_etfs() -> Optional[List[Dict[str, Any]]]:
    try:
        resp = requests.get(NAVER_ETF_API, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        items = resp.json().get("result", {}).get("etfItemList", [])
    except Exception as exc:
        print(f"[WARN] Naver ETF API fetch failed: {exc}")
        return None

    matched = []
    for it in items:
        name = str(it.get("itemname", "")).strip()
        if "자동연장" in name or "미국" in name or "달러" in name:
            continue
        m = MATURITY_RE.search(name)
        if not m:
            continue
        yy, mm, btype = int(m.group(1)), int(m.group(2)), m.group(3)
        if not (1 <= mm <= 12):
            continue
        year = 2000 + yy
        matched.append({
            "code": str(it.get("itemcode", "")).strip(),
            "name": name,
            "issuer": detect_issuer(name),
            "maturityYear": year,
            "maturityLabel": f"{year}.{mm:02d} 예정",
            "maturityDate": f"{year}-{mm:02d}-15",
            "bondType": "회사채" if btype == "채권" else btype,
            "rating": detect_rating(name, btype),
            "price": it.get("nowVal"),
            "ret3m": it.get("threeMonthEarnRate"),
            "aum": it.get("marketSum"),  # 억원 단위
        })
    return matched


def try_update_official_ytm(bond: Dict[str, Any], today_str: str) -> Dict[str, Any]:
    url = bond.get("officialUrl")
    if not url:
        return bond
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        text = BeautifulSoup(resp.text, "lxml").get_text(" ", strip=True)
    except Exception:
        return bond

    m_ytm = re.search(r"YTM(?:\(연환산\))?\s*[:：]?\s*([0-9]+\.[0-9]+)\s*%?", text)
    m_dur = re.search(r"듀레이션\s*[:：]?\s*([0-9]+\.[0-9]+)\s*(?:\(년\)|년)?", text)
    if m_ytm:
        val = float(m_ytm.group(1))
        if 1.0 <= val <= 15.0:
            bond["ytm"] = val
            bond["ytmNote"] = f"{today_str[2:]} 공식"
    if m_dur:
        val = float(m_dur.group(1))
        if 0.01 <= val <= 30.0:
            bond["duration"] = val
            bond["durNote"] = f"{today_str[2:]} 공식"
    return bond


def main() -> None:
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    existing_by_code = {b["code"]: b for b in data.get("bonds", [])}
    kst = dt.timezone(dt.timedelta(hours=9))
    today_str = dt.datetime.now(kst).strftime("%Y.%m.%d")

    live_list = fetch_naver_maturity_etfs()
    if live_list is None or len(live_list) == 0:
        print("[WARN] Live ETF list unavailable; keeping existing snapshot safely.")
        return

    updated_bonds: List[Dict[str, Any]] = []
    for live in live_list:
        code = live["code"]
        if code in existing_by_code:
            b = dict(existing_by_code[code])
            b["isNew"] = False
            if live.get("price"):
                b["price"] = live["price"]
            if live.get("aum"):
                b["aum"] = float(live["aum"])
            if live.get("ret3m") is not None:
                b["ret3m"] = live["ret3m"]
        else:
            b = {
                **live,
                "ret1m": None,
                "ret1y": None,
                "fee": None,
                "ter": None,
                "ytm": None,
                "ytmNote": "신규상장 자동감지",
                "duration": None,
                "durNote": "미확인",
                "officialUrl": None,
                "funUrl": f"https://www.funetf.co.kr/search?schVal={code}",
                "isNew": True,
            }
            print(f"[NEW] Auto-discovered ETF: {b['name']} ({code})")

        b = try_update_official_ytm(b, today_str)
        updated_bonds.append(b)

    removed = set(existing_by_code.keys()) - {b["code"] for b in updated_bonds}
    for rcode in removed:
        print(f"[DELISTED] Removed expired/delisted ETF: {existing_by_code[rcode]['name']} ({rcode})")

    updated_bonds.sort(key=lambda x: (x["maturityDate"], x["code"]))
    data["updatedAt"] = today_str
    data["bonds"] = updated_bonds

    tmp = SNAPSHOT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SNAPSHOT_PATH)
    print(f"[DONE] Synced {len(updated_bonds)} active maturity-matching bond ETFs for {today_str}")


if __name__ == "__main__":
    main()
