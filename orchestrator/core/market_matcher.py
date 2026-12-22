from __future__ import annotations

import logging
import os
import statistics
import urllib.parse
from typing import Any

import requests

from core.models import ExtractionResult, MarketCheck, VideoItem

logger = logging.getLogger(__name__)

# Conservative category reference retail prices (KRW) used ONLY when NAVER_CLIENT_ID is absent
CATEGORY_REF_PRICE_KRW: dict[str, int] = {
    "kitchen_home": 22900,
    "desk_office": 29900,
    "cleaning_bath": 24900,
    "outdoor_travel": 34900,
    "pet_supplies": 25900,
    "beauty_personal": 27900,
    "tech_gadget": 39900,
    "home_living": 23900,
}


def check_domestic_market(
    video: VideoItem,
    ext: ExtractionResult,
    market_cfg: dict[str, Any],
) -> MarketCheck:
    """
    Matches extracted keywords against Naver Shopping Search API when configured.
    Without credentials, generates direct Naver/AliExpress verification links and
    a transparently labeled heuristic margin ceiling (`source_mode='heuristic_estimate'`).
    """
    primary_kw = (
        ext.keywords_ko[0]
        if ext.keywords_ko
        else (ext.product_name_ko or ext.product_name_en or video.matched_query or video.title[:20])
    )
    ali_kw = ext.sourcing_terms_1688_ali[0] if ext.sourcing_terms_1688_ali else (ext.product_name_en or primary_kw)
    naver_url = f"https://search.shopping.naver.com/search/all?query={urllib.parse.quote(primary_kw)}"
    ali_url = f"https://www.aliexpress.com/wholesale?SearchText={urllib.parse.quote(ali_kw)}"

    price_floor = int(market_cfg.get("min_krw_price_floor", 15000))
    fee_rate = float(market_cfg.get("platform_fee_rate", 0.06))
    ship_krw = int(market_cfg.get("shipping_cost_krw", 3000))
    ad_rate = float(market_cfg.get("ad_buffer_rate", 0.10))
    target_margin = float(market_cfg.get("target_margin_max", 0.30))

    client_id = os.getenv("NAVER_CLIENT_ID")
    client_secret = os.getenv("NAVER_CLIENT_SECRET")

    if client_id and client_secret and ext.is_physical_product:
        try:
            resp = requests.get(
                "https://openapi.naver.com/v1/search/shop.json",
                headers={
                    "X-Naver-Client-Id": client_id,
                    "X-Naver-Client-Secret": client_secret,
                },
                params={"query": primary_kw, "display": 20, "sort": "sim"},
                timeout=8,
            )
            resp.raise_for_status()
            data = resp.json()
            total = int(data.get("total") or 0)
            prices = [int(it["lprice"]) for it in (data.get("items") or []) if int(it.get("lprice") or 0) > 0]
            min_p = min(prices) if prices else 0
            med_p = int(statistics.median(prices)) if prices else 0
            max_p = max(prices) if prices else 0
            sat = "low" if total < 500 else ("medium" if total < 5000 else "high")
            max_cost = int(max(med_p * (1 - fee_rate - ad_rate - target_margin) - ship_krw, 0))
            price_ok = med_p >= price_floor

            rec_score = _calc_score(video, ext, sat, price_ok)
            return MarketCheck(
                platform=video.platform,
                item_id=video.item_id,
                source_mode="naver_shopping_api",
                api_connected=True,
                primary_keyword=primary_kw,
                naver_search_url=naver_url,
                aliexpress_search_url=ali_url,
                total_listings=total,
                min_price_krw=min_p,
                median_price_krw=med_p,
                max_price_krw=max_p,
                saturation_level=sat,  # type: ignore[arg-type]
                max_sourcing_cost_krw=max_cost,
                estimated_margin_pct=round(target_margin * 100, 1),
                price_floor_passed=price_ok,
                recommendation_score=rec_score,
            )
        except Exception as exc:
            logger.warning("[market:naver] API call failed for '%s': %s", primary_kw, exc)

    # Transparent heuristic mode when Naver API keys are not yet configured
    ref_price = CATEGORY_REF_PRICE_KRW.get(ext.category, 0) if ext.is_physical_product else 0
    max_cost = int(max(ref_price * (1 - fee_rate - ad_rate - target_margin) - ship_krw, 0)) if ref_price else 0
    price_ok = ref_price >= price_floor
    sat = "unknown"
    rec_score = _calc_score(video, ext, sat, price_ok)

    return MarketCheck(
        platform=video.platform,
        item_id=video.item_id,
        source_mode="heuristic_estimate",
        api_connected=False,
        primary_keyword=primary_kw,
        naver_search_url=naver_url,
        aliexpress_search_url=ali_url,
        total_listings=0,
        min_price_krw=int(ref_price * 0.75) if ref_price else 0,
        median_price_krw=ref_price,
        max_price_krw=int(ref_price * 1.45) if ref_price else 0,
        saturation_level=sat,  # type: ignore[arg-type]
        max_sourcing_cost_krw=max_cost,
        estimated_margin_pct=round(target_margin * 100, 1) if ref_price else 0.0,
        price_floor_passed=price_ok,
        recommendation_score=rec_score,
    )


def _calc_score(video: VideoItem, ext: ExtractionResult, sat: str, price_ok: bool) -> float:
    if not ext.is_physical_product:
        return round(min(video.trend_score * 0.25, 24.0), 1)
    score = 40.0
    score += min(video.outlier_ratio * 8.0, 22.0)
    score += min(video.velocity_per_hr / 400.0, 16.0)
    if sat == "low":
        score += 18.0
    elif sat == "medium":
        score += 10.0
    elif sat == "unknown":
        score += 6.0
    if price_ok:
        score += 6.0
    if ext.risk_flags.level == "high":
        score -= 22.0
    elif ext.risk_flags.level == "medium":
        score -= 8.0
    return round(max(0.0, min(score, 100.0)), 1)
