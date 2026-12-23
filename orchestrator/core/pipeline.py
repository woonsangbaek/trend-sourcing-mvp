from __future__ import annotations

import logging
import statistics
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

from core.capture import capture_video_frames
from core.commerce_sources import fetch_naver_datalab_insights
from core.discovery import (
    collect_instagram,
    collect_tiktok,
    collect_youtube_channels,
    collect_youtube_search,
)
from core.extraction import extract_product_and_hooks
from core.intent_scorer import (
    analyze_comments_for_intent,
    fetch_top_comments,
    score_purchase_intent,
)
from core.market_matcher import check_domestic_market
from core.models import (
    DAGEdgeSpec,
    DAGNodeSpec,
    ProductCandidate,
    QueryPlan,
    RunSummary,
    VideoItem,
    utc_now_iso,
)
from core.query_engine import augment_queries
from core.storage import UnifiedStore
from core.store_adapters import build_shopify_draft, build_smartstore_draft

logger = logging.getLogger(__name__)

EventCallback = Callable[[dict[str, Any]], None]


def build_default_dag() -> tuple[list[DAGNodeSpec], list[DAGEdgeSpec]]:
    nodes = [
        DAGNodeSpec(
            id="query_hub",
            label="Query & Seed Hub",
            subtitle="사용자 텍스트 증강 + 트렌드 시드",
            stage=0,
            group="input",
            x=60,
            y=230,
            z=0,
        ),
        DAGNodeSpec(
            id="collect_yt",
            label="YouTube Shopping",
            subtitle="구매의도 해시태그 + 소형채널",
            stage=1,
            group="discovery",
            x=310,
            y=10,
            z=-2.4,
        ),
        DAGNodeSpec(
            id="collect_tt",
            label="TikTok Commerce",
            subtitle="Apify / 공개 URL 폴백",
            stage=1,
            group="discovery",
            x=310,
            y=142,
            z=-0.8,
        ),
        DAGNodeSpec(
            id="collect_ig",
            label="Instagram / Muse",
            subtitle="Apify / Meta Muse 브릿지",
            stage=1,
            group="discovery",
            x=310,
            y=274,
            z=0.8,
        ),
        DAGNodeSpec(
            id="collect_commerce",
            label="Commerce Signals",
            subtitle="아마존·와디즈·DataLab·광고",
            stage=1,
            group="discovery",
            x=310,
            y=406,
            z=2.4,
        ),
        DAGNodeSpec(
            id="viral_filter",
            label="Purchase Intent Filter",
            subtitle="기획사차단 · 구매링크 · 댓글",
            stage=2,
            group="scoring",
            x=575,
            y=215,
            z=0,
        ),
        DAGNodeSpec(
            id="capture",
            label="Smart Frame Capture",
            subtitle="Browser <video> / MP4 / sb0",
            stage=3,
            group="media",
            x=825,
            y=215,
            z=0,
        ),
        DAGNodeSpec(
            id="extract",
            label="AI Keyword & Risk",
            subtitle="상품명 · 키워드 · KC/식약처/IP",
            stage=4,
            group="intelligence",
            x=1075,
            y=215,
            z=0,
        ),
        DAGNodeSpec(
            id="market_match",
            label="Market & Margin",
            subtitle="네이버 포화도 · 마진 상한선",
            stage=5,
            group="catalog",
            x=1325,
            y=215,
            z=0,
        ),
        DAGNodeSpec(
            id="draft_shopify",
            label="Shopify Draft",
            subtitle="Admin API JSON 초안 생성",
            stage=6,
            group="export",
            x=1585,
            y=135,
            z=-1.3,
        ),
        DAGNodeSpec(
            id="draft_smartstore",
            label="SmartStore Draft",
            subtitle="Commerce API WAIT 초안",
            stage=6,
            group="export",
            x=1585,
            y=295,
            z=1.3,
        ),
    ]
    edges = [
        DAGEdgeSpec(id="e_hub_yt", source="query_hub", target="collect_yt", label="구매해시태그"),
        DAGEdgeSpec(id="e_hub_tt", source="query_hub", target="collect_tt", label="트렌드"),
        DAGEdgeSpec(id="e_hub_ig", source="query_hub", target="collect_ig", label="Muse/릴스"),
        DAGEdgeSpec(id="e_hub_com", source="query_hub", target="collect_commerce", label="커머스"),
        DAGEdgeSpec(id="e_yt_f", source="collect_yt", target="viral_filter"),
        DAGEdgeSpec(id="e_tt_f", source="collect_tt", target="viral_filter"),
        DAGEdgeSpec(id="e_ig_f", source="collect_ig", target="viral_filter"),
        DAGEdgeSpec(id="e_com_f", source="collect_commerce", target="viral_filter"),
        DAGEdgeSpec(id="e_f_cap", source="viral_filter", target="capture", label="Intent Top N"),
        DAGEdgeSpec(id="e_cap_ext", source="capture", target="extract", label="키프레임"),
        DAGEdgeSpec(id="e_ext_mkt", source="extract", target="market_match", label="상품/키워드"),
        DAGEdgeSpec(id="e_mkt_sh", source="market_match", target="draft_shopify", label="USD Draft"),
        DAGEdgeSpec(id="e_mkt_ss", source="market_match", target="draft_smartstore", label="KRW WAIT"),
    ]
    return nodes, edges


def score_and_filter_videos(
    videos: list[VideoItem],
    filter_cfg: dict[str, Any],
) -> tuple[list[VideoItem], list[VideoItem]]:
    """Computes channel median outlier ratio, view velocity/hr, engagement rate, and v2 purchase_intent_score."""
    now_ts = int(time.time())
    max_age_h = float(filter_cfg.get("max_age_hours", 4320))
    max_capture = int(filter_cfg.get("max_capture_items", 6))

    by_author: dict[tuple[str, str], list[int]] = defaultdict(list)
    for v in videos:
        by_author[(v.platform, v.author or "unknown")].append(max(v.views, 0))

    medians = {
        k: max(float(statistics.median(vals)), 1.0) for k, vals in by_author.items()
    }

    scored: list[VideoItem] = []
    passed: list[VideoItem] = []
    for v in videos:
        med = medians.get((v.platform, v.author or "unknown"), max(v.views, 1))
        age_h = max((now_ts - v.upload_ts) / 3600.0, 1.0) if v.upload_ts > 0 else max_age_h + 1.0
        vel = round(v.views / age_h, 2)
        outlier = round(v.views / med, 2)
        eng = round((v.likes + v.comments) / max(v.views, 1), 4)

        updated = score_purchase_intent(
            v,
            age_hours=age_h,
            velocity=vel,
            outlier=outlier,
            eng_rate=eng,
            filter_cfg=filter_cfg,
        )
        scored.append(updated)
        if updated.passed_filter and not updated.agency_blocked:
            passed.append(updated)

    passed.sort(
        key=lambda x: (
            x.purchase_intent_score,
            1 if x.has_commerce_link else 0,
            x.views_to_subs_ratio,
            x.views,
        ),
        reverse=True,
    )
    return scored, passed[:max_capture]


class WorkflowOrchestrator:
    def __init__(self, store: UnifiedStore, cfg: dict[str, Any]):
        self.store = store
        self.cfg = cfg
        self.nodes, self.edges = build_default_dag()
        self.logs: list[dict[str, Any]] = []
        self.active_run: Optional[RunSummary] = None
        self.listeners: list[EventCallback] = []

    def subscribe(self, cb: EventCallback) -> None:
        self.listeners.append(cb)

    def unsubscribe(self, cb: EventCallback) -> None:
        if cb in self.listeners:
            self.listeners.remove(cb)

    def _emit(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {"type": event_type, "ts": utc_now_iso(), **data}
        for cb in list(self.listeners):
            try:
                cb(payload)
            except Exception:
                pass

    def _log(self, node_id: str, level: str, message: str) -> None:
        entry = {"ts": utc_now_iso(), "node_id": node_id, "level": level, "message": message}
        self.logs.append(entry)
        self.logs = self.logs[-200:]
        self._emit("log", entry)

    def _set_node(
        self,
        node_id: str,
        *,
        status: Optional[str] = None,
        in_count: Optional[int] = None,
        out_count: Optional[int] = None,
        duration_ms: Optional[int] = None,
        cost_usd: Optional[float] = None,
        message: Optional[str] = None,
    ) -> None:
        for n in self.nodes:
            if n.id == node_id:
                if status is not None:
                    n.status = status  # type: ignore[assignment]
                if in_count is not None:
                    n.in_count = in_count
                if out_count is not None:
                    n.out_count = out_count
                if duration_ms is not None:
                    n.duration_ms = duration_ms
                if cost_usd is not None:
                    n.cost_usd = round(cost_usd, 6)
                if message is not None:
                    n.last_message = message
                self._emit("node_state", {"node": n.model_dump()})
                break

    def _pulse_edge(self, edge_id: str, active: bool) -> None:
        for e in self.edges:
            if e.id == edge_id:
                e.active = active
                self._emit("edge_pulse", {"edge": e.model_dump()})
                break

    def _reset_dag(self) -> None:
        self.nodes, self.edges = build_default_dag()
        self._emit(
            "dag_reset",
            {
                "nodes": [n.model_dump() for n in self.nodes],
                "edges": [e.model_dump() for e in self.edges],
            },
        )

    def run(
        self,
        *,
        mode: str = "reanalyze",
        user_queries: Optional[list[str]] = None,
        include_channels: bool = True,
        use_llm_expander: bool = False,
        capture_mode: Optional[str] = None,
        tagger_mode: Optional[str] = None,
        gemini_model: Optional[str] = None,
        filter_overrides: Optional[dict[str, Any]] = None,
        max_search_queries: int = 3,
        max_capture_items: Optional[int] = None,
    ) -> RunSummary:
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        eff_capture = capture_mode or self.cfg.get("capture", {}).get("default_mode", "yt-dlp")
        eff_tagger = tagger_mode or self.cfg.get("extraction", {}).get("default_tagger", "auto")
        eff_gemini_model = gemini_model or self.cfg.get("extraction", {}).get("gemini_model", "gemini-3.5-flash-lite")
        eff_queries = (
            user_queries
            if user_queries is not None
            else list(self.cfg.get("discovery", {}).get("default_user_queries", []))
        )
        filter_cfg = {**self.cfg.get("filter", {}), **(filter_overrides or {})}
        if max_capture_items is not None:
            filter_cfg["max_capture_items"] = int(max_capture_items)

        summary = RunSummary(
            run_id=run_id,
            mode=mode,  # type: ignore[arg-type]
            status="running",
            storage_backend=self.store.backend,
            user_queries=eff_queries,
            capture_mode=eff_capture,
            tagger_mode=eff_tagger,
            gemini_model=eff_gemini_model,
            counts={
                "queries_generated": 0,
                "videos_collected": 0,
                "videos_filtered": 0,
                "frames_captured": 0,
                "products_extracted": 0,
                "physical_products": 0,
                "market_checked": 0,
                "drafts_created": 0,
            },
            costs_usd={"discovery": 0.0, "capture": 0.0, "extraction": 0.0, "market": 0.0, "total": 0.0},
        )
        self.active_run = summary
        self.store.save_run(summary)
        self._reset_dag()
        self._emit("run_started", {"run": summary.model_dump()})

        try:
            # --------------------------------------------------------------
            # Stage 0: Query & Seed Augmentation Hub
            # --------------------------------------------------------------
            t0 = time.monotonic()
            self._set_node("query_hub", status="running", in_count=len(eff_queries), message="쿼리 증강 중...")
            trend_seeds = list(self.cfg.get("discovery", {}).get("trend_queries", []))
            plan: QueryPlan = augment_queries(
                user_inputs=eff_queries,
                trend_seeds=trend_seeds,
                include_channels=include_channels,
                use_llm=use_llm_expander,
                gemini_model=eff_gemini_model,
            )
            self.store.save_query_plan(plan)
            summary.counts["queries_generated"] = len(plan.queries)
            dt0 = int((time.monotonic() - t0) * 1000)
            self._set_node(
                "query_hub",
                status="completed",
                in_count=len(eff_queries),
                out_count=len(plan.queries),
                duration_ms=dt0,
                message=f"{plan.expander_mode} 증강 완료: {len(plan.queries)}개 쿼리 생성",
            )
            self._log("query_hub", "info", f"사용자 시드 {len(eff_queries)}개 → 총 {len(plan.queries)}개 플랫폼별 쿼리로 증강")
            self._pulse_edge("e_hub_yt", True)
            self._pulse_edge("e_hub_tt", True)
            self._pulse_edge("e_hub_ig", True)
            self._pulse_edge("e_hub_com", True)

            # --------------------------------------------------------------
            # Stage 1: Discovery (YouTube / TikTok / Instagram / Commerce)
            # --------------------------------------------------------------
            raw_pool: list[VideoItem] = []
            if mode == "full":
                # YouTube
                t1 = time.monotonic()
                yt_q_cnt = sum(1 for q in plan.queries if q.platform in ("youtube", "all"))
                self._set_node("collect_yt", status="running", in_count=yt_q_cnt, message="YouTube 구매의도 해시태그 수집 중...")
                disc_cfg = self.cfg.get("discovery", {})
                delay = tuple(disc_cfg.get("request_delay_sec", [0.8, 1.6]))
                yt_items: list[VideoItem] = []
                if plan.queries:
                    yt_items.extend(
                        collect_youtube_search(
                            plan,
                            max_per_query=int(disc_cfg.get("max_results_per_search_query", 5)),
                            max_total_queries=max_search_queries,
                            delay_range=(float(delay[0]), float(delay[1])),
                        )
                    )
                if include_channels:
                    yt_items.extend(
                        collect_youtube_channels(
                            disc_cfg.get("youtube_channels", []),
                            max_per_channel=int(disc_cfg.get("max_videos_per_channel", 6)),
                            delay_range=(float(delay[0]), float(delay[1])),
                        )
                    )
                raw_pool.extend(yt_items)
                self._set_node(
                    "collect_yt",
                    status="completed",
                    in_count=yt_q_cnt,
                    out_count=len(yt_items),
                    duration_ms=int((time.monotonic() - t1) * 1000),
                    cost_usd=0.0,
                    message=f"YouTube {len(yt_items)}건 수집 (구매해시태그+소형채널, 비용 $0)",
                )
                self._log("collect_yt", "info", f"YouTube Shorts {len(yt_items)}건 수집 완료")
                self._pulse_edge("e_yt_f", True)

                # TikTok
                t_tt = time.monotonic()
                tt_items, tt_msg = collect_tiktok(plan, self.cfg)
                raw_pool.extend(tt_items)
                self._set_node(
                    "collect_tt",
                    status="completed" if tt_items else "skipped",
                    in_count=sum(1 for q in plan.queries if q.platform in ("tiktok", "all")),
                    out_count=len(tt_items),
                    duration_ms=int((time.monotonic() - t_tt) * 1000),
                    cost_usd=0.0,
                    message=tt_msg,
                )
                self._log("collect_tt", "info" if tt_items else "warn", tt_msg)
                self._pulse_edge("e_tt_f", bool(tt_items))

                # Instagram
                t_ig = time.monotonic()
                ig_items, ig_msg = collect_instagram(plan, self.cfg)
                raw_pool.extend(ig_items)
                self._set_node(
                    "collect_ig",
                    status="completed" if ig_items else "skipped",
                    in_count=sum(1 for q in plan.queries if q.platform == "instagram"),
                    out_count=len(ig_items),
                    duration_ms=int((time.monotonic() - t_ig) * 1000),
                    cost_usd=0.0,
                    message=ig_msg,
                )
                self._log("collect_ig", "info" if ig_items else "warn", ig_msg)
                self._pulse_edge("e_ig_f", bool(ig_items))

                # Stage 1D: Commerce Signals (DB imports + official Naver DataLab Shopping Insight API)
                t_com = time.monotonic()
                existing_videos = self.store.list_videos()
                commerce_cnt = sum(1 for v in existing_videos if v.platform == "commerce")
                datalab = fetch_naver_datalab_insights(ages=["20", "30", "40"])
                dl_ok = datalab.get("status") == "ok"
                if commerce_cnt > 0 or dl_ok:
                    com_status = "completed"
                    dl_txt = f"DataLab {len(datalab.get('results', []))}개 카테고리 연동" if dl_ok else "DataLab 미설정"
                    com_msg = f"커머스 시드 {commerce_cnt}건 · {dl_txt}"
                else:
                    com_status = "skipped"
                    com_msg = "커머스 시드 0건 · DataLab 미설정 (런치패드/JSON 가져오기 가능)"
                self._set_node(
                    "collect_commerce",
                    status=com_status,
                    in_count=1,
                    out_count=commerce_cnt,
                    duration_ms=int((time.monotonic() - t_com) * 1000),
                    cost_usd=0.0,
                    message=com_msg,
                )
                self._log("collect_commerce", "info" if com_status == "completed" else "warn", com_msg)
                self._pulse_edge("e_com_f", commerce_cnt > 0 or dl_ok)

                # Merge with existing DB pool so trend/outlier medians stay rich
                existing_map = {(v.platform, v.item_id): v for v in existing_videos}
                for item in raw_pool:
                    existing_map[(item.platform, item.item_id)] = item
                all_videos = list(existing_map.values())
                self.store.record_cost(collect_items=len(raw_pool), cost_usd=0.0, category="discovery")
            else:
                # Re-analyze / demo_replay mode: ZERO crawling cost!
                all_videos = self.store.list_videos()
                yt_cnt = sum(1 for v in all_videos if v.platform == "youtube")
                tt_cnt = sum(1 for v in all_videos if v.platform == "tiktok")
                ig_cnt = sum(1 for v in all_videos if v.platform == "instagram")
                com_cnt = sum(1 for v in all_videos if v.platform == "commerce")
                self._set_node("collect_yt", status="completed", out_count=yt_cnt, duration_ms=12, message=f"DB 캐시 재사용 {yt_cnt}건 (재크롤링 비용 $0)")
                self._set_node("collect_tt", status="completed" if tt_cnt else "skipped", out_count=tt_cnt, duration_ms=4, message=f"DB 캐시 {tt_cnt}건" if tt_cnt else "APIFY_TOKEN 미설정 — 건너뜀")
                self._set_node("collect_ig", status="completed" if ig_cnt else "skipped", out_count=ig_cnt, duration_ms=4, message=f"DB 캐시 {ig_cnt}건" if ig_cnt else "APIFY_TOKEN 미설정 — 건너뜀")
                self._set_node("collect_commerce", status="completed" if com_cnt else "skipped", out_count=com_cnt, duration_ms=4, message=f"DB 커머스 시드 {com_cnt}건" if com_cnt else "커머스 시드 0건 — 런치패드/JSON 가져오기 가능")
                self._pulse_edge("e_yt_f", yt_cnt > 0)
                self._pulse_edge("e_tt_f", tt_cnt > 0)
                self._pulse_edge("e_ig_f", ig_cnt > 0)
                self._pulse_edge("e_com_f", com_cnt > 0)
                self._log("collect_yt", "info", f"재분석 모드: 저장된 원본 {len(all_videos)}건 재사용 (크롤링 비용 $0.00)")

            summary.counts["videos_collected"] = len(all_videos)

            # --------------------------------------------------------------
            # Stage 2: Purchase Intent Filter (2A Metadata + 2B Buyer Comments)
            # --------------------------------------------------------------
            t2 = time.monotonic()
            self._set_node("viral_filter", status="running", in_count=len(all_videos), message="기획사 차단 · 구매의도 점수 계산 중...")
            scored_all, selected = score_and_filter_videos(all_videos, filter_cfg)

            # Phase 2B: Targeted comment intent scan on top non-blocked YouTube finalists ($0 via yt-dlp)
            if filter_cfg.get("fetch_buyer_comments", True):
                max_cmt_scan = int(filter_cfg.get("max_comment_scan_items", 10))
                min_views_scan = int(filter_cfg.get("min_views", 10000))
                finalists = [
                    v for v in scored_all
                    if v.platform == "youtube" and not v.agency_blocked and v.views >= min_views_scan
                ]
                finalists.sort(key=lambda x: (x.purchase_intent_score, x.views_to_subs_ratio, x.views), reverse=True)
                to_scan = finalists[:max_cmt_scan]
                scanned_cnt = 0
                updated_map = {(v.platform, v.item_id): v for v in scored_all}
                for fv in to_scan:
                    if mode != "full" and (fv.buyer_comment_hits > 0 or fv.buyer_comment_samples or fv.ai_slop_warning):
                        continue
                    self._set_node(
                        "viral_filter",
                        status="running",
                        in_count=len(all_videos),
                        message=f"구매의도 댓글 스캔 중 ({scanned_cnt + 1}/{len(to_scan)}): {fv.item_id}",
                    )
                    comments = fetch_top_comments(fv.url, limit=15)
                    hits, samples, ai_warn = analyze_comments_for_intent(comments)
                    updated_map[(fv.platform, fv.item_id)] = fv.model_copy(
                        update={
                            "buyer_comment_hits": hits,
                            "buyer_comment_samples": samples,
                            "ai_slop_warning": ai_warn,
                        }
                    )
                    scanned_cnt += 1
                    if hits or ai_warn:
                        self._log(
                            "viral_filter",
                            "warn" if ai_warn else "info",
                            f"댓글 분석 {fv.item_id}: 구매질문 {hits}건" + (" · AI합성/주작 경고!" if ai_warn else ""),
                        )
                if scanned_cnt > 0:
                    scored_all, selected = score_and_filter_videos(list(updated_map.values()), filter_cfg)

            for v in scored_all:
                self.store.upsert_video(v)
            blocked_cnt = sum(1 for v in scored_all if v.agency_blocked)
            link_cnt = sum(1 for v in selected if v.has_commerce_link)
            summary.counts["videos_filtered"] = len(selected)
            self._set_node(
                "viral_filter",
                status="completed",
                in_count=len(all_videos),
                out_count=len(selected),
                duration_ms=int((time.monotonic() - t2) * 1000),
                message=f"기획사 {blocked_cnt}건 차단 · 구매의도 상위 {len(selected)}건 선정 (링크 {link_cnt}건)",
            )
            self._log(
                "viral_filter",
                "info",
                f"구매의도 필터 완료: 차단 {blocked_cnt}건 / 선정 {len(selected)}건 (최소점수 {filter_cfg.get('min_purchase_intent_score')}, 최대구독자 {filter_cfg.get('max_channel_subs')})",
            )
            self._pulse_edge("e_f_cap", len(selected) > 0)

            # --------------------------------------------------------------
            # Stage 3: Smart Frame Capture (skip for platform == "commerce")
            # --------------------------------------------------------------
            t3 = time.monotonic()
            self._set_node("capture", status="running", in_count=len(selected), message="키프레임 캡처 중...")
            tmp_dir = self.store.storage_root / "tmp_videos"
            captured_map: dict[tuple[str, str], Any] = {}
            total_frames = 0
            cap_cfg = self.cfg.get("capture", {})
            skipped_commerce = 0
            for v in selected:
                if v.platform == "commerce":
                    skipped_commerce += 1
                    self._log("capture", "info", f"{v.item_id}: 커머스 시그널 항목 — 영상 캡처 생략")
                    continue
                existing_cap = self.store.get_capture(v.platform, v.item_id)
                if existing_cap and existing_cap.frames and mode != "full":
                    captured_map[(v.platform, v.item_id)] = existing_cap
                    total_frames += len(existing_cap.frames)
                    continue
                if existing_cap and existing_cap.frames and existing_cap.capture_mode in ("browser", "yt-dlp"):
                    captured_map[(v.platform, v.item_id)] = existing_cap
                    total_frames += len(existing_cap.frames)
                    continue
                try:
                    bundle = capture_video_frames(
                        video=v,
                        frames_root=self.store.frames_root,
                        tmp_dir=tmp_dir,
                        mode=eff_capture,  # type: ignore[arg-type]
                        max_frames=int(cap_cfg.get("max_frames_per_video", 5)),
                        phash_threshold=int(cap_cfg.get("phash_threshold", 6)),
                        min_blur_warning=float(cap_cfg.get("min_blur_warning", 35.0)),
                    )
                    self.store.save_capture(bundle)
                    captured_map[(v.platform, v.item_id)] = bundle
                    total_frames += len(bundle.frames)
                    self._log("capture", "info", f"{v.item_id}: {len(bundle.frames)}장 캡처 ({bundle.capture_mode})")
                except Exception as exc:
                    self._log("capture", "warn", f"{v.item_id} 캡처 실패: {exc}")

            summary.counts["frames_captured"] = total_frames
            cap_msg = f"{len(captured_map)}개 영상에서 총 {total_frames}장 확보"
            if skipped_commerce:
                cap_msg += f" (커머스 {skipped_commerce}건 생략)"
            self._set_node(
                "capture",
                status="completed",
                in_count=len(selected),
                out_count=total_frames,
                duration_ms=int((time.monotonic() - t3) * 1000),
                cost_usd=0.0,
                message=cap_msg,
            )
            self._pulse_edge("e_cap_ext", len(selected) > 0)

            # --------------------------------------------------------------
            # Stage 4: Keyword, Product & Risk Extraction
            # --------------------------------------------------------------
            t4 = time.monotonic()
            self._set_node("extract", status="running", in_count=len(selected), message="상품·키워드·리스크 추출 중...")
            ext_cfg = self.cfg.get("extraction", {})
            prompt_ver = ext_cfg.get("prompt_version", "v2.0")
            extracted_map: dict[tuple[str, str], Any] = {}
            ext_cost = 0.0
            llm_calls_made = 0
            physical_cnt = 0

            for v in selected:
                cached_ext = self.store.get_extraction(v.platform, v.item_id, prompt_ver)
                if cached_ext and eff_tagger in ("gemini", "ollama"):
                    if cached_ext.extractor_mode != eff_tagger:
                        cached_ext = None
                    elif eff_tagger == "gemini" and cached_ext.model_name != eff_gemini_model:
                        cached_ext = None
                if cached_ext is None:
                    ext = extract_product_and_hooks(
                        video=v,
                        capture=captured_map.get((v.platform, v.item_id)),
                        frames_root=self.store.frames_root,
                        mode=eff_tagger,
                        prompt_version=prompt_ver,
                        gemini_model=eff_gemini_model,
                        ollama_model=ext_cfg.get("ollama_model", "qwen3-vl:2b-instruct"),
                    )
                    self.store.save_extraction(ext)
                    ext_cost += ext.estimated_cost_usd
                    if ext.extractor_mode in ("gemini", "ollama"):
                        llm_calls_made += 1
                else:
                    ext = cached_ext
                extracted_map[(v.platform, v.item_id)] = ext
                if ext.is_physical_product:
                    physical_cnt += 1

            if llm_calls_made or ext_cost:
                self.store.record_cost(llm_calls=llm_calls_made, cost_usd=ext_cost, category="extraction")
            summary.counts["products_extracted"] = len(extracted_map)
            summary.counts["physical_products"] = physical_cnt
            summary.costs_usd["extraction"] = round(ext_cost, 6)
            self._set_node(
                "extract",
                status="completed",
                in_count=len(selected),
                out_count=physical_cnt,
                duration_ms=int((time.monotonic() - t4) * 1000),
                cost_usd=ext_cost,
                message=f"분석 {len(extracted_map)}건 → 실물 상품 후보 {physical_cnt}건 (비용 ${ext_cost:.4f})",
            )
            self._log("extract", "info", f"추출 완료: 전체 {len(extracted_map)}건 중 실물 상품 {physical_cnt}건, 비용 ${ext_cost:.4f}")
            self._pulse_edge("e_ext_mkt", len(extracted_map) > 0)

            # --------------------------------------------------------------
            # Stage 5: Market Saturation & Margin Matching
            # --------------------------------------------------------------
            t5 = time.monotonic()
            self._set_node("market_match", status="running", in_count=len(extracted_map), message="네이버 시장/마진 점검 중...")
            mkt_cfg = self.cfg.get("market", {})
            decisions = self.store.get_decisions_map()
            candidates: list[ProductCandidate] = []
            for v in selected:
                ext = extracted_map[(v.platform, v.item_id)]
                mc = check_domestic_market(v, ext, mkt_cfg)
                self.store.save_market_check(mc)
                ckey = f"{v.platform}:{v.item_id}"
                dec, note, dec_ts = decisions.get(ckey, ("pending", "", utc_now_iso()))
                candidates.append(
                    ProductCandidate(
                        candidate_key=ckey,
                        video=v,
                        capture=captured_map.get((v.platform, v.item_id)),
                        extraction=ext,
                        market=mc,
                        decision=dec,  # type: ignore[arg-type]
                        decision_note=note,
                        updated_at=dec_ts,
                    )
                )
            summary.counts["market_checked"] = len(candidates)
            api_connected = any(c.market and c.market.api_connected for c in candidates)
            self._set_node(
                "market_match",
                status="completed",
                in_count=len(extracted_map),
                out_count=sum(1 for c in candidates if c.extraction and c.extraction.is_physical_product),
                duration_ms=int((time.monotonic() - t5) * 1000),
                cost_usd=0.0,
                message=("네이버 Shopping API 연동" if api_connected else "휴리스틱 마진 상한 + 검색 링크 생성"),
            )
            self._pulse_edge("e_mkt_sh", True)
            self._pulse_edge("e_mkt_ss", True)

            # --------------------------------------------------------------
            # Stage 6: Shopify & SmartStore Draft Generation
            # --------------------------------------------------------------
            t6 = time.monotonic()
            self._set_node("draft_shopify", status="running", in_count=len(candidates), message="Shopify 초안 생성 중...")
            self._set_node("draft_smartstore", status="running", in_count=len(candidates), message="SmartStore 초안 생성 중...")
            sh_cnt = 0
            ss_cnt = 0
            for c in candidates:
                if not (c.extraction and c.extraction.is_physical_product):
                    continue
                sh = build_shopify_draft(c, self.cfg)
                ss = build_smartstore_draft(c, self.cfg)
                self.store.save_store_draft(sh)
                self.store.save_store_draft(ss)
                sh_cnt += 1
                ss_cnt += 1

            dt6 = int((time.monotonic() - t6) * 1000)
            summary.counts["drafts_created"] = sh_cnt + ss_cnt
            self._set_node(
                "draft_shopify",
                status="completed" if sh_cnt else "warning",
                in_count=physical_cnt,
                out_count=sh_cnt,
                duration_ms=dt6,
                message=f"Draft JSON {sh_cnt}건 준비 (DRY-RUN)" if sh_cnt else "실물 상품 후보 없음 (검색 키워드 실행 권장)",
            )
            self._set_node(
                "draft_smartstore",
                status="completed" if ss_cnt else "warning",
                in_count=physical_cnt,
                out_count=ss_cnt,
                duration_ms=dt6,
                message=f"WAIT JSON {ss_cnt}건 준비 (DRY-RUN)" if ss_cnt else "실물 상품 후보 없음 (검색 키워드 실행 권장)",
            )
            self._log("draft_shopify", "info", f"Shopify/SmartStore 초안 총 {sh_cnt + ss_cnt}건 생성 완료")

            # Finish run
            summary.costs_usd["total"] = round(sum(v for k, v in summary.costs_usd.items() if k != "total"), 6)
            summary.status = "completed"
            summary.finished_at = utc_now_iso()
            self.store.save_run(summary)
            self._emit("run_complete", {"run": summary.model_dump()})
            return summary

        except Exception as exc:
            logger.exception("[pipeline] Run failed")
            summary.status = "failed"
            summary.error_message = str(exc)
            summary.finished_at = utc_now_iso()
            self.store.save_run(summary)
            self._log("pipeline", "error", str(exc))
            self._emit("run_complete", {"run": summary.model_dump()})
            raise
