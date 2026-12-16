"""두 수집 스크립트(update_etf_data.py, update_maturity_bonds.py)가
공유하는 유틸리티·공식 출처 조회·생성 블록 동기화.

예전에는 이 함수들이 양쪽 스크립트에 복사돼 있어 한쪽만 고치면
다른 쪽이 낡은 예제로 남았다. 새 공통 로직은 여기에만 추가한다.
스크립트는 `python scripts/update_etf_data.py`로 실행되므로
`from common import ...`가 그대로 동작한다.
"""
import json
import re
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
    """삼성자산운용 KODEX 공식 YTM/듀레이션 목록 API (전 종목, 기준일 포함)."""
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
        out[code] = {"ytm": ytm, "duration": dur, "date": dotted(item.get("gijunYMD"))}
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
