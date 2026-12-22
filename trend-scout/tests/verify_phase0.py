"""
Phase 0 Verification Script
Validates:
1. All 9 collections and expected unique/TTL indexes exist on `trend_scout`.
2. Repeated batch execution causes 0 duplicate documents in `raw_videos`,
   `video_metric_snapshots`, and `llm_analyses`.
3. Prompt version bump (`v1.0` -> `v1.1`) allows re-analysis without re-crawling
   and without overwriting `v1.0` results.
4. Execution history and estimated cost are recorded in `batch_runs` and `daily_cost_ledger`.
5. BudgetGuard circuit breaker stops calls once daily limit is reached.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import (
    BatchRunTracker,
    BudgetGuard,
    BudgetLimits,
    TrendRepository,
    get_db,
    get_mongo_client,
    today_kst_str,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def assert_collections_and_indexes(db) -> None:
    expected_collections = {
        "seeds",
        "raw_videos",
        "video_metric_snapshots",
        "llm_analyses",
        "market_checks",
        "product_decisions",
        "daily_reports",
        "batch_runs",
        "daily_cost_ledger",
    }
    actual = set(db.list_collection_names())
    missing = expected_collections - actual
    assert not missing, f"Missing collections in {db.name}: {missing}"

    raw_idx = db.raw_videos.index_information()
    assert raw_idx["uq_raw_video"]["unique"] is True

    llm_idx = db.llm_analyses.index_information()
    assert llm_idx["uq_llm_analysis_version"]["unique"] is True

    snap_idx = db.video_metric_snapshots.index_information()
    assert snap_idx["uq_metric_snapshot_daily"]["unique"] is True
    assert snap_idx["ttl_snapshots_30d"]["expireAfterSeconds"] == 2592000

    ledger_idx = db.daily_cost_ledger.index_information()
    assert ledger_idx["uq_daily_cost_date"]["unique"] is True
    print(f"[PASS] All 9 collections and unique/TTL indexes verified on '{db.name}'.")


def init_test_db_schema() -> None:
    init_js = (PROJECT_ROOT / "mongo" / "init" / "01_schema_and_indexes.js").read_text(
        encoding="utf-8"
    )
    user = os.getenv("MONGO_ROOT_USER", "trend_admin")
    password = os.getenv("MONGO_ROOT_PASSWORD", "trend_local_dev_2026")
    cmd = [
        "docker",
        "exec",
        "-i",
        "-e",
        "MONGO_INITDB_DATABASE=trend_scout_test",
        "trend_scout_mongo",
        "mongosh",
        "--quiet",
        "-u",
        user,
        "-p",
        password,
        "--authenticationDatabase",
        "admin",
    ]
    proc = subprocess.run(
        cmd,
        input=init_js,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)


def run_simulated_batch(
    repo: TrendRepository,
    guard: BudgetGuard,
    db,
    prompt_version: str,
    view_bump: int = 0,
) -> BatchRunTracker:
    tracker = BatchRunTracker(db, job_name=f"phase0_verify_{prompt_version}")
    tracker.start()

    sample_videos = [
        {
            "platform": "youtube",
            "platform_video_id": "yt_demo_001",
            "url": "https://www.youtube.com/shorts/yt_demo_001",
            "title": "Cool magnetic cable organizer",
            "metrics": {
                "views": 120000 + view_bump,
                "likes": 8500,
                "comments": 140,
                "shares": 50,
            },
            "seed_ref": {
                "platform": "youtube",
                "seed_type": "keyword",
                "value": "amazon finds",
            },
        },
        {
            "platform": "youtube",
            "platform_video_id": "yt_demo_002",
            "url": "https://www.youtube.com/shorts/yt_demo_002",
            "title": "Funny cat jumping",
            "metrics": {
                "views": 500000 + view_bump,
                "likes": 40000,
                "comments": 300,
                "shares": 1200,
            },
            "seed_ref": {
                "platform": "youtube",
                "seed_type": "keyword",
                "value": "viral shorts",
            },
        },
    ]

    for item in sample_videos:
        if not guard.try_reserve_collect(items=1, estimated_cost_usd=0.0):
            tracker.finish(status="aborted_budget", error_message="Collect budget exceeded")
            return tracker

        tracker.counts["fetched"] += 1
        is_new, _ = repo.upsert_raw_video(**item)
        if is_new:
            tracker.counts["new_inserted"] += 1
        else:
            tracker.counts["updated_existing"] += 1

        cached = repo.get_cached_llm_analysis(
            item["platform"], item["platform_video_id"], prompt_version
        )
        if cached:
            tracker.counts["llm_skipped_cached"] += 1
            continue

        est_llm_cost = 0.002
        if not guard.try_reserve_llm(calls=1, estimated_cost_usd=est_llm_cost):
            tracker.finish(status="aborted_budget", error_message="LLM budget exceeded")
            return tracker

        tracker.counts["llm_called"] += 1
        tracker.costs["llm"] += est_llm_cost
        repo.save_llm_analysis(
            platform=item["platform"],
            platform_video_id=item["platform_video_id"],
            prompt_version=prompt_version,
            model="gemini-2.5-flash-lite",
            status="success",
            is_physical_product=(item["platform_video_id"] == "yt_demo_001"),
            product={
                "name_ko": "자석 케이블 정리홀더"
                if item["platform_video_id"] == "yt_demo_001"
                else "",
                "name_en": "Magnetic Cable Organizer"
                if item["platform_video_id"] == "yt_demo_001"
                else "",
                "naver_keywords": ["자석 케이블 홀더", "선정리 클립"]
                if item["platform_video_id"] == "yt_demo_001"
                else [],
            },
            risk_flags={"kc_required": False, "mfds_restricted": False, "ip_risk": False},
            usage={"input_tokens": 350, "output_tokens": 120, "cost_usd": est_llm_cost},
        )

    tracker.finish(status="completed")
    return tracker


def main() -> None:
    client = get_mongo_client()
    prod_db = get_db(client, db_name=os.getenv("MONGO_DB", "trend_scout"))
    assert_collections_and_indexes(prod_db)

    # Set up clean isolated test database
    client.drop_database("trend_scout_test")
    init_test_db_schema()
    test_db = get_db(client, db_name="trend_scout_test")
    assert_collections_and_indexes(test_db)

    try:
        repo = TrendRepository(test_db)
        guard = BudgetGuard(
            test_db,
            limits=BudgetLimits(
                max_collect_items=100,
                max_llm_calls=10,
                max_daily_cost_usd=0.50,
            ),
        )

        # Run 1: initial ingestion + LLM v1.0
        t1 = run_simulated_batch(repo, guard, test_db, prompt_version="v1.0", view_bump=0)
        assert t1.counts["new_inserted"] == 2
        assert t1.counts["llm_called"] == 2
        assert test_db.raw_videos.count_documents({}) == 2
        assert test_db.video_metric_snapshots.count_documents({}) == 2
        assert test_db.llm_analyses.count_documents({}) == 2

        # Run 2: repeat same batch (same day, updated view count, same prompt v1.0)
        t2 = run_simulated_batch(repo, guard, test_db, prompt_version="v1.0", view_bump=15000)
        assert t2.counts["new_inserted"] == 0
        assert t2.counts["updated_existing"] == 2
        assert t2.counts["llm_called"] == 0
        assert t2.counts["llm_skipped_cached"] == 2
        assert test_db.raw_videos.count_documents({}) == 2
        assert test_db.video_metric_snapshots.count_documents({}) == 2
        assert test_db.llm_analyses.count_documents({}) == 2

        updated_doc = test_db.raw_videos.find_one(
            {"platform": "youtube", "platform_video_id": "yt_demo_001"}
        )
        assert updated_doc["metrics"]["views"] == 135000

        ledger = test_db.daily_cost_ledger.find_one({"date_kst": today_kst_str()})
        assert ledger["usage"]["llm_calls"] == 2
        assert abs(ledger["usage"]["total_cost_usd"] - 0.004) < 1e-9
        print("[PASS] Idempotency & 0 duplicate LLM billing verified.")

        # Run 3: prompt version bump v1.1 (re-analysis without duplicating raw_videos)
        t3 = run_simulated_batch(repo, guard, test_db, prompt_version="v1.1", view_bump=15000)
        assert t3.counts["llm_called"] == 2
        assert test_db.raw_videos.count_documents({}) == 2
        assert test_db.llm_analyses.count_documents({}) == 4
        print("[PASS] Versioned re-analysis (v1.0 + v1.1) verified.")

        # Test 4: BudgetGuard circuit breaker on tight limit
        tight_date = "2099-01-01"
        tight_guard = BudgetGuard(
            test_db,
            limits=BudgetLimits(
                max_collect_items=5,
                max_llm_calls=1,
                max_daily_cost_usd=0.05,
            ),
        )
        assert tight_guard.try_reserve_llm(calls=1, estimated_cost_usd=0.01, date_kst=tight_date) is True
        assert tight_guard.try_reserve_llm(calls=1, estimated_cost_usd=0.01, date_kst=tight_date) is False
        tripped_ledger = test_db.daily_cost_ledger.find_one({"date_kst": tight_date})
        assert tripped_ledger["circuit_tripped"] is True
        assert test_db.batch_runs.count_documents({}) == 3
        print("[PASS] BudgetGuard circuit breaker & batch_runs history verified.")
    finally:
        client.drop_database("trend_scout_test")
        client.close()


if __name__ == "__main__":
    main()
