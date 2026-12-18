"""운용사 공식 페이지 파서 픽스처 테스트 (오프라인).

픽스처는 실제 페이지 사본이 아니라 파서가 기대하는 고시 형식을
재현한 것이다. 운용사가 고시 형식을 바꾸면 픽스처와 파서를 함께
고쳐야 하며, 그 변경이 이 테스트에서 드러나는 것이 목적이다.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import update_etf_data as etf  # noqa: E402
import update_maturity_bonds as bonds  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestIssuerParsers(unittest.TestCase):
    def test_parse_hana(self):
        out = etf.parse_hana(fixture("hana_1q.txt"))
        self.assertEqual(out["ytm"], 3.85)
        self.assertEqual(out["duration"], 0.123)
        self.assertEqual(out["date"], "2026.12.15")
        self.assertEqual(out["nav"], 102345.67)

    def test_parse_kiwoom(self):
        out = etf.parse_kiwoom(fixture("kiwoom.txt"))
        self.assertEqual(out["ytm"], 3.912)
        self.assertEqual(out["duration"], 0.25)
        self.assertEqual(out["date"], "2026.12.15")
        self.assertEqual(out["nav"], 58336.0)

    def test_parse_kiwoom_cd_reference_rate(self):
        # CD합성형은 YTM 대신 CD 91일 참고금리를 고시한다.
        out = etf.parse_kiwoom(fixture("kiwoom_cd.txt"))
        self.assertEqual(out["ytm"], 3.42)
        self.assertEqual(out["date"], "2026.12.15")

    def test_parse_tiger(self):
        out = etf.parse_tiger(fixture("tiger.txt"))
        self.assertEqual(out["ytm"], 3.81)
        self.assertEqual(out["duration"], 0.15)
        self.assertEqual(out["date"], "2026.12.11")
        self.assertEqual(out["nav"], 102189.0)

    def test_parse_rise_reads_only_notice_line(self):
        out = etf.parse_rise(fixture("rise.txt"))
        self.assertEqual(out["ytm"], 4.12)
        self.assertEqual(out["duration"], 0.91)
        self.assertEqual(out["date"], "2026.12.01")

    def test_parse_plus(self):
        out = etf.parse_plus(fixture("plus.txt"))
        self.assertEqual(out["ytm"], 3.93)
        self.assertEqual(out["duration"], 0.21)
        self.assertEqual(out["date"], "2026.12.17")
        self.assertEqual(out["nav"], 52969.0)

    def test_resolve_official_plus_uses_parser_and_reports_failure(self):
        row = {
            "code": "477050",
            "issuer": "한화자산운용",
            "officialUrl": "https://www.plusetf.co.kr/product/detail?n=006367",
        }
        original = etf.get_text_with_repair
        try:
            etf.get_text_with_repair = lambda url: fixture("plus.txt")
            parsed, status = etf.resolve_official(row, {}, {})
            self.assertEqual(status, etf.OFFICIAL_OK)
            self.assertEqual(parsed["ytm"], 3.93)
            self.assertEqual(parsed["duration"], 0.21)

            etf.get_text_with_repair = lambda url: None
            parsed, status = etf.resolve_official(row, {}, {})
            self.assertEqual(status, etf.OFFICIAL_FETCH_FAILED)
            self.assertIsNone(parsed)
        finally:
            etf.get_text_with_repair = original

    def test_parsers_return_empty_on_no_match(self):
        text = fixture("no_match.txt")
        self.assertEqual(etf.parse_hana(text), {})
        self.assertEqual(etf.parse_kiwoom(text), {})
        self.assertEqual(etf.parse_tiger(text), {})
        self.assertEqual(etf.parse_rise(text), {})
        self.assertEqual(etf.parse_plus(text), {})


class TestBondClassification(unittest.TestCase):
    def test_detect_issuer(self):
        self.assertEqual(bonds.detect_issuer("KODEX 27-12 회사채액티브"), "삼성자산운용")
        self.assertEqual(bonds.detect_issuer("HANARO 28-04 회사채"), "NH-Amundi자산운용")
        self.assertEqual(bonds.detect_issuer("1Q 27-06 금융채"), "하나자산운용")
        self.assertEqual(bonds.detect_issuer("UNKNOWN 27-06 금융채"), "UNKNOWN")

    def test_detect_rating(self):
        self.assertEqual(
            bonds.detect_rating("ACE 27-12 회사채(AA-이상)액티브", "회사채"), "AA-이상"
        )
        self.assertEqual(
            bonds.detect_rating("KODEX 28-12 국고채액티브", "국고채"), "국고채(무위험)"
        )
        self.assertEqual(bonds.detect_rating("SOL 27-06 회사채", "회사채"), "등급 미표기")

    def test_month_end(self):
        self.assertEqual(bonds.month_end(2027, 2), "2027-02-28")
        self.assertEqual(bonds.month_end(2028, 2), "2028-02-29")

    def test_fetch_naver_maturity_etfs_classifies_offline(self):
        payload = {
            "result": {
                "etfItemList": [
                    {
                        "itemcode": "123456",
                        "itemname": "KODEX 27-12 회사채(AA-이상)액티브",
                        "nowVal": 50100,
                        "threeMonthEarnRate": "0.95",
                        "marketSum": 1234.56,
                    },
                    {
                        "itemcode": "654321",
                        "itemname": "TIGER 미국채30년스트립액티브",
                        "nowVal": 9000,
                        "threeMonthEarnRate": "1.0",
                        "marketSum": 100,
                    },
                ]
            }
        }
        original = bonds.get_json
        bonds.get_json = lambda url, referer=None: payload
        try:
            matched = bonds.fetch_naver_maturity_etfs()
        finally:
            bonds.get_json = original
        self.assertEqual(len(matched), 1)
        row = matched[0]
        self.assertEqual(row["code"], "123456")
        self.assertEqual(row["issuer"], "삼성자산운용")
        self.assertEqual(row["maturityYear"], 2027)
        self.assertEqual(row["maturityDate"], "2027-12-31")
        self.assertEqual(row["bondType"], "회사채")
        self.assertEqual(row["rating"], "AA-이상")


class TestCommonUtilities(unittest.TestCase):
    def test_dotted(self):
        self.assertEqual(common.dotted("20261215"), "2026.12.15")
        self.assertEqual(common.dotted("2026-12-15"), "2026.12.15")
        self.assertEqual(common.dotted("2026.12.15"), "2026.12.15")
        self.assertIsNone(common.dotted("2026/12/15"))
        self.assertIsNone(common.dotted(None))
        self.assertIsNone(common.dotted(""))

    def test_to_float(self):
        self.assertEqual(common.to_float("1,234.5"), 1234.5)
        self.assertEqual(common.to_float(3), 3.0)
        self.assertIsNone(common.to_float(""))
        self.assertIsNone(common.to_float(None))
        self.assertIsNone(common.to_float("abc"))

    def test_both_scripts_share_common_functions(self):
        # 중복 복사본이 다시 생기지 않았는지 확인한다.
        self.assertIs(etf.fetch_samsung_ytm, common.fetch_samsung_ytm)
        self.assertIs(bonds.fetch_samsung_ytm, common.fetch_samsung_ytm)
        self.assertIs(etf.load_overrides, common.load_overrides)
        self.assertIs(bonds.load_overrides, common.load_overrides)
        self.assertIs(etf.get_text, common.get_text)
        self.assertIs(bonds.get_text, common.get_text)


if __name__ == "__main__":
    unittest.main()
