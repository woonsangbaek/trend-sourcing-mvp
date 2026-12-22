from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from dotenv import load_dotenv
from pymongo import MongoClient, ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

KST = timezone(timedelta(hours=9))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def today_kst_str(dt: Optional[datetime] = None) -> str:
    target = dt or now_utc()
    return target.astimezone(KST).strftime("%Y-%m-%d")


@dataclass(frozen=True)
class BudgetLimits:
    max_collect_items: int = 500
    max_llm_calls: int = 50
    max_daily_cost_usd: float = 0.50

    @classmethod
    def from_env(cls) -> "BudgetLimits":
        return cls(
            max_collect_items=int(os.getenv("MAX_DAILY_COLLECT_ITEMS", "500")),
            max_llm_calls=int(os.getenv("MAX_DAILY_LLM_CALLS", "50")),
            max_daily_cost_usd=float(os.getenv("MAX_DAILY_COST_USD", "0.50")),
        )


def get_mongo_client(uri: Optional[str] = None) -> MongoClient:
    load_dotenv()
    mongo_uri = uri or os.getenv("MONGO_URI")
    if not mongo_uri:
        raise ValueError("MONGO_URI is not set")
    return MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)


def get_db(client: Optional[MongoClient] = None, db_name: Optional[str] = None) -> Database:
    load_dotenv()
    mongo_client = client or get_mongo_client()
    name = db_name or os.getenv("MONGO_DB", "trend_scout")
    return mongo_client[name]


class TrendRepository:
    """Phase 0 repository for idempotent ingestion, snapshot tracking, and cached LLM analyses."""

    def __init__(self, db: Database):
        self.db = db

    def upsert_seed(
        self,
        platform: str,
        seed_type: str,
        value: str,
        active: bool = True,
        note: str = "",
    ) -> dict[str, Any]:
        ts = now_utc()
        doc = self.db.seeds.find_one_and_update(
            {"platform": platform, "seed_type": seed_type, "value": value},
            {
                "$setOnInsert": {
                    "created_at": ts,
                    "stats": {
                        "total_collected": 0,
                        "candidates_passed": 0,
                        "adopted_count": 0,
                    },
                },
                "$set": {
                    "active": active,
                    "note": note,
                    "updated_at": ts,
                },
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return doc

    def upsert_raw_video(
        self,
        *,
        platform: str,
        platform_video_id: str,
        url: str,
        title: str = "",
        description: str = "",
        hashtags: Optional[list[str]] = None,
        channel_id: str = "",
        channel_name: str = "",
        published_at: Optional[datetime] = None,
        duration_sec: Optional[int] = None,
        thumbnail_url: str = "",
        captions_text: str = "",
        metrics: Optional[dict[str, int]] = None,
        seed_ref: Optional[dict[str, str]] = None,
        raw_payload: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Upserts a raw video without creating duplicates.
        Updates latest metrics & snapshots so view velocity/delta can be tracked across runs.
        Returns (is_new, document).
        """
        ts = now_utc()
        date_kst = today_kst_str(ts)
        metrics_data = metrics or {"views": 0, "likes": 0, "comments": 0, "shares": 0}

        existing = self.db.raw_videos.find_one(
            {"platform": platform, "platform_video_id": platform_video_id},
            {"_id": 1, "metrics": 1},
        )
        is_new = existing is None

        update_doc: dict[str, Any] = {
            "$setOnInsert": {
                "platform": platform,
                "platform_video_id": platform_video_id,
                "first_seen_at": ts,
            },
            "$set": {
                "url": url,
                "title": title,
                "description": description,
                "hashtags": hashtags or [],
                "channel_id": channel_id,
                "channel_name": channel_name,
                "published_at": published_at or ts,
                "duration_sec": duration_sec,
                "thumbnail_url": thumbnail_url,
                "captions_text": captions_text,
                "metrics": metrics_data,
                "raw_payload": raw_payload or {},
                "last_seen_at": ts,
            },
        }
        if seed_ref:
            update_doc["$addToSet"] = {"seed_refs": seed_ref}

        doc = self.db.raw_videos.find_one_and_update(
            {"platform": platform, "platform_video_id": platform_video_id},
            update_doc,
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

        # Daily snapshot upsert (1 doc per video per KST day, TTL 30 days)
        self.db.video_metric_snapshots.update_one(
            {
                "platform": platform,
                "platform_video_id": platform_video_id,
                "captured_date": date_kst,
            },
            {
                "$set": {
                    "captured_at": ts,
                    "views": int(metrics_data.get("views", 0)),
                    "likes": int(metrics_data.get("likes", 0)),
                    "comments": int(metrics_data.get("comments", 0)),
                    "shares": int(metrics_data.get("shares", 0)),
                }
            },
            upsert=True,
        )

        return is_new, doc

    def get_cached_llm_analysis(
        self,
        platform: str,
        platform_video_id: str,
        prompt_version: str,
    ) -> Optional[dict[str, Any]]:
        return self.db.llm_analyses.find_one(
            {
                "platform": platform,
                "platform_video_id": platform_video_id,
                "prompt_version": prompt_version,
            }
        )

    def save_llm_analysis(
        self,
        *,
        platform: str,
        platform_video_id: str,
        prompt_version: str,
        model: str,
        status: str,
        is_physical_product: bool,
        product: dict[str, Any],
        risk_flags: dict[str, Any],
        usage: dict[str, Any],
    ) -> tuple[bool, dict[str, Any]]:
        """
        Inserts an LLM analysis record keyed by (platform, platform_video_id, prompt_version).
        Returns (inserted_new, doc). Guarantees zero duplicate records for same version.
        """
        ts = now_utc()
        payload = {
            "platform": platform,
            "platform_video_id": platform_video_id,
            "prompt_version": prompt_version,
            "model": model,
            "status": status,
            "is_physical_product": is_physical_product,
            "product": product,
            "risk_flags": risk_flags,
            "usage": usage,
            "analyzed_at": ts,
        }
        try:
            res = self.db.llm_analyses.insert_one(payload)
            payload["_id"] = res.inserted_id
            return True, payload
        except DuplicateKeyError:
            existing = self.get_cached_llm_analysis(
                platform, platform_video_id, prompt_version
            )
            return False, existing or payload


class BudgetGuard:
    """Atomic daily circuit breaker for collection items, LLM calls, and USD cost."""

    def __init__(self, db: Database, limits: Optional[BudgetLimits] = None):
        self.db = db
        self.limits = limits or BudgetLimits.from_env()

    def ensure_today_ledger(self, date_kst: Optional[str] = None) -> dict[str, Any]:
        key = date_kst or today_kst_str()
        ts = now_utc()
        try:
            return self.db.daily_cost_ledger.find_one_and_update(
                {"date_kst": key},
                {
                    "$setOnInsert": {
                        "date_kst": key,
                        "limits": {
                            "max_collect_items": self.limits.max_collect_items,
                            "max_llm_calls": self.limits.max_llm_calls,
                            "max_daily_cost_usd": self.limits.max_daily_cost_usd,
                        },
                        "usage": {
                            "collect_items": 0,
                            "llm_calls": 0,
                            "scraping_cost_usd": 0.0,
                            "llm_cost_usd": 0.0,
                            "total_cost_usd": 0.0,
                        },
                        "circuit_tripped": False,
                        "updated_at": ts,
                    }
                },
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            return self.db.daily_cost_ledger.find_one({"date_kst": key})  # type: ignore[return-value]

    def try_reserve_collect(
        self,
        items: int = 1,
        estimated_cost_usd: float = 0.0,
        date_kst: Optional[str] = None,
    ) -> bool:
        key = date_kst or today_kst_str()
        self.ensure_today_ledger(key)
        ts = now_utc()

        updated = self.db.daily_cost_ledger.find_one_and_update(
            {
                "date_kst": key,
                "circuit_tripped": False,
                "$expr": {
                    "$and": [
                        {
                            "$lte": [
                                {"$add": ["$usage.collect_items", items]},
                                "$limits.max_collect_items",
                            ]
                        },
                        {
                            "$lte": [
                                {"$add": ["$usage.total_cost_usd", estimated_cost_usd]},
                                {"$add": ["$limits.max_daily_cost_usd", 1e-9]},
                            ]
                        },
                    ]
                },
            },
            {
                "$inc": {
                    "usage.collect_items": items,
                    "usage.scraping_cost_usd": estimated_cost_usd,
                    "usage.total_cost_usd": estimated_cost_usd,
                },
                "$set": {"updated_at": ts},
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            self.trip_circuit(key, reason="collect_or_cost_limit_reached")
            return False
        return True

    def try_reserve_llm(
        self,
        calls: int = 1,
        estimated_cost_usd: float = 0.0,
        date_kst: Optional[str] = None,
    ) -> bool:
        key = date_kst or today_kst_str()
        self.ensure_today_ledger(key)
        ts = now_utc()

        updated = self.db.daily_cost_ledger.find_one_and_update(
            {
                "date_kst": key,
                "circuit_tripped": False,
                "$expr": {
                    "$and": [
                        {
                            "$lte": [
                                {"$add": ["$usage.llm_calls", calls]},
                                "$limits.max_llm_calls",
                            ]
                        },
                        {
                            "$lte": [
                                {"$add": ["$usage.total_cost_usd", estimated_cost_usd]},
                                {"$add": ["$limits.max_daily_cost_usd", 1e-9]},
                            ]
                        },
                    ]
                },
            },
            {
                "$inc": {
                    "usage.llm_calls": calls,
                    "usage.llm_cost_usd": estimated_cost_usd,
                    "usage.total_cost_usd": estimated_cost_usd,
                },
                "$set": {"updated_at": ts},
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            self.trip_circuit(key, reason="llm_or_cost_limit_reached")
            return False
        return True

    def reconcile_llm_cost(
        self,
        actual_cost_usd: float,
        reserved_cost_usd: float,
        date_kst: Optional[str] = None,
    ) -> None:
        delta = actual_cost_usd - reserved_cost_usd
        if abs(delta) < 1e-12:
            return
        key = date_kst or today_kst_str()
        self.db.daily_cost_ledger.update_one(
            {"date_kst": key},
            {
                "$inc": {
                    "usage.llm_cost_usd": delta,
                    "usage.total_cost_usd": delta,
                },
                "$set": {"updated_at": now_utc()},
            },
        )

    def trip_circuit(self, date_kst: Optional[str] = None, reason: str = "") -> None:
        key = date_kst or today_kst_str()
        self.db.daily_cost_ledger.update_one(
            {"date_kst": key},
            {
                "$set": {
                    "circuit_tripped": True,
                    "trip_reason": reason,
                    "updated_at": now_utc(),
                }
            },
        )


class BatchRunTracker:
    """Tracks execution history, counts, and estimated costs per batch run."""

    def __init__(self, db: Database, job_name: str):
        self.db = db
        self.job_name = job_name
        self.run_id = str(uuid.uuid4())
        self.counts = {
            "fetched": 0,
            "new_inserted": 0,
            "updated_existing": 0,
            "filter_passed": 0,
            "llm_called": 0,
            "llm_skipped_cached": 0,
            "errors": 0,
        }
        self.costs = {
            "api_scraping": 0.0,
            "llm": 0.0,
            "total": 0.0,
        }

    def start(self) -> str:
        self.db.batch_runs.insert_one(
            {
                "run_id": self.run_id,
                "job_name": self.job_name,
                "started_at": now_utc(),
                "finished_at": None,
                "status": "running",
                "counts": self.counts,
                "estimated_cost_usd": self.costs,
                "error_message": None,
            }
        )
        return self.run_id

    def finish(self, status: str = "completed", error_message: Optional[str] = None) -> None:
        self.costs["total"] = round(self.costs["api_scraping"] + self.costs["llm"], 6)
        self.db.batch_runs.update_one(
            {"run_id": self.run_id},
            {
                "$set": {
                    "finished_at": now_utc(),
                    "status": status,
                    "counts": self.counts,
                    "estimated_cost_usd": self.costs,
                    "error_message": error_message,
                }
            },
        )
