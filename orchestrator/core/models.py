from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Stage 0: Query & Seed Augmentation
# ---------------------------------------------------------------------------
class AugmentedQuery(BaseModel):
    query: str
    platform: Literal["youtube", "tiktok", "instagram", "naver", "all"] = "all"
    language: Literal["ko", "en", "mixed"] = "ko"
    strategy: Literal["user_seed", "trend_velocity", "synonym_ko", "translated_en", "hashtag", "llm_expanded"]
    parent_seed: str = ""
    expected_cost_usd: float = 0.0


class QueryPlan(BaseModel):
    plan_id: str
    created_at: str = Field(default_factory=utc_now_iso)
    user_inputs: list[str] = Field(default_factory=list)
    trend_seeds: list[str] = Field(default_factory=list)
    include_channels: bool = True
    expander_mode: Literal["rule_based", "gemini"] = "rule_based"
    queries: list[AugmentedQuery] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Stage 1 & 2: Discovery & Viral/Trend Scoring
# ---------------------------------------------------------------------------
DiscoveryStream = Literal[
    "channel_feed",
    "keyword_search",
    "trend_search",
    "imported_radar",
    "muse_import",
    "commerce_import",
    "naver_datalab",
]


class VideoItem(BaseModel):
    platform: Literal["youtube", "instagram", "tiktok", "commerce"]
    item_id: str
    url: str
    embed_url: str = ""
    author: str = ""
    title: str = ""
    description: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    channel_subs: int = 0
    upload_ts: int = 0
    duration_sec: float = 0.0
    thumbnail_url: str = ""
    stream: DiscoveryStream = "channel_feed"
    matched_query: str = ""
    # Computed in Stage 2 (Purchase-Intent Sourcing Scorer)
    age_hours: float = 0.0
    velocity_per_hr: float = 0.0
    outlier_ratio: float = 0.0
    views_to_subs_ratio: float = 0.0
    engagement_rate: float = 0.0
    trend_score: float = 0.0
    purchase_intent_score: float = 0.0
    has_commerce_link: bool = False
    commerce_links: list[str] = Field(default_factory=list)
    buyer_comment_hits: int = 0
    buyer_comment_samples: list[str] = Field(default_factory=list)
    ai_slop_warning: bool = False
    agency_blocked: bool = False
    age_cohort_tags: list[str] = Field(default_factory=list)
    passed_filter: bool = False
    filter_reason: str = ""
    first_seen_at: str = Field(default_factory=utc_now_iso)
    last_seen_at: str = Field(default_factory=utc_now_iso)


# ---------------------------------------------------------------------------
# Stage 3: Frame Capture
# ---------------------------------------------------------------------------
class CapturedFrame(BaseModel):
    filename: str
    rel_url: str          # Served by FastAPI at /media/frames/...
    timestamp_sec: float
    source: Literal["hook", "scene"]
    blur_score: float = 0.0
    sharpness_ok: bool = True


class CaptureBundle(BaseModel):
    platform: str
    item_id: str
    capture_mode: Literal["browser", "yt-dlp", "storyboard_fallback", "imported_existing", "none"]
    frames: list[CapturedFrame] = Field(default_factory=list)
    note: str = ""
    captured_at: str = Field(default_factory=utc_now_iso)


# ---------------------------------------------------------------------------
# Stage 4: Keyword, Product & Risk Extraction
# ---------------------------------------------------------------------------
class RiskFlags(BaseModel):
    kc_required: bool = False
    mfds_restricted: bool = False
    ip_risk: bool = False
    level: Literal["low", "medium", "high"] = "low"
    reasons: list[str] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    platform: str
    item_id: str
    prompt_version: str = "v2.0"
    extractor_mode: Literal["gemini", "ollama", "heuristic_local"] = "heuristic_local"
    model_name: str = "rule-based-v2"
    is_physical_product: bool = False
    product_confidence: float = 0.0
    product_name_ko: str = ""
    product_name_en: str = ""
    category: str = "general"
    hook_type: Literal["질문형", "충격반전", "공감썰", "정보리스트", "비교", "시각자극"] = "시각자극"
    overlay_text: str = ""
    has_face: bool = False
    pacing: Literal["빠름", "보통", "느림"] = "보통"
    target_fit_2030: int = Field(default=3, ge=1, le=5)
    why_viral_one_line: str = ""
    keywords_ko: list[str] = Field(default_factory=list)
    keywords_en: list[str] = Field(default_factory=list)
    sourcing_terms_1688_ali: list[str] = Field(default_factory=list)
    risk_flags: RiskFlags = Field(default_factory=RiskFlags)
    estimated_cost_usd: float = 0.0
    analyzed_at: str = Field(default_factory=utc_now_iso)


# ---------------------------------------------------------------------------
# Stage 5: Market Matching & Sourcing Catalog
# ---------------------------------------------------------------------------
class MarketCheck(BaseModel):
    platform: str
    item_id: str
    source_mode: Literal["naver_shopping_api", "heuristic_estimate"] = "heuristic_estimate"
    api_connected: bool = False
    primary_keyword: str = ""
    naver_search_url: str = ""
    aliexpress_search_url: str = ""
    total_listings: int = 0
    min_price_krw: int = 0
    median_price_krw: int = 0
    max_price_krw: int = 0
    saturation_level: Literal["low", "medium", "high", "unknown"] = "unknown"
    max_sourcing_cost_krw: int = 0
    estimated_margin_pct: float = 0.0
    price_floor_passed: bool = False
    recommendation_score: float = 0.0
    checked_at: str = Field(default_factory=utc_now_iso)


ReviewDecision = Literal["pending", "approved", "hold", "rejected"]


class ProductCandidate(BaseModel):
    candidate_key: str     # "{platform}:{item_id}"
    video: VideoItem
    capture: Optional[CaptureBundle] = None
    extraction: Optional[ExtractionResult] = None
    market: Optional[MarketCheck] = None
    decision: ReviewDecision = "pending"
    decision_note: str = ""
    updated_at: str = Field(default_factory=utc_now_iso)


# ---------------------------------------------------------------------------
# Stage 6: Store Draft Adapters (Shopify & Naver SmartStore)
# ---------------------------------------------------------------------------
class StoreDraft(BaseModel):
    draft_id: str
    candidate_key: str
    store: Literal["shopify", "smartstore"]
    status: Literal["draft_ready", "blocked_risk", "awaiting_approval", "pushed_live"] = "draft_ready"
    api_endpoint: str
    credentials_configured: bool = False
    title: str
    price_display: str
    estimated_margin_pct: float = 0.0
    tags: list[str] = Field(default_factory=list)
    compliance_notes: list[str] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


# ---------------------------------------------------------------------------
# DAG Telemetry & Cost Control
# ---------------------------------------------------------------------------
NodeStatus = Literal["idle", "running", "completed", "skipped", "warning", "error"]


class DAGNodeSpec(BaseModel):
    id: str
    label: str
    subtitle: str
    stage: int
    group: str
    x: float
    y: float
    z: float = 0.0
    status: NodeStatus = "idle"
    in_count: int = 0
    out_count: int = 0
    duration_ms: int = 0
    cost_usd: float = 0.0
    last_message: str = ""


class DAGEdgeSpec(BaseModel):
    id: str
    source: str
    target: str
    label: str = ""
    active: bool = False


class RunSummary(BaseModel):
    run_id: str
    mode: Literal["full", "reanalyze", "demo_replay"] = "full"
    status: Literal["running", "completed", "failed", "aborted_budget"] = "running"
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: Optional[str] = None
    storage_backend: str = "sqlite"
    user_queries: list[str] = Field(default_factory=list)
    capture_mode: str = "yt-dlp"
    tagger_mode: str = "auto"
    gemini_model: str = "gemini-3.5-flash-lite"
    counts: dict[str, int] = Field(default_factory=dict)
    costs_usd: dict[str, float] = Field(default_factory=dict)
    error_message: Optional[str] = None


class DeepResearchJob(BaseModel):
    interaction_id: str
    agent_id: str = "deep-research-preview-04-2026"
    candidate_key: Optional[str] = None
    topic: str
    prompt: str
    status: str = "in_progress"
    report_markdown: str = ""
    estimated_cost_usd: float = 0.35
    error: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
