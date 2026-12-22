from __future__ import annotations

import logging
import sqlite3
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from config.schema import ShortItem

logger = logging.getLogger(__name__)


def _init_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            platform TEXT NOT NULL,
            item_id TEXT NOT NULL,
            url TEXT NOT NULL,
            author TEXT,
            title TEXT,
            upload_ts INTEGER,
            duration_sec REAL,
            first_seen_ts INTEGER NOT NULL,
            last_seen_ts INTEGER NOT NULL,
            latest_views INTEGER,
            latest_likes INTEGER,
            latest_comments INTEGER,
            velocity_per_hr REAL,
            outlier_ratio REAL,
            engagement_rate REAL,
            PRIMARY KEY (platform, item_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL,
            item_id TEXT NOT NULL,
            captured_ts INTEGER NOT NULL,
            views INTEGER NOT NULL,
            likes INTEGER NOT NULL,
            comments INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_snapshots_item ON snapshots(platform, item_id, captured_ts)"
    )
    conn.commit()


def filter_and_store(
    raw_items: list[ShortItem],
    cfg: dict[str, Any],
    db_path: Path,
    limit_override: int | None = None,
) -> tuple[list[ShortItem], dict[str, int]]:
    """
    1. Calculate channel median views, outlier_ratio, velocity_per_hr, engagement_rate.
    2. Deduplicate by (platform, item_id) and accumulate snapshots in SQLite.
    3. Filter by max_age_hours, min_views, min_outlier_ratio and return top N per platform.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    now_ts = int(time.time())

    filter_cfg = cfg.get("filter", {})
    max_age_hours = float(filter_cfg.get("max_age_hours", 168))
    min_views = int(filter_cfg.get("min_views", 30000))
    min_outlier_ratio = float(filter_cfg.get("min_outlier_ratio", 1.5))
    max_per_platform = int(filter_cfg.get("max_samples_per_platform", 5))
    if limit_override is not None and limit_override > 0:
        max_per_platform = min(max_per_platform, limit_override)

    # Deduplicate raw_items in memory first (in case multiple seeds overlap)
    dedup_map: dict[tuple[str, str], ShortItem] = {}
    for item in raw_items:
        dedup_map[(item.platform, item.item_id)] = item
    unique_items = list(dedup_map.values())

    # Group by (platform, author) to compute channel_median_views
    by_channel: dict[tuple[str, str], list[int]] = defaultdict(list)
    for item in unique_items:
        by_channel[(item.platform, item.author)].append(max(item.views, 0))

    channel_medians: dict[tuple[str, str], float] = {}
    for key, view_list in by_channel.items():
        med = float(statistics.median(view_list)) if view_list else 1.0
        channel_medians[key] = max(med, 1.0)

    enriched: list[ShortItem] = []
    for item in unique_items:
        med = channel_medians[(item.platform, item.author)]
        age_hours = (
            max((now_ts - item.upload_ts) / 3600.0, 1.0)
            if item.upload_ts > 0
            else max_age_hours + 1.0
        )
        velocity = round(item.views / age_hours, 2)
        outlier = round(item.views / med, 2)
        eng_rate = round((item.likes + item.comments) / max(item.views, 1), 4)

        enriched.append(
            item.model_copy(
                update={
                    "velocity_per_hr": velocity,
                    "outlier_ratio": outlier,
                    "engagement_rate": eng_rate,
                }
            )
        )

    # Store in SQLite + accumulate snapshots
    conn = sqlite3.connect(db_path)
    new_count = 0
    existing_count = 0
    try:
        _init_db(conn)
        cur = conn.cursor()
        for item in enriched:
            cur.execute(
                "SELECT first_seen_ts FROM items WHERE platform = ? AND item_id = ?",
                (item.platform, item.item_id),
            )
            row = cur.fetchone()
            if row is None:
                new_count += 1
                first_seen = now_ts
            else:
                existing_count += 1
                first_seen = int(row[0])

            cur.execute(
                """
                INSERT INTO items (
                    platform, item_id, url, author, title, upload_ts, duration_sec,
                    first_seen_ts, last_seen_ts, latest_views, latest_likes, latest_comments,
                    velocity_per_hr, outlier_ratio, engagement_rate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, item_id) DO UPDATE SET
                    url = excluded.url,
                    author = excluded.author,
                    title = excluded.title,
                    upload_ts = excluded.upload_ts,
                    duration_sec = excluded.duration_sec,
                    last_seen_ts = excluded.last_seen_ts,
                    latest_views = excluded.latest_views,
                    latest_likes = excluded.latest_likes,
                    latest_comments = excluded.latest_comments,
                    velocity_per_hr = excluded.velocity_per_hr,
                    outlier_ratio = excluded.outlier_ratio,
                    engagement_rate = excluded.engagement_rate
                """,
                (
                    item.platform,
                    item.item_id,
                    item.url,
                    item.author,
                    item.title,
                    item.upload_ts,
                    item.duration_sec,
                    first_seen,
                    now_ts,
                    item.views,
                    item.likes,
                    item.comments,
                    item.velocity_per_hr,
                    item.outlier_ratio,
                    item.engagement_rate,
                ),
            )
            cur.execute(
                """
                INSERT INTO snapshots (platform, item_id, captured_ts, views, likes, comments)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    item.platform,
                    item.item_id,
                    now_ts,
                    item.views,
                    item.likes,
                    item.comments,
                ),
            )
        conn.commit()
        total_db_items = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        total_db_snapshots = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    finally:
        conn.close()

    # Apply filter thresholds
    passed_by_platform: dict[str, list[ShortItem]] = defaultdict(list)
    for item in enriched:
        if item.upload_ts <= 0:
            continue
        age_hours = (now_ts - item.upload_ts) / 3600.0
        if age_hours > max_age_hours:
            continue
        if item.views < min_views:
            continue
        if item.outlier_ratio < min_outlier_ratio:
            continue
        passed_by_platform[item.platform].append(item)

    selected: list[ShortItem] = []
    for platform, p_items in passed_by_platform.items():
        p_items.sort(key=lambda x: (x.outlier_ratio, x.velocity_per_hr), reverse=True)
        selected.extend(p_items[:max_per_platform])

    stats = {
        "raw_collected": len(raw_items),
        "unique_in_batch": len(unique_items),
        "db_new_inserted": new_count,
        "db_existing_updated": existing_count,
        "db_total_items": int(total_db_items),
        "db_total_snapshots": int(total_db_snapshots),
        "filter_passed_total": sum(len(v) for v in passed_by_platform.values()),
        "selected_for_extraction": len(selected),
    }
    logger.info("[filter] Stats: %s", stats)
    return selected, stats
