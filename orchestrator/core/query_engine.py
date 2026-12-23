from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any

from core.models import AugmentedQuery, QueryPlan

logger = logging.getLogger(__name__)

# Domain-tuned bilingual sourcing synonym map (smartstore / Shopify 2030 product categories)
CONCEPT_SYNONYMS: dict[str, dict[str, list[str]]] = {
    "주방": {
        "ko": ["주방 정리", "싱크대 수납", "주방 꿀템", "요리 도구"],
        "en": ["kitchen organizer", "kitchen gadget", "sink caddy", "kitchen finds"],
        "tags": ["주방꿀템", "살림템", "kitchengadgets"],
    },
    "정리": {
        "ko": ["수납 정리함", "공간 활용", "틈새 수납"],
        "en": ["storage organizer", "space saving", "home organization"],
        "tags": ["정리정돈", "수납꿀팁", "homeorganization"],
    },
    "자취": {
        "ko": ["자취 꿀템", "원룸 인테리어", "자취 필수템"],
        "en": ["apartment essentials", "small space finds", "dorm gadget"],
        "tags": ["자취꿀템", "원룸꾸미기", "apartmentfinds"],
    },
    "데스크": {
        "ko": ["데스크 셋업", "책상 정리", "사무실 꿀템", "재택근무 아이템"],
        "en": ["desk setup", "desk accessories", "desk gadget", "cable organizer"],
        "tags": ["데스크테리어", "desksetup", "deskfinds"],
    },
    "가젯": {
        "ko": ["미니 가젯", "아이디어 상품", "신박템", "전자 꿀템"],
        "en": ["cool tech gadget", "amazon tech finds", "useful gadget"],
        "tags": ["신박템", "테크꿀템", "techfinds"],
    },
    "청소": {
        "ko": ["청소 꿀템", "미니 청소기", "틈새 청소", "살림 꿀템"],
        "en": ["cleaning gadget", "cleaning hack product", "mini vacuum"],
        "tags": ["청소꿀템", "살림스타그램", "cleantok"],
    },
    "캠핑": {
        "ko": ["캠핑 용품", "감성 캠핑", "차박 꿀템"],
        "en": ["camping gear", "portable outdoor gadget", "mini camping light"],
        "tags": ["캠핑용품", "campinggear"],
    },
    "반려": {
        "ko": ["강아지 꿀템", "고양이 장난감", "펫 용품"],
        "en": ["pet gadget", "dog toy viral", "cat grooming brush"],
        "tags": ["강아지꿀템", "petfinds"],
    },
    "뷰티": {
        "ko": ["뷰티 디바이스", "화장대 정리", "헤어 꿀템"],
        "en": ["beauty tool", "makeup organizer", "hair styling gadget"],
        "tags": ["뷰티꿀템", "beautyfinds"],
    },
    "욕실": {
        "ko": ["욕실 정리", "화장실 꿀템", "무타공 선반"],
        "en": ["bathroom organizer", "shower caddy", "no drill shelf"],
        "tags": ["욕실정리", "bathroomfinds"],
    },
    "amazon": {
        "ko": ["아마존 꿀템", "해외 직구 신박템"],
        "en": ["amazon finds", "amazon must haves", "tiktok made me buy it"],
        "tags": ["amazonfinds", "tiktokmademebuyit"],
    },
    "desk": {
        "ko": ["데스크테리어", "책상 정리템"],
        "en": ["desk setup", "desk organizer", "magnetic desk accessory"],
        "tags": ["desksetup", "deskfinds"],
    },
    "kitchen": {
        "ko": ["주방 꿀템", "주방 수납"],
        "en": ["kitchen finds", "kitchen organizer", "cooking gadget"],
        "tags": ["kitchenfinds", "kitchenhacks"],
    },
    "gadget": {
        "ko": ["아이디어 가젯", "신박템"],
        "en": ["cool gadgets", "viral product review", "useful tech finds"],
        "tags": ["gadgets", "techfinds"],
    },
}

KO_MODIFIERS = ["추천", "리뷰", "꿀템"]
EN_MODIFIERS = ["review", "must haves"]


def _normalize_tag(text: str) -> str:
    cleaned = re.sub(r"[^\w가-힣]", "", text).strip().lower()
    return cleaned


def _dedupe_queries(queries: list[AugmentedQuery]) -> list[AugmentedQuery]:
    seen: set[tuple[str, str]] = set()
    out: list[AugmentedQuery] = []
    for q in queries:
        key = (q.query.strip().lower(), q.platform)
        if not key[0] or key in seen:
            continue
        seen.add(key)
        out.append(q)
    return out


def augment_queries(
    user_inputs: list[str],
    trend_seeds: list[str] | None = None,
    include_channels: bool = True,
    use_llm: bool = False,
    max_per_seed: int = 4,
    gemini_model: str = "gemini-3.5-flash-lite",
) -> QueryPlan:
    """
    Expands user text seeds and trend presets into structured multilingual,
    platform-specific search queries for organic unified discovery.
    """
    cleaned_user = [s.strip() for s in user_inputs if s and s.strip()]
    cleaned_trends = [s.strip() for s in (trend_seeds or []) if s and s.strip()]

    queries: list[AugmentedQuery] = []

    # 1. User seeds + synonym/bilingual/hashtag expansion
    for seed in cleaned_user:
        is_ko = bool(re.search(r"[가-힣]", seed))
        queries.append(
            AugmentedQuery(
                query=seed,
                platform="youtube",
                language="ko" if is_ko else "en",
                strategy="user_seed",
                parent_seed=seed,
            )
        )
        # Add concise hashtag variant for IG/TikTok
        tag = _normalize_tag(seed)
        if tag:
            queries.append(
                AugmentedQuery(
                    query=f"#{tag}",
                    platform="instagram",
                    language="ko" if is_ko else "en",
                    strategy="hashtag",
                    parent_seed=seed,
                )
            )

        added_for_seed = 0
        seed_lower = seed.lower()
        for trigger, bundle in CONCEPT_SYNONYMS.items():
            if trigger in seed_lower:
                for kw_ko in bundle["ko"]:
                    if added_for_seed >= max_per_seed:
                        break
                    if kw_ko.lower() != seed_lower:
                        queries.append(
                            AugmentedQuery(
                                query=kw_ko,
                                platform="youtube",
                                language="ko",
                                strategy="synonym_ko",
                                parent_seed=seed,
                            )
                        )
                        queries.append(
                            AugmentedQuery(
                                query=kw_ko,
                                platform="naver",
                                language="ko",
                                strategy="synonym_ko",
                                parent_seed=seed,
                            )
                        )
                        added_for_seed += 1
                for kw_en in bundle["en"][:2]:
                    queries.append(
                        AugmentedQuery(
                            query=kw_en,
                            platform="youtube",
                            language="en",
                            strategy="translated_en",
                            parent_seed=seed,
                        )
                    )
                    queries.append(
                        AugmentedQuery(
                            query=kw_en,
                            platform="tiktok",
                            language="en",
                            strategy="translated_en",
                            parent_seed=seed,
                        )
                    )
                for htag in bundle["tags"][:2]:
                    queries.append(
                        AugmentedQuery(
                            query=f"#{htag}",
                            platform="instagram",
                            language="ko" if re.search(r"[가-힣]", htag) else "en",
                            strategy="hashtag",
                            parent_seed=seed,
                        )
                    )

        # Fallback modifier expansion if no dictionary concept matched
        if added_for_seed == 0:
            if is_ko:
                for mod in KO_MODIFIERS[:2]:
                    queries.append(
                        AugmentedQuery(
                            query=f"{seed} {mod}",
                            platform="youtube",
                            language="ko",
                            strategy="synonym_ko",
                            parent_seed=seed,
                        )
                    )
            else:
                for mod in EN_MODIFIERS[:2]:
                    queries.append(
                        AugmentedQuery(
                            query=f"{seed} {mod}",
                            platform="youtube",
                            language="en",
                            strategy="translated_en",
                            parent_seed=seed,
                        )
                    )

    # 2. Trend velocity seeds
    for ts in cleaned_trends:
        is_ko = bool(re.search(r"[가-힣]", ts))
        queries.append(
            AugmentedQuery(
                query=ts,
                platform="youtube",
                language="ko" if is_ko else "en",
                strategy="trend_velocity",
                parent_seed=ts,
            )
        )
        queries.append(
            AugmentedQuery(
                query=ts,
                platform="tiktok",
                language="ko" if is_ko else "en",
                strategy="trend_velocity",
                parent_seed=ts,
            )
        )

    # 3. Optional Gemini expansion when explicitly requested and API key is configured
    expander_mode = "rule_based"
    if use_llm and os.getenv("GEMINI_API_KEY") and cleaned_user:
        try:
            from google import genai
            from google.genai import types
            from pydantic import BaseModel

            class _ExpandedBatch(BaseModel):
                ko_queries: list[str]
                en_queries: list[str]
                hashtags: list[str]

            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            prompt = (
                "You are an e-commerce sourcing researcher for Korean SmartStore and Shopify. "
                f"Expand these seed product ideas into short, high-signal Shorts/TikTok search terms:\n"
                f"{cleaned_user}\n"
                "Return up to 4 Korean shopping/review queries, 4 English viral gadget queries, and 4 hashtags."
            )
            from core.gemini_models import estimate_call_cost, is_deep_research_agent

            expand_model = "gemini-3.5-flash-lite" if is_deep_research_agent(gemini_model) else gemini_model
            est_cost = round(estimate_call_cost(expand_model), 6)
            resp = client.models.generate_content(
                model=expand_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_ExpandedBatch,
                    temperature=0.2,
                ),
            )
            batch = _ExpandedBatch.model_validate_json(resp.text)
            for kq in batch.ko_queries[:4]:
                queries.append(
                    AugmentedQuery(
                        query=kq,
                        platform="youtube",
                        language="ko",
                        strategy="llm_expanded",
                        parent_seed=cleaned_user[0],
                        expected_cost_usd=est_cost,
                    )
                )
            for eq in batch.en_queries[:4]:
                queries.append(
                    AugmentedQuery(
                        query=eq,
                        platform="tiktok",
                        language="en",
                        strategy="llm_expanded",
                        parent_seed=cleaned_user[0],
                        expected_cost_usd=0.0001,
                    )
                )
            for ht in batch.hashtags[:4]:
                queries.append(
                    AugmentedQuery(
                        query=f"#{ht.lstrip('#')}",
                        platform="instagram",
                        language="mixed",
                        strategy="llm_expanded",
                        parent_seed=cleaned_user[0],
                        expected_cost_usd=0.0001,
                    )
                )
            expander_mode = "gemini"
        except Exception as exc:
            logger.warning("[query_engine] Gemini expansion failed; kept rule-based results: %s", exc)

    return QueryPlan(
        plan_id=f"qp_{uuid.uuid4().hex[:10]}",
        user_inputs=cleaned_user,
        trend_seeds=cleaned_trends,
        include_channels=include_channels,
        expander_mode=expander_mode,
        queries=_dedupe_queries(queries),
    )


def load_yaml_safe(path: Any) -> dict[str, Any]:
    import yaml

    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}
