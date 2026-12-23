from __future__ import annotations

import logging
import os
import random
import time
from datetime import datetime, timezone
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from core.models import QueryPlan, VideoItem

logger = logging.getLogger(__name__)


def _parse_upload_ts(info: dict[str, Any]) -> int:
    ts = info.get("timestamp") or info.get("release_timestamp")
    if ts:
        return int(ts)
    ud = info.get("upload_date")
    if ud and len(str(ud)) == 8:
        try:
            return int(datetime.strptime(str(ud), "%Y%m%d").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
    return 0


def _yt_embed_url(video_id: str) -> str:
    return f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0&modestbranding=1"


def collect_youtube_channels(
    channels: list[dict[str, Any]],
    max_per_channel: int = 8,
    delay_range: tuple[float, float] = (0.8, 1.6),
) -> list[VideoItem]:
    """Stream A: Trend/benchmark YouTube Shorts channels via yt-dlp flat + detail extraction."""
    items: list[VideoItem] = []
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

    for ch in channels:
        if not ch.get("enabled", True):
            continue
        ch_url = ch.get("url", "")
        ch_name = ch.get("name", ch_url)
        if not ch_url:
            continue
        logger.info("[discovery:yt_channel] Scanning %s", ch_name)
        try:
            with yt_dlp.YoutubeDL(flat_opts) as ydl:
                playlist_info = ydl.extract_info(ch_url, download=False)
        except Exception as exc:
            logger.warning("[discovery:yt_channel] Failed %s: %s", ch_url, exc)
            continue

        entries = (playlist_info or {}).get("entries") or []
        for entry in entries[:max_per_channel]:
            if not entry or not entry.get("id"):
                continue
            vid_id = str(entry["id"])
            time.sleep(random.uniform(delay_range[0], delay_range[1]))
            try:
                with yt_dlp.YoutubeDL(detail_opts) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/shorts/{vid_id}", download=False)
            except Exception as exc:
                logger.warning("[discovery:yt_channel] Detail failed for %s: %s", vid_id, exc)
                continue
            if not info:
                continue
            items.append(
                VideoItem(
                    platform="youtube",
                    item_id=vid_id,
                    url=f"https://www.youtube.com/shorts/{vid_id}",
                    embed_url=_yt_embed_url(vid_id),
                    author=str(info.get("channel") or info.get("uploader") or ch_name),
                    title=str(info.get("title") or ""),
                    description=str(info.get("description") or "")[:1200],
                    views=int(info.get("view_count") or 0),
                    likes=int(info.get("like_count") or 0),
                    comments=int(info.get("comment_count") or 0),
                    channel_subs=int(info.get("channel_follower_count") or 0),
                    upload_ts=_parse_upload_ts(info),
                    duration_sec=float(info.get("duration") or 0.0),
                    thumbnail_url=str(info.get("thumbnail") or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"),
                    stream="channel_feed",
                    matched_query=ch_name,
                )
            )
    return items


def _to_hashtag_slug(text: str) -> str:
    import re

    return re.sub(r"[^\w가-힣]", "", text).strip().lower()


def collect_youtube_search(
    query_plan: QueryPlan,
    max_per_query: int = 6,
    max_total_queries: int = 4,
    delay_range: tuple[float, float] = (0.6, 1.2),
) -> list[VideoItem]:
    """
    Stream B: Augmented keyword/hashtag discovery on pure YouTube Shorts feeds
    (`https://www.youtube.com/hashtag/{tag}/shorts`) at zero API cost, with ytsearch fallback.
    """
    import urllib.parse

    yt_queries = [q for q in query_plan.queries if q.platform in ("youtube", "instagram", "all")]
    # Prioritize user_seed -> translated_en -> trend_velocity -> hashtag -> synonym_ko
    priority = {"user_seed": 0, "translated_en": 1, "trend_velocity": 2, "hashtag": 2, "synonym_ko": 3, "llm_expanded": 1}
    yt_queries.sort(key=lambda q: priority.get(q.strategy, 9))

    seen_slugs: set[str] = set()
    selected = []
    for q in yt_queries:
        slug = _to_hashtag_slug(q.query)
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        selected.append((q, slug))
        if len(selected) >= max_total_queries:
            break

    items: list[VideoItem] = []
    seen_ids: set[str] = set()
    flat_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "playlistend": max_per_query,
        "skip_download": True,
        "ignoreerrors": True,
    }
    detail_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
    }

    for q, slug in selected:
        hashtag_url = f"https://www.youtube.com/hashtag/{urllib.parse.quote(slug)}/shorts"
        stream_kind = "trend_search" if q.strategy == "trend_velocity" else "keyword_search"
        logger.info("[discovery:yt_hashtag] Fetching #%s (%s)", slug, q.strategy)
        entries = []
        try:
            with yt_dlp.YoutubeDL(flat_opts) as ydl:
                res = ydl.extract_info(hashtag_url, download=False)
            entries = (res or {}).get("entries") or []
        except Exception as exc:
            logger.warning("[discovery:yt_hashtag] Failed #%s: %s", slug, exc)

        # Fallback to ytsearch if hashtag feed returned nothing
        if not entries:
            search_spec = f"ytsearch{max_per_query}:{q.query} shorts"
            try:
                with yt_dlp.YoutubeDL({**detail_opts, "extract_flat": True}) as ydl:
                    res = ydl.extract_info(search_spec, download=False)
                entries = (res or {}).get("entries") or []
            except Exception as exc:
                logger.warning("[discovery:yt_search] Fallback failed for '%s': %s", q.query, exc)
                continue

        fetched_for_q = 0
        for entry in entries:
            if fetched_for_q >= max_per_query:
                break
            if not entry or not entry.get("id"):
                continue
            vid_id = str(entry["id"])
            if vid_id in seen_ids:
                continue
            seen_ids.add(vid_id)
            time.sleep(random.uniform(delay_range[0], delay_range[1]))
            try:
                with yt_dlp.YoutubeDL(detail_opts) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/shorts/{vid_id}", download=False)
            except Exception as exc:
                logger.warning("[discovery:yt_hashtag] Detail failed for %s: %s", vid_id, exc)
                continue
            if not info:
                continue
            dur = float(info.get("duration") or 0.0)
            if dur > 180.0:
                continue
            fetched_for_q += 1
            items.append(
                VideoItem(
                    platform="youtube",
                    item_id=vid_id,
                    url=f"https://www.youtube.com/shorts/{vid_id}",
                    embed_url=_yt_embed_url(vid_id),
                    author=str(info.get("channel") or info.get("uploader") or ""),
                    title=str(info.get("title") or ""),
                    description=str(info.get("description") or "")[:1200],
                    views=int(info.get("view_count") or 0),
                    likes=int(info.get("like_count") or 0),
                    comments=int(info.get("comment_count") or 0),
                    channel_subs=int(info.get("channel_follower_count") or 0),
                    upload_ts=_parse_upload_ts(info),
                    duration_sec=dur,
                    thumbnail_url=str(info.get("thumbnail") or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"),
                    stream=stream_kind,  # type: ignore[arg-type]
                    matched_query=f"#{slug}",
                )
            )
    return items


def collect_tiktok(
    query_plan: QueryPlan,
    cfg: dict[str, Any],
) -> tuple[list[VideoItem], str]:
    """Stream C: TikTok via Apify (if APIFY_TOKEN present) or public_urls via yt-dlp."""
    token = os.getenv("APIFY_TOKEN")
    tk_cfg = cfg.get("discovery", {}).get("tiktok", {})
    items: list[VideoItem] = []

    if token:
        from apify_client import ApifyClient

        keywords = [q.query for q in query_plan.queries if q.platform in ("tiktok", "all")][:5]
        if keywords:
            client = ApifyClient(token)
            actor_id = tk_cfg.get("actor_id", "clockworks/tiktok-scraper")
            run = client.actor(actor_id).call(
                run_input={
                    "searchQueries": keywords,
                    "resultsPerPage": int(tk_cfg.get("results_limit", 10)),
                }
            )
            for raw in client.dataset(run["defaultDatasetId"]).iterate_items():
                vid_id = str(raw.get("id") or "")
                web_url = str(raw.get("webVideoUrl") or raw.get("url") or "")
                if not vid_id or not web_url:
                    continue
                author_meta = raw.get("authorMeta") or {}
                video_meta = raw.get("videoMeta") or {}
                items.append(
                    VideoItem(
                        platform="tiktok",
                        item_id=vid_id,
                        url=web_url,
                        embed_url=f"https://www.tiktok.com/embed/v2/{vid_id}",
                        author=str(author_meta.get("name") or author_meta.get("nickName") or "tiktok"),
                        title=str(raw.get("text") or "")[:200],
                        description=str(raw.get("text") or "")[:600],
                        views=int(raw.get("playCount") or 0),
                        likes=int(raw.get("diggCount") or 0),
                        comments=int(raw.get("commentCount") or 0),
                        upload_ts=int(raw.get("createTime") or 0),
                        duration_sec=float(video_meta.get("duration") or 0.0),
                        stream="keyword_search",
                        matched_query=keywords[0],
                    )
                )
        return items, f"Apify 연동 수집 완료 ({len(items)}건)"

    public_urls = tk_cfg.get("public_urls") or []
    if public_urls:
        ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True}
        for url in public_urls:
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if info and info.get("id"):
                    vid_id = str(info["id"])
                    items.append(
                        VideoItem(
                            platform="tiktok",
                            item_id=vid_id,
                            url=str(info.get("webpage_url") or url),
                            embed_url=f"https://www.tiktok.com/embed/v2/{vid_id}",
                            author=str(info.get("uploader") or "tiktok"),
                            title=str(info.get("title") or info.get("description") or "")[:200],
                            views=int(info.get("view_count") or 0),
                            likes=int(info.get("like_count") or 0),
                            comments=int(info.get("comment_count") or 0),
                            upload_ts=int(info.get("timestamp") or 0),
                            duration_sec=float(info.get("duration") or 0.0),
                            stream="keyword_search",
                            matched_query="public_url",
                        )
                    )
            except DownloadError as exc:
                logger.warning("[discovery:tiktok] Skipping %s: %s", url, exc)
        return items, f"공개 URL yt-dlp 폴백 수집 완료 ({len(items)}건)"

    return [], "APIFY_TOKEN 미설정 — 건너뜀 (비용 $0.00)"


def collect_instagram(
    query_plan: QueryPlan,
    cfg: dict[str, Any],
) -> tuple[list[VideoItem], str]:
    """Stream D: Instagram Reels via Apify (if APIFY_TOKEN present)."""
    token = os.getenv("APIFY_TOKEN")
    if not token:
        return [], "APIFY_TOKEN 미설정 — 건너뜀 (비용 $0.00)"

    from apify_client import ApifyClient

    ig_cfg = cfg.get("discovery", {}).get("instagram", {})
    actor_id = ig_cfg.get("actor_id", "apify/instagram-reel-scraper")
    hashtags = [
        q.query.lstrip("#")
        for q in query_plan.queries
        if q.platform == "instagram" and q.strategy == "hashtag"
    ][:4]
    if not hashtags:
        hashtags = list(ig_cfg.get("hashtags") or [])[:4]

    urls = [f"https://www.instagram.com/explore/tags/{h}/" for h in hashtags]
    client = ApifyClient(token)
    run = client.actor(actor_id).call(
        run_input={"username": urls, "resultsLimit": int(ig_cfg.get("results_limit", 10))}
    )
    items: list[VideoItem] = []
    for raw in client.dataset(run["defaultDatasetId"]).iterate_items():
        code = str(raw.get("shortCode") or raw.get("id") or "")
        if not code:
            continue
        items.append(
            VideoItem(
                platform="instagram",
                item_id=code,
                url=str(raw.get("url") or f"https://www.instagram.com/reel/{code}/"),
                embed_url=f"https://www.instagram.com/reel/{code}/embed",
                author=str(raw.get("ownerUsername") or "instagram"),
                title=str(raw.get("caption") or "")[:200],
                description=str(raw.get("caption") or "")[:600],
                views=int(raw.get("videoPlayCount") or raw.get("videoViewCount") or 0),
                likes=int(raw.get("likesCount") or 0),
                comments=int(raw.get("commentsCount") or 0),
                duration_sec=float(raw.get("videoDuration") or 0.0),
                stream="keyword_search",
                matched_query=f"#{hashtags[0]}" if hashtags else "instagram",
            )
        )
    return items, f"Apify 릴스 수집 완료 ({len(items)}건)"
