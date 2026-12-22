from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from config.schema import ShortItem

logger = logging.getLogger(__name__)


def _parse_ts(val: Any) -> int:
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str) and val:
        try:
            return int(datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


def collect(cfg: dict[str, Any]) -> list[ShortItem]:
    """
    Collect TikTok videos:
    - Uses Apify Actor when APIFY_TOKEN is set.
    - Supports fallback metadata extraction via yt-dlp on explicitly configured public_urls
      (no cookies, no custom User-Agent injection; skips photo slides gracefully).
    """
    tk_cfg = cfg.get("tiktok", {})
    token = os.getenv("APIFY_TOKEN")
    items: list[ShortItem] = []

    if token:
        from apify_client import ApifyClient

        actor_id = tk_cfg.get("actor_id", "clockworks/tiktok-scraper")
        results_limit = int(tk_cfg.get("results_limit", 10))
        keywords = tk_cfg.get("keywords", [])

        if keywords:
            client = ApifyClient(token)
            run_input = {
                "searchQueries": keywords,
                "resultsPerPage": results_limit,
            }
            logger.info("[tiktok] Running Apify actor %s for %d keywords", actor_id, len(keywords))
            run = client.actor(actor_id).call(run_input=run_input)
            for raw in client.dataset(run["defaultDatasetId"]).iterate_items():
                vid_id = raw.get("id")
                web_url = raw.get("webVideoUrl") or raw.get("url")
                if not vid_id or not web_url:
                    continue
                author_meta = raw.get("authorMeta") or {}
                video_meta = raw.get("videoMeta") or {}
                items.append(
                    ShortItem(
                        platform="tiktok",
                        item_id=str(vid_id),
                        url=str(web_url),
                        author=str(author_meta.get("name") or author_meta.get("nickName") or "tiktok"),
                        title=str(raw.get("text") or "")[:200],
                        views=int(raw.get("playCount") or 0),
                        likes=int(raw.get("diggCount") or 0),
                        comments=int(raw.get("commentCount") or 0),
                        upload_ts=_parse_ts(raw.get("createTimeISO") or raw.get("createTime")),
                        duration_sec=float(video_meta.get("duration") or 0.0),
                    )
                )
    else:
        logger.info("[tiktok] APIFY_TOKEN not set; skipping Apify TikTok actor.")

    # Fallback: explicitly configured public TikTok URLs via yt-dlp (no cookies / no custom UA)
    public_urls = tk_cfg.get("public_urls", [])
    if public_urls:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
        }
        for url in public_urls:
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if not info:
                    continue
                vid_id = str(info.get("id") or "")
                if not vid_id:
                    continue
                items.append(
                    ShortItem(
                        platform="tiktok",
                        item_id=vid_id,
                        url=str(info.get("webpage_url") or url),
                        author=str(info.get("uploader") or info.get("creator") or "tiktok"),
                        title=str(info.get("title") or info.get("description") or "")[:200],
                        views=int(info.get("view_count") or 0),
                        likes=int(info.get("like_count") or 0),
                        comments=int(info.get("comment_count") or 0),
                        upload_ts=int(info.get("timestamp") or 0),
                        duration_sec=float(info.get("duration") or 0.0),
                    )
                )
            except DownloadError as exc:
                if "Unsupported URL" in str(exc):
                    logger.warning("[tiktok] Skipping unsupported URL (e.g. photo slide): %s", url)
                else:
                    logger.warning("[tiktok] yt-dlp failed for %s: %s", url, exc)
            except Exception as exc:
                logger.warning("[tiktok] Unexpected error for %s: %s", url, exc)

    logger.info("[tiktok] Collected %d TikTok items.", len(items))
    return items
