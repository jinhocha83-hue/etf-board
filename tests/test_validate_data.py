"""데이터 계약 검증기 테스트.

실제 파일을 건드리지 않고, 저장소 데이터·HTML을 임시 디렉터리로
복사한 뒤 복사본만 오염시켜 검증기가 잡아내는지 확인한다.
"""
import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import validate_data  # noqa: E402



class TestValidateData(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="etf-board-validate-"))
        (self.tmp / "data").mkdir()
        for name in ("etf_snapshot.json", "maturity_bonds.json", "official_overrides.json"):
            shutil.copy(ROOT / "data" / name, self.tmp / "data" / name)
        for name in ("index.html", "bonds.html"):
            shutil.copy(ROOT / name, self.tmp / name)
        # 데이터가 매일 갱신되므로 고정 날짜를 쓰면 미래 기준일 검사가
        # 정상 데이터를 오탐한다. 스냅샷 갱신일을 오늘로 삼는다.
        snapshot = json.loads(
            (self.tmp / "data" / "etf_snapshot.json").read_text(encoding="utf-8")
        )
        self.today = dt.datetime.strptime(snapshot["updatedAt"], "%Y.%m.%d").date()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mutate_json(self, rel, fn):
        path = self.tmp / rel
        data = json.loads(path.read_text(encoding="utf-8"))
        fn(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def errors(self):
        return validate_data.validate(self.tmp, self.today)

    def test_current_data_passes(self):
        self.assertEqual(self.errors(), [])

    def test_duplicate_code_is_caught(self):
        def dup(data):
            data["etfs"][1]["code"] = data["etfs"][0]["code"]
        self.mutate_json("data/etf_snapshot.json", dup)
        self.assertTrue(any("중복" in e for e in self.errors()))

    def test_out_of_range_ytm_is_caught(self):
        def bad(data):
            data["etfs"][0]["ytm"] = 99.0
        self.mutate_json("data/etf_snapshot.json", bad)
        self.assertTrue(any("ytm" in e for e in self.errors()))

    def test_missing_ret6m_is_caught(self):
        def drop(data):
            data["etfs"][0].pop("ret6m")
        self.mutate_json("data/etf_snapshot.json", drop)
        self.assertTrue(any("ret6m" in e for e in self.errors()))

    def test_out_of_range_ret6m_is_caught(self):
        def bad(data):
            data["etfs"][0]["ret6m"] = 999.0
        self.mutate_json("data/etf_snapshot.json", bad)
        self.assertTrue(any("ret6m" in e for e in self.errors()))

    def test_null_ret6m_is_allowed_for_short_history(self):
        # 상장 6개월 미만 종목은 추정하지 않고 null로 둔다.
        def null_out(data):
            data["etfs"][0]["ret6m"] = None
        self.mutate_json("data/etf_snapshot.json", null_out)
        # JSON만 바꾼 탓에 생기는 내장 스냅샷 불일치는 제외하고 ret6m 오류만 본다.
        self.assertFalse(any("ret6m" in e for e in self.errors()))

    def test_missing_to_plus_url_is_caught(self):
        def drop(data):
            data["etfs"][0].pop("toPlusUrl")
        self.mutate_json("data/etf_snapshot.json", drop)
        self.assertTrue(any("toPlusUrl" in e for e in self.errors()))

        def drop_bond(data):
            data["bonds"][0].pop("toPlusUrl")
        self.mutate_json("data/maturity_bonds.json", drop_bond)
        self.assertTrue(any("toPlusUrl" in e for e in self.errors()))

    def test_invalid_to_plus_url_is_caught(self):
        def bad(data):
            data["etfs"][0]["toPlusUrl"] = "https://example.com/product/123"
        self.mutate_json("data/etf_snapshot.json", bad)
        self.assertTrue(any("toPlusUrl" in e for e in self.errors()))

        def bad_bond(data):
            data["bonds"][0]["toPlusUrl"] = "https://to-plus.co.kr/discover/etf/product/"
        self.mutate_json("data/maturity_bonds.json", bad_bond)
        self.assertTrue(any("toPlusUrl" in e for e in self.errors()))

    def test_null_to_plus_url_is_allowed(self):
        # TO+ 미등록 신규상장 종목은 null 허용.
        def null_out(data):
            data["etfs"][0]["toPlusUrl"] = None
        self.mutate_json("data/etf_snapshot.json", null_out)
        self.assertFalse(any("toPlusUrl" in e for e in self.errors()))

    def test_future_asof_is_caught(self):
        # 데이터가 매일 갱신되므로 고정 날짜 대신 오늘(스냅샷 갱신일)+1일을 쓴다.
        future = (self.today + dt.timedelta(days=1)).strftime("%Y.%m.%d")

        def bad(data):
            data["etfs"][0]["asOf"] = future
        self.mutate_json("data/etf_snapshot.json", bad)
        self.assertTrue(any("미래" in e or "뒤" in e for e in self.errors()))

    def test_past_maturity_is_caught(self):
        def bad(data):
            data["bonds"][0]["maturityDate"] = "2026-12-01"
            data["bonds"][0]["maturityYear"] = 2026
        self.mutate_json("data/maturity_bonds.json", bad)
        self.assertTrue(any("maturityDate" in e for e in self.errors()))

    def test_override_asof_after_checked_at_is_caught(self):
        def bad(data):
            entry = next(iter(data["etfs"].values()))
            entry["asOf"] = "2026.12.15"
            entry["checkedAt"] = "2026.12.14"
        self.mutate_json("data/official_overrides.json", bad)
        self.assertTrue(any("checkedAt" in e for e in self.errors()))

    def test_generated_block_mismatch_is_caught(self):
        # JSON은 그대로 두고 HTML 생성 블록만 손으로 고친 상황을 재현한다.
        # 기준금리는 매일 갱신되므로 고정값 대신 현재 스냅샷의 cd91 값을 쓴다.
        path = self.tmp / "index.html"
        html = path.read_text(encoding="utf-8")
        snapshot = json.loads(
            (self.tmp / "data" / "etf_snapshot.json").read_text(encoding="utf-8")
        )
        marker = f'"cd91": {snapshot["rates"]["cd91"]}'
        self.assertIn(marker, html)
        path.write_text(html.replace(marker, '"cd91": 9.99', 1), encoding="utf-8")
        self.assertTrue(any("INITIAL_RATES" in e for e in self.errors()))

    def test_bonds_generated_block_mismatch_is_caught(self):
        path = self.tmp / "bonds.html"
        html = path.read_text(encoding="utf-8")
        # 만기 도래로 종목이 빠지면 고정 코드는 사라지므로 첫 번째 종목 코드를 쓴다.
        bonds = json.loads(
            (self.tmp / "data" / "maturity_bonds.json").read_text(encoding="utf-8")
        )
        marker = f'"code": "{bonds["bonds"][0]["code"]}"'
        self.assertIn(marker, html)
        path.write_text(html.replace(marker, '"code": "999999"', 1), encoding="utf-8")
        self.assertTrue(any("INITIAL_BONDS" in e for e in self.errors()))


if __name__ == "__main__":
    unittest.main()
