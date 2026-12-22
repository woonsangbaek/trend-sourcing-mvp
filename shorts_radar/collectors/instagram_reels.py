from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any

from config.schema import ShortItem

logger = logging.getLogger(__name__)


def _parse_iso_ts(val: Any) -> int:
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str) and val:
        try:
            return int(datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


def collect(cfg: dict[str, Any]) -> list[ShortItem]:
    """Collect Instagram Reels via Apify when APIFY_TOKEN is set; otherwise skip cleanly."""
    token = os.getenv("APIFY_TOKEN")
    if not token:
        logger.info(
            "[instagram] APIFY_TOKEN not set; skipping Instagram Reels collection (mock skip)."
        )
        return []

    from apify_client import ApifyClient

    ig_cfg = cfg.get("instagram_reels", {})
    actor_id = ig_cfg.get("actor_id", "apify/instagram-reel-scraper")
    results_limit = int(ig_cfg.get("results_limit", 10))
    hashtags = ig_cfg.get("hashtags", [])
    profile_urls = ig_cfg.get("profile_urls", [])

    direct_urls = list(profile_urls)
    for tag in hashtags:
        clean_tag = str(tag).lstrip("#")
        direct_urls.append(f"https://www.instagram.com/explore/tags/{clean_tag}/")

    if not direct_urls:
        logger.info("[instagram] No hashtags or profile_urls configured; skipping.")
        return []

    client = ApifyClient(token)
    run_input = {
        "username": direct_urls,
        "resultsLimit": results_limit,
    }
    logger.info("[instagram] Running Apify actor %s for %d seeds", actor_id, len(direct_urls))
    run = client.actor(actor_id).call(run_input=run_input)
    dataset_items = client.dataset(run["defaultDatasetId"]).iterate_items()

    items: list[ShortItem] = []
    for raw in dataset_items:
        short_code = raw.get("shortCode") or raw.get("id")
        url = raw.get("url") or (
            f"https://www.instagram.com/reel/{short_code}/" if short_code else ""
        )
        if not short_code or not url:
            continue

        views = int(raw.get("videoPlayCount") or raw.get("videoViewCount") or raw.get("viewsCount") or 0)
        items.append(
            ShortItem(
                platform="instagram",
                item_id=str(short_code),
                url=url,
                author=str(raw.get("ownerUsername") or raw.get("ownerFullName") or "instagram"),
                title=str(raw.get("caption") or "")[:200],
                views=views,
                likes=int(raw.get("likesCount") or 0),
                comments=int(raw.get("commentsCount") or 0),
                upload_ts=_parse_iso_ts(raw.get("timestamp")),
                duration_sec=float(raw.get("videoDuration") or 0.0),
            )
        )

    logger.info("[instagram] Collected %d Reels items.", len(items))
    return items
