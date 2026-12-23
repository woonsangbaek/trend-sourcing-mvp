from __future__ import annotations

import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from core.models import VideoItem

logger = logging.getLogger(__name__)

# Pre-filtered zero-bypass research launchpad for 20s-40s commerce sourcing
CURATED_RESEARCH_LAUNCHPAD: list[dict[str, Any]] = [
    {
        "id": "meta_ads_kr",
        "name": "Meta Ad Library (한국 · 무료배송 동영상 광고)",
        "layer": "Paid Validation",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=KR&media_type=video&q=%22%EB%AC%B4%EB%A3%8C%EB%B0%B0%EC%86%A1%22&search_type=keyword_exact_phrase",
        "signal": "수주~수개월째 계속 도는 광고 = 마진 나오는 위닝 상품",
    },
    {
        "id": "meta_ads_us",
        "name": "Meta Ad Library (미국 · Free Shipping 동영상)",
        "layer": "Paid Validation",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=US&media_type=video&q=%22free%20shipping%22&search_type=keyword_exact_phrase",
        "signal": "Shopify 글로벌 확장 전 선검증된 데모 광고 발굴",
    },
    {
        "id": "amazon_movers_kitchen",
        "name": "Amazon Movers & Shakers (Kitchen)",
        "layer": "Sales Spike",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://www.amazon.com/gp/movers-and-shakers/kitchen",
        "signal": "최근 24시간 실제 판매 순위 급등 주방/정리 용품",
    },
    {
        "id": "amazon_movers_home",
        "name": "Amazon Movers & Shakers (Home & Garden)",
        "layer": "Sales Spike",
        "cohorts": ["30s", "40s"],
        "url": "https://www.amazon.com/gp/movers-and-shakers/home-garden",
        "signal": "생활·수납·인테리어 급상승 히트템",
    },
    {
        "id": "wadiz_funding",
        "name": "와디즈 (Wadiz · 리빙/테크 펀딩)",
        "layer": "Pre-Order Validation",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://www.wadiz.io/web/wcampaign/search?keyword=%EC%A0%95%EB%A6%AC",
        "signal": "한국 20~40대가 선결제로 검증한 문제해결 신제품",
    },
    {
        "id": "kickstarter_design",
        "name": "Kickstarter (Design & Tech)",
        "layer": "Pre-Order Validation",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://www.kickstarter.com/discover/categories/design?sort=magic",
        "signal": "글로벌 얼리어답터 선결제 아이템 (특허/독점 여부 확인 필수)",
    },
    {
        "id": "naver_datalab",
        "name": "네이버 데이터랩 쇼핑 인사이트",
        "layer": "KR Click Trend",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://datalab.naver.com/shoppingInsight/sCategory.naver",
        "signal": "연령·성별별 실제 네이버 쇼핑 클릭량 급상승 키워드",
    },
    {
        "id": "tiktok_creative_center",
        "name": "TikTok Creative Center (Top Products)",
        "layer": "Paid Validation",
        "cohorts": ["20s", "30s"],
        "url": "https://ads.tiktok.com/business/creativecenter/inspiration/topads/pc/en",
        "signal": "틱톡 공식 광고 성과 상위 상품 및 후킹 포맷",
    },
    {
        "id": "ohou_best",
        "name": "오늘의집 베스트 (리빙/수납)",
        "layer": "KR Needs",
        "cohorts": ["20s", "30s", "40s"],
        "url": "https://ohou.se/store/ranks?type=best",
        "signal": "자취·살림·신혼 20~40대 실제 구매 리뷰 급증 상품",
    },
    {
        "id": "oliveyoung_best",
        "name": "올리브영 랭킹 (뷰티툴/라이프)",
        "layer": "KR Needs",
        "cohorts": ["20s", "30s"],
        "url": "https://www.oliveyoung.co.kr/store/main/getBestList.do",
        "signal": "20~30대 뷰티 디바이스·소품·루틴 수요 파악",
    },
]

# Naver Shopping standard category codes (official DataLab Shopping Insight API)
NAVER_CATEGORIES = [
    {"name": "생활/건강", "param": ["50000008"]},
    {"name": "디지털/가전", "param": ["50000003"]},
    {"name": "가구/인테리어", "param": ["50000004"]},
    {"name": "출산/육아", "param": ["50000005"]},
    {"name": "화장품/미용", "param": ["50000002"]},
]


def fetch_naver_datalab_insights(ages: list[str] | None = None) -> dict[str, Any]:
    """
    Calls the official free Naver DataLab Shopping Insight API when
    NAVER_CLIENT_ID and NAVER_CLIENT_SECRET are configured.
    """
    cid = os.getenv("NAVER_CLIENT_ID")
    csec = os.getenv("NAVER_CLIENT_SECRET")
    if not cid or not csec:
        return {
            "configured": False,
            "status": "not_configured",
            "message": "NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 미설정 — 설정 시 20·30·40대 실시간 쇼핑 클릭 지수 자동 연동",
            "results": [],
        }

    end_dt = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_dt = end_dt - timedelta(days=30)
    payload = {
        "startDate": start_dt.isoformat(),
        "endDate": end_dt.isoformat(),
        "timeUnit": "week",
        "category": NAVER_CATEGORIES,
        "ages": ages or ["20", "30", "40"],
    }
    try:
        resp = requests.post(
            "https://openapi.naver.com/v1/datalab/shopping/categories",
            headers={
                "X-Naver-Client-Id": cid,
                "X-Naver-Client-Secret": csec,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        summary = []
        for item in data.get("results") or []:
            points = item.get("data") or []
            if len(points) >= 2:
                prev_r = float(points[-2].get("ratio") or 0)
                last_r = float(points[-1].get("ratio") or 0)
                delta = round(((last_r - prev_r) / max(prev_r, 0.1)) * 100.0, 1)
            else:
                last_r = float(points[-1].get("ratio") or 0) if points else 0.0
                delta = 0.0
            summary.append(
                {
                    "category": item.get("title"),
                    "latest_ratio": round(last_r, 1),
                    "wow_change_pct": delta,
                    "points": points,
                }
            )
        summary.sort(key=lambda x: x["wow_change_pct"], reverse=True)
        return {
            "configured": True,
            "status": "ok",
            "ages": ages or ["20", "30", "40"],
            "results": summary,
        }
    except Exception as exc:
        logger.warning("[commerce:datalab] API failed: %s", exc)
        return {
            "configured": True,
            "status": "error",
            "message": str(exc),
            "results": [],
        }


def normalize_commerce_imports(raw_items: list[dict[str, Any]]) -> list[VideoItem]:
    """
    Converts curated items pasted from Amazon Movers, Wadiz, Kickstarter,
    Meta Ad Library, Olive Young, Daiso, or Today's House into unified VideoItem objects.
    """
    out: list[VideoItem] = []
    now_ts = int(datetime.now(timezone.utc).timestamp())
    for raw in raw_items:
        url = str(raw.get("url") or "").strip()
        title = str(raw.get("title") or "").strip()
        if not title and not url:
            continue
        source = str(raw.get("source") or "commerce_manual").strip()
        safe_url = url or f"https://www.google.com/search?q={requests.utils.quote(title)}"
        item_id = hashlib.sha1(f"{source}:{safe_url}:{title}".encode("utf-8")).hexdigest()[:12]
        price_hint = str(raw.get("price") or "").strip()
        note = str(raw.get("note") or raw.get("description") or "").strip()
        desc = " | ".join([x for x in [f"출처: {source}", f"가격: {price_hint}" if price_hint else "", note] if x])
        rank_jump = int(raw.get("rank_jump_pct") or raw.get("views") or 50000)

        out.append(
            VideoItem(
                platform="commerce",
                item_id=item_id,
                url=safe_url,
                author=source,
                title=title[:160],
                description=desc[:600],
                views=max(rank_jump, 10000),
                likes=int(raw.get("supporters") or raw.get("reviews") or 0),
                comments=int(raw.get("comments") or 0),
                upload_ts=now_ts,
                stream="commerce_import",
                matched_query=source,
                has_commerce_link=True,
                commerce_links=[safe_url] if url else [],
            )
        )
    return out
