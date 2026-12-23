from __future__ import annotations

import logging
import re
from typing import Any

import yt_dlp

from core.models import VideoItem

logger = logging.getLogger(__name__)

# Known mega entertainment / comedy / broadcast channels to block from product sourcing
DEFAULT_AGENCY_BLACKLIST = {
    "숏박스",
    "너덜트",
    "nerdult",
    "침착맨",
    "피식대학",
    "워크맨",
    "문명특급",
    "mbc",
    "sbs",
    "kbs",
    "tvn",
    "jtbc",
    "hybe",
    "smtown",
    "jyp",
    "yg entertainment",
    "dingo",
    "딩고",
    "1thek",
}

ENTERTAINMENT_NOISE_RE = re.compile(
    r"(빌런|퇴치|공감썰|면접\s*꿀팁|코미디|유머|상황극|성형중독|제비뽑기|좀비|월급|직캠|뮤비|mv|prank|comedy|skit|standup|드라마|예고편|아이돌|idol|kpop|슬램덩크|slamdunk|anime)",
    re.IGNORECASE,
)

# Direct affiliate / smartstore / link-in-bio commercial CTAs
COMMERCE_URL_RE = re.compile(
    r"https?://(?:\S*(?:inpock\.co\.kr|litt\.ly|linktr\.ee|amzn\.to|amazon\.com|coupang\.com|smartstore\.naver\.com|naver\.me|aliexpress\.com|temu\.com|shopify\.com|bit\.ly|vo\.la|url\.kr|myshopify\.com|storefront)\S*)",
    re.IGNORECASE,
)

COMMERCE_CTA_RE = re.compile(
    r"(프로필\s*링크|고정\s*댓글|제품\s*정보|제품\s*번호|구매\s*링크|할인\s*링크|공동\s*구매|공구|쿠팡\s*파트너스|쇼핑\s*태그|내돈내산|link\s*in\s*bio|amazon\s*storefront|affiliate|shop\s*now|comment\s*link|check\s*bio|번호\s*검색|\[?\d+번\]?)",
    re.IGNORECASE,
)

BUYER_COMMENT_RE = re.compile(
    r"(링크|어디서|얼마|가격|구매|좌표|사고\s*싶|갖고\s*싶|프로필|번호|쿠팡|제품\s*정보|정보\s*좀|샀어요|사야|내돈내산|where\s*to\s*buy|where\s*can\s*i|link\b|price\b|how\s*much|need\s*this|want\s*this|take\s*my\s*money|amazon|order\b|bought)",
    re.IGNORECASE,
)

AI_SLOP_RE = re.compile(
    r"(이건\s*ai|ai\s*잖아|ai\s*영상|합성\s*이|주작|가짜|사기|scam|fake\s+product|ai\s+generated|dropship\s+scam)",
    re.IGNORECASE,
)

AGE_COHORT_PATTERNS: dict[str, re.Pattern[str]] = {
    "20s": re.compile(r"(자취|원룸|데스크|책상|키보드|뷰티|메이크업|헤어|다꾸|폰케이스|학생|기숙사|가젯|desk|dorm|apartment|beauty|makeup|gadget|mini)", re.IGNORECASE),
    "30s": re.compile(r"(살림|주방|싱크대|육아|아기|아이|어린이|미술매트|청소|세정|욕실|출퇴근|사무실|kitchen|clean|baby|toddler|kids|mom|home|organizer|stain)", re.IGNORECASE),
    "40s": re.compile(r"(차량|자동차|세차|캠핑|차박|자세|마사지|허리|목|수면|건강|수납|리폼|조명|car|auto|camping|posture|massage|sleep|storage|lamp|tool)", re.IGNORECASE),
}

PHYSICAL_SIGNAL_RE = re.compile(
    r"(꿀템|살림템|육아템|육아꿀템|자취꿀템|추천템|내돈내산|정리|수납|홀더|거치대|선반|케이블|청소|매트|미니|휴대용|무선|자석|주방|욕실|차량|세정|스프레이|브러시|케이스|램프|amazon|finds|gadget|organizer|holder|magnetic|stand|cleaner|spray|foam|stain|scrubber|mat|lamp|kitchen|desk|tool|rack|shelf|hook|bag|kit|set|review|unboxing)",
    re.IGNORECASE,
)


def extract_commerce_signals(text: str) -> tuple[bool, list[str]]:
    urls = list(dict.fromkeys(COMMERCE_URL_RE.findall(text or "")))[:5]
    has_cta = bool(COMMERCE_CTA_RE.search(text or ""))
    return (bool(urls) or has_cta), urls


def detect_age_cohorts(text: str) -> list[str]:
    hits = [cohort for cohort, pat in AGE_COHORT_PATTERNS.items() if pat.search(text or "")]
    return hits or ["20s", "30s"]


def fetch_top_comments(video_url: str, limit: int = 15) -> list[str]:
    """
    Stage 2 targeted buyer-intent comment scan ($0 via yt-dlp).
    Only invoked for top pre-filtered product Shorts candidates.
    """
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "getcomments": True,
        "ignoreerrors": True,
        "extractor_args": {
            "youtube": {
                "max_comments": [str(limit), str(limit), "0", "0"],
                "comment_sort": ["top"],
            }
        },
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
        raw_cmts = (info or {}).get("comments") or []
        return [str(c.get("text") or "").strip() for c in raw_cmts if c and c.get("text")][:limit]
    except Exception as exc:
        logger.warning("[intent_scorer] Comment fetch skipped for %s: %s", video_url, exc)
        return []


def analyze_comments_for_intent(comments: list[str]) -> tuple[int, list[str], bool]:
    hits = 0
    samples: list[str] = []
    ai_warn = False
    for c in comments:
        if AI_SLOP_RE.search(c):
            ai_warn = True
        if BUYER_COMMENT_RE.search(c):
            hits += 1
            if len(samples) < 4:
                samples.append(c[:90])
    return hits, samples, ai_warn


def score_purchase_intent(
    v: VideoItem,
    *,
    age_hours: float,
    velocity: float,
    outlier: float,
    eng_rate: float,
    filter_cfg: dict[str, Any],
) -> VideoItem:
    """
    Computes a 0–100 Purchase-Intent Sourcing Score that prioritizes
    product-driven breakout videos from small/mid sellers while blocking mega agencies & comedy.
    """
    max_subs = int(filter_cfg.get("max_channel_subs", 500000))
    min_views = int(filter_cfg.get("min_views", 10000))
    max_age_h = float(filter_cfg.get("max_age_hours", 4320))
    min_intent = float(filter_cfg.get("min_purchase_intent_score", 28.0))
    blacklist = {s.lower() for s in (filter_cfg.get("agency_blacklist") or DEFAULT_AGENCY_BLACKLIST)}

    author_low = (v.author or "").strip().lower()
    text_blob = f"{v.title} {v.description}".strip()

    # Check agency / entertainment channel block
    is_blacklisted = any(b and b in author_low for b in blacklist)
    is_mega_channel = v.platform == "youtube" and v.channel_subs > max_subs
    has_ent_noise = bool(ENTERTAINMENT_NOISE_RE.search(text_blob))

    has_comm_link, comm_links = extract_commerce_signals(text_blob)
    if v.platform == "commerce":
        has_comm_link = True

    cohorts = detect_age_cohorts(f"{text_blob} {v.matched_query}")
    has_phys = bool(PHYSICAL_SIGNAL_RE.search(f"{text_blob} {v.matched_query}")) or v.platform == "commerce"

    # Views-to-subscribers breakout ratio ("상품 빨" vs "인물 빨")
    if v.channel_subs > 0:
        v_to_s = round(v.views / max(v.channel_subs, 100), 2)
    else:
        v_to_s = 0.0

    # Score components (0–100)
    score = 0.0
    # 1. Breakout ratio (0..32 pts)
    if v_to_s >= 50:
        score += 32.0
    elif v_to_s >= 10:
        score += 24.0
    elif v_to_s >= 3:
        score += 16.0
    elif v_to_s >= 1:
        score += 8.0
    elif v.platform == "commerce":
        score += 28.0

    # 2. Commerce link / CTA presence (0..28 pts)
    if comm_links:
        score += 28.0
    elif has_comm_link:
        score += 20.0

    # 3. Buyer-intent comments (0..22 pts)
    if v.buyer_comment_hits > 0:
        score += min(v.buyer_comment_hits * 5.5, 22.0)

    # 4. Physical product demo + velocity signal (0..18 pts)
    if has_phys:
        score += 12.0
    if velocity >= 500:
        score += 6.0
    elif velocity >= 80:
        score += 3.0

    # Hard penalties for non-sourcing noise
    if is_blacklisted:
        score -= 65.0
    if is_mega_channel:
        score -= 40.0
    if has_ent_noise and not has_comm_link:
        score -= 35.0
    if v.ai_slop_warning:
        score -= 18.0

    intent_score = round(max(0.0, min(100.0, score)), 1)
    agency_blocked = is_blacklisted or is_mega_channel

    reasons: list[str] = []
    ok = True
    if agency_blocked:
        ok = False
        reasons.append(
            "기획사/예능 블랙리스트" if is_blacklisted else f"대형채널 제외(구독자 {v.channel_subs:,} > {max_subs:,})"
        )
    if v.platform != "commerce" and v.upload_ts > 0 and age_hours > max_age_h:
        ok = False
        reasons.append(f"경과 {age_hours:.0f}h > {max_age_h:.0f}h")
    if v.platform != "commerce" and v.views < min_views:
        ok = False
        reasons.append(f"조회수 {v.views:,} < {min_views:,}")
    if has_ent_noise and not has_comm_link:
        ok = False
        reasons.append("유머/예능/비실물 패턴 감지")
    if intent_score < min_intent:
        ok = False
        reasons.append(f"구매의도 점수 {intent_score:.1f} < {min_intent:.0f}")

    reason_text = (
        f"통과 · 구매의도 {intent_score}점"
        + (f" · 구독자대비 {v_to_s:,.0f}배" if v_to_s >= 3 else "")
        + (" · 구매링크 확인" if has_comm_link else "")
        + (" · AI합성 주의" if v.ai_slop_warning else "")
        if ok
        else " · ".join(reasons)
    )

    trend_score = round(
        min(100.0, intent_score * 0.72 + min(velocity / 350.0, 18.0) + min(eng_rate * 600.0, 10.0)),
        1,
    )

    return v.model_copy(
        update={
            "age_hours": round(age_hours, 1),
            "velocity_per_hr": velocity,
            "outlier_ratio": outlier,
            "views_to_subs_ratio": v_to_s,
            "engagement_rate": eng_rate,
            "trend_score": trend_score,
            "purchase_intent_score": intent_score,
            "has_commerce_link": has_comm_link,
            "commerce_links": comm_links,
            "agency_blocked": agency_blocked,
            "age_cohort_tags": cohorts,
            "passed_filter": ok,
            "filter_reason": reason_text,
        }
    )
