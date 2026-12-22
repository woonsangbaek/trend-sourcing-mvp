# Trend Scout — Phase 0 (MongoDB Foundation)

해외 숏폼 트렌드 탐색 서버의 **Phase 0 기반(로컬 Docker MongoDB, 컬렉션/유니크 인덱스, 비용 차단기, 실행 이력 추적)** 구성입니다.

## 디렉터리 구조

- `docker-compose.yml`: `mongo:8.0` 컨테이너 (`127.0.0.1:27017` 바인딩, 볼륨 영속화, healthcheck)
- `mongo/init/01_schema_and_indexes.js`: 9개 컬렉션 생성, 스키마 검증, 유니크/TTL 인덱스 자동 생성
- `src/db.py`: 중복 없는 Upsert(`TrendRepository`), 일일 비용/호출 상한기(`BudgetGuard`), 배치 이력(`BatchRunTracker`)
- `tests/verify_phase0.py`: Phase 0 통과 기준 검증 테스트

## 컬렉션 구성 (9개)

1. `seeds` — 시드 키워드/해시태그/채널 및 Phase 4 적중률 통계 (`(platform, seed_type, value)` 유니크)
2. `raw_videos` — 플랫폼 원본 페이로드 및 최신 지표 (`(platform, platform_video_id)` 유니크)
3. `video_metric_snapshots` — 일별 스냅샷 (`(platform, platform_video_id, captured_date)` 유니크, 30일 TTL)
4. `llm_analyses` — 프롬프트 버전별 AI 추출 결과 (`(platform, platform_video_id, prompt_version)` 유니크)
5. `market_checks` — Phase 3 국내 쇼핑몰 검색/빈집 지표 (`(platform, platform_video_id, check_date)` 유니크)
6. `product_decisions` — 상품 단위 추천 쿨다운 및 Phase 4 소싱 판단(`adopted/hold/rejected`)
7. `daily_reports` — 텔레그램 등 일일 리포트 발송 이력 (`(report_date, channel)` 유니크)
8. `batch_runs` — 배치 실행별 수집·분석 건수 및 예상 비용 기록
9. `daily_cost_ledger` — KST 일별 수집/LLM 호출 상한 및 비용 차단기 (`date_kst` 유니크)

## 실행 및 검증

```bash
docker compose up -d
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tests/verify_phase0.py
```
