"""보존 원칙 테스트: 공식 출처 조회가 실패하면 기존 검증 값과
기준일(asOf)을 그대로 둔다. 이 저장소의 핵심 불변조건이다."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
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

    def test_period_returns_survive_without_funetf(self):
        # 기간수익률 4종은 모두 FunETF NAV 기준 스냅샷값이다.
        # 네이버 목록 API의 threeMonthEarnRate(종가 기준)는 기준이 달라
        # 자동갱신에서 덮어쓰지 않고 네 값을 모두 보존한다.
        row = dict(BASE_ETF, ret1m=0.33, ret3m=0.97, ret6m=1.90, ret1y=3.52)
        naver = {"0043B0": {"price": 102200, "nav": 102195.0, "ret3m": 0.99, "aum": 46000}}
        failed = etf.update_single_etf(
            dict(row), {}, naver, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None
        )
        self.assertEqual(
            (failed["ret1m"], failed["ret3m"], failed["ret6m"], failed["ret1y"]),
            (0.33, 0.97, 1.90, 3.52),
        )

        official = {"ytm": 3.9, "duration": 0.14, "date": "2026.12.15"}
        ok = etf.update_single_etf(
            dict(row), {}, naver, (official, etf.OFFICIAL_OK), "2026.12.16", None
        )
        self.assertEqual(ok["ret3m"], 0.97)
        self.assertEqual(ok["ret6m"], 1.90)

        new_row = dict(BASE_ETF, ret6m=None)
        still_none = etf.update_single_etf(
            new_row, {}, naver, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None
        )
        self.assertIsNone(still_none["ret6m"])

    def test_funetf_returns_update_all_four_together(self):
        row = dict(BASE_ETF, ret1m=0.31, ret3m=0.96, ret6m=1.90, ret1y=3.4)
        fun = {"ret1m": 0.37, "ret3m": 1.02, "ret6m": 1.85, "ret1y": 3.42}
        out = etf.update_single_etf(
            row, {}, {}, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None,
            fun_returns=fun,
        )
        self.assertEqual(
            (out["ret1m"], out["ret3m"], out["ret6m"], out["ret1y"]),
            (0.37, 1.02, 1.85, 3.42),
        )

    def test_official_nav_beats_list_nav(self):
        # 네이버 목록 nav는 실시간 추정치(53393)라 공식 기준가(53371.20)를 쓴다.
        naver = {"0043B0": {"price": 53390, "nav": 53393.0, "aum": 2497}}
        out = etf.update_single_etf(
            dict(BASE_ETF), {}, naver, (None, etf.OFFICIAL_NO_SOURCE), "2026.12.17", None,
            official_nav={"nav": 53371.2, "aum": 2496.0},
        )
        self.assertEqual(out["nav"], 53371.2)
        self.assertEqual(out["aum"], 2496)

    def test_to_plus_url_survives_update(self):
        # TO+ 상품 링크는 수집 스크립트가 덮어쓰지 않는다. 카탈로그가 없거나
        # 조회가 실패해도 기존 toPlusUrl은 그대로 남아야 한다.
        url = "https://to-plus.co.kr/discover/etf/product/K55301EI2420"
        row = dict(BASE_ETF, toPlusUrl=url)
        failed = etf.update_single_etf(
            row, {}, {}, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None
        )
        self.assertEqual(failed["toPlusUrl"], url)

        official = {"ytm": 3.9, "duration": 0.14, "date": "2026.12.15"}
        ok = etf.update_single_etf(
            dict(row), {}, {}, (official, etf.OFFICIAL_OK), "2026.12.16", None,
            to_plus_catalog={},
        )
        self.assertEqual(ok["toPlusUrl"], url)

    def test_to_plus_url_filled_from_catalog(self):
        catalog = {common.normalize_etf_name(BASE_ETF["name"]): "K55301EI2420"}
        row = dict(BASE_ETF, toPlusUrl=None)
        out = etf.update_single_etf(
            row, {}, {}, (None, etf.OFFICIAL_FETCH_FAILED), "2026.12.16", None,
            to_plus_catalog=catalog,
        )
        self.assertEqual(
            out["toPlusUrl"],
            "https://to-plus.co.kr/discover/etf/product/K55301EI2420",
        )

    def test_to_plus_url_miss_keeps_existing_and_nulls_new(self):
        row = {"code": "0043B0", "name": "TIGER 머니마켓액티브",
               "toPlusUrl": "https://to-plus.co.kr/discover/etf/product/K55301EI2420"}
        self.assertFalse(common.sync_to_plus_url(row, {}))
        self.assertEqual(
            row["toPlusUrl"],
            "https://to-plus.co.kr/discover/etf/product/K55301EI2420",
        )
        fresh = {"code": "000000", "name": "신규상장 ETF"}
        self.assertFalse(common.sync_to_plus_url(fresh, {}))
        self.assertIn("toPlusUrl", fresh)
        self.assertIsNone(fresh["toPlusUrl"])

    def test_toplus_catalog_normalizes_names(self):
        self.assertEqual(
            common.normalize_etf_name(" KODEX 머니마켓액티브 "),
            common.normalize_etf_name("KODEX머니마켓액티브"),
        )
        catalog = {
            common.normalize_etf_name("TIGER 27-04 회사채(A+이상)액티브"): "K55301E99955"
        }
        self.assertEqual(
            common.toplus_url_for("TIGER 27-04회사채(A+이상)액티브", catalog),
            "https://to-plus.co.kr/discover/etf/product/K55301E99955",
        )
        self.assertIsNone(common.toplus_url_for("없는 ETF", catalog))

    def test_new_bond_record_has_to_plus_url(self):
        live = {"code": "0281M0", "name": "KODEX 29-12 회사채(AA-이상)액티브"}
        fresh = bonds.make_new_bond(live)
        self.assertIn("toPlusUrl", fresh)
        self.assertIsNone(fresh["toPlusUrl"])
        catalog = {
            common.normalize_etf_name(live["name"]): "K55105F11481"
        }
        self.assertTrue(common.sync_to_plus_url(fresh, catalog))
        self.assertEqual(
            fresh["toPlusUrl"],
            "https://to-plus.co.kr/discover/etf/product/K55105F11481",
        )

    def test_parse_kr_amount(self):
        self.assertEqual(etf.parse_kr_amount("11조 9,886억"), 119886.0)
        self.assertEqual(etf.parse_kr_amount("2,496억"), 2496.0)
        self.assertIsNone(etf.parse_kr_amount("-"))

    def test_shared_naver_official_nav_lives_in_common(self):
        # 두 수집 스크립트가 같은 공식 NAV·순자산 조회를 쓴다(복사본 금지).
        self.assertIs(etf.fetch_naver_official_nav, common.fetch_naver_official_nav)
        self.assertIs(bonds.fetch_naver_official_nav, common.fetch_naver_official_nav)
        self.assertIs(etf.parse_kr_amount, common.parse_kr_amount)
        self.assertIs(bonds.fetch_samsung_ytm, common.fetch_samsung_ytm)

    def test_bond_aum_prefers_official_totalnav(self):
        # 목록 API marketSum은 시가총액(0119H0 5,202억)이라 공식 순자산(totalNav 5,200억)을 쓴다.
        bond = {"code": "0119H0", "price": 9780, "aum": 5212.0}
        live = {"price": 9795, "aum": 5202.0}
        bonds.apply_market_fields(bond, live, {"nav": 9772.38, "aum": 5200.0})
        self.assertEqual(bond["price"], 9795)
        self.assertEqual(bond["aum"], 5200)

    def test_bond_aum_falls_back_to_list_then_keeps(self):
        bond = {"code": "0119H0", "price": 9780, "aum": 5212.0}
        bonds.apply_market_fields(bond, {"price": 9795, "aum": 5202.0}, None)
        self.assertEqual(bond["aum"], 5202.0)
        bonds.apply_market_fields(bond, {"price": 9795, "aum": None}, {})
        self.assertEqual(bond["aum"], 5202.0)
        self.assertEqual(bond["price"], 9795)

    def test_bond_maturity_and_official_url_from_samsung(self):
        bond = {
            "code": "0007F0",
            "maturityYear": 2027,
            "maturityLabel": "2027.12 예정",
            "maturityDate": "2027-12-15",
            "officialUrl": None,
        }
        changed = bonds.apply_official_maturity(
            bond,
            {
                "ytm": 4.0,
                "duration": 1.0,
                "date": "2026.12.17",
                "maturity": "2027.12.14",
                "url": "https://www.samsungfund.com/etf/product/view.do?id=2ETFP7",
            },
        )
        self.assertTrue(changed)
        self.assertEqual(bond["maturityDate"], "2027-12-14")
        self.assertEqual(bond["maturityYear"], 2027)
        self.assertEqual(bond["maturityLabel"], "2027.12.14")
        self.assertEqual(
            bond["officialUrl"], "https://www.samsungfund.com/etf/product/view.do?id=2ETFP7"
        )
        # 이미 같은 값이면 아무것도 바꾸지 않는다.
        self.assertFalse(bonds.apply_official_maturity(bond, {"maturity": "2027.12.14"}))
        # 공시 값이 없으면 기존 값을 유지한다.
        other = {"maturityLabel": "2027.06.22", "maturityDate": "2027-06-22"}
        self.assertFalse(bonds.apply_official_maturity(other, {"ytm": 4.0}))
        self.assertEqual(other["maturityDate"], "2027-06-22")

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
