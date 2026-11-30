# 국내 머니마켓 · CD금리 · 만기매칭형 채권 ETF 통합 보드

하나의 GitHub Pages 주소(`https://jinhocha83-hue.github.io/etf-board/`)에서 상단 메뉴로 두 보드를 오가며 확인합니다.
매일 평일 오전 9시(KST)에 GitHub Actions가 데이터를 자동 갱신하며, 신규 상장 종목 자동 추가·만기 상폐 종목 자동 제외까지 처리합니다.

| 페이지 | 내용 | 데이터 파일 |
| --- | --- | --- |
| `index.html` | 머니마켓 ETF 5종 + CD금리 ETF 7종 (공식 YTM·듀레이션·NAV·수익률) | `data/etf_snapshot.json` |
| `bonds.html` | 만기매칭형 채권 ETF 전 종목 (만기·채권유형·YTM·듀레이션) | `data/maturity_bonds.json` |

## 자동 갱신

- 워크플로우: `.github/workflows/daily-update.yml`
- 스케줄: `0 0 * * 1-5` (UTC) = **평일 09:00 KST**
- 수동 실행: GitHub → Actions → `Daily ETF board update` → **Run workflow**, 또는 `gh workflow run daily-update.yml`
- 실행 내용: `scripts/update_etf_data.py` → `scripts/update_maturity_bonds.py` → JSON 검증 → 변경분 커밋·푸시
  (푸시되면 GitHub Pages가 자동 재배포됩니다)

### 데이터 출처

| 항목 | 출처 |
| --- | --- |
| KODEX 공식 YTM·듀레이션 | 삼성자산운용 공식 API (`m.samsungfund.com/api/v1/kodex/ytm.do`) |
| ACE 공식 YTM·듀레이션 | 한국투자신탁운용 공식 API (`papi.aceetf.co.kr/api/funds/{id}/ytmcalc`) |
| 1Q 공식 YTM·듀레이션 | 하나자산운용 1Q ETF 상품 페이지 |
| KIWOOM 공식 YTM·듀레이션 | 키움투자자산운용 상품 페이지 (서버가 중간 인증서를 누락해 AIA로 체인을 보완해 검증) |
| TIGER 공식 YTM·듀레이션 | 미래에셋 TIGER ETF 상품 페이지 (차단 시 기존 검증 값 보존) |
| 시세·기준가(NAV)·순자산·3개월 수익률 | 네이버 금융 ETF 목록 API |
| KOFR | 한국예탁결제원 KOFR 공시 서비스 (`www.kofr.kr`, 잠정/확정 구분 포함) |
| CD 91일물 | 금융투자협회 고시 값 (한국경제 데이터센터 게시본) |

### 원칙

- 공식 출처 파싱에 실패한 종목은 **기존 검증 값을 그대로 보존**하고, 기준일(`asOf`)을 오늘 날짜로 임의 갱신하지 않습니다.
- 기준일은 각 출처가 고시한 날짜를 그대로 사용합니다.
- 두 HTML 파일의 내장 스냅샷(`INITIAL_RATES`, `INITIAL_ETFS`, `INITIAL_BONDS`)은 스크립트가 JSON과 자동 동기화합니다.
  해당 블록은 `BEGIN_GENERATED_INITIAL` ~ `END_GENERATED_INITIAL` 사이에 있으며 직접 수정하지 마세요.
- 상단 메뉴의 `(N종)` 표기는 하드코딩이 아니라 로드된 데이터 개수로 계산됩니다.

## 로컬에서 직접 실행

```bash
pip install -r requirements.txt
python scripts/update_etf_data.py
python scripts/update_maturity_bonds.py
```

## 파일 구성

```
index.html                      머니마켓·CD금리 보드
bonds.html                      만기매칭형 채권 보드
data/etf_snapshot.json          보드 1 데이터 (rates + etfs)
data/maturity_bonds.json        보드 2 데이터 (bonds)
scripts/update_etf_data.py      보드 1 수집·갱신
scripts/update_maturity_bonds.py 보드 2 수집·신규/상폐 동기화
.github/workflows/daily-update.yml 자동 갱신 워크플로우
```
