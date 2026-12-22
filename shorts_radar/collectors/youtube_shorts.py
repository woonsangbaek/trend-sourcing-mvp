from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timezone
from typing import Any

import yt_dlp

from config.schema import ShortItem

logger = logging.getLogger(__name__)


def _parse_upload_ts(info: dict[str, Any]) -> int:
    ts = info.get("timestamp") or info.get("release_timestamp")
    if ts:
        return int(ts)
    upload_date = info.get("upload_date")
    if upload_date and len(str(upload_date)) == 8:
        try:
            dt = datetime.strptime(str(upload_date), "%Y%m%d").replace(
                tzinfo=timezone.utc
            )
            return int(dt.timestamp())
        except ValueError:
            pass
    return 0


def collect(cfg: dict[str, Any]) -> list[ShortItem]:
    """Collect recent YouTube Shorts metadata from seed channels."""
    yt_cfg = cfg.get("youtube_shorts", {})
    channels = yt_cfg.get("channels", [])
    max_per_channel = int(yt_cfg.get("max_videos_per_channel", 15))
    delay_range = yt_cfg.get("request_delay_sec", [2.0, 4.0])
    min_delay = float(delay_range[0]) if len(delay_range) >= 1 else 2.0
    max_delay = float(delay_range[1]) if len(delay_range) >= 2 else 4.0

    filter_cfg = cfg.get("filter", {})
    max_age_hours = float(filter_cfg.get("max_age_hours", 168))
    now_ts = int(time.time())

    items: list[ShortItem] = []

    flat_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "playlistend": max_per_channel,
        "skip_download": True,
        "ignoreerrors": True,
    }
    detail_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
    }

    for idx, ch in enumerate(channels):
        ch_url = ch.get("url") if isinstance(ch, dict) else str(ch)
        ch_name = ch.get("name", ch_url) if isinstance(ch, dict) else ch_url
        if not ch_url:
            continue

        logger.info("[youtube] Scanning channel %s (%s)", ch_name, ch_url)
        try:
            with yt_dlp.YoutubeDL(flat_opts) as ydl:
                playlist_info = ydl.extract_info(ch_url, download=False)
        except Exception as exc:
            logger.warning("[youtube] Failed flat scan for %s: %s", ch_url, exc)
            continue

        if not playlist_info:
            continue

        entries = playlist_info.get("entries") or []
        channel_author = playlist_info.get("channel") or playlist_info.get("uploader") or ch_name

        # Note: extract_flat on /shorts gives entries in reverse-chronological order (newest first).
        # We inspect up to max_per_channel entries; if consecutive old videos exceed max_age_hours, stop early to save requests.
        consecutive_old = 0
        for entry in entries[:max_per_channel]:
            if not entry:
                continue
            vid_id = entry.get("id")
            if not vid_id:
                continue
            video_url = entry.get("url") or f"https://www.youtube.com/shorts/{vid_id}"
            if not video_url.startswith("http"):
                video_url = f"https://www.youtube.com/shorts/{vid_id}"

            time.sleep(random.uniform(min_delay, max_delay))

            try:
                with yt_dlp.YoutubeDL(detail_opts) as ydl:
                    info = ydl.extract_info(video_url, download=False)
            except Exception as exc:
                logger.warning("[youtube] Failed detail fetch for %s: %s", vid_id, exc)
                continue

            if not info:
                continue

            upload_ts = _parse_upload_ts(info)
            if upload_ts > 0:
                age_hours = (now_ts - upload_ts) / 3600.0
                if age_hours > max_age_hours * 4.0:
                    consecutive_old += 1
                    if consecutive_old >= 5:
                        logger.info(
                            "[youtube] Reached much older uploads on %s; stopping channel scan early.",
                            ch_name,
                        )
                        break
                else:
                    consecutive_old = 0

            author = info.get("channel") or info.get("uploader") or channel_author
            items.append(
                ShortItem(
                    platform="youtube",
                    item_id=str(vid_id),
                    url=f"https://www.youtube.com/shorts/{vid_id}",
                    author=str(author),
                    title=str(info.get("title") or ""),
                    views=int(info.get("view_count") or 0),
                    likes=int(info.get("like_count") or 0),
                    comments=int(info.get("comment_count") or 0),
                    upload_ts=upload_ts,
                    duration_sec=float(info.get("duration") or 0.0),
                )
            )

        if idx < len(channels) - 1:
            time.sleep(random.uniform(min_delay, max_delay))

    logger.info("[youtube] Collected %d raw Shorts items.", len(items))
    return items
