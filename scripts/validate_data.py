#!/usr/bin/env python3
"""데이터 계약 검증 (표준 라이브러리만 사용, 네트워크 없음).

두 JSON 스냅샷과 보완값 파일, 그리고 HTML 내장 생성 블록이 서로
일치하는지 기계적으로 검사한다. README의 산문 규칙 중 검사 가능한
것(생성 블록 직접 수정 금지, 기준일 임의 갱신 금지의 결과인 미래
기준일 등)을 여기서 강제한다.

사용법:
    python scripts/validate_data.py [--root DIR] [--today YYYY.MM.DD]
종료 코드: 0 = 통과, 1 = 위반 발견.
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

CODE_RE = re.compile(r"^[0-9A-Z]{6}$")
DOTTED_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TO_PLUS_URL_RE = re.compile(r"^https://to-plus\.co\.kr/discover/etf/product/[A-Za-z0-9]+$")
BLOCK_RE = re.compile(
    r"/\* BEGIN_GENERATED_INITIAL \*/\n(.*?)\n\s*/\* END_GENERATED_INITIAL \*/", re.S
)

# 수집 스크립트가 받아들이는 값 범위와 맞춘다(update_etf_data.py /
# update_maturity_bonds.py의 apply·update 구간 참조).
YTM_RANGE = (0.5, 15.0)
BOND_YTM_RANGE = (1.0, 15.0)
DURATION_RANGE = (0.001, 30.0)
FEE_RANGE = (0.0, 2.0)
RATE_RANGE = (0.0, 10.0)


def parse_dotted(value: Any) -> Optional[dt.date]:
    if not isinstance(value, str) or not DOTTED_RE.match(value):
        return None
    try:
        return dt.datetime.strptime(value, "%Y.%m.%d").date()
    except ValueError:
        return None


def parse_iso(value: Any) -> Optional[dt.date]:
    if not isinstance(value, str) or not ISO_RE.match(value):
        return None
    try:
        return dt.datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Validator:
    def __init__(self, root: Path, today: dt.date) -> None:
        self.root = root
        self.today = today
        self.errors: List[str] = []

    def err(self, where: str, msg: str) -> None:
        self.errors.append(f"{where}: {msg}")

    # ------------------------------------------------------------ helpers
    def load_json(self, rel: str) -> Optional[Any]:
        path = self.root / rel
        if not path.exists():
            self.err(rel, "파일이 없습니다")
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.err(rel, f"JSON 파싱 실패: {exc}")
            return None

    def check_date_not_future(self, where: str, value: Any) -> Optional[dt.date]:
        parsed = parse_dotted(value)
        if parsed is None:
            self.err(where, f"날짜 형식이 YYYY.MM.DD가 아닙니다: {value!r}")
            return None
        if parsed > self.today:
            self.err(where, f"기준일이 미래입니다: {value} (오늘 {self.today:%Y.%m.%d})")
        return parsed

    def check_number(
        self,
        where: str,
        value: Any,
        lo: float,
        hi: float,
        allow_none: bool = False,
    ) -> None:
        if value is None and allow_none:
            return
        if not is_number(value):
            self.err(where, f"숫자가 아닙니다: {value!r}")
            return
        if not (lo <= float(value) <= hi):
            self.err(where, f"허용 범위 [{lo}, {hi}]를 벗어났습니다: {value}")

    def check_positive(self, where: str, value: Any, allow_none: bool = False) -> None:
        if value is None and allow_none:
            return
        if not is_number(value) or float(value) <= 0:
            self.err(where, f"양수가 아닙니다: {value!r}")

    def check_url(self, where: str, value: Any, allow_none: bool = True) -> None:
        if value is None and allow_none:
            return
        if not isinstance(value, str) or not value.startswith(("http://", "https://")):
            self.err(where, f"URL 형식이 아닙니다: {value!r}")

    def check_str(self, where: str, value: Any) -> None:
        if not isinstance(value, str) or not value.strip():
            self.err(where, f"비어 있지 않은 문자열이 아닙니다: {value!r}")

    def check_rows_common(
        self, rel: str, rows: Any, required: set
    ) -> List[Dict[str, Any]]:
        if not isinstance(rows, list) or not rows:
            self.err(rel, "행 목록이 비어 있거나 리스트가 아닙니다")
            return []
        seen = set()
        for i, row in enumerate(rows):
            where = f"{rel}[{i}]"
            if not isinstance(row, dict):
                self.err(where, "행이 객체가 아닙니다")
                continue
            missing = required - set(row.keys())
            if missing:
                self.err(where, f"필수 필드 누락: {sorted(missing)}")
            code = row.get("code")
            if not isinstance(code, str) or not CODE_RE.match(code):
                self.err(where, f"종목코드 형식이 아닙니다(영숫자 6자리): {code!r}")
            elif code in seen:
                self.err(where, f"종목코드 중복: {code}")
            seen.add(code)
            self.check_str(f"{where}.name", row.get("name"))
            self.check_str(f"{where}.issuer", row.get("issuer"))
            self.check_url(f"{where}.officialUrl", row.get("officialUrl"))
            self.check_url(f"{where}.funUrl", row.get("funUrl"))
            to_plus_url = row.get("toPlusUrl")
            if to_plus_url is not None:
                self.check_url(f"{where}.toPlusUrl", to_plus_url)
                if isinstance(to_plus_url, str) and not TO_PLUS_URL_RE.match(to_plus_url):
                    self.err(
                        f"{where}.toPlusUrl",
                        f"TO+ 상품 URL 형식이 아닙니다: {to_plus_url!r}",
                    )
            for key in ("ret1m", "ret3m", "ret6m", "ret1y"):
                self.check_number(
                    f"{where}.{key}", row.get(key), -100.0, 100.0, allow_none=True
                )
            self.check_number(
                f"{where}.fee", row.get("fee"), *FEE_RANGE, allow_none=True
            )
            self.check_number(
                f"{where}.ter", row.get("ter"), *FEE_RANGE, allow_none=True
            )
        return rows

    # ------------------------------------------------------------ sections
    def validate_etf_snapshot(self) -> Optional[Dict[str, Any]]:
        rel = "data/etf_snapshot.json"
        data = self.load_json(rel)
        if not isinstance(data, dict):
            if data is not None:
                self.err(rel, "최상위가 객체가 아닙니다")
            return None
        updated = self.check_date_not_future(f"{rel}.updatedAt", data.get("updatedAt"))

        rates = data.get("rates")
        if not isinstance(rates, dict):
            self.err(f"{rel}.rates", "객체가 아닙니다")
            rates = {}
        for key in ("cd91", "kofr"):
            self.check_number(f"{rel}.rates.{key}", rates.get(key), *RATE_RANGE)
        for key in ("cd91Date", "kofrDate"):
            self.check_date_not_future(f"{rel}.rates.{key}", rates.get(key))
        for key in ("kofrAvg5", "kofrAvg30", "kofrAvg90", "kofrAvg180"):
            if key in rates:
                self.check_number(
                    f"{rel}.rates.{key}", rates.get(key), *RATE_RANGE, allow_none=True
                )
        if "kofrProvisional" in rates and not isinstance(
            rates["kofrProvisional"], bool
        ):
            self.err(f"{rel}.rates.kofrProvisional", "bool이 아닙니다")

        required = {
            "code", "name", "issuer", "category", "ytm", "ytmType", "duration",
            "durationNote", "nav", "price", "ret1m", "ret3m", "ret6m", "ret1y", "aum",
            "fee", "ter", "asOf", "officialUrl", "funUrl", "toPlusUrl",
        }
        rows = self.check_rows_common(rel, data.get("etfs"), required)
        for i, row in enumerate(rows):
            where = f"{rel}.etfs[{i}]({row.get('code')})"
            if row.get("category") not in ("mmf", "cd"):
                self.err(f"{where}.category", f"mmf/cd가 아닙니다: {row.get('category')!r}")
            self.check_number(f"{where}.ytm", row.get("ytm"), *YTM_RANGE, allow_none=True)
            self.check_number(
                f"{where}.duration", row.get("duration"), *DURATION_RANGE, allow_none=True
            )
            self.check_positive(f"{where}.nav", row.get("nav"))
            self.check_positive(f"{where}.price", row.get("price"))
            self.check_positive(f"{where}.aum", row.get("aum"))
            self.check_str(f"{where}.ytmType", row.get("ytmType"))
            self.check_str(f"{where}.durationNote", row.get("durationNote"))
            as_of = self.check_date_not_future(f"{where}.asOf", row.get("asOf"))
            if as_of and updated and as_of > updated:
                self.err(
                    f"{where}.asOf",
                    f"기준일 {row.get('asOf')}이 스냅샷 갱신일 {data.get('updatedAt')}보다 뒤입니다",
                )
        return data

    def validate_maturity_bonds(self) -> Optional[Dict[str, Any]]:
        rel = "data/maturity_bonds.json"
        data = self.load_json(rel)
        if not isinstance(data, dict):
            if data is not None:
                self.err(rel, "최상위가 객체가 아닙니다")
            return None
        updated = self.check_date_not_future(f"{rel}.updatedAt", data.get("updatedAt"))

        required = {
            "code", "name", "issuer", "maturityYear", "maturityLabel",
            "maturityDate", "bondType", "rating", "price", "ret1m", "ret3m",
            "ret1y", "aum", "fee", "ter", "ytm", "ytmNote", "duration",
            "durNote", "officialUrl", "funUrl", "toPlusUrl", "isNew",
        }
        rows = self.check_rows_common(rel, data.get("bonds"), required)
        for i, row in enumerate(rows):
            where = f"{rel}.bonds[{i}]({row.get('code')})"
            # 만기매칭 보드 행에는 asOf 필드가 없고 기준일은 ytmNote/durNote에
            # 적힌다. 그래서 만기 검사는 스냅샷 갱신일(updatedAt)을 기준으로 한다.
            maturity = parse_iso(row.get("maturityDate"))
            if maturity is None:
                self.err(
                    f"{where}.maturityDate",
                    f"날짜 형식이 YYYY-MM-DD가 아닙니다: {row.get('maturityDate')!r}",
                )
            else:
                if updated and maturity <= updated:
                    self.err(
                        f"{where}.maturityDate",
                        f"만기일 {row.get('maturityDate')}이 갱신일 {data.get('updatedAt')}보다 뒤가 아닙니다",
                    )
                if row.get("maturityYear") != maturity.year:
                    self.err(
                        f"{where}.maturityYear",
                        f"만기연도 {row.get('maturityYear')!r}가 만기일 연도 {maturity.year}와 다릅니다",
                    )
            self.check_str(f"{where}.maturityLabel", row.get("maturityLabel"))
            self.check_str(f"{where}.bondType", row.get("bondType"))
            self.check_str(f"{where}.rating", row.get("rating"))
            self.check_str(f"{where}.ytmNote", row.get("ytmNote"))
            self.check_str(f"{where}.durNote", row.get("durNote"))
            if not isinstance(row.get("isNew"), bool):
                self.err(f"{where}.isNew", "bool이 아닙니다")
            self.check_number(
                f"{where}.ytm", row.get("ytm"), *BOND_YTM_RANGE, allow_none=True
            )
            self.check_number(
                f"{where}.duration", row.get("duration"), *DURATION_RANGE, allow_none=True
            )
            # 신규상장 자동감지 행은 price/aum이 아직 없을 수 있다.
            self.check_positive(f"{where}.price", row.get("price"), allow_none=True)
            if row.get("aum") is not None:
                self.check_number(f"{where}.aum", row.get("aum"), 0.0, float("inf"))
        return data

    def validate_overrides(self) -> None:
        rel = "data/official_overrides.json"
        data = self.load_json(rel)
        if not isinstance(data, dict):
            if data is not None:
                self.err(rel, "최상위가 객체가 아닙니다")
            return
        if "updatedAt" in data:
            self.check_date_not_future(f"{rel}.updatedAt", data.get("updatedAt"))
        for kind in ("etfs", "bonds"):
            section = data.get(kind)
            if section is None:
                continue
            if not isinstance(section, dict):
                self.err(f"{rel}.{kind}", "객체가 아닙니다")
                continue
            for code, entry in section.items():
                where = f"{rel}.{kind}.{code}"
                if not CODE_RE.match(str(code)):
                    self.err(where, "종목코드 형식이 아닙니다(영숫자 6자리)")
                if not isinstance(entry, dict):
                    self.err(where, "객체가 아닙니다")
                    continue
                self.check_url(f"{where}.source", entry.get("source"), allow_none=False)
                as_of = self.check_date_not_future(f"{where}.asOf", entry.get("asOf"))
                checked = self.check_date_not_future(
                    f"{where}.checkedAt", entry.get("checkedAt")
                )
                if as_of and checked and as_of > checked:
                    self.err(
                        where,
                        f"asOf {entry.get('asOf')}가 checkedAt {entry.get('checkedAt')}보다 뒤입니다",
                    )
                if entry.get("ytm") is None and entry.get("duration") is None:
                    self.err(where, "ytm과 duration 중 최소 하나는 있어야 합니다")
                self.check_number(
                    f"{where}.ytm", entry.get("ytm"), *YTM_RANGE, allow_none=True
                )
                self.check_number(
                    f"{where}.duration",
                    entry.get("duration"),
                    *DURATION_RANGE,
                    allow_none=True,
                )

    # ------------------------------------------------- generated HTML block
    def extract_generated(self, rel: str) -> Dict[str, Any]:
        """HTML 생성 블록에서 const INITIAL_* = <JSON>; 할당을 파싱한다."""
        path = self.root / rel
        if not path.exists():
            self.err(rel, "파일이 없습니다")
            return {}
        html = path.read_text(encoding="utf-8")
        m = BLOCK_RE.search(html)
        if not m:
            self.err(rel, "BEGIN/END_GENERATED_INITIAL 마커를 찾지 못했습니다")
            return {}
        block = m.group(1)
        out: Dict[str, Any] = {}
        decoder = json.JSONDecoder()
        for assign in re.finditer(r"const\s+(INITIAL_[A-Z_]+)\s*=\s*", block):
            name = assign.group(1)
            try:
                value, _end = decoder.raw_decode(block[assign.end():])
            except json.JSONDecodeError as exc:
                self.err(rel, f"{name} JSON 파싱 실패: {exc}")
                continue
            out[name] = value
        if not out:
            self.err(rel, "생성 블록에서 INITIAL_* 할당을 찾지 못했습니다")
        return out

    def validate_generated_blocks(
        self,
        etf_data: Optional[Dict[str, Any]],
        bond_data: Optional[Dict[str, Any]],
    ) -> None:
        if etf_data is not None:
            embedded = self.extract_generated("index.html")
            if embedded.get("INITIAL_RATES") != etf_data.get("rates"):
                self.err(
                    "index.html",
                    "INITIAL_RATES가 data/etf_snapshot.json의 rates와 일치하지 않습니다"
                    " (생성 블록은 직접 수정하지 말고 수집 스크립트로 동기화하세요)",
                )
            if embedded.get("INITIAL_ETFS") != etf_data.get("etfs"):
                self.err(
                    "index.html",
                    "INITIAL_ETFS가 data/etf_snapshot.json의 etfs와 일치하지 않습니다"
                    " (생성 블록은 직접 수정하지 말고 수집 스크립트로 동기화하세요)",
                )
        if bond_data is not None:
            embedded = self.extract_generated("bonds.html")
            if embedded.get("INITIAL_BONDS") != bond_data.get("bonds"):
                self.err(
                    "bonds.html",
                    "INITIAL_BONDS가 data/maturity_bonds.json의 bonds와 일치하지 않습니다"
                    " (생성 블록은 직접 수정하지 말고 수집 스크립트로 동기화하세요)",
                )

    def run(self) -> List[str]:
        etf_data = self.validate_etf_snapshot()
        bond_data = self.validate_maturity_bonds()
        self.validate_overrides()
        self.validate_generated_blocks(etf_data, bond_data)
        return self.errors


def validate(root: Path, today: Optional[dt.date] = None) -> List[str]:
    if today is None:
        kst = dt.timezone(dt.timedelta(hours=9))
        today = dt.datetime.now(kst).date()
    return Validator(Path(root), today).run()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ETF 보드 데이터 계약 검증")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="저장소 루트 (기본값: 이 스크립트의 상위 디렉터리)",
    )
    parser.add_argument(
        "--today",
        default=None,
        help="기준 오늘 날짜 YYYY.MM.DD (기본값: KST 오늘)",
    )
    args = parser.parse_args(argv)
    today = parse_dotted(args.today) if args.today else None
    if args.today and today is None:
        parser.error("--today 형식이 YYYY.MM.DD가 아닙니다")

    errors = validate(args.root, today)
    if errors:
        print(f"[FAIL] 데이터 계약 위반 {len(errors)}건")
        for error in errors:
            print(f"  - {error}")
        return 1

    # 통과 시에도 무엇을 검사했는지 남긴다.
    for rel, key in (
        ("data/etf_snapshot.json", "etfs"),
        ("data/maturity_bonds.json", "bonds"),
    ):
        data = json.loads((args.root / rel).read_text(encoding="utf-8"))
        print(f"[OK] {rel}: updatedAt={data.get('updatedAt')} rows={len(data.get(key, []))}")
    print("[OK] data/official_overrides.json 및 HTML 생성 블록 일치")
    return 0


if __name__ == "__main__":
    sys.exit(main())
