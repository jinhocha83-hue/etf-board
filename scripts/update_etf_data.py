"""
국내 머니마켓 · CD금리 ETF 일일 자동 수집 스크립트
- 운용사별 공식 페이지/공식 API에서 YTM·듀레이션을 수집 (실패 시 기존 검증 값 보존)
- 시세·기준가(NAV)·순자산·3개월 수익률은 네이버 금융 ETF 목록에서 일괄 갱신
- KOFR은 한국예탁결제원 공식 서비스(callServletService)에서 직접 수집
- 기준일(asOf)은 '오늘 날짜'가 아니라 각 출처가 고시한 기준일을 그대로 사용
  · 공식 YTM이 원래 없는 합성 ETF는 시세·순자산이 갱신되면 정상 파싱된 시장 기준일(보통 전영업일)로 보완
  · 공식 출처 조회가 실패한 종목은 기존 검증 값과 기준일을 그대로 보존
- GitHub Actions에서 매일 평일 08:10(KST) 자동 실행
"""
import datetime as dt
import json
import re
import socket
import ssl
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = ROOT / "data" / "etf_snapshot.json"
INDEX_HTML_PATH = ROOT / "index.html"

from common import (  # noqa: E402  (스크립트 직접 실행 기준 import)
    HEADERS,
    SESSION,
    TIMEOUT,
    dotted,
    fetch_samsung_ytm,
    fetch_toplus_catalog,
    get_json,
    get_text,
    load_overrides,
    log,
    sync_to_plus_url,
    to_float,
)
from common import sync_embedded_initial as _sync_embedded_initial  # noqa: E402


def ymd_of_date() -> str:
    kst = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(kst).strftime("%Y.%m.%d")


# ------------------------------------------------------- certificate repair
# 일부 운용사(키움) 서버는 중간 인증서(Intermediate CA)를 전송하지 않아
# 파이썬 SSL 검증이 실패한다. 브라우저는 AIA 확장으로 중간 인증서를 자동
# 보완하므로, 같은 방식으로 AIA에서 중간 인증서를 받아 certifi 번들에
# 덧붙인 뒤 검증을 그대로 수행한다(검증 생략이 아니다).

_VERIFY_BUNDLES: Dict[str, Optional[str]] = {}


def _aia_ca_issuers_url(der: bytes) -> Optional[str]:
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID

    cert = x509.load_der_x509_certificate(der)
    try:
        aia = cert.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
    except x509.ExtensionNotFound:
        return None
    for desc in aia:
        if desc.access_method == AuthorityInformationAccessOID.CA_ISSUERS:
            location = desc.access_location
            return getattr(location, "value", None)
    return None


def verify_bundle_for(host: str) -> Optional[str]:
    """host의 누락된 중간 인증서를 포함한 CA 번들 경로를 돌려준다."""
    if host in _VERIFY_BUNDLES:
        return _VERIFY_BUNDLES[host]
    path: Optional[str] = None
    try:
        import certifi
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        ctx = ssl._create_unverified_context()
        with socket.create_connection((host, 443), timeout=15) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                der = tls.getpeercert(binary_form=True)

        aia_url = _aia_ca_issuers_url(der)
        if aia_url:
            resp = requests.get(aia_url, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.content
            if b"BEGIN CERTIFICATE" not in data:
                data = x509.load_der_x509_certificate(data).public_bytes(
                    serialization.Encoding.PEM
                )
            bundle = Path(tempfile.gettempdir()) / f"ca_bundle_{host}.pem"
            bundle.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + data)
            path = str(bundle)
            log(f"[INFO] Built CA bundle for {host} with AIA intermediate: {aia_url}")
    except Exception as exc:
        log(f"[WARN] Could not build CA bundle for {host}: {exc}")
    _VERIFY_BUNDLES[host] = path
    return path


def get_text_with_repair(url: str) -> Optional[str]:
    """SSL 검증 실패 시 AIA 중간 인증서를 보완해 재시도한다(검증은 유지)."""
    try:
        resp = SESSION.get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return BeautifulSoup(resp.text, "lxml").get_text(" ", strip=True)
    except requests.exceptions.SSLError as exc:
        host = url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        bundle = verify_bundle_for(host)
        if not bundle:
            log(f"[WARN] Fetch failed for {url}: {exc}")
            return None
        try:
            resp = SESSION.get(url, timeout=TIMEOUT, verify=bundle)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            log(f"[INFO] SSL chain repaired via AIA intermediate for {host}")
            return BeautifulSoup(resp.text, "lxml").get_text(" ", strip=True)
        except Exception as exc2:
            log(f"[WARN] Fetch failed for {url} (after chain repair): {exc2}")
            return None
    except Exception as exc:
        log(f"[WARN] Fetch failed for {url}: {exc}")
        return None


# ------------------------------------------------------------------ sources


def fetch_naver_market() -> Dict[str, Dict[str, Any]]:
    """네이버 금융 ETF 목록: 현재가·기준가(NAV)·순자산(억원)·3개월 수익률."""
    url = "https://finance.naver.com/api/sise/etfItemList.nhn"
    payload = get_json(url, referer="https://finance.naver.com/sise/etf.naver")
    if not payload:
        return {}
    items = payload.get("result", {}).get("etfItemList", [])
    out: Dict[str, Dict[str, Any]] = {}
    for item in items:
        code = str(item.get("itemcode", "")).strip()
        if not code:
            continue
        out[code] = {
            "price": to_float(item.get("nowVal")),
            "nav": to_float(item.get("nav")),
            "ret3m": to_float(item.get("threeMonthEarnRate")),
            "aum": to_float(item.get("marketSum")),
            "name": str(item.get("itemname", "")).strip(),
        }
    return out


NAVER_INTEGRATION_URL = "https://m.stock.naver.com/api/stock/{code}/integration"
NAVER_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 Mobile/15E148"
)
FUNETF_SEARCH_URL = "https://www.funetf.co.kr/api/public/main/search/all?schVal={code}"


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


def fetch_naver_official_nav(codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """네이버 종목 종합 API의 공식 기준가(NAV)·순자산(억원).
    네이버 ETF 목록의 nav는 실시간 추정치에 가까워 공식 기준가와 다르므로
    (예 476450: 목록 53,393 vs 기준가 53,371.20) 공식 기준가를 여기서 읽는다.
    실패한 종목은 비워 둔쪽 기존 값을 보존한다."""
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


def fetch_funetf_returns(codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """FunETF 통합검색 API의 기간수익률(1개월·3개월·6개월·1년, NAV 기준).
    FunETF는 해외·데이터센터 IP를 Cloudflare로 막으므로(러너 403) 보통은
    비어 돌아오고, 그때는 기존 FunETF 스냅샷값을 그대로 보존한다."""
    out: Dict[str, Dict[str, Any]] = {}
    for i, code in enumerate(codes):
        data = get_json(FUNETF_SEARCH_URL.format(code=code), referer="https://www.funetf.co.kr/")
        if not data:
            if i == 0:
                log("[WARN] FunETF 조회 불가(러너 403 등) → 기간수익률 4종 기존값 보존")
                return {}
            continue
        content = (data.get("etfList") or {}).get("content") or []
        hit = next((x for x in content if str(x.get("sotCd")) == code), None)
        if not hit:
            continue
        row: Dict[str, Any] = {}
        for key, field in (
            ("ret1m", "suikRt1"), ("ret3m", "suikRt3"),
            ("ret6m", "suikRt6"), ("ret1y", "suikRt12"),
        ):
            value = to_float(hit.get(field))
            if value is not None:
                row[key] = round(value, 2)
        if row:
            out[code] = row
    log(f"[INFO] FunETF returns: {len(out)}건")
    return out


def parse_hana(text: str) -> Dict[str, Any]:
    """하나자산운용 1Q ETF 공식 페이지."""
    out: Dict[str, Any] = {}
    m = re.search(r"YTM\s*([0-9]{1,2}\.[0-9]{1,2})\s*%", text)
    if m:
        out["ytm"] = to_float(m.group(1))
    m = re.search(r"듀레이션\(연\)\s*([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["duration"] = to_float(m.group(1))
    m = re.search(r"기준일\s*[:：]\s*(\d{4}\.\d{2}\.\d{2})", text)
    if m:
        out["date"] = m.group(1)
    m = re.search(
        r"기준가\s*\(전일대비\)[^\d+\-]{0,10}[+\-]?[\d,.]+\s*\([^)]*\)\s*([\d,]+(?:\.\d+)?)\s*원",
        text,
    )
    if m:
        out["nav"] = to_float(m.group(1))
    return out


def parse_kiwoom(text: str) -> Dict[str, Any]:
    """키움투자자산운용 KIWOOM ETF 공식 페이지."""
    out: Dict[str, Any] = {}
    m = re.search(r"YTM\(%\)\s*([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["ytm"] = to_float(m.group(1))
    else:
        # CD합성형은 YTM 대신 참고금리(CD 91일)를 고시한다.
        m = re.search(r"CD금리\(91일\)\s*([0-9]{1,2}(?:\.[0-9]{1,3})?)\s*%", text)
        if m:
            out["ytm"] = to_float(m.group(1))
    m = re.search(r"Duration\(년\)\s*([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["duration"] = to_float(m.group(1))
    m = re.search(r"Duration\s*&\s*YTM\s*\((\d{4}\.\d{2}\.\d{2})\s*기준\)", text)
    if m:
        out["date"] = m.group(1)
    else:
        m = re.search(r"(\d{4}\.\d{2}\.\d{2})\s*기준", text)
        if m:
            out["date"] = m.group(1)
    m = re.search(r"기준가\s*([\d,]+\.\d+)\s*원", text)
    if m:
        out["nav"] = to_float(m.group(1))
    return out


def parse_tiger(text: str) -> Dict[str, Any]:
    """미래에셋 TIGER ETF 공식 페이지."""
    out: Dict[str, Any] = {}
    m = re.search(r"YTM\(연환산\)\s*[:：]\s*([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["ytm"] = to_float(m.group(1))
    m = re.search(r"듀레이션\s*[:：]\s*([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["duration"] = to_float(m.group(1))
    m = re.search(r"기준일자\s*[:：]\s*(\d{4}[-.]\d{2}[-.]\d{2})", text)
    if m:
        out["date"] = dotted(m.group(1))
    m = re.search(r"기준가격\(NAV\)\s*([\d,]+(?:\.\d+)?)", text)
    if m:
        out["nav"] = to_float(m.group(1))
    return out


TIGER_PRIMARY = "https://investments.miraeasset.com{path}"
TIGER_ALT = "https://www.tigeretf.com{path}"

# 공식 출처 조회 결과 구분
# - OK:            공식 값(또는 출처 고시 기준일)을 확보
# - NO_SOURCE:     합성 ETF 등 원래 공식 YTM·듀레이션이 없는 종목 → 시세 기준일로 보완
# - FETCH_FAILED:  403·타임아웃 등으로 조회 실패 → 기존 검증 값·기준일 보존
OFFICIAL_OK = "ok"
OFFICIAL_NO_SOURCE = "no_source"
OFFICIAL_FETCH_FAILED = "fetch_failed"

def parse_rise(text: str) -> Dict[str, Any]:
    """KB자산운용 RISE 상품 페이지 상단 고시 한 줄.
    '2026. 12. 01 기준 ETF YTM: 4.12, 듀레이션: 0.91'
    한 줄에서만 읽는다(다른 숫자·표와 섞이지 않게)."""
    out: Dict[str, Any] = {}
    m = re.search(
        r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\s*기준\s*ETF\s*YTM\s*:\s*([0-9]{1,2}(?:\.[0-9]{1,3})?)\s*,\s*"
        r"듀레이션\s*:\s*(-?[0-9]{1,2}(?:\.[0-9]{1,3})?)",
        text,
    )
    if m:
        out["ytm"] = to_float(m.group(4))
        out["duration"] = to_float(m.group(5))
        out["date"] = f"{m.group(1)}.{int(m.group(2)):02d}.{int(m.group(3)):02d}"
    return out


def fetch_rise_official(url: str) -> Tuple[Optional[Dict[str, Any]], str]:
    text = get_text_with_repair(url)
    if not text:
        return None, OFFICIAL_FETCH_FAILED
    parsed = parse_rise(text)
    if not parsed:
        # RISE 합성 CD ETF는 YTM·듀레이션을 고시하지 않는다(고시 없음이 확인된 경우).
        return None, OFFICIAL_NO_SOURCE
    return parsed, OFFICIAL_OK


def fetch_ace_official(fund_id: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """한국투자 ACE 공식 YTM/듀레이션 API (조회 실패와 미공시를 구분)."""
    base = "https://papi.aceetf.co.kr/api/funds/"
    data = get_json(base + fund_id + "/ytmcalc", referer="https://www.aceetf.co.kr/")
    if data is None:
        return None, OFFICIAL_FETCH_FAILED
    ytm = to_float(data.get("ytm"))
    dur = to_float(data.get("duration"))
    if ytm is None and dur is None:
        return None, OFFICIAL_NO_SOURCE
    return {"ytm": ytm, "duration": dur, "date": dotted(data.get("std_DT"))}, OFFICIAL_OK


def resolve_official(
    etf: Dict[str, Any],
    samsung: Dict[str, Dict[str, Any]],
    naver: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], str]:
    """종목별 공식 YTM·듀레이션 출처를 찾아 (값, 조회상태)로 반환한다."""
    code = etf["code"]
    issuer = etf.get("issuer") or ""
    url = etf.get("officialUrl")

    # 삼성 KODEX: 공식 API 한 번으로 전 종목 커버
    if "삼성" in issuer:
        data = samsung.get(code)
        if data:
            return data, OFFICIAL_OK
        if not samsung:
            # API 자체가 응답하지 않음 → 기존 값 보존 대상
            return None, OFFICIAL_FETCH_FAILED
        # API는 정상인데 목록에 없는 종목 = 공식 YTM을 고시하지 않는 합성 ETF
        return None, OFFICIAL_NO_SOURCE

    # 한국투자 ACE: 공식 API
    if "한국투자" in issuer:
        m = re.search(r"/fund/([A-Z0-9]+)", url or "")
        if m:
            return fetch_ace_official(m.group(1))
        return None, OFFICIAL_NO_SOURCE

    # KB자산운용 RISE: 공식 상품 페이지 고시 한 줄
    if "KB자산운용" in issuer:
        return fetch_rise_official(url)

    if not url:
        # 공식 출처 자체가 없는 종목(합성 ETF 등)
        return None, OFFICIAL_NO_SOURCE

    # 1Q(하나)
    if "하나자산운용" in issuer:
        text = get_text_with_repair(url)
        if not text:
            return None, OFFICIAL_FETCH_FAILED
        parsed = parse_hana(text)
        return parsed, OFFICIAL_OK if parsed else OFFICIAL_FETCH_FAILED

    # 키움
    if "키움" in issuer:
        text = get_text_with_repair(url)
        if not text:
            return None, OFFICIAL_FETCH_FAILED
        parsed = parse_kiwoom(text)
        return parsed, OFFICIAL_OK if parsed else OFFICIAL_FETCH_FAILED

    # 미래에셋 TIGER: 공식 도메인 → 대체 도메인 순으로 시도
    if "미래에셋" in issuer:
        path = re.sub(r"^https?://[^/]+", "", url)
        alt_path = re.sub(r"^/tigeretf", "", path)
        for template, candidate in ((TIGER_PRIMARY, path), (TIGER_ALT, alt_path)):
            text = get_text_with_repair(template.format(path=candidate))
            if text:
                parsed = parse_tiger(text)
                if parsed.get("ytm") is not None or parsed.get("duration") is not None:
                    return parsed, OFFICIAL_OK
        return None, OFFICIAL_FETCH_FAILED

    # 그 외 운용사: 공식 페이지 텍스트에서 일반 패턴으로 시도
    text = get_text_with_repair(url)
    if not text:
        return None, OFFICIAL_FETCH_FAILED
    out: Dict[str, Any] = {}
    m = re.search(r"YTM\s*(?:\(연환산\))?\s*[:：]?\s*([0-9]{1,2}\.[0-9]{1,3})\s*%", text)
    if m:
        out["ytm"] = to_float(m.group(1))
    m = re.search(r"(?:듀레이션|Duration)[^0-9]{0,12}([0-9]{1,2}\.[0-9]{1,3})", text)
    if m:
        out["duration"] = to_float(m.group(1))
    m = re.search(r"기준일\s*[:：]?\s*(\d{4}[-.]\d{2}[-.]\d{2})", text)
    if m:
        out["date"] = dotted(m.group(1))
    return (out, OFFICIAL_OK) if out else (None, OFFICIAL_FETCH_FAILED)


# ------------------------------------------------------------------- update

DATE_RE = re.compile(r"\d{4}\.\d{2}\.\d{2}")


def market_reference_date(
    official_dates: List[Optional[str]],
    cd91_date: Optional[str],
) -> Optional[str]:
    """이번 실행에서 정상 파싱된 공식 기준일 · CD91 고시일 중 최신 날짜(보통 전영업일)."""
    candidates = [d for d in official_dates if d and DATE_RE.fullmatch(d)]
    if cd91_date and DATE_RE.fullmatch(cd91_date):
        candidates.append(cd91_date)
    return max(candidates) if candidates else None


def apply_override_etf(updated: Dict[str, Any], override: Optional[Dict[str, Any]]) -> bool:
    """공식 직접 조회가 실패했을 때만 쓰는 보완값(직접 조회 성공 시에는 호출되지 않음)."""
    if not override:
        return False
    ytm = to_float(override.get("ytm"))
    dur = to_float(override.get("duration"))
    as_of = override.get("asOf")
    if ytm is not None and 0.5 <= ytm <= 15.0:
        updated["ytm"] = round(ytm, 3)
    if dur is not None and 0.001 <= dur <= 30.0:
        updated["duration"] = round(dur, 3)
        updated["durationNote"] = "공식"
    if as_of:
        updated["asOf"] = as_of
    if override.get("source"):
        updated["officialUrl"] = override["source"]
    return ytm is not None or dur is not None


def update_single_etf(
    etf: Dict[str, Any],
    samsung: Dict[str, Dict[str, Any]],
    naver: Dict[str, Dict[str, Any]],
    resolved: Optional[Tuple[Optional[Dict[str, Any]], str]] = None,
    reference_date: Optional[str] = None,
    override: Optional[Dict[str, Any]] = None,
    official_nav: Optional[Dict[str, Any]] = None,
    fun_returns: Optional[Dict[str, Any]] = None,
    to_plus_catalog: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    updated = dict(etf)
    if resolved is None:
        official, status = resolve_official(etf, samsung, naver)
    else:
        official, status = resolved

    notes: List[str] = []
    used_override = False
    if official:
        ytm = official.get("ytm")
        dur = official.get("duration")
        changed = False

        if ytm is not None and 0.5 <= ytm <= 15.0:
            if etf.get("ytm") is None or abs(float(etf["ytm"]) - ytm) >= 0.0005:
                updated["ytm"] = round(ytm, 3)
                changed = True
        if dur is not None and 0.001 <= dur <= 30.0:
            if etf.get("duration") is None or abs(float(etf["duration"]) - dur) >= 0.0005:
                updated["duration"] = round(dur, 3)
                if etf.get("category") == "mmf":
                    updated["durationNote"] = "공식"
                elif (etf.get("durationNote") or "").startswith(("합성", "미확인")):
                    updated["durationNote"] = "공식"
                changed = True

        source_date = official.get("date")
        if source_date:
            # 출처가 고시한 기준일을 그대로 쓴다(오늘 날짜로 덮어쓰지 않음)
            updated["asOf"] = source_date
        elif reference_date and str(reference_date) >= str(updated.get("asOf") or ""):
            # 값을 오늘 확인했으나 출처가 기준일을 함께 고시하지 않은 경우
            updated["asOf"] = reference_date
        if changed:
            notes.append(
                f"YTM={updated.get('ytm')}, Dur={updated.get('duration')}, 기준일={updated.get('asOf')}"
            )
        else:
            notes.append(f"변동 없음(기준일 {updated.get('asOf')} 유지)")
    else:
        notes.append("공식 출처 미확인 → 기존 값 보존")
        if status == OFFICIAL_FETCH_FAILED and apply_override_etf(updated, override):
            used_override = True
            notes.append(
                f"직접 확인값 적용 → YTM={updated.get('ytm')}, Dur={updated.get('duration')}, 기준일={updated.get('asOf')}"
            )

    market = naver.get(etf["code"])
    if market:
        if market.get("price"):
            updated["price"] = int(round(market["price"]))
        # 기간수익률(ret1m·ret3m·ret6m·ret1y)은 모두 FunETF 기간수익률(NAV·분배금 재투자 기준)
        # 스냅샷값이다. 네이버 목록 API의 threeMonthEarnRate는 산출 기준이 달라 FunETF와
        # 값이 어긋나므로(ret3m만 최대 0.02%p 차이) 자동갱신에서 덮어쓰지 않고 네 값 모두 보존한다.
        # FunETF는 해외·데이터센터 IP를 Cloudflare로 막으므로(러너 403) 브라우저로 조회해 반영한다.
        if market.get("aum"):
            updated["aum"] = int(round(market["aum"]))
        notes.append("시세/순자산 갱신")

    # 공식 기준가(NAV)·순자산: 네이버 공식 기준가가 우선, 없으면 운용사 공식 페이지 값.
    # 목록 API의 nav는 실시간 추정치에 가까워 쓰지 않는다. 실패 시 기존 값을 보존한다.
    if official_nav and official_nav.get("nav"):
        updated["nav"] = round(float(official_nav["nav"]), 2)
    elif official and official.get("nav"):
        updated["nav"] = round(float(official["nav"]), 2)
    if official_nav and official_nav.get("aum"):
        updated["aum"] = int(round(official_nav["aum"]))

    # FunETF 기간수익률(NAV 기준)이 조회된 날에만 1개월·3개월·6개월·1년을 함께 갱신한다.
    if fun_returns:
        for key in ("ret1m", "ret3m", "ret6m", "ret1y"):
            value = fun_returns.get(key)
            if value is not None:
                updated[key] = round(float(value), 2)
        notes.append("FunETF 기간수익률 4종 갱신")

    # TO+ 상품 링크: 카탈로그에 일치하는 상품이 있으면 채우고, 없거나 조회 실패 시 기존 값 보존.
    if to_plus_catalog:
        if sync_to_plus_url(updated, to_plus_catalog) and not etf.get("toPlusUrl"):
            notes.append("TO+ 상품 링크 반영")

    # 공식 YTM이 원래 없는 종목(합성 ETF 등)이라도 네이버 시세·순자산이 갱신되면
    # 기준일이 과거에 멈추지 않도록 정상 파싱된 시장 기준일(보통 전영업일)로 보완한다.
    if official is None and market and status == OFFICIAL_NO_SOURCE:
        prev = updated.get("asOf")
        if reference_date and str(reference_date) >= str(prev or ""):
            updated["asOf"] = reference_date
            notes.append(
                f"공식 YTM 미공시(합성) → 기준일 {prev} → {reference_date}(시세 기준)"
            )
        else:
            notes.append(f"공식 YTM 미공시(합성) · 시장 기준일 없음 → 기준일 {prev} 유지")
    elif official is None and status == OFFICIAL_FETCH_FAILED and not used_override:
        notes.append(f"공식 출처 조회 실패 → 기존 값·기준일({updated.get('asOf')}) 보존")

    log(f"[{'OK' if market or (official and official.get('ytm')) else 'KEEP'}] "
        f"{etf['name']} ({etf['code']}): " + " · ".join(notes))
    return updated


def update_rates(rates: Dict[str, Any]) -> Dict[str, Any]:
    updated = update_kofr(rates)
    updated = update_cd91(updated)
    return updated


def update_cd91(rates: Dict[str, Any]) -> Dict[str, Any]:
    """CD 91일물 금리(금융투자협회 고시, 한국경제 데이터센터 게시본)."""
    updated = dict(rates)
    try:
        text = get_text("https://datacenter.hankyung.com/rates-bonds")
        if not text:
            return updated
        m = re.search(
            r"CD91일물\s+CD91\s+([0-9]+\.[0-9]+)\s+([-+]?[0-9.]+)\s+[-+0-9.%]+\s+[0-9.]+\s+[0-9.]+\s+[0-9.]+\s+(\d{4}\.\d{2}\.\d{2})",
            text,
        )
        if not m:
            log("[WARN] CD91 row not found on source page")
            return updated
        value = to_float(m.group(1))
        if value is None or not (0.1 <= value <= 10.0):
            return updated
        updated["cd91"] = round(value, 2)
        updated["cd91Change"] = round(to_float(m.group(2)) or 0.0, 2)
        updated["cd91Date"] = m.group(3)
        log(f"[OK] CD91 {updated['cd91']}% (기준일 {updated['cd91Date']}, 전일비 {updated['cd91Change']})")
    except Exception as exc:
        log(f"[WARN] CD91 fetch failed: {exc}")
    return updated
KOFR_URL = "https://www.kofr.kr/websquare/engine/proworks/callServletService.jsp"
KOFR_TASK = "ksd.rfr.user.rate.process.RatePTask"
KOFR_PAGE = "https://www.kofr.kr/rate/rate.jsp"


def _xml_attr(xml: str, tag: str) -> Optional[str]:
    m = re.search(rf'<{tag}\s+value="([^"]*)"', xml)
    return m.group(1).strip() if m else None


def update_kofr(rates: Dict[str, Any]) -> Dict[str, Any]:
    updated = dict(rates)
    try:
        SESSION.get(KOFR_PAGE, timeout=TIMEOUT)
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<request action="getLastRateList1" task="{KOFR_TASK}">'
            '<reqParam><LANG value="01"/></reqParam></request>'
        )
        resp = SESSION.post(
            KOFR_URL,
            data=body.encode("utf-8"),
            headers={"Content-Type": "application/xml; charset=UTF-8", "Referer": KOFR_PAGE},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        xml = resp.text
        rate = to_float(_xml_attr(xml, "RFR_PUBN_MR"))
        std_dt = _xml_attr(xml, "PUBN_MR_STD_DT")
        if rate is None or not (0.5 <= rate <= 10.0):
            raise ValueError("KOFR value not found in response")
        updated["kofr"] = round(rate, 3)
        updated["kofrDate"] = dotted(std_dt) or updated.get("kofrDate")
        for key, tag in (
            ("kofrAvg5", "D5_AVG_MR"),
            ("kofrAvg30", "D30_AVG_MR"),
            ("kofrAvg90", "D90_AVG_MR"),
            ("kofrAvg180", "D180_AVG_MR"),
            ("kofrIndex", "RFR_INDEX"),
            ("kofrChange", "RFR_PUBN_MR_CHANGE_VAL"),
        ):
            val = to_float(_xml_attr(xml, tag))
            if val is not None:
                updated[key] = round(val, 5) if key == "kofrIndex" else round(val, 3)
        updated["kofrProvisional"] = _xml_attr(xml, "FIX_RATE_YN") == "0"
        log(f"[OK] KOFR {updated['kofr']}% (기준일 {updated.get('kofrDate')}, "
            f"30일 평균 {updated.get('kofrAvg30')}%)")
        return updated
    except Exception as exc:
        log(f"[WARN] KOFR official fetch failed: {exc}")

    # 대체 경로: 한국은행 ECOS 시장금리(일별)를 그대로 게시하는 레이트티커
    try:
        html = SESSION.get("https://rateticker.kr/item/KR-KOFR", timeout=TIMEOUT).text
        m = re.search(r"KOFR\(한국 무위험 지표금리\)는 연 ([0-9]+\.[0-9]+)%입니다\((\d{4})년 (\d{1,2})월 (\d{1,2})일 기준\)", html)
        if not m:
            m = re.search(r"KOFR는 연 ([0-9]+\.[0-9]+)%입니다\((\d{4})년 (\d{1,2})월 (\d{1,2})일 기준\)", html)
        if m:
            updated["kofr"] = round(float(m.group(1)), 3)
            updated["kofrDate"] = f"{m.group(2)}.{int(m.group(3)):02d}.{int(m.group(4)):02d}"
            log(f"[OK] KOFR {updated['kofr']}% via rateticker (기준일 {updated['kofrDate']})")
            return updated
        log("[WARN] KOFR fallback source produced no value")
    except Exception as exc:
        log(f"[WARN] KOFR fallback fetch failed: {exc}")
    return updated


# ------------------------------------------------- embedded snapshot sync


def sync_embedded_initial(data: Dict[str, Any]) -> None:
    """index.html 내장 스냅샷(INITIAL_RATES/INITIAL_ETFS)을 JSON과 일치시킨다."""
    _sync_embedded_initial(
        INDEX_HTML_PATH,
        [("INITIAL_RATES", data.get("rates", {})), ("INITIAL_ETFS", data.get("etfs", []))],
        "INITIAL_ETFS/INITIAL_RATES",
    )


# --------------------------------------------------------------------- main


def main() -> None:
    if not SNAPSHOT_PATH.exists():
        raise FileNotFoundError(f"Missing snapshot file: {SNAPSHOT_PATH}")

    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    today_str = ymd_of_date()

    samsung = fetch_samsung_ytm()
    naver = fetch_naver_market()
    overrides = load_overrides("etfs")
    log(f"[INFO] sources: samsung={len(samsung)}건, naver={len(naver)}건")

    data["rates"] = update_rates(data.get("rates", {}))

    # 공식 출처를 종목별로 한 번만 조회해 두고, 정상 파싱된 기준일에서 시장 기준일을 만든다.
    resolved = [resolve_official(item, samsung, naver) for item in data.get("etfs", [])]
    reference_date = market_reference_date(
        [official.get("date") for official, _status in resolved if official],
        data.get("rates", {}).get("cd91Date"),
    )
    log(f"[INFO] market reference date: {reference_date}")

    codes = [item["code"] for item in data.get("etfs", [])]
    official_nav = fetch_naver_official_nav(codes)
    fun_returns = fetch_funetf_returns(codes)
    # TO+ 상품 링크용 카탈로그. 실패해도 기존 toPlusUrl은 그대로 보존된다.
    to_plus_catalog = fetch_toplus_catalog()
    log(f"[INFO] TO+ catalog: {len(to_plus_catalog)}종목")
    data["etfs"] = [
        update_single_etf(
            item, samsung, naver, res, reference_date, overrides.get(item["code"]),
            official_nav=official_nav.get(item["code"]),
            fun_returns=fun_returns.get(item["code"]),
            to_plus_catalog=to_plus_catalog,
        )
        for item, res in zip(data.get("etfs", []), resolved)
    ]
    data["updatedAt"] = today_str

    tmp_path = SNAPSHOT_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(SNAPSHOT_PATH)
    log(f"[DONE] Saved snapshot for {today_str} ({len(data['etfs'])} ETFs)")

    sync_embedded_initial(data)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # 네트워크가 전부 막혀도 기존 스냅샷은 그대로 둔다
        log(f"[ERROR] {exc}")
        sys.exit(1)
