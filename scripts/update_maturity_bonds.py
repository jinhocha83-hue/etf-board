"""
국내 상장 만기매칭형 채권 ETF 일일 자동 수집 및 신규상장·상폐 자동 동기화 스크립트
1. 네이버 금융 전체 ETF 공개 API에서 'YY-MM + 채권 유형' 패턴의 고정 만기매칭형 ETF 전종목 조회
2. 신규 상장 종목 자동 분류(만기연도·채권유형·신용등급·운용사) 및 보드 자동 추가 (isNew=True)
3. 상장폐지·만기 도래로 거래소 목록에서 사라진 종목 자동 제외
4. 운용사 공식 API/페이지에서 YTM·듀레이션 개별 파싱 (실패 시 기존 검증 수치 보존)
5. 기준일은 출처가 고시한 날짜를 그대로 사용하고, 값이 바뀌지 않으면 표기만 갱신하지 않는다
"""
import calendar
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = ROOT / "data" / "maturity_bonds.json"
BONDS_HTML_PATH = ROOT / "bonds.html"
NAVER_ETF_API = "https://finance.naver.com/api/sise/etfItemList.nhn"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
TIMEOUT = 25

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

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


def log(msg: str) -> None:
    print(msg, flush=True)


def to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def dotted(ymd: Optional[str]) -> Optional[str]:
    if not ymd:
        return None
    m = re.fullmatch(r"(\d{4})[-.]?(\d{2})[-.]?(\d{2})", str(ymd).strip())
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}" if m else None


def month_end(year: int, month: int) -> str:
    last = calendar.monthrange(year, month)[1]
    return f"{year}-{month:02d}-{last:02d}"


def get_json(url: str, referer: Optional[str] = None) -> Optional[Any]:
    headers = {"Accept": "application/json, text/plain, */*"}
    if referer:
        headers["Referer"] = referer
    try:
        resp = SESSION.get(url, headers=headers, timeout=TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        log(f"[WARN] JSON fetch failed for {url}: {exc}")
        return None


def get_text(url: str) -> Optional[str]:
    try:
        resp = SESSION.get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return BeautifulSoup(resp.text, "lxml").get_text(" ", strip=True)
    except Exception as exc:
        log(f"[WARN] Fetch failed for {url}: {exc}")
        return None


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


def fetch_naver_all_etfs() -> Optional[List[Dict[str, Any]]]:
    payload = get_json(NAVER_ETF_API, referer="https://finance.naver.com/sise/etf.naver")
    if not payload:
        return None
    return payload.get("result", {}).get("etfItemList", []) or []


def fetch_naver_maturity_etfs() -> Optional[List[Dict[str, Any]]]:
    items = fetch_naver_all_etfs()
    if items is None:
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
        ret3m = to_float(it.get("threeMonthEarnRate"))
        aum = to_float(it.get("marketSum"))
        matched.append({
            "code": str(it.get("itemcode", "")).strip(),
            "name": name,
            "issuer": detect_issuer(name),
            "maturityYear": year,
            "maturityLabel": f"{year}.{mm:02d} 예정",
            "maturityDate": month_end(year, mm),
            "bondType": "회사채" if btype == "채권" else btype,
            "rating": detect_rating(name, btype),
            "price": it.get("nowVal"),
            "ret3m": round(ret3m, 2) if ret3m is not None else None,
            "aum": float(round(aum, 1)) if aum is not None else None,  # 억원 단위
        })
    return matched


def fetch_samsung_ytm() -> Dict[str, Dict[str, Any]]:
    """삼성자산운용 KODEX 공식 YTM/듀레이션 API (전 종목, 기준일 포함)."""
    data = get_json(
        "https://m.samsungfund.com/api/v1/kodex/ytm.do?pageRows=200",
        referer="https://m.samsungfund.com/etf/product/ytm.do",
    )
    out: Dict[str, Dict[str, Any]] = {}
    if not data:
        return out
    for item in data.get("ytmList", []) or []:
        code = str(item.get("stkTicker", "")).strip()
        ytm = to_float(item.get("ytm"))
        dur = to_float(item.get("dur"))
        if code and (ytm is not None or dur is not None):
            out[code] = {"ytm": ytm, "duration": dur, "date": dotted(item.get("gijunYMD"))}
    return out


def fetch_ace_ytm(fund_id: str) -> Optional[Dict[str, Any]]:
    data = get_json(
        f"https://papi.aceetf.co.kr/api/funds/{fund_id}/ytmcalc",
        referer="https://www.aceetf.co.kr/",
    )
    if not data:
        return None
    ytm = to_float(data.get("ytm"))
    dur = to_float(data.get("duration"))
    if ytm is None and dur is None:
        return None
    return {"ytm": ytm, "duration": dur, "date": dotted(data.get("std_DT"))}


def fetch_official_page(url: str) -> Optional[Dict[str, Any]]:
    text = get_text(url)
    if not text:
        return None
    out: Dict[str, Any] = {}
    m = re.search(r"YTM\s*(?:\(연환산\))?\s*[:：]?\s*([0-9]{1,2}\.[0-9]{1,3})\s*%?", text)
    if m:
        out["ytm"] = to_float(m.group(1))
    m = re.search(r"듀레이션\s*(?:\(년\))?\s*[:：]?\s*([0-9]{1,2}\.[0-9]{1,3})\s*%?", text)
    if m:
        out["duration"] = to_float(m.group(1))
    m = re.search(r"기준일\s*[:：]?\s*(\d{4}[-.]\d{2}[-.]\d{2})", text)
    if m:
        out["date"] = dotted(m.group(1))
    return out or None


def resolve_official(bond: Dict[str, Any], samsung: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    issuer = bond.get("issuer") or ""
    code = bond.get("code")
    if "삼성" in issuer and code in samsung:
        return samsung[code]
    url = bond.get("officialUrl")
    if not url:
        return None
    if "한국투자" in issuer:
        m = re.search(r"/fund/([A-Z0-9]+)", url)
        if m:
            return fetch_ace_ytm(m.group(1))
        return None
    if "미래에셋" in issuer:
        # 미래에셋 공식 도메인은 서버·러너 환경에 따라 403을 반환할 수 있어
        # 실패하면 기존 검증 값을 그대로 보존한다.
        return fetch_official_page(url)
    return fetch_official_page(url)


def main() -> None:
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    existing_by_code = {b["code"]: b for b in data.get("bonds", [])}
    kst = dt.timezone(dt.timedelta(hours=9))
    today_str = dt.datetime.now(kst).strftime("%Y.%m.%d")

    live_list = fetch_naver_maturity_etfs()
    if not live_list:
        log("[WARN] Live ETF list unavailable; keeping existing snapshot safely.")
        return

    samsung = fetch_samsung_ytm()
    log(f"[INFO] Samsung official YTM rows: {len(samsung)}")

    updated_bonds: List[Dict[str, Any]] = []
    for live in live_list:
        code = live["code"]
        if code in existing_by_code:
            b = dict(existing_by_code[code])
            b["isNew"] = False
            if live.get("price"):
                b["price"] = live["price"]
            if live.get("aum") is not None:
                b["aum"] = live["aum"]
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
            log(f"[NEW] Auto-discovered ETF: {b['name']} ({code})")

        official = resolve_official(b, samsung)
        if official:
            ytm = official.get("ytm")
            dur = official.get("duration")
            src_date = official.get("date")
            # 기준일 표기: 출처 고시일(없으면 기존 표기 유지). 오늘 날짜로 임의 대체하지 않는다.
            note_date = src_date[2:] if src_date else None
            if ytm is not None and 1.0 <= ytm <= 15.0:
                ytm = round(ytm, 2)
                if b.get("ytm") != ytm:
                    b["ytm"] = ytm
                if note_date:
                    b["ytmNote"] = f"{note_date} 공식"
                elif not b.get("ytmNote"):
                    b["ytmNote"] = "공식"
            if dur is not None and 0.001 <= dur <= 30.0:
                dur = round(dur, 2)
                if b.get("duration") != dur:
                    b["duration"] = dur
                if note_date:
                    b["durNote"] = f"{note_date} 공식"
                elif not b.get("durNote"):
                    b["durNote"] = "공식"

        updated_bonds.append(b)

    removed = set(existing_by_code.keys()) - {b["code"] for b in updated_bonds}
    for rcode in removed:
        log(f"[DELISTED] Removed expired/delisted ETF: {existing_by_code[rcode]['name']} ({rcode})")

    updated_bonds.sort(key=lambda x: (x["maturityDate"], x["code"]))
    data["updatedAt"] = today_str
    data["bonds"] = updated_bonds

    tmp = SNAPSHOT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(SNAPSHOT_PATH)
    log(f"[DONE] Synced {len(updated_bonds)} active maturity-matching bond ETFs for {today_str}")

    sync_embedded_initial(updated_bonds)


INITIAL_BLOCK_RE = re.compile(
    r"/\* BEGIN_GENERATED_INITIAL \*/\n(.*?)\n\s*/\* END_GENERATED_INITIAL \*/", re.S
)


def sync_embedded_initial(bonds: List[Dict[str, Any]]) -> None:
    if not BONDS_HTML_PATH.exists():
        return
    html = BONDS_HTML_PATH.read_text(encoding="utf-8")
    block = (
        "/* BEGIN_GENERATED_INITIAL */\n"
        "    const INITIAL_BONDS = "
        + json.dumps(bonds, ensure_ascii=False, indent=2)
        + ";\n    /* END_GENERATED_INITIAL */"
    )
    new_html, count = INITIAL_BLOCK_RE.subn(lambda _m: block, html)
    if count == 0:
        log("[WARN] bonds.html generated-initial markers not found; skipped sync")
        return
    if new_html != html:
        BONDS_HTML_PATH.write_text(new_html, encoding="utf-8")
        log("[OK] bonds.html 내장 스냅샷(INITIAL_BONDS) 동기화")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"[ERROR] {exc}")
        sys.exit(1)
