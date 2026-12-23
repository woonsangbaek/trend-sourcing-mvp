from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from core.models import CaptureBundle, ExtractionResult, RiskFlags, VideoItem

logger = logging.getLogger(__name__)

# Risk indicator regexes for 1st-pass compliance screening (KC / MFDS / IP)
KC_PATTERNS = r"(충전기|보조배터리|어댑터|전선|블루투스|이어폰|마사지기|헤어드라이기|고데기|무선|가습기|led|램프|장난감|유아|아기|전동|heater|charger|lamp|wireless|bluetooth|baby|kids)"
MFDS_PATTERNS = r"(화장품|세럼|크림|마스크팩|앰플|선크림|립|영양제|비타민|다이어트|콜라겐|치약|칫솔|식기|텀블러|프라이팬|도마|식품|skincare|serum|vitamin|supplement|cosmetic|cup|bottle|pan|food)"
IP_PATTERNS = r"(apple|iphone|airpods|magsafe|samsung|galaxy|sony|dyson|lego|disney|sanrio|pokemon|barbie|mattel|hello\s*kitty|nike|adidas|chanel|gucci|스타벅스|다이슨|애플|아이폰|에어팟|삼성|갤럭시|디즈니|산리오|포켓몬|바비(?!큐|q|Q|s)|마텔|헬로키티|짱구|카카오프렌즈|라인프렌즈)"

PRODUCT_HINTS = r"(꿀템|추천|리뷰|정리|수납|홀더|거치대|선반|케이블|청소|미니|휴대용|무선|자석|주방|욕실|데스크|책상|가젯|아이디어|신박템|쿠팡|알리|다이소|아마존|세트|물컵|티포트|세정|스프레이|브러시|케이스|매트|러그|amazon|finds|gadget|organizer|holder|magnetic|stand|cleaner|lamp|kitchen|desk|tool|hack|must have|buy|spray|foam|stain|scrubber|loofah|silicone|rug|keyboard|bottle|cup|brush|light|rack|shelf|hook|set|kit|bag)"
COMEDY_NON_PRODUCT = r"(빌런|퇴치|공감|면접|코미디|유머|스케치|상황극|썰|성형중독|제비뽑기|좀비|월급|브이로그|vlog|meme|prank|comedy)"

CATEGORY_RULES: list[tuple[str, str, str]] = [
    (r"(주방|싱크|조리|요리|식기|kitchen|cook|sink|spice)", "kitchen_home", "주방 수납/조리 도구"),
    (r"(데스크|책상|케이블|키보드|모니터|desk|cable|magnetic|setup)", "desk_office", "데스크/오피스 정리 가젯"),
    (r"(청소|먼지|욕실|샤워|clean|vacuum|bath|shower)", "cleaning_bath", "청소/욕실 편의 아이템"),
    (r"(캠핑|차박|아웃도어|camp|outdoor|travel|portable)", "outdoor_travel", "캠핑/여행 휴대용 용품"),
    (r"(강아지|고양이|반려|pet|dog|cat)", "pet_supplies", "반려동물 케어 용품"),
    (r"(뷰티|메이크업|헤어|beauty|makeup|hair|skincare)", "beauty_personal", "뷰티/헤어 툴"),
    (r"(테크|전자|충전|이어폰|gadget|tech|charger|led)", "tech_gadget", "디지털/미니 가젯"),
]


class _VlmProductSchema(BaseModel):
    is_physical_product: bool
    product_confidence: float = Field(ge=0.0, le=1.0)
    product_name_ko: str = ""
    product_name_en: str = ""
    category: str = "general"
    hook_type: Literal["질문형", "충격반전", "공감썰", "정보리스트", "비교", "시각자극"] = "시각자극"
    overlay_text: str = ""
    has_face: bool = False
    pacing: Literal["빠름", "보통", "느림"] = "보통"
    target_fit_2030: int = Field(ge=1, le=5)
    why_viral_one_line: str
    keywords_ko: list[str] = Field(default_factory=list)
    keywords_en: list[str] = Field(default_factory=list)
    sourcing_terms_1688_ali: list[str] = Field(default_factory=list)
    kc_required: bool = False
    mfds_restricted: bool = False
    ip_risk: bool = False
    risk_reasons: list[str] = Field(default_factory=list)


def _assess_risks(text: str) -> RiskFlags:
    lower = text.lower()
    kc = bool(re.search(KC_PATTERNS, lower))
    mfds = bool(re.search(MFDS_PATTERNS, lower))
    ip = bool(re.search(IP_PATTERNS, lower))
    reasons: list[str] = []
    if kc:
        reasons.append("KC 인증 대상 가능성(전기/전파/어린이 제품)")
    if mfds:
        reasons.append("식약처/위생 규제 대상 가능성(식품/화장품/피부접촉)")
    if ip:
        reasons.append("유명 브랜드·캐릭터 언급 (지재권/가품 주의)")
    level = "high" if ip else ("medium" if (kc or mfds) else "low")
    return RiskFlags(kc_required=kc, mfds_restricted=mfds, ip_risk=ip, level=level, reasons=reasons)


def _heuristic_extract(video: VideoItem, prompt_version: str) -> ExtractionResult:
    raw_content = f"{video.title} {video.description}".strip()
    # Strip URLs, email addresses, and social handles before matching product signals or keywords
    cleaned_blob = re.sub(r"https?://\S+", " ", raw_content)
    cleaned_blob = re.sub(r"\S+@\S+\.\S+", " ", cleaned_blob)
    cleaned_blob = re.sub(r"@\w+", " ", cleaned_blob)
    lower = cleaned_blob.lower()

    has_product_signal = bool(re.search(PRODUCT_HINTS, lower)) or video.platform == "commerce"
    has_comedy_signal = bool(re.search(COMEDY_NON_PRODUCT, lower)) if video.platform != "commerce" else False
    is_physical = (
        True
        if video.platform == "commerce"
        else (has_product_signal and not (has_comedy_signal and "꿀템" not in lower and "gadget" not in lower))
    )

    # Identify category
    category = "entertainment" if (has_comedy_signal and not is_physical) else "home_living"
    cat_label = "엔터테인먼트/비실물 콘텐츠" if category == "entertainment" else "생활/아이디어 소품"
    for pattern, cat_slug, label in CATEGORY_RULES:
        if re.search(pattern, lower):
            category = cat_slug
            cat_label = label
            break

    # Tokenize useful KO/EN keywords from title first, then cleaned description
    title_clean = re.sub(r"https?://\S+|\S+@\S+\.\S+|#\S+", " ", video.title)
    raw_tokens = re.findall(r"[가-힣]{2,}|[a-zA-Z]{3,}", f"{title_clean} {cleaned_blob}")
    stop = {
        "shorts", "youtube", "video", "the", "and", "for", "with", "that", "this", "from",
        "your", "have", "must", "com", "gmail", "http", "https", "www", "link", "bio",
        "subscribe", "follow", "like", "comment", "watch", "when", "what", "who", "did",
        "she", "him", "his", "her", "not", "was", "are", "you", "our", "out", "all",
        "추천", "영상", "쇼츠", "진짜", "이거", "그냥", "오늘", "문의", "비즈니스", "메일",
    }
    filtered = []
    seen_low: set[str] = set()
    for tok in raw_tokens:
        t = tok.lower()
        if t in stop or t in seen_low:
            continue
        seen_low.add(t)
        filtered.append(tok)

    kw_ko = [t for t in filtered if re.search(r"[가-힣]", t)][:5]
    kw_en = [t.lower() for t in filtered if re.search(r"^[a-zA-Z]+$", t)][:5]

    if is_physical:
        clean_title = re.sub(r"#\S+", "", video.title).strip()
        clean_title = re.sub(r"\s+", " ", clean_title)[:44]
        prod_ko = clean_title if re.search(r"[가-힣]", clean_title) else (kw_ko[0] if kw_ko else cat_label)
        prod_en = " ".join(kw_en[:3]).title() if kw_en else category.replace("_", " ").title()
        sourcing_terms = [x for x in [prod_en, " ".join(kw_en[:2]), " ".join(kw_ko[:2])] if x.strip()]
        confidence = 0.90 if video.platform == "commerce" else (0.72 if has_product_signal else 0.45)
    else:
        prod_ko = ""
        prod_en = ""
        sourcing_terms = []
        confidence = 0.15

    # Hook type guess
    if "?" in video.title or "왜" in video.title or "how" in lower:
        hook_type = "질문형"
    elif "비교" in video.title or "vs" in lower:
        hook_type = "비교"
    elif "top" in lower or "모음" in video.title or "best" in lower or re.search(r"\d+가지", video.title):
        hook_type = "정보리스트"
    elif has_comedy_signal:
        hook_type = "공감썰"
    elif "반전" in video.title or "충격" in video.title or "wait" in lower:
        hook_type = "충격반전"
    else:
        hook_type = "시각자극"

    pacing = "빠름" if video.duration_sec and video.duration_sec <= 35 else ("보통" if video.duration_sec <= 75 else "느림")
    fit_score = (
        5
        if video.platform == "commerce"
        else (4 if (is_physical and (video.has_commerce_link or video.purchase_intent_score >= 45 or video.views >= 30000)) else (3 if video.views >= 50000 else 2))
    )
    risk = _assess_risks(cleaned_blob)

    if video.platform == "commerce":
        why_viral = f"커머스 시그널({video.author}) 기반 직수집 실물 상품 — 구매 검증 완료 채널 유입"
    else:
        why_viral = (
            f"조회수 {video.views:,} · 시간당 {video.velocity_per_hr:,.0f}회 · 구매의도 {video.purchase_intent_score:.0f}점으로 "
            + (f"실물 상품({cat_label}) 반응이 뚜렷함" if is_physical else "비실물/유머 콘텐츠로 소싱 제외 권장")
        )

    return ExtractionResult(
        platform=video.platform,
        item_id=video.item_id,
        prompt_version=prompt_version,
        extractor_mode="heuristic_local",
        model_name="heuristic-multilingual-v2",
        is_physical_product=is_physical,
        product_confidence=confidence,
        product_name_ko=prod_ko,
        product_name_en=prod_en,
        category=category,
        hook_type=hook_type,  # type: ignore[arg-type]
        overlay_text="",
        has_face=not is_physical,
        pacing=pacing,  # type: ignore[arg-type]
        target_fit_2030=fit_score,
        why_viral_one_line=why_viral,
        keywords_ko=kw_ko,
        keywords_en=kw_en,
        sourcing_terms_1688_ali=sourcing_terms,
        risk_flags=risk,
        estimated_cost_usd=0.0,
    )


def extract_product_and_hooks(
    video: VideoItem,
    capture: Optional[CaptureBundle],
    frames_root: Path,
    mode: str = "auto",
    prompt_version: str = "v2.0",
    gemini_model: str = "gemini-3.5-flash-lite",
    ollama_model: str = "qwen3-vl:2b-instruct",
) -> ExtractionResult:
    """
    Runs VLM/LLM extraction (`gemini` or `ollama`) when explicitly configured & available,
    otherwise uses zero-cost multilingual heuristic extraction clearly tagged as `heuristic_local`.
    """
    from core.gemini_models import estimate_call_cost, is_deep_research_agent

    effective_mode = mode
    if effective_mode == "auto":
        effective_mode = "gemini" if os.getenv("GEMINI_API_KEY") else "heuristic"

    # Deep Research agents run asynchronously via the Interactions API; never call them per-video synchronously.
    safe_gemini_model = "gemini-3.5-flash-lite" if is_deep_research_agent(gemini_model) else gemini_model

    prompt = (
        f"You are a Korean SmartStore & Shopify product sourcing analyst.\n"
        f"Analyze the short-form video/commerce item metadata + early hook frames.\n"
        f"- Platform: {video.platform}\n- Author: {video.author}\n"
        f"- Title: {video.title}\n- Description: {video.description[:400]}\n"
        f"- Matched Search Query: {video.matched_query}\n"
        f"- Views: {video.views:,} / Subs: {video.channel_subs:,} / Views-to-Subs: {video.views_to_subs_ratio:.1f}x\n"
        f"- Purchase Intent Score: {video.purchase_intent_score:.1f} / Commerce Link: {video.has_commerce_link}\n"
        f"- Buyer Comment Hits: {video.buyer_comment_hits} / Samples: {'; '.join(video.buyer_comment_samples[:3])}\n"
        f"- AI Slop Warning: {video.ai_slop_warning} / Age Cohorts: {', '.join(video.age_cohort_tags)}\n"
        "Return strict JSON matching the schema. Flag KC certification, MFDS/food/cosmetic, and IP/brand risks conservatively."
    )

    if effective_mode == "gemini" and os.getenv("GEMINI_API_KEY"):
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            parts: list[object] = [prompt]
            if capture:
                for frame in capture.frames[:2]:
                    fpath = frames_root / f"{video.platform}_{video.item_id}" / frame.filename
                    if fpath.exists():
                        parts.append(types.Part.from_bytes(data=fpath.read_bytes(), mime_type="image/jpeg"))
            resp = client.models.generate_content(
                model=safe_gemini_model,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_VlmProductSchema,
                    temperature=0.0,
                ),
            )
            parsed = _VlmProductSchema.model_validate_json(resp.text)
            level = "high" if parsed.ip_risk else ("medium" if (parsed.kc_required or parsed.mfds_restricted) else "low")
            return ExtractionResult(
                platform=video.platform,
                item_id=video.item_id,
                prompt_version=prompt_version,
                extractor_mode="gemini",
                model_name=safe_gemini_model,
                is_physical_product=parsed.is_physical_product,
                product_confidence=parsed.product_confidence,
                product_name_ko=parsed.product_name_ko,
                product_name_en=parsed.product_name_en,
                category=parsed.category,
                hook_type=parsed.hook_type,
                overlay_text=parsed.overlay_text,
                has_face=parsed.has_face,
                pacing=parsed.pacing,
                target_fit_2030=parsed.target_fit_2030,
                why_viral_one_line=parsed.why_viral_one_line,
                keywords_ko=parsed.keywords_ko,
                keywords_en=parsed.keywords_en,
                sourcing_terms_1688_ali=parsed.sourcing_terms_1688_ali,
                risk_flags=RiskFlags(
                    kc_required=parsed.kc_required,
                    mfds_restricted=parsed.mfds_restricted,
                    ip_risk=parsed.ip_risk,
                    level=level,
                    reasons=parsed.risk_reasons,
                ),
                estimated_cost_usd=estimate_call_cost(safe_gemini_model),
            )
        except Exception as exc:
            logger.warning("[extract:gemini] Failed for %s (%s); falling back to heuristic: %s", video.item_id, safe_gemini_model, exc)

    if effective_mode == "ollama":
        try:
            import ollama

            host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
            client = ollama.Client(host=host, timeout=30.0)
            imgs = []
            if capture:
                for frame in capture.frames[:2]:
                    fpath = frames_root / f"{video.platform}_{video.item_id}" / frame.filename
                    if fpath.exists():
                        imgs.append(str(fpath))
            resp = client.chat(
                model=ollama_model,
                messages=[{"role": "user", "content": prompt, "images": imgs}],
                format=_VlmProductSchema.model_json_schema(),
                options={"temperature": 0},
            )
            parsed = _VlmProductSchema.model_validate_json(resp["message"]["content"])
            level = "high" if parsed.ip_risk else ("medium" if (parsed.kc_required or parsed.mfds_restricted) else "low")
            return ExtractionResult(
                platform=video.platform,
                item_id=video.item_id,
                prompt_version=prompt_version,
                extractor_mode="ollama",
                model_name=ollama_model,
                is_physical_product=parsed.is_physical_product,
                product_confidence=parsed.product_confidence,
                product_name_ko=parsed.product_name_ko,
                product_name_en=parsed.product_name_en,
                category=parsed.category,
                hook_type=parsed.hook_type,
                overlay_text=parsed.overlay_text,
                has_face=parsed.has_face,
                pacing=parsed.pacing,
                target_fit_2030=parsed.target_fit_2030,
                why_viral_one_line=parsed.why_viral_one_line,
                keywords_ko=parsed.keywords_ko,
                keywords_en=parsed.keywords_en,
                sourcing_terms_1688_ali=parsed.sourcing_terms_1688_ali,
                risk_flags=RiskFlags(
                    kc_required=parsed.kc_required,
                    mfds_restricted=parsed.mfds_restricted,
                    ip_risk=parsed.ip_risk,
                    level=level,
                    reasons=parsed.risk_reasons,
                ),
                estimated_cost_usd=0.0,
            )
        except Exception as exc:
            logger.warning("[extract:ollama] Failed for %s; falling back to heuristic: %s", video.item_id, exc)

    return _heuristic_extract(video, prompt_version)
