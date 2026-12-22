from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.models import ReviewDecision
from core.pipeline import WorkflowOrchestrator
from core.query_engine import augment_queries, load_yaml_safe
from core.storage import UnifiedStore
from core.store_adapters import build_shopify_draft, build_smartstore_draft

logger = logging.getLogger(__name__)

ORCH_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ORCH_ROOT.parent
CONFIG_PATH = ORCH_ROOT / "config" / "workflow.yaml"
STORAGE_DIR = ORCH_ROOT / "storage"
WEB_DIR = ORCH_ROOT / "web"

load_dotenv(REPO_ROOT / "trend-scout" / ".env")
load_dotenv(ORCH_ROOT / ".env", override=True)

cfg = load_yaml_safe(CONFIG_PATH)
store = UnifiedStore(STORAGE_DIR)
orchestrator = WorkflowOrchestrator(store, cfg)

# Seed existing shorts_radar data if orchestrator store is empty on first launch
legacy_db = REPO_ROOT / "shorts_radar" / "storage" / "radar.db"
legacy_frames = REPO_ROOT / "shorts_radar" / "storage" / "frames"
if not legacy_db.exists():
    alt_db = Path("/home/antigravity/shorts_radar/storage/radar.db")
    if alt_db.exists():
        legacy_db = alt_db
        legacy_frames = Path("/home/antigravity/shorts_radar/storage/frames")

if not store.list_videos() and legacy_db.exists():
    cnt = store.import_legacy_radar(legacy_db, legacy_frames)
    logger.info("[boot] Imported %d items from legacy shorts_radar DB", cnt)


def _hydrate_dag_from_store() -> None:
    """Populate initial DAG node counters, statuses, and active edges from persisted DB state."""
    candidates = store.list_candidates()
    if not candidates:
        return
    latest_plan = store.get_latest_query_plan()
    drafts = store.list_store_drafts()
    latest_runs = store.list_runs(limit=1)
    if latest_runs:
        orchestrator.active_run = latest_runs[0]

    yt_cnt = sum(1 for c in candidates if c.video.platform == "youtube")
    tt_cnt = sum(1 for c in candidates if c.video.platform == "tiktok")
    ig_cnt = sum(1 for c in candidates if c.video.platform == "instagram")
    passed_cnt = sum(1 for c in candidates if c.video.passed_filter)
    cap_videos = [c for c in candidates if c.capture and c.capture.frames]
    total_frames = sum(len(c.capture.frames) for c in cap_videos if c.capture)
    ext_cnt = sum(1 for c in candidates if c.extraction)
    phys_cnt = sum(1 for c in candidates if c.extraction and c.extraction.is_physical_product)
    mkt_cnt = sum(1 for c in candidates if c.market)
    sh_cnt = sum(1 for d in drafts if d.store == "shopify")
    ss_cnt = sum(1 for d in drafts if d.store == "smartstore")
    q_cnt = len(latest_plan.queries) if latest_plan else 0
    in_q = len(latest_plan.user_inputs) if latest_plan else 0
    llm_cost = sum(c.extraction.estimated_cost_usd for c in candidates if c.extraction)

    updates = {
        "query_hub": ("completed" if q_cnt else "idle", in_q, q_cnt, 0.0, f"{q_cnt}개 플랫폼별 검색/해시태그 쿼리 준비됨"),
        "collect_yt": ("completed" if yt_cnt else "idle", q_cnt, yt_cnt, 0.0, f"YouTube Shorts {yt_cnt}건 확보 (비용 $0)"),
        "collect_tt": ("completed" if tt_cnt else "skipped", 0, tt_cnt, 0.0, f"TikTok {tt_cnt}건" if tt_cnt else "APIFY_TOKEN 미설정 — 건너뜀"),
        "collect_ig": ("completed" if ig_cnt else "skipped", 0, ig_cnt, 0.0, f"Instagram {ig_cnt}건" if ig_cnt else "APIFY_TOKEN 미설정 — 건너뜀"),
        "viral_filter": ("completed" if candidates else "idle", len(candidates), passed_cnt or len(cap_videos), 0.0, f"{len(candidates)}건 스코어링 → 상위 {passed_cnt or len(cap_videos)}건 통과"),
        "capture": ("completed" if total_frames else "idle", len(cap_videos), total_frames, 0.0, f"{len(cap_videos)}개 영상에서 총 {total_frames}장 캡처 완료"),
        "extract": ("completed" if ext_cnt else "idle", ext_cnt, phys_cnt, llm_cost, f"{ext_cnt}건 분석 → 실물 상품 후보 {phys_cnt}건"),
        "market_match": ("completed" if mkt_cnt else "idle", mkt_cnt, phys_cnt, 0.0, "네이버 검색 링크 및 25~30% 마진 상한 산출"),
        "draft_shopify": ("completed" if sh_cnt else "idle", phys_cnt, sh_cnt, 0.0, f"Shopify Admin API 초안 {sh_cnt}건 (DRY-RUN)"),
        "draft_smartstore": ("completed" if ss_cnt else "idle", phys_cnt, ss_cnt, 0.0, f"SmartStore WAIT 초안 {ss_cnt}건 (DRY-RUN)"),
    }
    for n in orchestrator.nodes:
        if n.id in updates:
            st, inc, outc, cost, msg = updates[n.id]
            n.status = st  # type: ignore[assignment]
            n.in_count = inc
            n.out_count = outc
            n.cost_usd = round(cost, 6)
            n.last_message = msg

    active_edges = {
        "e_hub_yt": q_cnt > 0,
        "e_yt_f": yt_cnt > 0,
        "e_tt_f": tt_cnt > 0,
        "e_ig_f": ig_cnt > 0,
        "e_f_cap": len(cap_videos) > 0,
        "e_cap_ext": ext_cnt > 0,
        "e_ext_mkt": mkt_cnt > 0,
        "e_mkt_sh": sh_cnt > 0,
        "e_mkt_ss": ss_cnt > 0,
    }
    for e in orchestrator.edges:
        e.active = active_edges.get(e.id, False)


_hydrate_dag_from_store()

app = FastAPI(title="TrendFlow Sourcing Studio", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount captured frame images and static web assets
app.mount("/media/frames", StaticFiles(directory=str(store.frames_root)), name="frames")
app.mount("/css", StaticFiles(directory=str(WEB_DIR / "css")), name="css")
app.mount("/js", StaticFiles(directory=str(WEB_DIR / "js")), name="js")
app.mount("/vendor", StaticFiles(directory=str(WEB_DIR / "vendor")), name="vendor")

_run_lock = threading.Lock()


class QueryAugmentRequest(BaseModel):
    user_queries: list[str]
    include_channels: bool = True
    use_llm: bool = False


class RunPipelineRequest(BaseModel):
    mode: str = "reanalyze"          # "full" | "reanalyze" | "demo_replay"
    user_queries: Optional[list[str]] = None
    include_channels: bool = True
    use_llm_expander: bool = False
    capture_mode: str = "yt-dlp"
    tagger_mode: str = "auto"
    max_search_queries: int = 3
    max_capture_items: int = 6
    min_views: Optional[int] = None
    min_outlier_ratio: Optional[float] = None
    max_age_hours: Optional[int] = None


class DecisionRequest(BaseModel):
    decision: ReviewDecision
    note: str = ""


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/state")
def get_state():
    candidates = store.list_candidates()
    drafts = store.list_store_drafts()
    latest_plan = store.get_latest_query_plan()
    today_cost = store.get_today_cost()
    runs = store.list_runs(limit=10)
    env_status = {
        "mongodb_connected": store.backend == "mongodb",
        "gemini_key": bool(os.getenv("GEMINI_API_KEY")),
        "apify_token": bool(os.getenv("APIFY_TOKEN")),
        "naver_search_api": bool(os.getenv("NAVER_CLIENT_ID") and os.getenv("NAVER_CLIENT_SECRET")),
        "shopify_api": bool(os.getenv("SHOPIFY_STORE_DOMAIN") and os.getenv("SHOPIFY_ACCESS_TOKEN")),
        "smartstore_api": bool(os.getenv("NAVER_COMMERCE_CLIENT_ID") and os.getenv("NAVER_COMMERCE_CLIENT_SECRET")),
    }
    return {
        "project": cfg.get("project", {}),
        "storage_backend": store.backend,
        "env_status": env_status,
        "workflow_config": {
            "default_user_queries": cfg.get("discovery", {}).get("default_user_queries", []),
            "trend_queries": cfg.get("discovery", {}).get("trend_queries", []),
            "filter": cfg.get("filter", {}),
            "capture": cfg.get("capture", {}),
            "extraction": cfg.get("extraction", {}),
            "budget": cfg.get("budget", {}),
        },
        "dag": {
            "nodes": [n.model_dump() for n in orchestrator.nodes],
            "edges": [e.model_dump() for e in orchestrator.edges],
        },
        "active_run": orchestrator.active_run.model_dump() if orchestrator.active_run else None,
        "latest_query_plan": latest_plan.model_dump() if latest_plan else None,
        "candidates": [c.model_dump() for c in candidates],
        "drafts": [d.model_dump() for d in drafts],
        "cost_today": today_cost,
        "runs": [r.model_dump() for r in runs],
        "logs": orchestrator.logs[-60:],
    }


@app.post("/api/queries/augment")
def preview_query_augmentation(req: QueryAugmentRequest):
    trend_seeds = list(cfg.get("discovery", {}).get("trend_queries", []))
    plan = augment_queries(
        user_inputs=req.user_queries,
        trend_seeds=trend_seeds,
        include_channels=req.include_channels,
        use_llm=req.use_llm,
    )
    store.save_query_plan(plan)
    return plan.model_dump()


@app.post("/api/pipeline/run")
def trigger_pipeline(req: RunPipelineRequest):
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="파이프라인이 이미 실행 중입니다.")

    filter_overrides: dict[str, Any] = {}
    if req.min_views is not None:
        filter_overrides["min_views"] = req.min_views
    if req.min_outlier_ratio is not None:
        filter_overrides["min_outlier_ratio"] = req.min_outlier_ratio
    if req.max_age_hours is not None:
        filter_overrides["max_age_hours"] = req.max_age_hours

    def _worker():
        try:
            orchestrator.run(
                mode=req.mode,
                user_queries=req.user_queries,
                include_channels=req.include_channels,
                use_llm_expander=req.use_llm_expander,
                capture_mode=req.capture_mode,
                tagger_mode=req.tagger_mode,
                filter_overrides=filter_overrides,
                max_search_queries=req.max_search_queries,
                max_capture_items=req.max_capture_items,
            )
        finally:
            _run_lock.release()

    threading.Thread(target=_worker, daemon=True).start()
    return {"accepted": True, "mode": req.mode}


@app.post("/api/candidates/{candidate_key}/decision")
def update_decision(candidate_key: str, req: DecisionRequest):
    store.set_decision(candidate_key, req.decision, req.note)
    candidates = {c.candidate_key: c for c in store.list_candidates()}
    target = candidates.get(candidate_key)
    drafts_updated = []
    if target and req.decision == "approved":
        sh = build_shopify_draft(target, cfg)
        ss = build_smartstore_draft(target, cfg)
        store.save_store_draft(sh)
        store.save_store_draft(ss)
        drafts_updated = [sh.model_dump(), ss.model_dump()]
    return {"ok": True, "candidate_key": candidate_key, "decision": req.decision, "drafts": drafts_updated}


@app.post("/api/candidates/{candidate_key}/drafts")
def create_drafts_for_candidate(candidate_key: str):
    candidates = {c.candidate_key: c for c in store.list_candidates()}
    target = candidates.get(candidate_key)
    if not target:
        raise HTTPException(status_code=404, detail="후보 상품을 찾을 수 없습니다.")
    sh = build_shopify_draft(target, cfg)
    ss = build_smartstore_draft(target, cfg)
    store.save_store_draft(sh)
    store.save_store_draft(ss)
    return {"shopify": sh.model_dump(), "smartstore": ss.model_dump()}


@app.get("/api/drafts")
def list_drafts(store_filter: Optional[str] = Query(None, alias="store")):
    return {"drafts": [d.model_dump() for d in store.list_store_drafts(store=store_filter)]}


@app.get("/api/stream")
async def sse_stream():
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def listener(payload: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, payload)

    orchestrator.subscribe(listener)

    async def event_gen():
        try:
            yield f"data: {json.dumps({'type': 'connected'}, ensure_ascii=False)}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            orchestrator.unsubscribe(listener)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
