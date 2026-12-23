from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from core.models import (
    CaptureBundle,
    CapturedFrame,
    DeepResearchJob,
    ExtractionResult,
    MarketCheck,
    ProductCandidate,
    QueryPlan,
    ReviewDecision,
    RunSummary,
    StoreDraft,
    VideoItem,
    utc_now_iso,
)

logger = logging.getLogger(__name__)
KST = timezone(timedelta(hours=9))


def today_kst() -> str:
    return datetime.now(timezone.utc).astimezone(KST).strftime("%Y-%m-%d")


class UnifiedStore:
    """
    Dual-mode repository:
    - Primary: MongoDB (`trend_scout` Phase 0 schema) when MONGO_URI is reachable.
    - Fallback: Local SQLite (`orchestrator/storage/orchestrator.db`) for zero-friction dev/Windows runs.
    """

    def __init__(self, storage_root: Path):
        self.storage_root = storage_root
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.frames_root = storage_root / "frames"
        self.frames_root.mkdir(parents=True, exist_ok=True)
        self.sqlite_path = storage_root / "orchestrator.db"
        self.mongo_client = None
        self.mongo_db = None
        self.backend = "sqlite"

        self._init_sqlite()
        self._try_connect_mongo()

    def _try_connect_mongo(self) -> None:
        uri = os.getenv("MONGO_URI")
        if not uri:
            # Auto-probe default local trend_scout env if present in sibling folder
            env_candidate = self.storage_root.parent.parent / "trend-scout" / ".env"
            if env_candidate.exists():
                for line in env_candidate.read_text(encoding="utf-8").splitlines():
                    if line.startswith("MONGO_URI="):
                        uri = line.split("=", 1)[1].strip()
                    elif line.startswith("MONGO_DB="):
                        os.environ.setdefault("MONGO_DB", line.split("=", 1)[1].strip())
        if not uri:
            return
        try:
            from pymongo import MongoClient

            client = MongoClient(uri, serverSelectionTimeoutMS=1200)
            client.admin.command("ping")
            db_name = os.getenv("MONGO_DB", "trend_scout")
            self.mongo_client = client
            self.mongo_db = client[db_name]
            self.backend = "mongodb"
            logger.info("[storage] Connected to MongoDB (%s)", db_name)
        except Exception as exc:
            logger.info("[storage] MongoDB unreachable (%s); using SQLite fallback.", exc)
            self.backend = "sqlite"

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.sqlite_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_sqlite(self) -> None:
        conn = self._conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    platform TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (platform, item_id)
                );
                CREATE TABLE IF NOT EXISTS captures (
                    platform TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    PRIMARY KEY (platform, item_id)
                );
                CREATE TABLE IF NOT EXISTS extractions (
                    platform TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    analyzed_at TEXT NOT NULL,
                    PRIMARY KEY (platform, item_id, prompt_version)
                );
                CREATE TABLE IF NOT EXISTS market_checks (
                    platform TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    PRIMARY KEY (platform, item_id)
                );
                CREATE TABLE IF NOT EXISTS decisions (
                    candidate_key TEXT PRIMARY KEY,
                    decision TEXT NOT NULL,
                    note TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS query_plans (
                    plan_id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS store_drafts (
                    draft_id TEXT PRIMARY KEY,
                    candidate_key TEXT NOT NULL,
                    store TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    started_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cost_ledger (
                    date_kst TEXT PRIMARY KEY,
                    collect_items INTEGER NOT NULL DEFAULT 0,
                    llm_calls INTEGER NOT NULL DEFAULT 0,
                    total_cost_usd REAL NOT NULL DEFAULT 0.0,
                    breakdown_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deep_research_jobs (
                    interaction_id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Videos
    # ------------------------------------------------------------------
    def upsert_video(self, video: VideoItem) -> bool:
        """Returns True if newly inserted, False if updated."""
        conn = self._conn()
        try:
            exists = conn.execute(
                "SELECT 1 FROM videos WHERE platform=? AND item_id=?",
                (video.platform, video.item_id),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO videos (platform, item_id, data_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(platform, item_id) DO UPDATE SET
                    data_json=excluded.data_json,
                    updated_at=excluded.updated_at
                """,
                (video.platform, video.item_id, video.model_dump_json(), utc_now_iso()),
            )
            conn.commit()
        finally:
            conn.close()

        if self.mongo_db is not None:
            try:
                now = datetime.now(timezone.utc)
                self.mongo_db.raw_videos.update_one(
                    {"platform": video.platform, "platform_video_id": video.item_id},
                    {
                        "$setOnInsert": {
                            "platform": video.platform,
                            "platform_video_id": video.item_id,
                            "first_seen_at": now,
                        },
                        "$set": {
                            "url": video.url,
                            "title": video.title,
                            "description": video.description,
                            "channel_name": video.author,
                            "thumbnail_url": video.thumbnail_url,
                            "duration_sec": int(video.duration_sec or 0),
                            "metrics": {
                                "views": video.views,
                                "likes": video.likes,
                                "comments": video.comments,
                                "shares": 0,
                            },
                            "filter_status": {
                                "passed": video.passed_filter,
                                "reason": video.filter_reason,
                                "outlier_ratio": video.outlier_ratio,
                                "velocity_per_hr": video.velocity_per_hr,
                            },
                            "stream": video.stream,
                            "matched_query": video.matched_query,
                            "last_seen_at": now,
                        },
                    },
                    upsert=True,
                )
            except Exception as exc:
                logger.warning("[storage:mongo] upsert_video skipped: %s", exc)
        return exists is None

    def list_videos(self) -> list[VideoItem]:
        conn = self._conn()
        try:
            rows = conn.execute("SELECT data_json FROM videos ORDER BY updated_at DESC").fetchall()
            return [VideoItem.model_validate_json(r["data_json"]) for r in rows]
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Captures
    # ------------------------------------------------------------------
    def save_capture(self, bundle: CaptureBundle) -> None:
        conn = self._conn()
        try:
            conn.execute(
                """
                INSERT INTO captures (platform, item_id, data_json, captured_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(platform, item_id) DO UPDATE SET
                    data_json=excluded.data_json,
                    captured_at=excluded.captured_at
                """,
                (bundle.platform, bundle.item_id, bundle.model_dump_json(), bundle.captured_at),
            )
            conn.commit()
        finally:
            conn.close()

    def get_capture(self, platform: str, item_id: str) -> Optional[CaptureBundle]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM captures WHERE platform=? AND item_id=?",
                (platform, item_id),
            ).fetchone()
            return CaptureBundle.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Extractions (versioned cache prevents duplicate LLM spend)
    # ------------------------------------------------------------------
    def get_extraction(
        self, platform: str, item_id: str, prompt_version: str
    ) -> Optional[ExtractionResult]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM extractions WHERE platform=? AND item_id=? AND prompt_version=?",
                (platform, item_id, prompt_version),
            ).fetchone()
            return ExtractionResult.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    def get_latest_extraction(self, platform: str, item_id: str) -> Optional[ExtractionResult]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM extractions WHERE platform=? AND item_id=? ORDER BY analyzed_at DESC LIMIT 1",
                (platform, item_id),
            ).fetchone()
            return ExtractionResult.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    def save_extraction(self, ext: ExtractionResult) -> None:
        conn = self._conn()
        try:
            conn.execute(
                """
                INSERT INTO extractions (platform, item_id, prompt_version, data_json, analyzed_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(platform, item_id, prompt_version) DO UPDATE SET
                    data_json=excluded.data_json,
                    analyzed_at=excluded.analyzed_at
                """,
                (ext.platform, ext.item_id, ext.prompt_version, ext.model_dump_json(), ext.analyzed_at),
            )
            conn.commit()
        finally:
            conn.close()

        if self.mongo_db is not None:
            try:
                self.mongo_db.llm_analyses.update_one(
                    {
                        "platform": ext.platform,
                        "platform_video_id": ext.item_id,
                        "prompt_version": ext.prompt_version,
                    },
                    {
                        "$set": {
                            "model": ext.model_name,
                            "status": "success" if ext.is_physical_product else "skipped_non_physical",
                            "is_physical_product": ext.is_physical_product,
                            "product": {
                                "name_ko": ext.product_name_ko,
                                "name_en": ext.product_name_en,
                                "keywords_ko": ext.keywords_ko,
                                "keywords_en": ext.keywords_en,
                                "category": ext.category,
                            },
                            "risk_flags": ext.risk_flags.model_dump(),
                            "usage": {"cost_usd": ext.estimated_cost_usd},
                            "analyzed_at": datetime.now(timezone.utc),
                        }
                    },
                    upsert=True,
                )
            except Exception as exc:
                logger.warning("[storage:mongo] save_extraction skipped: %s", exc)

    # ------------------------------------------------------------------
    # Market checks
    # ------------------------------------------------------------------
    def save_market_check(self, mc: MarketCheck) -> None:
        conn = self._conn()
        try:
            conn.execute(
                """
                INSERT INTO market_checks (platform, item_id, data_json, checked_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(platform, item_id) DO UPDATE SET
                    data_json=excluded.data_json,
                    checked_at=excluded.checked_at
                """,
                (mc.platform, mc.item_id, mc.model_dump_json(), mc.checked_at),
            )
            conn.commit()
        finally:
            conn.close()

    def get_market_check(self, platform: str, item_id: str) -> Optional[MarketCheck]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM market_checks WHERE platform=? AND item_id=?",
                (platform, item_id),
            ).fetchone()
            return MarketCheck.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Review decisions
    # ------------------------------------------------------------------
    def set_decision(self, candidate_key: str, decision: ReviewDecision, note: str = "") -> None:
        ts = utc_now_iso()
        conn = self._conn()
        try:
            conn.execute(
                """
                INSERT INTO decisions (candidate_key, decision, note, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(candidate_key) DO UPDATE SET
                    decision=excluded.decision,
                    note=excluded.note,
                    updated_at=excluded.updated_at
                """,
                (candidate_key, decision, note, ts),
            )
            conn.commit()
        finally:
            conn.close()

    def get_decisions_map(self) -> dict[str, tuple[str, str, str]]:
        conn = self._conn()
        try:
            rows = conn.execute("SELECT candidate_key, decision, note, updated_at FROM decisions").fetchall()
            return {r["candidate_key"]: (r["decision"], r["note"], r["updated_at"]) for r in rows}
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Query Plans, Store Drafts, Runs, Cost Ledger
    # ------------------------------------------------------------------
    def save_query_plan(self, plan: QueryPlan) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO query_plans (plan_id, data_json, created_at) VALUES (?, ?, ?)",
                (plan.plan_id, plan.model_dump_json(), plan.created_at),
            )
            conn.commit()
        finally:
            conn.close()

    def get_latest_query_plan(self) -> Optional[QueryPlan]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM query_plans ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return QueryPlan.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    def save_research_job(self, job: DeepResearchJob) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO deep_research_jobs (interaction_id, data_json, created_at) VALUES (?, ?, ?)",
                (job.interaction_id, job.model_dump_json(), job.created_at),
            )
            conn.commit()
        finally:
            conn.close()

        if self.mongo_db is not None:
            try:
                self.mongo_db.deep_research_jobs.update_one(
                    {"interaction_id": job.interaction_id},
                    {"$set": job.model_dump()},
                    upsert=True,
                )
            except Exception as exc:
                logger.warning("[storage:mongo] save_research_job skipped: %s", exc)

    def get_research_job(self, interaction_id: str) -> Optional[DeepResearchJob]:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT data_json FROM deep_research_jobs WHERE interaction_id=?",
                (interaction_id,),
            ).fetchone()
            return DeepResearchJob.model_validate_json(row["data_json"]) if row else None
        finally:
            conn.close()

    def list_research_jobs(self, limit: int = 20) -> list[DeepResearchJob]:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT data_json FROM deep_research_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [DeepResearchJob.model_validate_json(r["data_json"]) for r in rows]
        finally:
            conn.close()

    def save_store_draft(self, draft: StoreDraft) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO store_drafts (draft_id, candidate_key, store, data_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (draft.draft_id, draft.candidate_key, draft.store, draft.model_dump_json(), draft.created_at),
            )
            conn.commit()
        finally:
            conn.close()

    def list_store_drafts(self, store: Optional[str] = None) -> list[StoreDraft]:
        conn = self._conn()
        try:
            if store:
                rows = conn.execute(
                    "SELECT data_json FROM store_drafts WHERE store=? ORDER BY created_at DESC",
                    (store,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT data_json FROM store_drafts ORDER BY created_at DESC"
                ).fetchall()
            return [StoreDraft.model_validate_json(r["data_json"]) for r in rows]
        finally:
            conn.close()

    def save_run(self, run: RunSummary) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, data_json, started_at) VALUES (?, ?, ?)",
                (run.run_id, run.model_dump_json(), run.started_at),
            )
            conn.commit()
        finally:
            conn.close()

    def list_runs(self, limit: int = 15) -> list[RunSummary]:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT data_json FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [RunSummary.model_validate_json(r["data_json"]) for r in rows]
        finally:
            conn.close()

    def record_cost(
        self,
        *,
        collect_items: int = 0,
        llm_calls: int = 0,
        cost_usd: float = 0.0,
        category: str = "other",
    ) -> dict[str, Any]:
        key = today_kst()
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT * FROM cost_ledger WHERE date_kst=?", (key,)
            ).fetchone()
            if row is None:
                breakdown = {category: round(cost_usd, 6)} if cost_usd else {}
                conn.execute(
                    "INSERT INTO cost_ledger (date_kst, collect_items, llm_calls, total_cost_usd, breakdown_json, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (key, collect_items, llm_calls, round(cost_usd, 6), json.dumps(breakdown), utc_now_iso()),
                )
            else:
                breakdown = json.loads(row["breakdown_json"] or "{}")
                breakdown[category] = round(float(breakdown.get(category, 0.0)) + cost_usd, 6)
                conn.execute(
                    """
                    UPDATE cost_ledger
                    SET collect_items = collect_items + ?,
                        llm_calls = llm_calls + ?,
                        total_cost_usd = ROUND(total_cost_usd + ?, 6),
                        breakdown_json = ?,
                        updated_at = ?
                    WHERE date_kst = ?
                    """,
                    (collect_items, llm_calls, cost_usd, json.dumps(breakdown), utc_now_iso(), key),
                )
            conn.commit()
            return self.get_today_cost()
        finally:
            conn.close()

    def get_today_cost(self) -> dict[str, Any]:
        key = today_kst()
        conn = self._conn()
        try:
            row = conn.execute("SELECT * FROM cost_ledger WHERE date_kst=?", (key,)).fetchone()
            if row is None:
                return {
                    "date_kst": key,
                    "collect_items": 0,
                    "llm_calls": 0,
                    "total_cost_usd": 0.0,
                    "breakdown": {},
                }
            return {
                "date_kst": row["date_kst"],
                "collect_items": int(row["collect_items"]),
                "llm_calls": int(row["llm_calls"]),
                "total_cost_usd": float(row["total_cost_usd"]),
                "breakdown": json.loads(row["breakdown_json"] or "{}"),
            }
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Aggregated candidate view for UI
    # ------------------------------------------------------------------
    def list_candidates(self) -> list[ProductCandidate]:
        videos = self.list_videos()
        decisions = self.get_decisions_map()
        candidates: list[ProductCandidate] = []
        for v in videos:
            ckey = f"{v.platform}:{v.item_id}"
            cap = self.get_capture(v.platform, v.item_id)
            ext = self.get_latest_extraction(v.platform, v.item_id)
            mc = self.get_market_check(v.platform, v.item_id)
            dec, note, dec_ts = decisions.get(ckey, ("pending", "", v.last_seen_at))
            candidates.append(
                ProductCandidate(
                    candidate_key=ckey,
                    video=v,
                    capture=cap,
                    extraction=ext,
                    market=mc,
                    decision=dec,  # type: ignore[arg-type]
                    decision_note=note,
                    updated_at=dec_ts or v.last_seen_at,
                )
            )
        # Prioritize non-blocked sourcing winners by purchase intent score
        candidates.sort(
            key=lambda c: (
                0 if c.video.agency_blocked else 1,
                1 if c.video.passed_filter else 0,
                c.video.purchase_intent_score,
                1 if c.capture and c.capture.frames else 0,
                c.market.recommendation_score if c.market else 0.0,
                c.video.views,
            ),
            reverse=True,
        )
        return candidates

    # ------------------------------------------------------------------
    # Import existing shorts_radar/storage/radar.db & frames automatically
    # ------------------------------------------------------------------
    def import_legacy_radar(self, radar_db_path: Path, legacy_frames_dir: Path) -> int:
        if not radar_db_path.exists():
            return 0
        imported = 0
        lconn = sqlite3.connect(radar_db_path)
        lconn.row_factory = sqlite3.Row
        try:
            rows = lconn.execute("SELECT * FROM items").fetchall()
            for r in rows:
                platform = str(r["platform"])
                item_id = str(r["item_id"])
                embed_url = (
                    f"https://www.youtube-nocookie.com/embed/{item_id}?rel=0&modestbranding=1"
                    if platform == "youtube"
                    else ""
                )
                video = VideoItem(
                    platform=platform,  # type: ignore[arg-type]
                    item_id=item_id,
                    url=str(r["url"]),
                    embed_url=embed_url,
                    author=str(r["author"] or ""),
                    title=str(r["title"] or ""),
                    views=int(r["latest_views"] or 0),
                    likes=int(r["latest_likes"] or 0),
                    comments=int(r["latest_comments"] or 0),
                    upload_ts=int(r["upload_ts"] or 0),
                    duration_sec=float(r["duration_sec"] or 0.0),
                    thumbnail_url=f"https://i.ytimg.com/vi/{item_id}/hqdefault.jpg" if platform == "youtube" else "",
                    stream="imported_radar",
                    matched_query="legacy_shorts_radar_seed",
                    velocity_per_hr=float(r["velocity_per_hr"] or 0.0),
                    outlier_ratio=float(r["outlier_ratio"] or 0.0),
                    engagement_rate=float(r["engagement_rate"] or 0.0),
                    passed_filter=False,
                )
                if self.upsert_video(video):
                    imported += 1

                # Copy existing extracted frames if present
                src_dir = legacy_frames_dir / f"{platform}_{item_id}"
                if src_dir.exists():
                    dst_dir = self.frames_root / f"{platform}_{item_id}"
                    dst_dir.mkdir(parents=True, exist_ok=True)
                    frames: list[CapturedFrame] = []
                    for jpg in sorted(src_dir.glob("*.jpg")):
                        target_jpg = dst_dir / jpg.name
                        if not target_jpg.exists():
                            shutil.copy2(jpg, target_jpg)
                        # Parse timestamp from frame_01_0.98s.jpg
                        ts_val = 0.0
                        parts = jpg.stem.split("_")
                        if len(parts) >= 3 and parts[-1].endswith("s"):
                            try:
                                ts_val = float(parts[-1][:-1])
                            except ValueError:
                                ts_val = 0.0
                        frames.append(
                            CapturedFrame(
                                filename=jpg.name,
                                rel_url=f"/media/frames/{platform}_{item_id}/{jpg.name}",
                                timestamp_sec=ts_val,
                                source="hook" if ts_val <= 3.5 else "scene",
                                blur_score=0.0,
                                sharpness_ok=True,
                            )
                        )
                    if frames:
                        self.save_capture(
                            CaptureBundle(
                                platform=platform,
                                item_id=item_id,
                                capture_mode="imported_existing",
                                frames=frames,
                                note="기존 shorts_radar 스모크 테스트에서 추출된 프레임 가져옴",
                            )
                        )
        finally:
            lconn.close()
        return imported
