"""보존 원칙 테스트: 공식 출처 조회가 실패하면 기존 검증 값과
기준일(asOf)을 그대로 둔다. 이 저장소의 핵심 불변조건이다."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import update_etf_data as etf  # noqa: E402
import update_maturity_bonds as bonds  # noqa: E402

BASE_ETF = {
    "code": "0043B0",
    "name": "TIGER 머니마켓액티브",
    "issuer": "미래에셋자산운용",
    "category": "mmf",
    "ytm": 3.81,
    "duration": 0.15,
    "durationNote": "공식",
    "asOf": "2026.12.11",
    "nav": 102189.0,
    "price": 102192,
    "officialUrl": "https://example.com/tiger",
}

OVERRIDE = {
    "ytm": 3.85,
    "duration": 0.16,
    "asOf": "2026.12.14",
    "source": "https://example.com/tiger",
    "checkedAt": "2026.12.15",
}


class TestPreservationInvariant(unittest.TestCase):
    def update(self, resolved, naver=None, reference_date="2026.12.16", override=None):
        return etf.update_single_etf(
            dict(BASE_ETF), {}, naver or {}, resolved, reference_date, override
        )

    def test_fetch_failed_keeps_value_and_asof(self):
        out = self.update((None, etf.OFFICIAL_FETCH_FAILED))
        self.assertEqual(out["ytm"], BASE_ETF["ytm"])
        self.assertEqual(out["duration"], BASE_ETF["duration"])
        self.assertEqual(out["asOf"], BASE_ETF["asOf"])

    def test_fetch_failed_applies_override(self):
        out = self.update((None, etf.OFFICIAL_FETCH_FAILED), override=OVERRIDE)
        self.assertEqual(out["ytm"], 3.85)
        self.assertEqual(out["duration"], 0.16)
        self.assertEqual(out["asOf"], "2026.12.14")

    def test_no_source_does_not_apply_override(self):
        # 공식 미공시(합성) 종목은 보완값을 쓰지 않고, 시세가 갱신되면
        # 기준일만 시장 기준일로 보완한다.
        naver = {"0043B0": {"price": 102200, "nav": 102195.0, "ret3m": 0.9, "aum": 46000}}
        out = self.update((None, etf.OFFICIAL_NO_SOURCE), naver=naver, override=OVERRIDE)
        self.assertEqual(out["ytm"], BASE_ETF["ytm"])
        self.assertEqual(out["asOf"], "2026.12.16")
        self.assertEqual(out["price"], 102200)

    def test_official_ok_uses_source_date_not_today(self):
        official = {"ytm": 3.9, "duration": 0.14, "date": "2026.12.15"}
        out = self.update((official, etf.OFFICIAL_OK), reference_date="2026.12.16")
        self.assertEqual(out["ytm"], 3.9)
        self.assertEqual(out["duration"], 0.14)
        self.assertEqual(out["asOf"], "2026.12.15")

    def test_official_out_of_range_value_is_not_applied(self):
        official = {"ytm": 99.0, "duration": 0.14, "date": "2026.12.15"}
        out = self.update((official, etf.OFFICIAL_OK))
        self.assertEqual(out["ytm"], BASE_ETF["ytm"])

    def test_ter_and_real_cost_survive_update(self):
        # FunETF에서 받은 TER(합성총보수)·실부담비율은 수집 스크립트가 다루지 않으므로
        # 자동갱신이 돌아도 값이 그대로 남아야 한다.
        row = dict(BASE_ETF, fee=0.04, ter=0.05, realCost=0.0621)
        failed = etf.update_single_etf(row, {}, {}, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None)
        self.assertEqual(failed["ter"], 0.05)
        self.assertEqual(failed["realCost"], 0.0621)
        self.assertEqual(failed["fee"], 0.04)

        official = {"ytm": 3.9, "duration": 0.14, "date": "2026.12.15"}
        ok = etf.update_single_etf(dict(row), {}, {}, (official, etf.OFFICIAL_OK), "2026.12.16", None)
        self.assertEqual(ok["ytm"], 3.9)
        self.assertEqual(ok["ter"], 0.05)
        self.assertEqual(ok["realCost"], 0.0621)

    def test_bond_override_only_changes_on_difference(self):
        bond = {
            "code": "480260",
            "name": "TIGER 27-04 회사채액티브",
            "ytm": 4.07,
            "duration": 0.39,
            "ytmNote": "26.12.11 공식",
            "durNote": "26.12.11 공식",
            "officialUrl": "https://example.com/old",
        }
        same = dict(bond)
        changed = bonds.apply_override(
            same,
            {"ytm": 4.07, "duration": 0.39, "asOf": "2026.12.11",
             "source": "https://example.com/old", "checkedAt": "2026.12.14"},
        )
        self.assertFalse(changed)
        self.assertEqual(same["ytm"], 4.07)

        changed = bonds.apply_override(
            bond,
            {"ytm": 4.1, "duration": 0.38, "asOf": "2026.12.15",
             "source": "https://example.com/new", "checkedAt": "2026.12.16"},
        )
        self.assertTrue(changed)
        self.assertEqual(bond["ytm"], 4.1)
        self.assertEqual(bond["ytmNote"], "26.12.15 공식")
        self.assertEqual(bond["officialUrl"], "https://example.com/new")


if __name__ == "__main__":
    unittest.main()
