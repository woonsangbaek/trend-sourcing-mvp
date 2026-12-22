from __future__ import annotations

import os
import uuid
from typing import Any

from core.models import ProductCandidate, StoreDraft


def build_shopify_draft(candidate: ProductCandidate, cfg: dict[str, Any]) -> StoreDraft:
    """Builds a real Shopify Admin REST API product draft payload (status='draft')."""
    ext = candidate.extraction
    mc = candidate.market
    vid = candidate.video
    store_cfg = cfg.get("stores", {}).get("shopify", {})
    usd_krw = float(cfg.get("project", {}).get("usd_krw_rate", 1420))
    creds_ok = bool(os.getenv("SHOPIFY_STORE_DOMAIN") and os.getenv("SHOPIFY_ACCESS_TOKEN"))

    title = (ext.product_name_en if ext and ext.product_name_en else "") or (
        ext.product_name_ko if ext and ext.product_name_ko else vid.title[:60]
    )
    krw_price = mc.median_price_krw if mc and mc.median_price_krw > 0 else 24900
    usd_price = round(max(krw_price / usd_krw, 12.99), 2)
    compare_price = round(usd_price * 1.35, 2)
    tags = list(dict.fromkeys((ext.keywords_en if ext else []) + (ext.keywords_ko if ext else []) + [vid.platform, "trendflow"]))

    compliance: list[str] = []
    if ext and ext.risk_flags.reasons:
        compliance.extend(ext.risk_flags.reasons)

    if ext and ext.risk_flags.level == "high":
        status = "blocked_risk"
    elif candidate.decision == "approved":
        status = "draft_ready"
    else:
        status = "awaiting_approval"

    payload = {
        "product": {
            "title": title,
            "body_html": (
                f"<p><strong>Why trending:</strong> {ext.why_viral_one_line if ext else vid.title}</p>"
                f"<p>Source video ({vid.platform}): <a href='{vid.url}' target='_blank'>{vid.url}</a></p>"
                f"<p><em>Generated as DRAFT by TrendFlow Sourcing Studio — verify supplier cost & compliance before publishing.</em></p>"
            ),
            "vendor": store_cfg.get("vendor", "TrendFlow Curated"),
            "product_type": ext.category if ext else "general",
            "status": "draft",
            "tags": ", ".join(tags),
            "variants": [
                {
                    "price": f"{usd_price:.2f}",
                    "compare_at_price": f"{compare_price:.2f}",
                    "inventory_management": "shopify",
                    "sku": f"TF-{vid.platform[:2].upper()}-{vid.item_id[:8]}",
                    "requires_shipping": True,
                }
            ],
            "metafields": [
                {"namespace": "trendflow", "key": "source_url", "value": vid.url, "type": "url"},
                {"namespace": "trendflow", "key": "outlier_ratio", "value": str(vid.outlier_ratio), "type": "single_line_text_field"},
                {"namespace": "trendflow", "key": "risk_level", "value": ext.risk_flags.level if ext else "low", "type": "single_line_text_field"},
            ],
        }
    }

    return StoreDraft(
        draft_id=f"sh_{uuid.uuid4().hex[:8]}",
        candidate_key=candidate.candidate_key,
        store="shopify",
        status=status,  # type: ignore[arg-type]
        api_endpoint="POST /admin/api/2025-10/products.json",
        credentials_configured=creds_ok,
        title=title,
        price_display=f"${usd_price:.2f} (compare ${compare_price:.2f})",
        estimated_margin_pct=mc.estimated_margin_pct if mc else 0.0,
        tags=tags,
        compliance_notes=compliance,
        payload=payload,
    )


def build_smartstore_draft(candidate: ProductCandidate, cfg: dict[str, Any]) -> StoreDraft:
    """Builds a real Naver SmartStore Commerce API v2 product registration payload (WAIT status)."""
    ext = candidate.extraction
    mc = candidate.market
    vid = candidate.video
    store_cfg = cfg.get("stores", {}).get("smartstore", {})
    creds_ok = bool(os.getenv("NAVER_COMMERCE_CLIENT_ID") and os.getenv("NAVER_COMMERCE_CLIENT_SECRET"))

    title = (ext.product_name_ko if ext and ext.product_name_ko else "") or vid.title[:50]
    sale_price = int(mc.median_price_krw if mc and mc.median_price_krw > 0 else 24900)
    delivery_fee = int(store_cfg.get("delivery_fee_krw", 3000))
    tags = list(dict.fromkeys((ext.keywords_ko if ext else []) + ([mc.primary_keyword] if mc and mc.primary_keyword else [])))[:10]

    compliance: list[str] = []
    if ext and ext.risk_flags.reasons:
        compliance.extend(ext.risk_flags.reasons)
    if ext and ext.risk_flags.kc_required:
        compliance.append("등록 전 KC 인증번호 입력 필수 (미입력 시 판매 제한)")

    if ext and ext.risk_flags.level == "high":
        status = "blocked_risk"
    elif candidate.decision == "approved":
        status = "draft_ready"
    else:
        status = "awaiting_approval"

    payload = {
        "originProduct": {
            "statusType": "WAIT",  # Safe draft state before human confirmation
            "saleType": "NEW",
            "leafCategoryId": "PENDING_NAVER_CATEGORY_MAP",
            "name": title[:100],
            "detailContent": (
                f"<div><h3>{title}</h3>"
                f"<p>{ext.why_viral_one_line if ext else ''}</p>"
                f"<p>참고 영상: {vid.url}</p>"
                f"<p><strong>권장 매입가 상한(25~30% 마진 기준):</strong> {mc.max_sourcing_cost_krw if mc else 0:,}원</p></div>"
            ),
            "salePrice": sale_price,
            "stockQuantity": 100,
            "deliveryInfo": {
                "deliveryType": "DELIVERY",
                "deliveryAttributeType": "NORMAL",
                "deliveryFee": {
                    "deliveryFeeType": "PAID",
                    "baseFee": delivery_fee,
                },
            },
            "detailAttribute": {
                "afterServiceInfo": {
                    "afterServiceTelephoneNumber": "000-0000-0000",
                    "afterServiceGuideContent": "문의 남겨주시면 신속히 답변드리겠습니다.",
                },
                "originAreaInfo": {"originAreaCode": "0200037", "content": "중국"},
                "sellerCommentContent": f"TrendFlow draft · max sourcing cost {mc.max_sourcing_cost_krw if mc else 0} KRW",
                "seoInfo": {
                    "sellerTags": [{"text": t} for t in tags],
                },
                "productCertificationInfos": (
                    [{"certificationInfoId": None, "kind": "KC_CERTIFICATION_REQUIRED"}]
                    if (ext and ext.risk_flags.kc_required)
                    else []
                ),
            },
        },
        "smartstoreChannelProduct": {
            "channelProductDisplayStatusType": "SUSPENSION",
        },
    }

    return StoreDraft(
        draft_id=f"ss_{uuid.uuid4().hex[:8]}",
        candidate_key=candidate.candidate_key,
        store="smartstore",
        status=status,  # type: ignore[arg-type]
        api_endpoint="POST /external/v2/products",
        credentials_configured=creds_ok,
        title=title,
        price_display=f"₩{sale_price:,} (배송비 ₩{delivery_fee:,})",
        estimated_margin_pct=mc.estimated_margin_pct if mc else 0.0,
        tags=tags,
        compliance_notes=compliance,
        payload=payload,
    )
