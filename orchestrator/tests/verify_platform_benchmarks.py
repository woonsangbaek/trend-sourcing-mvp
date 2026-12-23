from __future__ import annotations

import sys
from pathlib import Path

ORCH_ROOT = Path(__file__).resolve().parent.parent
if str(ORCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCH_ROOT))

from core.extraction import _assess_risks
from core.models import ProductCandidate, VideoItem
from core.platform_benchmarks import (
    PLATFORM_BENCHMARKS,
    build_platform_intel_report,
    evaluate_candidate_across_platforms,
)
from core.storage import UnifiedStore


def _cand(item_id: str, title: str, desc: str = "", ai_warn: bool = False) -> ProductCandidate:
    return ProductCandidate(
        candidate_key=f"youtube:{item_id}",
        video=VideoItem(
            platform="youtube",
            item_id=item_id,
            url=f"https://www.youtube.com/shorts/{item_id}",
            author="test_seller",
            title=title,
            description=desc,
            views=100_000,
            channel_subs=5_000,
            views_to_subs_ratio=20.0,
            purchase_intent_score=72.0,
            passed_filter=True,
            ai_slop_warning=ai_warn,
        ),
    )


def main() -> None:
    # 1. Verify platform benchmarks structure
    pids = {b["platform_id"] for b in PLATFORM_BENCHMARKS}
    assert pids == {"naver_smartstore", "shopee_crossborder", "shopify_global"}, f"Unexpected platforms: {pids}"
    print(f"[PASS] Loaded {len(PLATFORM_BENCHMARKS)} platform benchmarks: {sorted(pids)}")

    # 2. Verify IP risk regex upgrade catches Barbie/Mattel/Hello Kitty/Kakao
    r_barbie = _assess_risks("내 차가 바비 에디션으로? 바비 도어램프")
    assert r_barbie.ip_risk and r_barbie.level == "high", f"Barbie IP risk missed: {r_barbie}"
    print("[PASS] IP_PATTERNS detects 바비(Barbie) as high risk")

    # 3. Verify canonical demand/saturation/IP verdicts
    cases = [
        (_cand("c1", "내 차가 바비 에디션으로? 도어램프"), "BLOCKED_IP"),
        (_cand("c2", "치약부터 화장품까지 간편 치약 짜개"), "CAUTION_SATURATED"),
        (_cand("c3", "과일을 바로 긁어서 이유식 스푼"), "CAUTION_SATURATED"),
        (_cand("c4", "물감 쏟아도 엄마가 웃는 #미술매트 #육아꿀템"), "BUNDLE_REQUIRED"),
        (_cand("c5", "1초 만에 갈아 쓰는 비누 그라인더"), "TEST_GO"),
        (_cand("c6", "8mil 두꺼운 니트릴 장갑 내구성 테스트", desc="바비큐, 생선 손질, 김장용"), "TEST_GO"),
        (_cand("c7", "자동 계량 쌀통 버튼만 누르면"), "COMPLIANCE_REQUIRED"),
        (_cand("c8", "다들 내 차만 쳐다보네? 차량용 LED", ai_warn=True), "CAUTION_AI_SLOP"),
        (_cand("c9", "보온 텀블러 수납 정리대"), "TEST_GO"),
    ]
    for cand, expected in cases:
        res = evaluate_candidate_across_platforms(cand)
        assert res["verdict"] == expected, f"{cand.video.title}: expected {expected}, got {res['verdict']} ({res['verdict_ko']})"
        for k in ("naver", "coupang", "shopee_sg", "shopee_tw", "daiso"):
            assert res["verification_urls"].get(k, "").startswith("https://"), f"Missing URL {k}"
        print(f"[PASS] {cand.video.item_id} -> {res['verdict']} ({res['verdict_ko']})")

    # 4. Run audit against live server DB store
    store = UnifiedStore(ORCH_ROOT / "storage")
    report = build_platform_intel_report(store.list_candidates())
    s = report["summary"]
    print(f"\n[LIVE AUDIT] backend={store.backend} total={s['total_candidates']} passed={s['evaluated_passed']} counts={s['verdict_counts']}")
    for row in report["items"][:10]:
        print(f"  - [{row['verdict']:19s}] {row['purchase_intent_score']:4.1f}pt | {row['title'][:46]} | {row['verdict_ko']}")
    assert s["evaluated_passed"] > 0, "Expected at least 1 passed item in live store"
    print("\n[ALL PASS] Platform benchmark verification succeeded.")


if __name__ == "__main__":
    main()
