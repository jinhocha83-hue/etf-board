"""두 수집 스크립트(update_etf_data.py, update_maturity_bonds.py)가
공유하는 유틸리티·공식 출처 조회·생성 블록 동기화.

예전에는 이 함수들이 양쪽 스크립트에 복사돼 있어 한쪽만 고치면
다른 쪽이 낡은 예제로 남았다. 새 공통 로직은 여기에만 추가한다.
스크립트는 `python scripts/update_etf_data.py`로 실행되므로
`from common import ...`가 그대로 동작한다.
"""
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
OVERRIDES_PATH = ROOT / "data" / "official_overrides.json"

# 두 스크립트의 헤더가 조금 달랐다(Accept·Accept-Language 범위).
# 더 넓은 쪽(update_etf_data.py)을 채택했다. 좁은 쪽이던
# update_maturity_bonds.py의 요청 헤더만 이만큼 넓어진다.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Upgrade-Insecure-Requests": "1",
}
TIMEOUT = 25

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


def log(msg: str) -> None:
    print(msg, flush=True)


def dotted(ymd: Optional[str]) -> Optional[str]:
    """'20261127' / '2026-11-27' / '2026.11.27' -> '2026.11.27'"""
    if not ymd:
        return None
    s = str(ymd).strip()
    m = re.fullmatch(r"(\d{4})[-.]?(\d{2})[-.]?(\d{2})", s)
    if not m:
        return None
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"


def to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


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


def fetch_samsung_ytm() -> Dict[str, Dict[str, Any]]:
    """삼성자산운용 KODEX 공식 YTM/듀레이션 목록 API (전 종목, 기준일 포함).

    woRsgDt(존속기한)가 있으면 maturity로 함께 돌려준다(만기매칭 채권의
    만기일 동기화용). fid는 공식 상품 페이지 URL을 만드는 데 쓴다.
    """
    url = "https://m.samsungfund.com/api/v1/kodex/ytm.do?pageRows=200"
    payload = get_json(url, referer="https://m.samsungfund.com/etf/product/ytm.do")
    if not payload:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for item in payload.get("ytmList", []) or []:
        code = str(item.get("stkTicker", "")).strip()
        ytm = to_float(item.get("ytm"))
        dur = to_float(item.get("dur"))
        if not code or (ytm is None and dur is None):
            continue
        fid = str(item.get("fid") or "").strip()
        out[code] = {
            "ytm": ytm,
            "duration": dur,
            "date": dotted(item.get("gijunYMD")),
            "maturity": dotted(item.get("woRsgDt")),
            "url": (
                f"https://www.samsungfund.com/etf/product/view.do?id={fid}"
                if fid and fid != "-" else None
            ),
        }
    return out


def parse_kr_amount(text: Any) -> Optional[float]:
    """'11조 9,886억' / '2,496억' → 119886.0 / 2496.0 (억원)."""
    if not text:
        return None
    m = re.search(r"(?:([0-9,]+)\s*조)?\s*([0-9,]+(?:\.\d+)?)\s*억", str(text))
    if not m:
        return None
    jo = float(m.group(1).replace(",", "")) if m.group(1) else 0.0
    eok = float(m.group(2).replace(",", ""))
    return jo * 10000 + eok


NAVER_INTEGRATION_URL = "https://m.stock.naver.com/api/stock/{code}/integration"
NAVER_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 Mobile/15E148"
)


def fetch_naver_official_nav(codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """네이버 종목 종합 API의 공식 기준가(NAV)·순자산(억원).
    네이버 ETF 목록의 nav는 실시간 추정치에 가까워 공식 기준가와 다르고,
    목록의 marketSum은 시가총액이라 공식 순자산(totalNav)과 다르다
    (예 0119H0: 시가총액 5,202억 vs 순자산 5,200억). 공식 값을 여기서 읽는다.
    실패한 종목은 비워 두어 기존 값을 보존한다."""
    out: Dict[str, Dict[str, Any]] = {}
    headers = {"User-Agent": NAVER_MOBILE_UA, "Accept": "application/json"}
    for code in codes:
        try:
            resp = SESSION.get(
                NAVER_INTEGRATION_URL.format(code=code), headers=headers, timeout=TIMEOUT
            )
            resp.raise_for_status()
            payload = resp.json() or {}
        except Exception as exc:
            log(f"[WARN] Naver official NAV fetch failed for {code}: {exc}")
            continue
        ind = payload.get("etfKeyIndicator") or {}
        nav = to_float(ind.get("nav"))
        aum = parse_kr_amount(ind.get("totalNav"))
        if nav or aum:
            out[code] = {"nav": nav, "aum": aum}
    log(f"[INFO] Naver official NAV: {len(out)}건")
    return out


def load_overrides(kind: str) -> Dict[str, Dict[str, Any]]:
    """브라우저로 직접 확인한 공식 값(러너에서 차단되는 종목 보완용)."""
    try:
        if not OVERRIDES_PATH.exists():
            return {}
        data = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        out = data.get(kind) or {}
        return out if isinstance(out, dict) else {}
    except Exception as exc:
        log(f"[WARN] overrides load failed: {exc}")
        return {}


# ------------------------------------------------- TO+ (투자플러스) 링크

TO_PLUS_BASE = "https://to-plus.co.kr"
TO_PLUS_CATALOG_URL = TO_PLUS_BASE + "/api/v1/search/etf?page={page}&size={size}"
TO_PLUS_PRODUCT_URL = TO_PLUS_BASE + "/discover/etf/product/{code}"
TO_PLUS_PAGE_SIZE = 100
# TO+는 자체 상품코드(예: K55105EC8033)를 쓰므로 단축코드가 아니라 종목명으로 매칭한다.
# kr-etf-board(scripts/fetch_holdings.py)와 같은 정규화 규칙을 쓴다.

def normalize_etf_name(name: Any) -> str:
    """종목명 정규화: 공백·'증권상장지수투자신탁' 제거, NFKC, 대문자."""
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = text.replace("증권상장지수투자신탁", "")
    text = re.sub(r"\s+", "", text)
    return text.upper()


def fetch_toplus_catalog() -> Dict[str, str]:
    """TO+ 전체 ETF 카탈로그를 받아 정규화 종목명 → TO+ 상품코드로 돌려준다.

    실패해도 예외를 던지지 않고 빈 dict를 돌려준다(기존 toPlusUrl 보존).
    이름이 겹치는 항목은 오매칭을 피하려고 담지 않는다.
    """
    seen: Dict[str, Optional[str]] = {}
    page = 1
    try:
        while True:
            payload = get_json(
                TO_PLUS_CATALOG_URL.format(page=page, size=TO_PLUS_PAGE_SIZE),
                referer=TO_PLUS_BASE + "/discover/etf",
            )
            if not payload:
                break
            rows = payload.get("data") or []
            meta = payload.get("meta") or {}
            for row in rows:
                key = normalize_etf_name(row.get("name"))
                code = str(row.get("code") or "").strip()
                if not key or not code:
                    continue
                if key in seen and seen[key] != code:
                    seen[key] = None  # 동명 상품은 매칭하지 않는다
                elif key not in seen:
                    seen[key] = code
            if not meta.get("hasNext") or not rows:
                break
            page += 1
            time.sleep(0.1)
    except Exception as exc:  # noqa: BLE001 - TO+ 조회 실패는 자동갱신을 막지 않는다
        log(f"[WARN] TO+ catalog fetch failed: {exc}")
    return {key: code for key, code in seen.items() if code}


def toplus_url_for(name: Any, catalog: Optional[Dict[str, str]]) -> Optional[str]:
    code = (catalog or {}).get(normalize_etf_name(name))
    return TO_PLUS_PRODUCT_URL.format(code=code) if code else None


def sync_to_plus_url(row: Dict[str, Any], catalog: Optional[Dict[str, str]]) -> bool:
    """카탈로그에 일치하는 TO+ 상품이 있으면 toPlusUrl을 채우고, 없으면 기존 값을 보존한다.

    키 자체가 없을 때만 null로 만든다(TO+ 미등록 신규상장 종목).
    """
    url = toplus_url_for(row.get("name"), catalog)
    if url:
        row["toPlusUrl"] = url
        return True
    if "toPlusUrl" not in row:
        row["toPlusUrl"] = None
    return False


# ------------------------------------------------- embedded snapshot sync

INITIAL_BLOCK_RE = re.compile(
    r"/\* BEGIN_GENERATED_INITIAL \*/\n(.*?)\n\s*/\* END_GENERATED_INITIAL \*/", re.S
)


def sync_embedded_initial(
    html_path: Path,
    assignments: List[Tuple[str, Any]],
    label: str,
) -> None:
    """HTML 내장 스냅샷(INITIAL_*)을 JSON 데이터와 일치시킨다.

    assignments는 (변수명, 값) 목록이며, 생성 블록 안의 할당 순서와
    서식(indent=2 JSON)은 기존 스크립트와 동일하게 유지한다.
    """
    if not html_path.exists():
        return
    html = html_path.read_text(encoding="utf-8")
    parts = ["/* BEGIN_GENERATED_INITIAL */\n"]
    for i, (name, value) in enumerate(assignments):
        if i:
            parts.append("\n")
        parts.append(
            f"    const {name} = "
            + json.dumps(value, ensure_ascii=False, indent=2)
            + ";\n"
        )
    parts.append("    /* END_GENERATED_INITIAL */")
    block = "".join(parts)
    new_html, count = INITIAL_BLOCK_RE.subn(lambda _m: block, html)
    if count == 0:
        log(f"[WARN] {html_path.name} generated-initial markers not found; skipped sync")
        return
    if new_html != html:
        html_path.write_text(new_html, encoding="utf-8")
        log(f"[OK] {html_path.name} 내장 스냅샷({label}) 동기화")
