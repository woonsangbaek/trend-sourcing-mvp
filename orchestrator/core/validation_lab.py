from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import sqlite3
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import quote, urlparse

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Marketplaces to exclude when identifying true SME D2C brand domains on Meta Ad Library
MARKETPLACE_DOMAINS = {
    "coupang.com",
    "link.coupang.com",
    "smartstore.naver.com",
    "brand.naver.com",
    "shopping.naver.com",
    "oliveyoung.co.kr",
    "gmarket.co.kr",
    "auction.co.kr",
    "11st.co.kr",
    "ohou.se",
    "musinsa.com",
    "kurly.com",
    "ssg.com",
    "wemakeprice.com",
    "tmon.co.kr",
    "zigzag.kr",
    "ably.kr",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "facebook.com",
}

# Deterministic Korean review complaint tagging rules (zero-cost fallback & default)
PAIN_TAG_RULES: list[tuple[str, re.Pattern[str], bool, bool, str]] = [
    (
        "배송/단순변심(제외)",
        re.compile(r"(배송\s*지연|택배|오배송|늦게\s*옴|늦게\s*왔|단순\s*변심|박스\s*구겨|포장만\s*뜯)", re.IGNORECASE),
        False,
        False,
        "단순 물류/변심 이슈 — 제품 개선 가설 집계에서 제외",
    ),
    (
        "위생/물때/악취",
        re.compile(r"(물때|곰팡이|냄새|악취|위생|세균|끈적|물\s*고임|물고임|비린|썩)", re.IGNORECASE),
        True,
        True,
        "교체형 리필/실리콘 건조받침/배수 트레이 구성으로 해결 가능",
    ),
    (
        "용기/누수/파손",
        re.compile(r"(새요|새네|샜|누수|파손|깨졌|깨짐|부러|뚜껑|펌프|분사|엉김|터졌|터짐|찢어|캡슐)", re.IGNORECASE),
        True,
        True,
        "이중 밀폐 용기·보강 패킹·노즐 리필/휴대용 소분 용기 번들로 개선",
    ),
    (
        "성능/효과부족",
        re.compile(r"(안\s*녹|미용해|안\s*지워|약해|약하|안\s*됨|안\s*돼|효과\s*없|밀림|미끄|떨어지|고정\s*안|불만족)", re.IGNORECASE),
        True,
        True,
        "보조 픽스/전처리 브러시·리필 패드 등 효과 보강 번들 + 전후 데모 강조",
    ),
    (
        "내구성/마감",
        re.compile(r"(마감|일주일|한\s*달|금방\s*고장|녹슬|변색|벗겨|헐거|약함|날카|불량|내구성|뜯어)", re.IGNORECASE),
        False,
        True,
        "중장기 자체 기획(OEM/금형) 시 소재 업그레이드(스텐/두께 보강) 포인트",
    ),
    (
        "사용불편/세척",
        re.compile(r"(불편|세척|분리|번거|무거|어렵|소음|시끄|귀찮|힘들|복잡|끼기|안\s*빠|닦기)", re.IGNORECASE),
        True,
        True,
        "전용 세척솔·거치 홀더·분리형 파츠 추가 번들로 사용성 개선",
    ),
    (
        "용량/단가불만",
        re.compile(r"(비싸|비쌈|양\s*적|양이\s*적|작아|작음|금방\s*써|가성비|리필\s*없|용량)", re.IGNORECASE),
        True,
        False,
        "본품+리필 대용량 3~5만 원대 무료배송 구성으로 단위 가격 인하",
    ),
    (
        "설명불일치/과장",
        re.compile(r"(달라|다르|과장|사진과|광고와|ai\s*영상|사기|낚시|기대\s*이하|색상\s*다)", re.IGNORECASE),
        False,
        True,
        "실사용 무보정 데모·사이즈 실측 비교표로 신뢰 확보",
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_domain(raw: str) -> str:
    txt = (raw or "").strip().lower()
    if not txt:
        return ""
    if "://" not in txt:
        txt = f"https://{txt}"
    try:
        host = urlparse(txt).hostname or ""
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def is_d2c_brand_domain(domain_or_url: str) -> bool:
    host = _extract_domain(domain_or_url)
    if not host:
        return False
    return not any(host == m or host.endswith(f".{m}") for m in MARKETPLACE_DOMAINS)


def compute_days_active(start_date_str: str) -> int:
    s = (start_date_str or "").strip()
    if not s:
        return 0
    try:
        sd = date.fromisoformat(s[:10])
        return max(0, (date.today() - sd).days)
    except ValueError:
        return 0


class MetaAdRef(BaseModel):
    ad_id: str = Field(default_factory=lambda: f"ad_{uuid.uuid4().hex[:8]}")
    brand: str = ""
    library_id: str = ""
    ad_url: str = ""
    start_date: str = ""  # YYYY-MM-DD
    multi_version: bool = False
    landing_domain: str = ""
    price_offer: str = ""
    hook_text: str = ""
    note: str = ""
    # Computed fields
    days_active: int = 0
    is_d2c_domain: bool = False
    qualified_30d_d2c: bool = False

    def refresh_computed(self) -> "MetaAdRef":
        dom = _extract_domain(self.landing_domain or self.ad_url)
        # Do not treat facebook.com ad library link as landing domain unless explicitly entered
        if self.landing_domain.strip():
            d2c = is_d2c_brand_domain(self.landing_domain)
        else:
            d2c = False
        days = compute_days_active(self.start_date)
        qual = d2c and days >= 30 and self.multi_version
        return self.model_copy(
            update={
                "landing_domain": dom if self.landing_domain.strip() else "",
                "days_active": days,
                "is_d2c_domain": d2c,
                "qualified_30d_d2c": qual,
            }
        )


class ReviewPainItem(BaseModel):
    review_id: str = Field(default_factory=lambda: f"rv_{uuid.uuid4().hex[:8]}")
    platform: Literal["naver", "coupang", "other"] = "naver"
    product_name: str = ""
    rating: int = Field(default=2, ge=1, le=5)
    raw_text: str
    pain_tag: str = "미분류"
    bundle_solvable: bool = False
    visual_demo: bool = False
    is_shipping_noise: bool = False
    oem_idea: str = ""
    analyzer_mode: str = "manual"


class SkuHypothesis(BaseModel):
    sku_id: str = Field(default_factory=lambda: f"sku_{uuid.uuid4().hex[:8]}")
    target_pain: str = ""
    pain_count: int = 0
    bundle_solution: str = ""
    hook_offer: str = ""
    target_price_krw: int = 39900
    cogs_krw: int = 10000
    shipping_pack_krw: int = 3500
    platform_fee_pct: float = 6.0
    cert_mold_total_krw: int = 0
    cert_amortize_units: int = 300
    risk_note: str = ""
    path_strategy: Literal["resell_bundle", "private_label_oem", "dropship_test"] = "resell_bundle"
    one_line_hypothesis: str = ""
    # Computed unit economics
    fee_krw: int = 0
    cert_per_unit_krw: int = 0
    contribution_margin_krw: int = 0
    margin_pct: float = 0.0
    max_cac_krw: int = 0
    breakeven_roas: float = 0.0
    econ_status: str = "ok"

    def refresh_economics(self) -> "SkuHypothesis":
        price = max(int(self.target_price_krw or 0), 0)
        cogs = max(int(self.cogs_krw or 0), 0)
        ship = max(int(self.shipping_pack_krw or 0), 0)
        fee_pct = max(0.0, min(50.0, float(self.platform_fee_pct or 0.0)))
        fee = round(price * fee_pct / 100.0)
        amort = max(int(self.cert_amortize_units or 1), 1)
        cert_unit = round(max(int(self.cert_mold_total_krw or 0), 0) / amort) if self.cert_mold_total_krw > 0 else 0
        margin = price - cogs - ship - fee - cert_unit
        margin_pct = round((margin / price) * 100.0, 1) if price > 0 else 0.0
        be_roas = round(price / margin, 2) if margin > 0 else 99.9
        if margin <= 0:
            econ = "loss"
        elif be_roas > 3.0:
            econ = "tight"
        elif price < 29000:
            econ = "low_aov"
        else:
            econ = "healthy"
        one_line = self.one_line_hypothesis.strip()
        if not one_line and (self.target_pain or self.bundle_solution):
            pain_part = self.target_pain or "기존 1위 상품 반복 불만"
            sol_part = self.bundle_solution or "번들·개선 대안 구성"
            hook_part = self.hook_offer or "Meta 검증 훅·오퍼"
            price_label = f"{price:,}원" if price else "3~5만 원대"
            one_line = f"[{pain_part}]을 [{sol_part}]으로 해결하고, [{hook_part}]을 붙여 {price_label} 무료배송으로 판다."
        return self.model_copy(
            update={
                "fee_krw": fee,
                "cert_per_unit_krw": cert_unit,
                "contribution_margin_krw": margin,
                "margin_pct": margin_pct,
                "max_cac_krw": max(0, margin),
                "breakeven_roas": be_roas,
                "econ_status": econ,
                "one_line_hypothesis": one_line,
            }
        )


class ValidationProject(BaseModel):
    project_id: str = Field(default_factory=lambda: f"val_{uuid.uuid4().hex[:8]}")
    name: str
    category_keyword: str = ""
    total_reviews_checked: int = 0
    low_star_ratio_pct: float = 0.0
    notes: str = ""
    meta_ads: list[MetaAdRef] = Field(default_factory=list)
    reviews: list[ReviewPainItem] = Field(default_factory=list)
    hypotheses: list[SkuHypothesis] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def refresh_all(self) -> "ValidationProject":
        return self.model_copy(
            update={
                "meta_ads": [a.refresh_computed() for a in self.meta_ads],
                "hypotheses": [h.refresh_economics() for h in self.hypotheses],
                "updated_at": utc_now_iso(),
            }
        )


def build_meta_ad_links(keyword: str) -> list[dict[str, str]]:
    kw = (keyword or "").strip()
    if not kw:
        kw = "생활용품"
    queries = [
        ("무료배송", f'{kw} "무료배송"'),
        ("첫구매", f'{kw} "첫구매"'),
        ("불만족 환불", f'{kw} "불만족"'),
        ("기본 검색", kw),
    ]
    out = []
    for label, q in queries:
        url = (
            "https://www.facebook.com/ads/library/"
            f"?active_status=active&ad_type=all&country=KR&media_type=video&q={quote(q)}"
        )
        out.append({"label": f"Meta 광고: {label}", "query": q, "url": url})
    return out


def parse_bulk_reviews(
    raw_blob: str,
    *,
    default_platform: Literal["naver", "coupang", "other"] = "naver",
    default_product: str = "",
    default_rating: int = 2,
) -> list[ReviewPainItem]:
    items: list[ReviewPainItem] = []
    for line in (raw_blob or "").splitlines():
        s = line.strip()
        if not s:
            continue
        rating = default_rating
        platform = default_platform
        text = s

        # Support TSV: "1\t냉수에 안 녹아요" or "쿠팡\t1\t뚜껑이 새요"
        parts = [p.strip() for p in s.split("\t") if p.strip()]
        if len(parts) >= 2 and re.match(r"^[1-5]점?$", parts[0]):
            rating = int(parts[0][0])
            text = " ".join(parts[1:])
        elif len(parts) >= 3 and re.match(r"^[1-5]점?$", parts[1]):
            p0 = parts[0].lower()
            if "쿠팡" in p0 or "coupang" in p0:
                platform = "coupang"
            elif "네이버" in p0 or "naver" in p0:
                platform = "naver"
            rating = int(parts[1][0])
            text = " ".join(parts[2:])
        else:
            # Support prefix like "[1점] ...", "2점 | ...", "★1 ..."
            m = re.match(r"^\[?(?:별점\s*|★\s*)?([1-5])\s*점?\]?\s*[\|:\-]\s*(.+)$", s)
            if m:
                rating = int(m.group(1))
                text = m.group(2).strip()
        if len(text) < 2:
            continue
        items.append(
            ReviewPainItem(
                platform=platform,
                product_name=default_product,
                rating=max(1, min(5, rating)),
                raw_text=text[:500],
            )
        )
    return items


def classify_review_rule(review: ReviewPainItem) -> ReviewPainItem:
    text = review.raw_text
    for tag, pat, solvable, visual, idea in PAIN_TAG_RULES:
        if pat.search(text):
            return review.model_copy(
                update={
                    "pain_tag": tag,
                    "bundle_solvable": solvable,
                    "visual_demo": visual,
                    "is_shipping_noise": tag.startswith("배송/"),
                    "oem_idea": review.oem_idea or idea,
                    "analyzer_mode": "rule_local",
                }
            )
    return review.model_copy(
        update={
            "pain_tag": "기타/직접확인",
            "bundle_solvable": True,
            "visual_demo": False,
            "is_shipping_noise": False,
            "analyzer_mode": "rule_local",
        }
    )


def analyze_reviews(
    reviews: list[ReviewPainItem],
    *,
    use_llm: bool = False,
    gemini_model: str = "gemini-3.5-flash-lite",
) -> tuple[list[ReviewPainItem], dict[str, Any]]:
    """
    Tags verbatim 1-3 star customer reviews without altering raw_text.
    Uses Gemini JSON mode only when explicitly requested and GEMINI_API_KEY is set;
    otherwise uses deterministic zero-cost Korean rule clustering.
    """
    analyzed = [classify_review_rule(r) for r in reviews]
    engine_used = "rule_local"

    if use_llm and os.getenv("GEMINI_API_KEY") and reviews:
        try:
            from google import genai
            from google.genai import types

            class _TagRow(BaseModel):
                idx: int
                pain_tag: str
                bundle_solvable: bool
                visual_demo: bool
                is_shipping_noise: bool
                oem_idea: str

            class _TagResp(BaseModel):
                rows: list[_TagRow]

            safe_model = gemini_model if "deep-research" not in gemini_model else "gemini-3.5-flash-lite"
            lines = "\n".join([f"{i}. ({r.rating}점) {r.raw_text}" for i, r in enumerate(reviews[:40])])
            prompt = (
                "당신은 이커머스 상품 기획/소싱 분석가입니다.\n"
                "아래 소비자 1~3점 리뷰 원문을 절대 수정하지 말고 원인 태그로만 분류하세요.\n"
                "추천 태그: 위생/물때/악취, 용기/누수/파손, 성능/효과부족, 내구성/마감, 사용불편/세척, 용량/단가불만, 설명불일치/과장, 배송/단순변심(제외)\n"
                "각 리뷰에 대해 bundle_solvable(번들/용기/구성품 추가로 해결 가능), visual_demo(전후 비교 영상화 가능), "
                "is_shipping_noise(단순 택배/변심 제외 여부), oem_idea(향후 자체 제작 개선 한 줄)를 JSON으로 반환하세요.\n\n"
                f"{lines}"
            )
            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            resp = client.models.generate_content(
                model=safe_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_TagResp,
                    temperature=0.0,
                ),
            )
            parsed = _TagResp.model_validate_json(resp.text)
            for row in parsed.rows:
                if 0 <= row.idx < len(analyzed):
                    analyzed[row.idx] = analyzed[row.idx].model_copy(
                        update={
                            "pain_tag": row.pain_tag[:24],
                            "bundle_solvable": row.bundle_solvable,
                            "visual_demo": row.visual_demo,
                            "is_shipping_noise": row.is_shipping_noise,
                            "oem_idea": row.oem_idea[:120],
                            "analyzer_mode": f"gemini:{safe_model}",
                        }
                    )
            engine_used = f"gemini:{safe_model}"
        except Exception as exc:
            logger.warning("[validation_lab] Gemini review tagging failed, fell back to rules: %s", exc)

    summary = summarize_pain_points(analyzed)
    summary["engine_used"] = engine_used
    return analyzed, summary


def summarize_pain_points(reviews: list[ReviewPainItem]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    solvable_map: dict[str, int] = defaultdict(int)
    visual_map: dict[str, int] = defaultdict(int)
    platforms_by_tag: dict[str, set[str]] = defaultdict(set)
    samples: dict[str, list[str]] = defaultdict(list)
    noise_cnt = 0

    for r in reviews:
        if r.is_shipping_noise or r.pain_tag.startswith("배송/"):
            noise_cnt += 1
            continue
        counts[r.pain_tag] += 1
        if r.bundle_solvable:
            solvable_map[r.pain_tag] += 1
        if r.visual_demo:
            visual_map[r.pain_tag] += 1
        platforms_by_tag[r.pain_tag].add(r.platform)
        if len(samples[r.pain_tag]) < 2:
            samples[r.pain_tag].append(r.raw_text[:90])

    ranked = []
    for tag, cnt in counts.most_common():
        solvable_pct = round((solvable_map[tag] / cnt) * 100) if cnt else 0
        visual_pct = round((visual_map[tag] / cnt) * 100) if cnt else 0
        cross_platform = len(platforms_by_tag[tag]) >= 2
        score = cnt * 10 + solvable_pct * 0.25 + visual_pct * 0.2 + (8 if cross_platform else 0)
        ranked.append(
            {
                "pain_tag": tag,
                "count": cnt,
                "solvable_pct": solvable_pct,
                "visual_pct": visual_pct,
                "platforms": sorted(platforms_by_tag[tag]),
                "cross_platform": cross_platform,
                "priority_score": round(score, 1),
                "sample_quotes": samples[tag],
            }
        )
    ranked.sort(key=lambda x: x["priority_score"], reverse=True)
    return {
        "total_reviews": len(reviews),
        "shipping_noise_excluded": noise_cnt,
        "valid_product_reviews": len(reviews) - noise_cnt,
        "top_pains": ranked,
    }


def generate_hypothesis_drafts(project: ValidationProject) -> list[SkuHypothesis]:
    """Builds up to 3 actionable 30k-50k KRW bundle/OEM hypotheses from top pain tags & qualified Meta ads."""
    pain_summary = summarize_pain_points(project.reviews)
    top_pains = pain_summary["top_pains"][:3]
    qual_ads = [a.refresh_computed() for a in project.meta_ads if a.refresh_computed().qualified_30d_d2c]
    best_ad = qual_ads[0] if qual_ads else (project.meta_ads[0] if project.meta_ads else None)
    hook_seed = (best_ad.hook_text or best_ad.price_offer) if best_ad else "무료배송·문제해결 전후 비교 훅"

    idea_lookup = {
        "위생/물때/악취": "교체형 리필 + 건조/배수 트레이 세트",
        "용기/누수/파손": "이중 밀폐 용기 + 소분/리필 파우치 번들",
        "성능/효과부족": "효과 보강 보조툴 + 대용량 리필 패키지",
        "내구성/마감": "스테인리스/두께 보강 업그레이드(OEM) 대안",
        "사용불편/세척": "전용 세척솔 + 원터치 거치 홀더 세트",
        "용량/단가불만": "본품 + 리필 대용량(3~5만 원대) 무료배송 묶음",
        "설명불일치/과장": "무보정 실사용 전후 비교 + 리필 보장 구성",
    }

    drafts: list[SkuHypothesis] = []
    target_prices = [34900, 39900, 44900]
    for i, p in enumerate(top_pains):
        tag = p["pain_tag"]
        quote_hint = p["sample_quotes"][0][:40] if p["sample_quotes"] else ""
        sol = idea_lookup.get(tag, f"{tag} 보완 번들·개선 구성")
        price = target_prices[i % len(target_prices)]
        cogs = round(price * 0.25 / 100) * 100
        h = SkuHypothesis(
            target_pain=f"{tag} ({p['count']}건)",
            pain_count=p["count"],
            bundle_solution=sol,
            hook_offer=(f'"{quote_hint}…" 해결 + {hook_seed}' if quote_hint else hook_seed)[:120],
            target_price_krw=price,
            cogs_krw=cogs,
            shipping_pack_krw=3500,
            platform_fee_pct=6.0,
            risk_note="KC/식약처 대상 여부·MOQ·실물 샘플 확인 필수" + ("" if p["cross_platform"] else " (단일 플랫폼 표본 주의)"),
            path_strategy="private_label_oem" if tag == "내구성/마감" else "resell_bundle",
        ).refresh_economics()
        drafts.append(h)

    return drafts


def export_project_csvs(project: ValidationProject) -> dict[str, str]:
    p = project.refresh_all()

    def _to_csv(headers: list[str], rows: list[list[Any]]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        writer.writerows(rows)
        return "\ufeff" + buf.getvalue()

    meta_csv = _to_csv(
        ["브랜드", "라이브러리ID", "원본링크", "게재시작일", "경과일", "다중버전", "랜딩도메인", "자사몰여부", "30일+자격", "가격/번들구성", "핵심훅", "메모"],
        [
            [
                a.brand, a.library_id, a.ad_url, a.start_date, a.days_active,
                "O" if a.multi_version else "X", a.landing_domain,
                "O" if a.is_d2c_domain else "X", "통과" if a.qualified_30d_d2c else "미달",
                a.price_offer, a.hook_text, a.note,
            ]
            for a in p.meta_ads
        ],
    )
    rev_csv = _to_csv(
        ["플랫폼", "상품명", "별점", "리뷰원문", "불만태그", "번들해결가능", "시각전후비교", "배송노이즈제외", "OEM/개선아이디어", "분석모드"],
        [
            [
                r.platform, r.product_name, r.rating, r.raw_text, r.pain_tag,
                "O" if r.bundle_solvable else "X", "O" if r.visual_demo else "X",
                "제외" if r.is_shipping_noise else "포함", r.oem_idea, r.analyzer_mode,
            ]
            for r in p.reviews
        ],
    )
    hyp_csv = _to_csv(
        ["타깃불만", "건수", "번들/대안구성", "광고훅/오퍼", "목표판매가", "예상원가", "포장택배비", "수수료%", "인증/금형단가분담", "공헌이익", "이익률%", "허용CAC", "손익분기ROAS", "전략", "리스크", "한줄가설"],
        [
            [
                h.target_pain, h.pain_count, h.bundle_solution, h.hook_offer,
                h.target_price_krw, h.cogs_krw, h.shipping_pack_krw, h.platform_fee_pct,
                h.cert_per_unit_krw, h.contribution_margin_krw, h.margin_pct, h.max_cac_krw,
                h.breakeven_roas, h.path_strategy, h.risk_note, h.one_line_hypothesis,
            ]
            for h in p.hypotheses
        ],
    )
    return {"meta_ads.csv": meta_csv, "reviews.csv": rev_csv, "hypotheses.csv": hyp_csv}


class ValidationLabStore:
    """
    Standalone persistence for Validation Lab.
    Primary: SQLite file (`validation_lab.db`) — works completely without Docker or video DB.
    Optional mirror: MongoDB collection `validation_projects` if MONGO_URI is reachable.
    """

    def __init__(self, storage_dir: Path):
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.storage_dir / "validation_lab.db"
        self._init_sqlite()
        self._mongo_col = self._try_connect_mongo()

    def _init_sqlite(self) -> None:
        with sqlite3.connect(self.db_path) as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS validation_projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            con.commit()

    def _try_connect_mongo(self):
        uri = os.getenv("MONGO_URI")
        if not uri:
            return None
        try:
            from pymongo import MongoClient

            client = MongoClient(uri, serverSelectionTimeoutMS=1500)
            client.admin.command("ping")
            db_name = os.getenv("MONGO_DB", "trend_scout")
            return client[db_name]["validation_projects"]
        except Exception:
            return None

    def list_projects(self) -> list[ValidationProject]:
        with sqlite3.connect(self.db_path) as con:
            rows = con.execute(
                "SELECT payload_json FROM validation_projects ORDER BY updated_at DESC"
            ).fetchall()
        out = []
        for (blob,) in rows:
            try:
                out.append(ValidationProject.model_validate_json(blob).refresh_all())
            except Exception:
                continue
        return out

    def get_project(self, project_id: str) -> Optional[ValidationProject]:
        with sqlite3.connect(self.db_path) as con:
            row = con.execute(
                "SELECT payload_json FROM validation_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if not row:
            return None
        return ValidationProject.model_validate_json(row[0]).refresh_all()

    def save_project(self, project: ValidationProject) -> ValidationProject:
        clean = project.refresh_all()
        blob = clean.model_dump_json()
        with sqlite3.connect(self.db_path) as con:
            con.execute(
                """
                INSERT INTO validation_projects (project_id, name, payload_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    name = excluded.name,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (clean.project_id, clean.name, blob, clean.updated_at),
            )
            con.commit()
        if self._mongo_col is not None:
            try:
                self._mongo_col.replace_one(
                    {"project_id": clean.project_id},
                    json.loads(blob),
                    upsert=True,
                )
            except Exception:
                pass
        return clean

    def delete_project(self, project_id: str) -> bool:
        with sqlite3.connect(self.db_path) as con:
            cur = con.execute(
                "DELETE FROM validation_projects WHERE project_id = ?",
                (project_id,),
            )
            con.commit()
            deleted = cur.rowcount > 0
        if self._mongo_col is not None:
            try:
                self._mongo_col.delete_one({"project_id": project_id})
            except Exception:
                pass
        return deleted


def build_starter_sample_project() -> ValidationProject:
    """Explicitly labeled starter template (only loaded when user clicks '예시 불러오기' or --seed-demo)."""
    return ValidationProject(
        name="[예시 템플릿] 욕실 비누 그라인더 · 건조 홀더",
        category_keyword="비누 그라인더",
        total_reviews_checked=420,
        low_star_ratio_pct=11.4,
        notes="예시 데이터입니다. 실제 Meta 광고와 네이버/쿠팡 1~3점 리뷰 원문으로 교체해 사용하세요.",
        meta_ads=[
            MetaAdRef(
                brand="샘플리빙(예시)",
                library_id="EXAMPLE-001",
                ad_url="https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=KR&q=%EB%B9%84%EB%88%84%EA%B7%B8%EB%9D%BC%EC%9D%B8%EB%8D%94",
                start_date="2026-10-15",
                multi_version=True,
                landing_domain="sample-living-example.kr",
                price_offer="본품+리필 2종 34,900원 무료배송",
                hook_text="아직도 물러터진 비누 손으로 만지세요? 1초 만에 갈아 쓰세요",
                note="예시 행 — 실제 자사몰 광고 스냅샷으로 교체",
            )
        ],
        reviews=[
            ReviewPainItem(platform="coupang", product_name="예시 비누 디스펜서", rating=2, raw_text="물고임이 심해서 일주일만에 물때랑 곰팡이가 껴요"),
            ReviewPainItem(platform="naver", product_name="예시 비누 그라인더", rating=1, raw_text="물때가 너무 끼고 냄새가 나서 위생적으로 별로네요"),
            ReviewPainItem(platform="coupang", product_name="예시 벽부착 비누홀더", rating=2, raw_text="세척하려고 분리하기가 너무 불편하고 손이 아파요"),
            ReviewPainItem(platform="naver", product_name="예시 비누 그라인더", rating=3, raw_text="성능은 괜찮은데 세척이 번거롭고 물기 안 빠져요"),
            ReviewPainItem(platform="coupang", product_name="예시 비누 케이스", rating=1, raw_text="한 달 쓰니까 뚜껑 연결 부위가 부러지고 펌프가 헛돌아요"),
            ReviewPainItem(platform="naver", product_name="예시 벽부착 비누홀더", rating=2, raw_text="배송은 늦었지만 일단 써보는데 접착력이 약해 떨어져요"),
        ],
    ).refresh_all()
