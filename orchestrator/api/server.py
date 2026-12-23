from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.commerce_sources import (
    CURATED_RESEARCH_LAUNCHPAD,
    fetch_naver_datalab_insights,
    normalize_commerce_imports,
)
from core.models import ReviewDecision
from core.pipeline import WorkflowOrchestrator
from core.platform_benchmarks import build_platform_intel_report
from core.query_engine import augment_queries, load_yaml_safe
from core.storage import UnifiedStore
from core.store_adapters import build_shopify_draft, build_smartstore_draft
from core.validation_lab import (
    MetaAdRef,
    ReviewPainItem,
    SkuHypothesis,
    ValidationLabStore,
    ValidationProject,
    analyze_reviews,
    build_meta_ad_links,
    build_starter_sample_project,
    export_project_csvs,
    generate_hypothesis_drafts,
    parse_bulk_reviews,
    summarize_pain_points,
)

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
val_store = ValidationLabStore(STORAGE_DIR)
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
    com_cnt = sum(1 for c in candidates if c.video.platform == "commerce")
    blocked_cnt = sum(1 for c in candidates if c.video.agency_blocked)
    passed_cnt = sum(1 for c in candidates if c.video.passed_filter and not c.video.agency_blocked)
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
        "query_hub": ("completed" if q_cnt else "idle", in_q, q_cnt, 0.0, f"{q_cnt}개 구매의도 검색/해시태그 쿼리 준비됨"),
        "collect_yt": ("completed" if yt_cnt else "idle", q_cnt, yt_cnt, 0.0, f"YouTube Shorts {yt_cnt}건 확보 (비용 $0)"),
        "collect_tt": ("completed" if tt_cnt else "skipped", 0, tt_cnt, 0.0, f"TikTok {tt_cnt}건" if tt_cnt else "APIFY_TOKEN 미설정 — 건너뜀"),
        "collect_ig": ("completed" if ig_cnt else "skipped", 0, ig_cnt, 0.0, f"Instagram {ig_cnt}건" if ig_cnt else "APIFY_TOKEN 미설정 / Muse 브릿지 대기"),
        "collect_commerce": ("completed" if com_cnt else "skipped", 0, com_cnt, 0.0, f"커머스 시드 {com_cnt}건 유입" if com_cnt else "커머스 시드 0건 — 런치패드/JSON 가져오기 가능"),
        "viral_filter": ("completed" if candidates else "idle", len(candidates), passed_cnt, 0.0, f"기획사 {blocked_cnt}건 차단 · 구매의도 통과 {passed_cnt}건"),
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
        "e_hub_com": com_cnt > 0,
        "e_yt_f": yt_cnt > 0,
        "e_tt_f": tt_cnt > 0,
        "e_ig_f": ig_cnt > 0,
        "e_com_f": com_cnt > 0,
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

_run_lock = threading.Lock()


class QueryAugmentRequest(BaseModel):
    user_queries: list[str]
    include_channels: bool = True
    use_llm: bool = False
    gemini_model: Optional[str] = None


class RunPipelineRequest(BaseModel):
    mode: str = "reanalyze"          # "full" | "reanalyze" | "demo_replay"
    user_queries: Optional[list[str]] = None
    include_channels: bool = True
    use_llm_expander: bool = False
    capture_mode: str = "yt-dlp"
    tagger_mode: str = "auto"
    gemini_model: Optional[str] = None
    max_search_queries: int = 3
    max_capture_items: int = 6
    min_views: Optional[int] = None
    min_outlier_ratio: Optional[float] = None
    max_age_hours: Optional[int] = None
    max_channel_subs: Optional[int] = None
    min_purchase_intent_score: Optional[float] = None
    fetch_buyer_comments: Optional[bool] = None


class CommerceImportRequest(BaseModel):
    items: list[dict[str, Any]]


class DecisionRequest(BaseModel):
    decision: ReviewDecision
    note: str = ""


class DeepResearchRequest(BaseModel):
    topic: str
    prompt: Optional[str] = None
    agent_id: str = "deep-research-preview-04-2026"
    candidate_key: Optional[str] = None


class MuseReelItem(BaseModel):
    url: str
    author: str = ""
    title: str = ""
    caption: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    saves: int = 0
    posted_at: str = ""
    matched_query: str = "muse_app"


class MuseImportRequest(BaseModel):
    items: list[MuseReelItem]


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/state")
def get_state():
    from core.gemini_models import GEMINI_MODELS

    candidates = store.list_candidates()
    drafts = store.list_store_drafts()
    latest_plan = store.get_latest_query_plan()
    today_cost = store.get_today_cost()
    runs = store.list_runs(limit=10)
    research_jobs = store.list_research_jobs(limit=15)
    env_status = {
        "mongodb_connected": store.backend == "mongodb",
        "gemini_key": bool(os.getenv("GEMINI_API_KEY")),
        "apify_token": bool(os.getenv("APIFY_TOKEN")),
        "muse_bridge_token": bool(os.getenv("MUSE_BRIDGE_TOKEN")),
        "naver_search_api": bool(os.getenv("NAVER_CLIENT_ID") and os.getenv("NAVER_CLIENT_SECRET")),
        "shopify_api": bool(os.getenv("SHOPIFY_STORE_DOMAIN") and os.getenv("SHOPIFY_ACCESS_TOKEN")),
        "smartstore_api": bool(os.getenv("NAVER_COMMERCE_CLIENT_ID") and os.getenv("NAVER_COMMERCE_CLIENT_SECRET")),
    }
    return {
        "project": cfg.get("project", {}),
        "storage_backend": store.backend,
        "env_status": env_status,
        "gemini_models": GEMINI_MODELS,
        "commerce_launchpad": CURATED_RESEARCH_LAUNCHPAD,
        "platform_intel_summary": build_platform_intel_report(candidates)["summary"],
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
        "research_jobs": [j.model_dump() for j in research_jobs],
        "cost_today": today_cost,
        "runs": [r.model_dump() for r in runs],
        "logs": orchestrator.logs[-60:],
    }


@app.post("/api/queries/augment")
def preview_query_augmentation(req: QueryAugmentRequest):
    trend_seeds = list(cfg.get("discovery", {}).get("trend_queries", []))
    model_id = req.gemini_model or cfg.get("extraction", {}).get("gemini_model", "gemini-3.5-flash-lite")
    plan = augment_queries(
        user_inputs=req.user_queries,
        trend_seeds=trend_seeds,
        include_channels=req.include_channels,
        use_llm=req.use_llm,
        gemini_model=model_id,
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
    if req.max_channel_subs is not None:
        filter_overrides["max_channel_subs"] = req.max_channel_subs
    if req.min_purchase_intent_score is not None:
        filter_overrides["min_purchase_intent_score"] = req.min_purchase_intent_score
    if req.fetch_buyer_comments is not None:
        filter_overrides["fetch_buyer_comments"] = req.fetch_buyer_comments

    def _worker():
        try:
            orchestrator.run(
                mode=req.mode,
                user_queries=req.user_queries,
                include_channels=req.include_channels,
                use_llm_expander=req.use_llm_expander,
                capture_mode=req.capture_mode,
                tagger_mode=req.tagger_mode,
                gemini_model=req.gemini_model,
                filter_overrides=filter_overrides,
                max_search_queries=req.max_search_queries,
                max_capture_items=req.max_capture_items,
            )
        finally:
            _run_lock.release()

    threading.Thread(target=_worker, daemon=True).start()
    return {"accepted": True, "mode": req.mode, "gemini_model": req.gemini_model}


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


# ---------------------------------------------------------------------------
# Gemini Deep Research Agent (Interactions API, async background jobs)
# ---------------------------------------------------------------------------
@app.get("/api/research/deep")
def list_deep_research_jobs():
    return {"jobs": [j.model_dump() for j in store.list_research_jobs(limit=20)]}


@app.post("/api/research/deep")
def launch_deep_research(req: DeepResearchRequest):
    from core.gemini_models import start_deep_research
    from core.models import DeepResearchJob

    prompt = req.prompt or (
        f"당신은 한국 스마트스토어·Shopify 이커머스 소싱 리서치 전문가입니다.\n"
        f"주제/상품: '{req.topic}'\n"
        "아래 항목을 출처와 함께 한국어 마크다운 리포트로 조사해 주세요:\n"
        "1. 해외(미국/틱톡/아마존) 바이럴 수요와 유행 배경\n"
        "2. 한국 스마트스토어·쿠팡 국내 진입 포화도 및 주요 경쟁 가격대\n"
        "3. 1688/알리익스프레스 도매 추정 원가와 25~30% 마진 확보 가능성\n"
        "4. KC인증 / 식약처 / 지식재산권(디자인·상표) 리스크 체크리스트\n"
        "5. 최종 소싱 추천 여부(추천/보류/제외)와 핵심 검색 키워드 5개"
    )
    try:
        started = start_deep_research(prompt=prompt, agent_id=req.agent_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Deep Research 호출 실패: {exc}") from exc

    job = DeepResearchJob(
        interaction_id=started["interaction_id"],
        agent_id=started["agent_id"],
        candidate_key=req.candidate_key,
        topic=req.topic,
        prompt=prompt,
        status=started["status"],
        estimated_cost_usd=started["estimated_cost_usd"],
    )
    store.save_research_job(job)
    store.record_cost(llm_calls=1, cost_usd=job.estimated_cost_usd, category="deep_research")
    orchestrator._log("extract", "info", f"Deep Research 시작 ({job.agent_id}): {job.topic}")
    return job.model_dump()


@app.get("/api/research/deep/{interaction_id}")
def poll_deep_research_job(interaction_id: str):
    from core.gemini_models import poll_deep_research
    from core.models import utc_now_iso

    job = store.get_research_job(interaction_id)
    if not job:
        raise HTTPException(status_code=404, detail="리서치 작업을 찾을 수 없습니다.")
    if job.status in ("completed", "failed", "cancelled"):
        return job.model_dump()

    try:
        res = poll_deep_research(interaction_id)
        job.status = res["status"]
        if res["report_markdown"]:
            job.report_markdown = res["report_markdown"]
        if res["error"]:
            job.error = res["error"]
        job.updated_at = utc_now_iso()
        store.save_research_job(job)
        if job.status == "completed":
            orchestrator._log("extract", "info", f"Deep Research 완료: {job.topic}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"상태 조회 실패: {exc}") from exc
    return job.model_dump()


@app.post("/api/research/deep/{interaction_id}/cancel")
def cancel_deep_research_job(interaction_id: str):
    from core.gemini_models import cancel_deep_research
    from core.models import utc_now_iso

    job = store.get_research_job(interaction_id)
    if not job:
        raise HTTPException(status_code=404, detail="리서치 작업을 찾을 수 없습니다.")
    try:
        res = cancel_deep_research(interaction_id)
        job.status = res["status"]
        job.updated_at = utc_now_iso()
        store.save_research_job(job)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"취소 실패: {exc}") from exc
    return job.model_dump()


# ---------------------------------------------------------------------------
# Meta Muse (뮤즈앱) Instagram Bridge: JSON Import + Lightweight MCP Endpoint
# ---------------------------------------------------------------------------
def _ingest_muse_items(items: list[MuseReelItem]) -> dict[str, Any]:
    import hashlib
    import re
    from datetime import datetime
    from core.models import VideoItem

    imported = 0
    updated = 0
    ingested_ids: list[str] = []
    for raw in items:
        url = raw.url.strip()
        if not url:
            continue
        m = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", url)
        item_id = m.group(1) if m else hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
        upload_ts = 0
        if raw.posted_at:
            try:
                upload_ts = int(datetime.fromisoformat(raw.posted_at.replace("Z", "+00:00")).timestamp())
            except ValueError:
                upload_ts = 0

        embed_url = f"https://www.instagram.com/reel/{item_id}/embed" if m else ""
        title_txt = (raw.title or raw.caption or item_id).strip()[:160]
        video = VideoItem(
            platform="instagram",
            item_id=item_id,
            url=url,
            embed_url=embed_url,
            author=(raw.author or "instagram_muse").lstrip("@"),
            title=title_txt,
            description=(raw.caption or raw.title or "")[:600],
            views=max(int(raw.views or 0), 0),
            likes=max(int(raw.likes or 0), 0),
            comments=max(int(raw.comments or 0) + int(raw.saves or 0), 0),
            upload_ts=upload_ts,
            stream="muse_import",
            matched_query=raw.matched_query or "muse_app",
        )
        if store.upsert_video(video):
            imported += 1
        else:
            updated += 1
        ingested_ids.append(item_id)

    _hydrate_dag_from_store()
    orchestrator._log(
        "collect_ig",
        "info",
        f"Meta Muse 인스타 릴스 유입 완료: 신규 {imported}건, 갱신 {updated}건",
    )
    return {"imported": imported, "updated": updated, "item_ids": ingested_ids}


@app.post("/api/instagram/import")
def import_instagram_from_muse(req: MuseImportRequest):
    return _ingest_muse_items(req.items)


@app.post("/api/muse/mcp")
async def muse_mcp_endpoint(request: Request):
    """
    Minimal MCP (JSON-RPC 2.0) server endpoint for connecting TrendFlow to Meta Muse
    (Settings > Connectors). Requires MUSE_BRIDGE_TOKEN if configured.
    """
    expected_token = os.getenv("MUSE_BRIDGE_TOKEN")
    if expected_token:
        auth = request.headers.get("authorization", "")
        if auth != f"Bearer {expected_token}":
            raise HTTPException(status_code=401, detail="Invalid MUSE_BRIDGE_TOKEN")

    body = await request.json()
    rpc_id = body.get("id")
    method = body.get("method", "")
    params = body.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "trendflow-sourcing-studio", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "tools": [
                    {
                        "name": "ingest_instagram_reels",
                        "description": "Import Instagram Reels discovered by Meta Muse into TrendFlow Sourcing Studio.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "url": {"type": "string"},
                                            "author": {"type": "string"},
                                            "title": {"type": "string"},
                                            "caption": {"type": "string"},
                                            "views": {"type": "integer"},
                                            "likes": {"type": "integer"},
                                            "comments": {"type": "integer"},
                                            "saves": {"type": "integer"},
                                            "posted_at": {"type": "string"},
                                        },
                                        "required": ["url"],
                                    },
                                }
                            },
                            "required": ["items"],
                        },
                    },
                    {
                        "name": "get_sourcing_candidates",
                        "description": "List top sourcing product candidates currently in TrendFlow Studio.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"limit": {"type": "integer", "default": 10}},
                        },
                    },
                ]
            },
        }
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "ingest_instagram_reels":
            parsed = [MuseReelItem(**x) for x in (args.get("items") or [])]
            res = _ingest_muse_items(parsed)
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]},
            }
        if name == "get_sourcing_candidates":
            limit = int(args.get("limit", 10))
            cands = store.list_candidates()[:limit]
            summary = [
                {
                    "key": c.candidate_key,
                    "title": c.video.title,
                    "url": c.video.url,
                    "views": c.video.views,
                    "decision": c.decision,
                    "product_ko": c.extraction.product_name_ko if c.extraction else "",
                }
                for c in cands
            ]
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"content": [{"type": "text", "text": json.dumps(summary, ensure_ascii=False)}]},
            }
        return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}

    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}}


# ---------------------------------------------------------------------------
# Commerce Signal Channels: Launchpad, Naver DataLab API, Manual JSON Import
# ---------------------------------------------------------------------------
@app.get("/api/commerce/launchpad")
def get_commerce_launchpad():
    return {"launchpad": CURATED_RESEARCH_LAUNCHPAD}


@app.get("/api/commerce/datalab")
def get_commerce_datalab(ages: str = Query("20,30,40")):
    age_list = [a.strip() for a in ages.split(",") if a.strip()]
    return fetch_naver_datalab_insights(ages=age_list or ["20", "30", "40"])


@app.post("/api/commerce/import")
def import_commerce_signals(req: CommerceImportRequest):
    normalized = normalize_commerce_imports(req.items)
    imported = 0
    updated = 0
    item_ids: list[str] = []
    for item in normalized:
        if store.upsert_video(item):
            imported += 1
        else:
            updated += 1
        item_ids.append(item.item_id)

    _hydrate_dag_from_store()
    orchestrator._log(
        "collect_commerce",
        "info",
        f"커머스 시그널 유입 완료: 신규 {imported}건, 갱신 {updated}건",
    )
    return {"imported": imported, "updated": updated, "item_ids": item_ids}


@app.get("/api/intel/platforms")
def get_platform_intel():
    candidates = store.list_candidates()
    return build_platform_intel_report(candidates)


# ---------------------------------------------------------------------------
# Standalone Validation Lab API (Meta 30d+ Ads + 1-3★ Reviews + 3 SKU Bundle)
# Completely decoupled from video crawling pipeline (/api/pipeline/*).
# ---------------------------------------------------------------------------
class CreateValidationProjectRequest(BaseModel):
    name: str
    category_keyword: str = ""
    notes: str = ""
    seed_sample: bool = False


class BulkReviewPasteRequest(BaseModel):
    raw_text: str
    default_platform: str = "naver"
    default_product: str = ""
    default_rating: int = 2


class AnalyzeValidationRequest(BaseModel):
    use_llm: bool = False
    gemini_model: str = "gemini-3.5-flash-lite"
    generate_hypotheses: bool = True


def _serialize_val_project(proj: ValidationProject) -> dict[str, Any]:
    refreshed = proj.refresh_all()
    return {
        **refreshed.model_dump(),
        "pain_summary": summarize_pain_points(refreshed.reviews),
        "meta_links": build_meta_ad_links(refreshed.category_keyword or refreshed.name),
    }


@app.get("/api/validation/projects")
def list_validation_projects():
    projects = val_store.list_projects()
    return {"projects": [_serialize_val_project(p) for p in projects]}


@app.post("/api/validation/projects")
def create_validation_project(req: CreateValidationProjectRequest):
    if req.seed_sample:
        proj = val_store.save_project(build_starter_sample_project())
    else:
        name = req.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="프로젝트 이름을 입력해 주세요.")
        proj = val_store.save_project(
            ValidationProject(
                name=name,
                category_keyword=(req.category_keyword or name).strip(),
                notes=req.notes.strip(),
            )
        )
    return _serialize_val_project(proj)


@app.get("/api/validation/projects/{project_id}")
def get_validation_project(project_id: str):
    proj = val_store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    return _serialize_val_project(proj)


@app.put("/api/validation/projects/{project_id}")
def update_validation_project(project_id: str, payload: dict[str, Any]):
    existing = val_store.get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    merged = {**existing.model_dump(), **payload, "project_id": project_id}
    try:
        updated = ValidationProject.model_validate(merged)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"잘못된 데이터 형식: {exc}") from exc
    saved = val_store.save_project(updated)
    return _serialize_val_project(saved)


@app.delete("/api/validation/projects/{project_id}")
def delete_validation_project(project_id: str):
    ok = val_store.delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    return {"deleted": True, "project_id": project_id}


@app.post("/api/validation/projects/{project_id}/reviews/bulk")
def bulk_add_validation_reviews(project_id: str, req: BulkReviewPasteRequest):
    proj = val_store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    plat = req.default_platform if req.default_platform in ("naver", "coupang", "other") else "naver"
    added = parse_bulk_reviews(
        req.raw_text,
        default_platform=plat,  # type: ignore[arg-type]
        default_product=req.default_product.strip(),
        default_rating=max(1, min(5, int(req.default_rating or 2))),
    )
    if not added:
        raise HTTPException(status_code=400, detail="파싱할 리뷰 문장이 없습니다.")
    proj.reviews.extend(added)
    saved = val_store.save_project(proj)
    return {"added_count": len(added), "project": _serialize_val_project(saved)}


@app.post("/api/validation/projects/{project_id}/analyze")
def analyze_validation_project(project_id: str, req: AnalyzeValidationRequest):
    proj = val_store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    analyzed, summary = analyze_reviews(
        proj.reviews,
        use_llm=req.use_llm,
        gemini_model=req.gemini_model,
    )
    proj.reviews = analyzed
    if req.generate_hypotheses:
        proj.hypotheses = generate_hypothesis_drafts(proj)
    saved = val_store.save_project(proj)
    return {"engine_used": summary.get("engine_used", "rule_local"), "project": _serialize_val_project(saved)}


@app.get("/api/validation/projects/{project_id}/export/{tab}")
def export_validation_csv(project_id: str, tab: str):
    proj = val_store.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="검증 프로젝트를 찾을 수 없습니다.")
    csvs = export_project_csvs(proj)
    fname = f"{tab}.csv"
    if fname not in csvs:
        raise HTTPException(status_code=400, detail="tab은 meta_ads, reviews, hypotheses 중 하나여야 합니다.")
    return Response(
        content=csvs[fname].encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{project_id}_{fname}"'},
    )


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
