from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

from core.models import ProductCandidate

# Source-cited 2026 platform top-seller benchmarks (zero fabricated API metrics).
PLATFORM_BENCHMARKS: list[dict[str, Any]] = [
    {
        "platform_id": "naver_smartstore",
        "name": "Naver SmartStore (국내)",
        "source_label": "국가데이터처 2026.10 온라인쇼핑동향 · 다이소/맘맘/다나와 실가격 기준",
        "market_snapshot": "2026년 10월 국내 온라인쇼핑 거래액 24조 6,745억 원 (모바일 비중 79.0%). 스마트스토어 입점 판매자 약 60만 명으로 단품 최저가 경쟁 심화.",
        "categories": [
            {
                "slug": "auto_accessories",
                "name": "자동차 · 차량 관리용품",
                "rank_or_growth": "YoY +42.2% (월 7,929억 원 · 성장률 1위)",
                "price_band": "₩12,000 ~ ₩49,000",
                "product_lines": ["틈새 수납함", "세차 타월/코팅제", "무선 미니 청소기(KC)", "범용 무드등(무지)"],
                "risk": "LED/전자제품 KC인증 필수 · 완성차/캐릭터 로고 IP 침해 주의",
                "fit_2040": "30대·40대 남성/패밀리카 수요 집중",
            },
            {
                "slug": "living_bath_clean",
                "name": "생활용품 · 욕실 · 청소",
                "rank_or_growth": "월 1조 8,111억 원 (전체 5위 · 모바일 1조 4,336억 원)",
                "price_band": "₩9,900 ~ ₩29,900 (세트화 권장)",
                "product_lines": ["대용량 니트릴 장갑(50~100매)", "욕실 물때/곰팡이 세정제", "비누 그라인더(자석형)", "수납/선반 정리템"],
                "risk": "다이소 1,000~3,000원대 초저가 대체재 존재(치약짜개 등 단품 적자 위험)",
                "fit_2040": "20대 자취 · 30~40대 살림 반복구매",
            },
            {
                "slug": "kitchen_home",
                "name": "주방 수납 · 조리 편의도구",
                "rank_or_growth": "생활용품 핵심 축 (꾸준한 고회전)",
                "price_band": "₩15,000 ~ ₩89,000",
                "product_lines": ["슬림/진공/제습 계량 쌀통", "모듈형 냉장고 정리함", "실리콘 조리도구 세트", "스텐 싱크대 선반"],
                "risk": "식품 직접 접촉 기구 → 수입식품안전관리 특별법 수입신고 필수",
                "fit_2040": "20~40대 집밥·미니멀 정리 수요",
            },
            {
                "slug": "baby_kids",
                "name": "출산 · 아동 · 유아용품",
                "rank_or_growth": "YoY 두 자릿수 성장군 (2026.10)",
                "price_band": "₩18,000 ~ ₩49,000 (단품 ₩3천~8천 포화)",
                "product_lines": ["실리콘 미술매트 세트(앞치마+컵)", "외출용 수유/이유식 파우치", "목욕 샴푸캡/안전용품", "방수 놀이매트"],
                "risk": "어린이제품 KC안전확인 필수 · 이유식 스푼 등 국민템(리뷰 1만+) 장벽 높음",
                "fit_2040": "30대 부모 객단가 높음 (세트 차별화 필수)",
            },
            {
                "slug": "office_stationery",
                "name": "사무 · 문구 · 데스크테리어",
                "rank_or_growth": "YoY +17.5% (월 1,979억 원)",
                "price_band": "₩12,900 ~ ₩39,000",
                "product_lines": ["자석 케이블 정리 홀더", "모니터 받침/거치대", "데스크 매트", "미니 정리 트레이"],
                "risk": "충전/전자 기능 포함 시 KC인증, 일반 거치/수납은 저위험",
                "fit_2040": "20~30대 재택·직장인",
            },
        ],
    },
    {
        "platform_id": "shopee_crossborder",
        "name": "Shopee (동남아 · 대만 역직구)",
        "source_label": "쇼피코리아 공식 리포트 (2026.08 홈앤리빙 · 2025 한국발 크로스보더 성장률)",
        "market_snapshot": "2026년 동남아 이커머스 2,260억 달러 전망. K-뷰티가 매출 1위, 성장률은 패션 액세서리(+105%) > 홈앤리빙(+52%) > 뷰티(+19%) 순.",
        "categories": [
            {
                "slug": "shopee_home_fragrance",
                "name": "홈앤리빙 · K-프래그런스 / 디퓨저",
                "rank_or_growth": "MY·VN·TH 매출 1위 (홈앤리빙 YoY +52%)",
                "price_band": "입문 50~100ml(고성장) / 200~500ml(고매출)",
                "product_lines": ["리드 디퓨저(코코도르·헤트라스류)", "룸 스프레이", "리필 오일 번들", "패브릭 미스트"],
                "risk": "액체·향료 항공운송 제한 및 국가별 라벨 규정 확인",
                "fit_2040": "말레이시아·베트남·태국·필리핀",
            },
            {
                "slug": "shopee_water_filter",
                "name": "욕실 소모품 · 샤워 필터 (재구매형)",
                "rank_or_growth": "대만·필리핀 매출 2~5위 독점군",
                "price_band": "본체+필터 3P / 대용량 리필(12개입)",
                "product_lines": ["비타민/녹물 제거 샤워기 헤드", "대용량 교체 필터 세트", "여행용 미니 샤워필터", "세면대/싱크대 필터"],
                "risk": "본체 단품보다 리필 대용량 묶음이 장기 순위 유지에 유리",
                "fit_2040": "대만·필리핀 수질 관리 니즈",
            },
            {
                "slug": "shopee_gap_tumbler_storage",
                "name": "★ 공백 기회: 텀블러 · 수납/정리함",
                "rank_or_growth": "8개 마켓 검색량 1위 (한국 셀러 공급 부족!)",
                "price_band": "저가(TH·VN) / 중고가 기능성(SG·TW)",
                "product_lines": ["보온/보냉 텀블러·물병", "접이식 수납함·옷걸이", "주방/신발 정리대", "실리콘 아이스 트레이"],
                "risk": "매출 상위는 디퓨저·필터이나 검색 1위는 텀블러·수납 — 진입 빈집 후보",
                "fit_2040": "싱가포르·대만·말레이시아·태국·베트남 전 마켓",
            },
            {
                "slug": "shopee_sg_durable",
                "name": "고단가 내구재 · 세라믹 주방/헬스케어",
                "rank_or_growth": "싱가포르 매출 1~5위 (저볼륨·고객단가)",
                "price_band": "S$40 ~ S$300+",
                "product_lines": ["체성분 스마트 체중계", "인덕션 세라믹 냄비/웍", "감성 주방 조리도구", "프리미엄 소형가전"],
                "risk": "싱가포르는 고단가 컬러 옵션 병행 판매 유리 / TH·VN은 저가 다판매 구조",
                "fit_2040": "싱가포르 (구매력 최상위 마켓)",
            },
        ],
    },
    {
        "platform_id": "shopify_global",
        "name": "Shopify (글로벌 DTC / 광고형)",
        "source_label": "Shopify 2026 Official Trending & Dropshipping Report",
        "market_snapshot": "Meta/TikTok 유료 광고 ROAS 확보를 위해 최소 판매가 $29~$69 (원가 대비 3~4배) 이상 문제해결·시각 데모 상품이 필수.",
        "categories": [
            {
                "slug": "shopify_kitchen_home",
                "name": "Kitchen & Home Organization",
                "rank_or_growth": "글로벌 상시 TOP 3 (Before/After 강점)",
                "price_band": "$24 ~ $59",
                "product_lines": ["자동 비누 디스펜서/그라인더", "모듈형 주방 오거나이저", "실리콘 매트/트레이 번들", "LED 무드 램프"],
                "risk": "15초 숏폼으로 문제→해결이 바로 안 보이면 광고 효율 급락",
                "fit_2040": "북미·유럽 25~44세 홈/리빙 구매층",
            },
            {
                "slug": "shopify_baby_pet",
                "name": "Baby & Pet Problem-Solvers",
                "rank_or_growth": "재구매·번들 객단가 최상위",
                "price_band": "$22 ~ $65",
                "product_lines": ["실리콘 미술매트 풀세트", "아기 손발도장/기념 키트", "반려동물 털 제거 롤러", "휴대용 목욕/외출 용품"],
                "risk": "안전/인증(CPSC·CE·FDA) 및 과장광고(AI합성 영상) 심사 강화",
                "fit_2040": "북미·호주 영유아 부모 & 펫팸족",
            },
            {
                "slug": "shopify_car_desk_beauty",
                "name": "Car / Desk / Beauty Tools",
                "rank_or_growth": "충동구매(Impulse Buy) 전환율 상위",
                "price_band": "$19 ~ $49",
                "product_lines": ["차량 시트 틈새 오거나이저", "노트북 거치대·USB 허브", "페이셜 아이스 롤러", "무열 헤어 컬링/정돈 스틱"],
                "risk": "전자/배터리 제품은 물류·반품률 주의, 무전원 기구물 우선 테스트",
                "fit_2040": "북미·유럽 20~39세",
            },
        ],
    },
]

# Empirical market saturation & compliance rules derived from live KR retail checks (2026-12)
MARKET_RULES: list[dict[str, Any]] = [
    {
        "id": "ip_barbie_brand",
        "pattern": re.compile(r"(바비(?!큐|q|Q|s)|barbie|마텔|mattel|디즈니|disney|산리오|sanrio|헬로키티|포켓몬|pokemon|짱구|카카오프렌즈)", re.IGNORECASE),
        "category": "ip_restricted",
        "category_label": "IP/브랜드 캐릭터 위험",
        "verdict": "BLOCKED_IP",
        "verdict_ko": "IP 차단 (상표권 고위험)",
        "naver_fit": "avoid",
        "shopee_fit": "avoid",
        "shopify_fit": "avoid",
        "shopee_markets": [],
        "price_band_krw": "판매 불가 (지재권 분쟁)",
        "evidence": "유명 캐릭터/상표(예: Barbie) 무단 도안은 스마트스토어·쇼피·Shopify 모두 계정 정지 위험. 무지/범용 디자인으로 피벗 필수.",
    },
    {
        "id": "daiso_tooth_squeezer",
        "pattern": re.compile(r"(치약\s*짜개|치약\s*디스펜서|치약짜개)", re.IGNORECASE),
        "category": "living_bath_clean",
        "category_label": "욕실 초저가 소품",
        "verdict": "CAUTION_SATURATED",
        "verdict_ko": "탈락 권장 (다이소 1,000원 포화)",
        "naver_fit": "avoid",
        "shopee_fit": "low",
        "shopify_fit": "low",
        "shopee_markets": ["TH", "VN"],
        "price_band_krw": "₩1,000 ~ ₩3,000 (택배비 이하)",
        "evidence": "다이소몰 실가격 기준 간편 치약 짜개 2개입 1,000원(구매 8천+, 리뷰 1,411개), 조르단 3,000원. 단독 판매 시 배송비 포함 역마진 구조.",
    },
    {
        "id": "incumbent_baby_spoon",
        "pattern": re.compile(r"(이유식\s*스푼|아기\s*숟가락|과일.*긁|과즙망)", re.IGNORECASE),
        "category": "baby_kids",
        "category_label": "유아 이유식 소품",
        "verdict": "CAUTION_SATURATED",
        "verdict_ko": "포화 주의 (국민템 장벽 높음)",
        "naver_fit": "low",
        "shopee_fit": "medium",
        "shopify_fit": "low",
        "shopee_markets": ["SG", "TW", "MY"],
        "price_band_krw": "₩2,500 ~ ₩8,000",
        "evidence": "맘맘 2026.12 랭킹 기준 블루마마(6,400원, 후기 9,999+), 릿첼(8,000원, 후기 999+), 에디슨(3,900원)이 완전히 장악. 세트 차별화 없이는 진입 비추천.",
    },
    {
        "id": "art_mat_bundle",
        "pattern": re.compile(r"(미술매트|미술\s*매트|물감.*매트|실리콘\s*매트|놀이매트)", re.IGNORECASE),
        "category": "baby_kids",
        "category_label": "유아 미술/놀이 매트",
        "verdict": "BUNDLE_REQUIRED",
        "verdict_ko": "세트화 추천 (KC+번들)",
        "naver_fit": "medium",
        "shopee_fit": "medium",
        "shopify_fit": "high",
        "shopee_markets": ["SG", "TW", "MY"],
        "price_band_krw": "단품 ₩12,000 / 세트 ₩24,900~₩34,900",
        "evidence": "아동·유아용품 2026.10 두 자릿수 성장군. 단품 경쟁은 치열해 앞치마+토시+물감컵 올인원 세트화 및 어린이제품 KC안전확인 필수.",
    },
    {
        "id": "soap_grinder_niche",
        "pattern": re.compile(r"(비누\s*그라인더|비누\s*슬라이서|갈아\s*쓰는\s*비누|비누\s*거치대|soap\s*grinder)", re.IGNORECASE),
        "category": "living_bath_clean",
        "category_label": "욕실 틈새 아이디어 소품",
        "verdict": "TEST_GO",
        "verdict_ko": "테스트 추천 (저위험 틈새)",
        "naver_fit": "high",
        "shopee_fit": "medium",
        "shopify_fit": "high",
        "shopee_markets": ["SG", "MY", "TW"],
        "price_band_krw": "₩12,900 ~ ₩22,900 (리필/홀더 세트)",
        "evidence": "'다이소에 없다' 훅으로 2025~2026 반복 검증된 욕실 니치 아이템. 저가 복제품 출현 전 자석/스텐/리필 비누 번들로 객단가 방어 권장.",
    },
    {
        "id": "nitrile_gloves_repeat",
        "pattern": re.compile(r"(니트릴\s*장갑|고무장갑|청소\s*장갑|8mil)", re.IGNORECASE),
        "category": "living_bath_clean",
        "category_label": "생활/세차 소모품 (재구매)",
        "verdict": "TEST_GO",
        "verdict_ko": "테스트 추천 (대용량 소모품)",
        "naver_fit": "high",
        "shopee_fit": "medium",
        "shopify_fit": "medium",
        "shopee_markets": ["SG", "MY", "PH"],
        "price_band_krw": "₩13,900 ~ ₩29,900 (50~100매)",
        "evidence": "생활용품(월 1.81조) 핵심 반복구매군. 세차·캠핑·청소용 두꺼운 8mil 포지셔닝이 유효하며 식품용 표기 시 식약처 기준 확인 필요.",
    },
    {
        "id": "rice_dispenser_tier",
        "pattern": re.compile(r"(쌀통|계량\s*쌀통|진공\s*쌀통|잡곡통)", re.IGNORECASE),
        "category": "kitchen_home",
        "category_label": "주방 수납 · 고단가 계량/진공",
        "verdict": "COMPLIANCE_REQUIRED",
        "verdict_ko": "중고가 차별화 가능 (식약처 신고)",
        "naver_fit": "high",
        "shopee_fit": "high",
        "shopify_fit": "medium",
        "shopee_markets": ["SG", "TW"],
        "price_band_krw": "일반 ₩19,500~27,300 / 진공 ₩89,000~149,000",
        "evidence": "다나와 실가격 기준 애정살림 5kg ₩19,500(구매 990+), 락앤락 10kg ₩24,570, 미락 진공 20kg ₩149,000. 슬림·제습·진공 고단가 구간 유리하며 수입식품신고 필수.",
    },
    {
        "id": "meat_slicer_kitchen",
        "pattern": re.compile(r"(고기\s*슬라이서|야채\s*슬라이서|칼질|채칼|만능\s*슬라이서|주방꿀템)", re.IGNORECASE),
        "category": "kitchen_home",
        "category_label": "주방 조리 편의도구",
        "verdict": "COMPLIANCE_REQUIRED",
        "verdict_ko": "조건부 검토 (수입식품신고 필수)",
        "naver_fit": "medium",
        "shopee_fit": "medium",
        "shopify_fit": "high",
        "shopee_markets": ["SG", "MY", "TW"],
        "price_band_krw": "₩14,900 ~ ₩32,000",
        "evidence": "주방 데모 숏폼 전환율이 높으나, 식품 직접 접촉 칼날/용기는 수입식품안전관리 특별법 신고 필수. 국내 수입신고 완료 도매처 테스트 권장.",
    },
    {
        "id": "car_lighting_generic",
        "pattern": re.compile(r"(도어램프|웰컴등|차량용|내\s*차|자동차|세차|차박)", re.IGNORECASE),
        "category": "auto_accessories",
        "category_label": "자동차 · 차량 관리용품",
        "verdict": "COMPLIANCE_REQUIRED",
        "verdict_ko": "성장 카테고리 (KC/로고 확인)",
        "naver_fit": "high",
        "shopee_fit": "medium",
        "shopify_fit": "high",
        "shopee_markets": ["MY", "TH", "PH", "SG"],
        "price_band_krw": "₩15,000 ~ ₩49,000",
        "evidence": "국가데이터처 2026.10 자동차 및 자동차용품 YoY +42.2%(성장률 1위, 7,929억 원). 단 전자/LED는 KC인증, 브랜드 로고는 IP 검증 필수.",
    },
    {
        "id": "bath_renovation_coating",
        "pattern": re.compile(r"(욕조|물때|곰팡이|코팅제|줄눈|실리콘\s*테이프|방수)", re.IGNORECASE),
        "category": "living_bath_clean",
        "category_label": "욕실/리빙 셀프 시공·보수",
        "verdict": "TEST_GO",
        "verdict_ko": "테스트 추천 (비포/애프터 강점)",
        "naver_fit": "high",
        "shopee_fit": "high",
        "shopify_fit": "high",
        "shopee_markets": ["TW", "PH", "MY", "SG"],
        "price_band_krw": "₩14,900 ~ ₩39,900",
        "evidence": "20~40대 집수리/세정 전후 영상 전환율이 매우 높음. 화학/세정제는 생활화학제품 안전확인(초록누리) 여부 확인 후 진입 권장.",
    },
    {
        "id": "baby_shampoo_cap",
        "pattern": re.compile(r"(샴푸캡|머리\s*감길|유아\s*목욕|아기\s*목욕)", re.IGNORECASE),
        "category": "baby_kids",
        "category_label": "유아 목욕 보조용품",
        "verdict": "BUNDLE_REQUIRED",
        "verdict_ko": "번들 권장 (어린이 KC)",
        "naver_fit": "medium",
        "shopee_fit": "medium",
        "shopify_fit": "medium",
        "shopee_markets": ["SG", "TW", "MY"],
        "price_band_krw": "단품 ₩5,900~9,900 / 세트 ₩15,900+",
        "evidence": "단품 저가 경쟁이 있어 목욕 완구/실리콘 브러시/타월 세트화 권장. 어린이제품 안전확인 확인 필요.",
    },
    {
        "id": "tumbler_storage_gap",
        "pattern": re.compile(r"(텀블러|보온병|물병|수납함|정리대|선반|옷걸이|tumbler|bottle|organizer|storage|rack|shelf)", re.IGNORECASE),
        "category": "shopee_gap_tumbler_storage",
        "category_label": "쇼피 검색 1위 빈집군 (텀블러·수납)",
        "verdict": "TEST_GO",
        "verdict_ko": "우선 테스트 (쇼피 공백 키워드)",
        "naver_fit": "high",
        "shopee_fit": "high",
        "shopify_fit": "high",
        "shopee_markets": ["SG", "MY", "TW", "TH", "VN", "PH"],
        "price_band_krw": "₩16,900 ~ ₩42,000",
        "evidence": "쇼피코리아 2026.08 공식 리포트: 8개 마켓 검색량 1위(텀블러·물병) & 2위(수납·선반)이나 한국 셀러 매출 상위는 비어 있는 공백 기회.",
    },
    {
        "id": "plush_toy_stress",
        "pattern": re.compile(r"(인형|손인형|놀이템|스트레스\s*해소|피젯|채집기|장난감)", re.IGNORECASE),
        "category": "baby_kids",
        "category_label": "완구 · 시즌/트렌드 놀이템",
        "verdict": "COMPLIANCE_REQUIRED",
        "verdict_ko": "단기 트렌드 (어린이 KC 필수)",
        "naver_fit": "medium",
        "shopee_fit": "medium",
        "shopify_fit": "medium",
        "shopee_markets": ["TW", "TH", "PH"],
        "price_band_krw": "₩12,000 ~ ₩29,000",
        "evidence": "바이럴 유입은 빠르나 유행 수명이 짧고 어린이용 완구 KC안전확인 필수. 재고 리스크 적은 국내 도매/테스트 판매 권장.",
    },
]

VERDICT_PRIORITY = {
    "TEST_GO": 5,
    "BUNDLE_REQUIRED": 4,
    "COMPLIANCE_REQUIRED": 3,
    "CAUTION_AI_SLOP": 2,
    "CAUTION_SATURATED": 1,
    "BLOCKED_IP": 0,
}


def build_platform_search_urls(keyword: str, keyword_en: str = "") -> dict[str, str]:
    q_ko = quote_plus(keyword.strip()[:36]) if keyword.strip() else ""
    q_en = quote_plus((keyword_en or keyword).strip()[:36]) if (keyword_en or keyword).strip() else ""
    return {
        "naver": f"https://search.shopping.naver.com/search/all?query={q_ko}",
        "coupang": f"https://www.coupang.com/np/search?q={q_ko}",
        "shopee_sg": f"https://shopee.sg/search?keyword={q_en}",
        "shopee_tw": f"https://shopee.tw/search?keyword={q_en}",
        "shopee_my": f"https://shopee.com.my/search?keyword={q_en}",
        "daiso": f"https://www.daisomall.co.kr/ds/dst/SCR_DST_0015?searchTerm={q_ko}",
        "aliexpress": f"https://ko.aliexpress.com/wholesale?SearchText={q_en}",
        "meta_ads_kr": f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=KR&media_type=video&q={q_ko}",
    }


def _clean_search_keyword(c: ProductCandidate) -> tuple[str, str]:
    ext = c.extraction
    if ext and ext.product_name_ko and len(ext.product_name_ko.strip()) >= 2:
        ko = ext.product_name_ko.strip()[:28]
    else:
        raw = re.sub(r"#\S+|https?://\S+|[^\w\s가-힣]", " ", c.video.title)
        words = [w for w in raw.split() if len(w) >= 2]
        ko = " ".join(words[:4]) or c.video.item_id
    en = (ext.product_name_en or " ".join(ext.keywords_en[:3])) if ext else ""
    return ko, en.strip()


def evaluate_candidate_across_platforms(c: ProductCandidate) -> dict[str, Any]:
    """
    Maps a trending video/commerce item to verified 2026 Naver SmartStore,
    Shopee SEA/TW, and Shopify category intelligence + saturation/IP guards.
    """
    v = c.video
    ext = c.extraction
    text_blob = f"{v.title} {v.description} {ext.product_name_ko if ext else ''} {ext.product_name_en if ext else ''}"
    ko_kw, en_kw = _clean_search_keyword(c)
    urls = build_platform_search_urls(ko_kw, en_kw or ko_kw)

    matched_rule: dict[str, Any] | None = None
    for rule in MARKET_RULES:
        if rule["pattern"].search(text_blob):
            matched_rule = rule
            break

    if matched_rule:
        verdict = matched_rule["verdict"]
        verdict_ko = matched_rule["verdict_ko"]
        naver_fit = matched_rule["naver_fit"]
        shopee_fit = matched_rule["shopee_fit"]
        shopify_fit = matched_rule["shopify_fit"]
        shopee_markets = matched_rule["shopee_markets"]
        category_label = matched_rule["category_label"]
        price_band = matched_rule["price_band_krw"]
        evidence = matched_rule["evidence"]
    else:
        verdict = "COMPLIANCE_REQUIRED"
        verdict_ko = "개별 시장 확인 필요"
        naver_fit = "medium"
        shopee_fit = "medium"
        shopify_fit = "medium"
        shopee_markets = ["SG", "MY"]
        category_label = (ext.category if ext else "") or "일반 생활/아이디어"
        price_band = "₩15,000 ~ ₩35,000 (참고 추정)"
        evidence = "실제 네이버·쿠팡 리뷰 수 및 다이소 대체재 가격 확인 후 테스트 진입 권장."

    # Escalate AI-slop warning even on high-scoring videos
    if v.ai_slop_warning and verdict not in ("BLOCKED_IP", "CAUTION_SATURATED"):
        verdict = "CAUTION_AI_SLOP"
        verdict_ko = "AI 영상 과장 주의 (실물 검증 필수)"
        evidence = f"댓글에 AI/합성/주작 지적 감지됨. 실물 샘플 확인 전 대량 발주 금지. | {evidence}"
    elif v.ai_slop_warning:
        evidence = f"[추가경고: 댓글 AI/합성 지적] {evidence}"

    if ext and ext.risk_flags.ip_risk and verdict != "BLOCKED_IP":
        verdict = "BLOCKED_IP"
        verdict_ko = "IP 차단 (상표/브랜드 확인)"
        naver_fit = shopee_fit = shopify_fit = "avoid"

    live_api_verified = bool(c.market and c.market.api_connected)
    return {
        "candidate_key": c.candidate_key,
        "item_id": v.item_id,
        "title": v.title,
        "author": v.author,
        "platform": v.platform,
        "views": v.views,
        "channel_subs": v.channel_subs,
        "views_to_subs_ratio": v.views_to_subs_ratio,
        "purchase_intent_score": v.purchase_intent_score,
        "passed_filter": v.passed_filter and not v.agency_blocked,
        "agency_blocked": v.agency_blocked,
        "ai_slop_warning": v.ai_slop_warning,
        "keyword_ko": ko_kw,
        "category_label": category_label,
        "verdict": verdict,
        "verdict_ko": verdict_ko,
        "naver_fit": naver_fit,
        "shopee_fit": shopee_fit,
        "shopify_fit": shopify_fit,
        "shopee_markets": shopee_markets,
        "price_band_krw": price_band,
        "evidence": evidence,
        "verification_urls": urls,
        "live_api_verified": live_api_verified,
        "source_url": v.url,
    }


def build_platform_intel_report(candidates: list[ProductCandidate]) -> dict[str, Any]:
    active = [c for c in candidates if c.video.passed_filter and not c.video.agency_blocked]
    evaluated = [evaluate_candidate_across_platforms(c) for c in active]
    evaluated.sort(
        key=lambda x: (VERDICT_PRIORITY.get(x["verdict"], 0), x["purchase_intent_score"], x["views_to_subs_ratio"]),
        reverse=True,
    )
    verdict_counts: dict[str, int] = {}
    for row in evaluated:
        verdict_counts[row["verdict"]] = verdict_counts.get(row["verdict"], 0) + 1

    return {
        "benchmarks": PLATFORM_BENCHMARKS,
        "methodology_note": (
            "플랫폼 탑셀러 카테고리·성장률은 2026년 공식 발표(국가데이터처 온라인쇼핑동향, 쇼피코리아 리포트, Shopify 트렌드)와 "
            "실제 국내 리테일 판매가(다이소몰·맘맘·다나와)를 기준으로 정리되었습니다. "
            "NAVER_CLIENT_ID 설정 시 네이버 Shopping API 실시간 등록 수·가격대 검증이 자동으로 결합되며, "
            "봇 차단(Anti-bot) 우회 크롤링은 수행하지 않습니다."
        ),
        "summary": {
            "total_candidates": len(candidates),
            "evaluated_passed": len(evaluated),
            "verdict_counts": verdict_counts,
            "test_go_count": verdict_counts.get("TEST_GO", 0),
            "bundle_count": verdict_counts.get("BUNDLE_REQUIRED", 0),
            "compliance_count": verdict_counts.get("COMPLIANCE_REQUIRED", 0),
            "caution_count": verdict_counts.get("CAUTION_SATURATED", 0) + verdict_counts.get("CAUTION_AI_SLOP", 0),
            "blocked_ip_count": verdict_counts.get("BLOCKED_IP", 0),
        },
        "items": evaluated,
    }
