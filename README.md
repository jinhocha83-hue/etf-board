# 국내 머니마켓 · CD금리 ETF 비교 보드 (GitHub Pages 자동화 패키지)

운용사 공식 YTM·듀레이션 및 FunETF NAV·기간수익률이 검증된 12종(머니마켓 5종 + CD금리 7종)을 비교하는 정적 대시보드와, 매일 평일 오전 9시(KST) 데이터를 자동 갱신하는 GitHub Actions 워크플로우 패키지입니다.

## 폴더 구성
- `index.html`: 메인 대시보드 (`./data/etf_snapshot.json` 자동 로드 + 로컬 폴백 지원)
- `data/etf_snapshot.json`: 검증된 최신 ETF 지표 및 기준금리 스냅샷
- `scripts/update_etf_data.py`: 종목별 독립 파싱 수집 스크립트 (특정 사이트 일시 오류 시 기존 값 자동 보존)
- `.github/workflows/daily-update.yml`: 평일 오전 9시(KST) 자동 실행 및 커밋 워크플로우
- `requirements.txt`: Python 의존성 (`requests`, `beautifulsoup4`, `lxml`)

## 5분 배포 방법 (GitHub Pages)
1. GitHub에서 새 저장소(예: `kr-mmf-cd-etf-board`, Public 권장)를 생성합니다.
2. 이 압축 파일의 내용(숨김 폴더 `.github` 포함)을 저장소 루트에 그대로 업로드(또는 `git push`)합니다.
3. 저장소 상단 **Settings → Pages**로 이동해 **Source: Deploy from a branch**, **Branch: `main` / `/ (root)`**를 선택하고 저장합니다.
4. 약 1~2분 뒤 `https://<본인아이디>.github.io/<저장소명>/` 주소로 고정 대시보드가 열립니다.
5. **Actions** 탭에서 **Daily ETF YTM & Duration Update → Run workflow**를 눌러 수동 실행이 정상 작동하는지 확인합니다. (이후 평일 오전 9시 KST마다 자동 실행됩니다.)
