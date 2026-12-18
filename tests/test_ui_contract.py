"""머니마켓 보드(index.html) 6개월 수익률 컬럼 계약 테스트.

네트워크·브라우저 없이 HTML 원문에서 컬럼·연환산 기준·정렬·CSV·차트 탭이
서로 어긋나지 않았는지 확인한다.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


class TestRet6mColumn(unittest.TestCase):
    def test_header_sits_between_3m_and_1y(self):
        i3 = HTML.index('data-sort="ret3m"')
        i6 = HTML.index('data-sort="ret6m"')
        i12 = HTML.index('data-sort="ret1y"')
        self.assertLess(i3, i6)
        self.assertLess(i6, i12)
        block = HTML[i6:i12]
        self.assertIn("6개월(%)", block)
        self.assertIn("(연환산 수익률)", block)

    def test_annualize_uses_182_days_and_footnote_says_so(self):
        m = re.search(r"const ANNUALIZE_DAYS = \{([^}]*)\};", HTML)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"ret6m:\s*182")
        self.assertIn("6개월=182일", HTML)

    def test_ret_cell_and_csv_include_ret6m(self):
        self.assertIn("retCell(e.ret6m, 'ret6m'", HTML)
        self.assertIn("'6개월(%)'", HTML)
        self.assertIn("e.ret6m ?? ''", HTML)

    def test_bar_chart_has_6m_metric(self):
        self.assertIn('data-metric="ret6m"', HTML)
        self.assertIn("ret6m: { label: '6개월 수익률 (%)'", HTML)

    def test_empty_state_colspan_matches_12_columns(self):
        self.assertIn('colspan="12"', HTML)
        thead = HTML[HTML.index("<thead"):HTML.index("</thead>")]
        self.assertEqual(thead.count("<th "), 12)


class TestToPlusLinks(unittest.TestCase):
    """두 보드 모두 공식·FunETF 옆에 TO+ 상품 링크 버튼을 붙인다."""

    def test_index_renders_to_plus_button(self):
        self.assertIn("공식 · FunETF · TO+", HTML)
        self.assertIn("if (e.toPlusUrl)", HTML)
        self.assertIn(">TO+</a>", HTML)

    def test_bonds_renders_to_plus_button(self):
        bonds_html = (ROOT / "bonds.html").read_text(encoding="utf-8")
        self.assertIn("공식 · FunETF · TO+", bonds_html)
        self.assertIn("if (b.toPlusUrl)", bonds_html)
        self.assertIn(">TO+</a>", bonds_html)

    def test_link_group_stays_on_one_line(self):
        for name in ("index.html", "bonds.html"):
            html = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("flex flex-nowrap items-center justify-center gap-1", html)


class TestMmfBoardCounts14(unittest.TestCase):
    """머니마켓 보드가 14종(머니마켓 7 + CD금리 7) 기준으로 표기되는지 확인한다."""

    def test_static_counts_are_14_and_7(self):
        self.assertIn('<span id="navMmfCount">14</span>종', HTML)
        self.assertIn('<span id="headerCount">14</span>종', HTML)
        self.assertIn('전체 <span id="countAll" class="ml-1 text-slate-400">14</span>', HTML)
        self.assertIn('머니마켓 <span id="countMmf" class="ml-1 text-slate-400">7</span>', HTML)
        self.assertIn('CD금리 <span id="countCd" class="ml-1 text-slate-400">7</span>', HTML)
        self.assertIn('>7종 검증</span>', HTML)
        self.assertIn('14종 표시 중', HTML)

    def test_bonds_nav_count_is_14(self):
        bonds_html = (ROOT / "bonds.html").read_text(encoding="utf-8")
        self.assertIn('<span id="navMmfCount">14</span>종', bonds_html)

    def test_plus_and_rise_removed_from_excluded_list(self):
        start = HTML.index('id="excludedContent"')
        excluded = HTML[start:HTML.index("</section>", start)]
        self.assertNotIn("477050", excluded)
        self.assertNotIn("455890", excluded)
        self.assertIn("7종 제외", HTML)
        self.assertIn("PLUS 국공채머니마켓액티브", excluded)


if __name__ == "__main__":
    unittest.main()
