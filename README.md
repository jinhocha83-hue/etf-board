# 국내 머니마켓 · CD금리 · 만기매칭형 채권 ETF 통합 보드

하나의 GitHub Pages 주소(`https://jinhocha83-hue.github.io/etf-board/`)에서 상단 메뉴로 두 보드를 오가며 확인합니다.
매일 평일 08:10(KST)에 GitHub Actions가 데이터를 자동 갱신하며, 신규 상장 종목 자동 추가·만기 상폐 종목 자동 제외까지 처리합니다.

| 페이지 | 내용 | 데이터 파일 |
| --- | --- | --- |
| `index.html` | 머니마켓 ETF 7종 + CD금리 ETF 7종 (공식 YTM·듀레이션·NAV·수익률) | `data/etf_snapshot.json` |
| `bonds.html` | 만기매칭형 채권 ETF 전 종목 (만기·채권유형·YTM·듀레이션) | `data/maturity_bonds.json` |

## 자동 갱신

- 워크플로우: `.github/workflows/daily-update.yml`
- 스케줄: `10 23 * * 0-4` (UTC) = **평일 08:10 KST**
- 수동 실행: GitHub → Actions → `Daily ETF board update` → **Run workflow**, 또는 `gh workflow run daily-update.yml`
- 실행 내용: 오프라인 테스트 → `scripts/update_etf_data.py` → `scripts/update_maturity_bonds.py` → 데이터 계약 검증(`scripts/validate_data.py`) → 변경분 커밋·푸시
  (푸시되면 GitHub Pages가 자동 재배포됩니다)

### 데이터 출처

| 항목 | 출처 |
| --- | --- |
| KODEX 공식 YTM·듀레이션 | 삼성자산운용 공식 API (`m.samsungfund.com/api/v1/kodex/ytm.do`) — `gijunYMD`(기준일)·`woRsgDt`(존속기한)·`fid`(상품 URL) 포함 |
| ACE 공식 YTM·듀레이션 | 한국투자신탁운용 공식 API (`papi.aceetf.co.kr/api/funds/{id}/ytmcalc`) |
| HANARO 공식 YTM·듀레이션 | NH-Amundi 공식 API (`hanaroetf.com/api/v1/fund/{uid}/get-duration-and-ytm`) + 상품 페이지의 `maxBaseDate`(기준일) |
| 1Q 공식 YTM·듀레이션 | 하나자산운용 1Q ETF 상품 페이지 |
| KIWOOM 공식 YTM·듀레이션 | 키움투자자산운용 상품 페이지 (서버가 중간 인증서를 누락해 AIA로 체인을 보완해 검증) |
| RISE 공식 YTM·듀레이션 | KB자산운용 RISE 상품 페이지 상단 고시줄(`YYYY. MM. DD 기준 ETF YTM: x, 듀레이션: y`) |
| PLUS 공식 YTM·듀레이션 | 한화자산운용 PLUS ETF 상품 페이지 기본정보(서버 렌더링 HTML)의 `실시간YTM`·`듀레이션`(별도 XHR 없음, 화면상 스크롤 아래에 있어도 HTML에 그대로 있음). 기준일은 요약 영역의 `기준가 … 기준`. 해외·데이터센터 IP 접속 차단 시 `data/official_overrides.json`의 직접 확인값 |
| TIGER 공식 YTM·듀레이션 | 미래에셋 TIGER ETF 상품 페이지 (해외·데이터센터 IP 403 차단 시 `data/official_overrides.json`의 직접 확인값 → 그것도 없으면 기존 검증 값 보존) |
| 현재가(종가) | 네이버 금융 ETF 목록 API (평일 08:10 실행 시 전 거래일 종가) |
| 기준가(NAV)·순자산(억원) | 네이버 종목 종합 API(`m.stock.naver.com/api/stock/{code}/integration`)의 `etfKeyIndicator.nav`·`totalNav` = 공식 기준가·순자산 (목록 API `nav`는 실시간 추정치, `marketSum`은 시가총액이라 순자산 컬럼에는 쓰지 않음). 머니마켓·만기매칭 채권 두 보드 모두 같은 공식 순자산을 쓴다. |
| 만기일·신용등급 | 만기일은 운용사 공시 존속기한(예: KODEX는 삼성자산운용 API `woRsgDt`), 신용등급은 상품명 표기(AA-이상·A+이상·AAA이상·국고채) |
| 기간수익률(`ret1m`·`ret3m`·`ret6m`·`ret1y`) | FunETF 통합검색 API(`/api/public/main/search/all?schVal={code}`)의 `suikRt1`·`suikRt3`·`suikRt6`·`suikRt12` = 상품 상세 '기간별 수익률' 표의 **NAV 기준**(분배금 재투자·세전, 2026.12.17 값). 종가 기준·네이버 수익률과 다름(예 476450 FunETF NAV 0.37/1.02/1.85/3.42 vs 네이버 종가 0.39/1.01/1.87/3.45). FunETF는 데이터센터 IP·러너에서 403으로 막혀 자동갱신은 기존 4종을 보존하고, 조회가 되는 환경(브라우저)에서는 4종을 함께 갱신한다. |
| 투자플러스(TO+) 상품 링크 (`toPlusUrl`) | 한국투자신탁운용 투자플러스 TO+ 검색 카탈로그 API(`https://to-plus.co.kr/api/v1/search/etf`)를 종목명으로 매칭해 `https://to-plus.co.kr/discover/etf/product/{TO+코드}` 링크를 만든다. 2026.12.18 기준 머니마켓·CD 14종 및 만기매칭 채권 15종 전 종목 매칭·상세 API `ticker`로 검증 완료. 자동갱신은 카탈로그 조회가 되면 채우고, 실패하거나 미등록 신규상장 종목이면 기존 값을 보존하거나 `null`로 둔다. |
| KOFR | 한국예탁결제원 KOFR 공시 서비스 (`www.kofr.kr`, 잠정/확정 구분 포함) |
| CD 91일물 | 금융투자협회 고시 값 (한국경제 데이터센터 게시본) |

### 차단 종목 보완값 (`data/official_overrides.json`)

- 미래에셋 TIGER는 CloudFront가 해외·데이터센터 IP를 403으로 막아 GitHub Actions 러너에서 직접 못 읽습니다(러너에서 재현 확인). KB자산운용 `kbam.co.kr`도 해외 클라우드 IP에서 접속이 막혀 같은 처지입니다. 한화자산운용 `plusetf.co.kr`도 해외 IP에서 접속이 타임아웃으로 막힙니다(현재 환경에서 재현 확인).
- 이런 종목만 **국내 회선 브라우저로 운용사 공식 상품 페이지에서 직접 확인한 값**을 `data/official_overrides.json`에 적습니다. 값마다 `source`(공식 URL)·`asOf`(출처 고시 기준일)·`checkedAt`(확인일)을 함께 남깁니다.
- 스크립트 규칙: **공식 페이지 직접 조회가 성공하면 항상 직접 조회 값이 이깁니다.** 보완값은 조회가 실패했을 때만 쓰이므로, 나중에 러너에서 접속이 뚫리면 자동으로 직접 조회로 돌아갑니다.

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

커밋 전 검증(네트워크 불필요):

```bash
python -m unittest discover -s tests -v
python scripts/validate_data.py
```

## 파일 구성

```
index.html                      머니마켓·CD금리 보드
bonds.html                      만기매칭형 채권 보드
data/etf_snapshot.json          보드 1 데이터 (rates + etfs)
data/maturity_bonds.json        보드 2 데이터 (bonds)
data/official_overrides.json    러너에서 차단되는 종목의 브라우저 직접 확인값(보완용)
scripts/common.py               두 수집 스크립트 공통 유틸리티·공식 조회·생성 블록 동기화
scripts/update_etf_data.py      보드 1 수집·갱신
scripts/update_maturity_bonds.py 보드 2 수집·신규/상폐 동기화
scripts/validate_data.py        데이터 계약·생성 블록 일치 검증 (표준 라이브러리만 사용)
tests/                          파서 픽스처·보존 원칙·검증기 오프라인 테스트
.github/workflows/daily-update.yml 자동 갱신 워크플로우
```
