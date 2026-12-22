# TrendFlow Sourcing Studio (`trend-sourcing-mvp`)

해외/국내 숏폼 바이럴 영상 수집부터 **재생 가능한 원본 영상 + 실제 캡처 프레임 + 쿼리 증강 검색 + AI 상품/키워드/리스크 추출 + 시장성/마진 검증 + Shopify/스마트스토어 초안 생성**까지 **6단계 DAG 워크플로우(2D n8n + 3D Three.js)**로 한눈에 모니터링하는 통합 시스템입니다.

---

## 시스템 아키텍처

```text
[00 Query & Seed Hub] (사용자 텍스트 증강 + 트렌드 시드 + 채널 피드)
          │
          ├──▶ [01A YouTube Shorts] (채널 피드 + ytsearch 키워드 검색, $0)
          ├──▶ [01B TikTok Trending] (Apify 토큰 연동 / 공개 URL 폴백)
          └──▶ [01C Instagram Reels] (Apify 해시태그 스크래퍼)
                    │
                    ▼
           [02 Viral & Trend Filter] (중복 제거 · 조회수 속도 · 채널 중앙값 Outlier)
                    │
                    ▼
           [03 Smart Frame Capture] (Browser <video> / 720p MP4 / sb0 폴백 + phash)
                    │
                    ▼
           [04 AI Keyword & Risk] (Gemini/Ollama/Heuristic · KC/식약처/IP 태깅)
                    │
                    ▼
           [05 Market & Margin] (네이버 쇼핑 포화도 · 25~30% 마진 매입가 상한)
                    │
         ┌──────────┴──────────┐
         ▼                     ▼
[06A Shopify Draft]    [06B SmartStore Draft]
(Admin API JSON)       (Commerce API WAIT JSON)
```

---

## 폴더 구성

- **`orchestrator/`** — 통합 6단계 DAG 오케스트레이터 + FastAPI 제어 서버 + **2D n8n / 3D Three.js 웹 스튜디오**
- **`trend-scout/`** — Phase 0 기반 (Docker MongoDB 8.0, 9개 컬렉션·유니크/TTL 인덱스, `BudgetGuard`)
- **`shorts_radar/`** — 초기 경량 MVP (`run_sample.py`, `sample.html`, `radar.db`)
- **`start_studio.bat`** — Windows 원클릭 실행 스크립트

---

## 빠른 실행

### Windows (CMD / 더블클릭)
1. `git pull` 후 폴더 안의 **`start_studio.bat`** 더블클릭
   또는 CMD에서:
   ```cmd
   cd orchestrator
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\python run_server.py
   ```
2. 브라우저에서 **`http://127.0.0.1:8766`** 접속

### macOS / Linux
```bash
cd orchestrator
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run_server.py
```

### 헤드리스 자동 실행 (스케줄러 / cron)
```bash
python orchestrator/run_pipeline.py --mode full --queries "자취 주방 정리템,desk gadget" --capture-mode browser
```

---

## 비용 통제 구조 (실측 기준)

| 단계 | 기본 (무료 MVP) | 확장 (API 연동 시) |
|---|---|---|
| Query 증강 + YouTube 검색/채널 | **$0.00** (규칙 증강 + `yt-dlp`) | **$0.00** (YouTube Data API 10,000u/일 무료) |
| Frame Capture | **$0.00** (`browser` / `yt-dlp` / `sb0`) | **$0.00** |
| Keyword & Risk 추출 | **$0.00** (Heuristic / Ollama 로컬) | ~$0.36/월 (Gemini 2.5 Flash-Lite, 30건/일) |
| Market Saturation | **$0.00** (휴리스틱 + 검색 링크) | **$0.00** (Naver Search API 25,000/일 무료) |
| TikTok / Instagram | **$0.00** (미설정 시 자동 Skip) | $5 무료 크레딧 테스트 → 약 $19~30/월 |
| Shopify / SmartStore Draft | **$0.00** (DRY-RUN JSON 초안) | **$0.00** (API 자체 무료) |
