# trend-sourcing-mvp

숏폼 트렌드 탐색 및 소싱 파이프라인 MVP 모노레포입니다.

## 구성

1. **`trend-scout/`** — Phase 0 기반 (로컬 Docker MongoDB 8.0, 9개 컬렉션·유니크/TTL 인덱스, 일일 비용 차단기 `BudgetGuard`, 배치 이력 추적 `BatchRunTracker`)
2. **`shorts_radar/`** — 20/30대 타깃 숏폼(YouTube Shorts / Instagram Reels / TikTok) 바이럴 감시 MVP (`yt-dlp`·Apify 수집 → SQLite 스냅샷/Outlier 필터 → 키프레임 추출(`yt-dlp` / `browser`) → VLM 훅 태깅(`ollama` / `gemini` / `none`) → 단일 HTML 리포트)

---

## 로컬 실행 가이드

### 1) `trend-scout` (MongoDB Phase 0)
```bash
cd trend-scout
cp .env.example .env
docker compose up -d
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tests/verify_phase0.py
```

### 2) `shorts_radar` (숏폼 바이럴 레이더 MVP)
```bash
cd shorts_radar
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium   # --capture-mode browser 사용 시 최초 1회

# 스모크 테스트 (브라우저 <video> 캡처 모드)
.venv/bin/python run_sample.py --platforms youtube --tagger none --limit 3 --capture-mode browser

# 또는 yt-dlp MP4 추출 모드 (ffmpeg 설치 필요)
.venv/bin/python run_sample.py --platforms youtube --tagger none --limit 3 --capture-mode yt-dlp
```
