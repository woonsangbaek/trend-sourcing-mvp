from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ORCH_ROOT = Path(__file__).resolve().parent.parent
if str(ORCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCH_ROOT))

from core.validation_lab import (
    MetaAdRef,
    SkuHypothesis,
    ValidationLabStore,
    ValidationProject,
    analyze_reviews,
    build_meta_ad_links,
    build_starter_sample_project,
    export_project_csvs,
    generate_hypothesis_drafts,
    is_d2c_brand_domain,
    parse_bulk_reviews,
)


def main() -> None:
    # 1. D2C domain filter check
    assert is_d2c_brand_domain("cleanhome.kr") is True
    assert is_d2c_brand_domain("https://www.mybrand-store.co.kr/product/1") is True
    assert is_d2c_brand_domain("https://smartstore.naver.com/shop/1") is False
    assert is_d2c_brand_domain("https://www.coupang.com/vp/products/1") is False
    assert is_d2c_brand_domain("https://www.oliveyoung.co.kr/store/goods") is False
    print("[PASS] D2C domain qualifier filters marketplaces cleanly")

    # 2. Meta ad 30d+ intersection check
    qual = MetaAdRef(brand="A", landing_domain="a-brand.kr", start_date="2026-10-01", multi_version=True).refresh_computed()
    fail_mkt = MetaAdRef(brand="B", landing_domain="coupang.com", start_date="2026-10-01", multi_version=True).refresh_computed()
    fail_mv = MetaAdRef(brand="C", landing_domain="c-brand.kr", start_date="2026-10-01", multi_version=False).refresh_computed()
    assert qual.qualified_30d_d2c is True and qual.days_active >= 30
    assert fail_mkt.qualified_30d_d2c is False
    assert fail_mv.qualified_30d_d2c is False
    print(f"[PASS] Meta 3-intersection rule verified (days_active={qual.days_active})")

    # 3. Bulk review parser + verbatim preservation + rule clustering + noise exclusion
    raw_blob = "\n".join([
        "1\t물고임이 심해서 일주일만에 물때랑 곰팡이가 껴요",
        "[2점] 뚜껑이 헛돌고 내용물이 줄줄 새요",
        "쿠팡\t1점\t세척하려고 분리하기가 너무 불편합니다",
        "배송 지연 때문에 늦게 왔어요",
        "냉수에 안 녹고 가루가 덩어리로 남아요",
        "물때가 끼고 악취가 심해서 버렸어요",
    ])
    revs = parse_bulk_reviews(raw_blob, default_platform="naver", default_product="테스트 1위 상품")
    assert len(revs) == 6
    analyzed, summary = analyze_reviews(revs, use_llm=False)
    assert summary["shipping_noise_excluded"] == 1
    assert summary["valid_product_reviews"] == 5
    # Verify verbatim raw_text strictly preserved
    assert analyzed[0].raw_text == "물고임이 심해서 일주일만에 물때랑 곰팡이가 껴요"
    assert analyzed[0].pain_tag == "위생/물때/악취"
    assert summary["top_pains"][0]["pain_tag"] == "위생/물때/악취"
    assert summary["top_pains"][0]["cross_platform"] is False
    print(f"[PASS] Review tagging & verbatim check passed (noise_excluded=1, top={summary['top_pains'][0]['pain_tag']})")

    # 4. Hypothesis draft + unit economics / break-even ROAS math
    h = SkuHypothesis(
        target_pain="위생/물때/악취 (2건)",
        pain_count=2,
        bundle_solution="건조 트레이 + 리필 2개입",
        hook_offer="물때 없는 리필 39,900원 무료배송",
        target_price_krw=39900,
        cogs_krw=9500,
        shipping_pack_krw=3500,
        platform_fee_pct=6.0,
        cert_mold_total_krw=600000,
        cert_amortize_units=300,
    ).refresh_economics()
    # fee = 2394, cert_unit = 2000 -> margin = 39900 - 9500 - 3500 - 2394 - 2000 = 22506
    assert h.fee_krw == 2394
    assert h.cert_per_unit_krw == 2000
    assert h.contribution_margin_krw == 22506
    assert h.econ_status == "healthy"
    assert h.breakeven_roas == round(39900 / 22506, 2)
    print(f"[PASS] Unit economics math verified (margin=₩{h.contribution_margin_krw:,}, ROAS={h.breakeven_roas}x)")

    # 5. Standalone SQLite persistence & CSV export (temp dir so prod DB stays clean)
    with tempfile.TemporaryDirectory() as tmp:
        st = ValidationLabStore(Path(tmp))
        sample = build_starter_sample_project()
        sample.reviews, _ = analyze_reviews(sample.reviews)
        sample.hypotheses = generate_hypothesis_drafts(sample)
        saved = st.save_project(sample)
        loaded = st.get_project(saved.project_id)
        assert loaded is not None and len(loaded.hypotheses) == 3
        csvs = export_project_csvs(loaded)
        assert set(csvs.keys()) == {"meta_ads.csv", "reviews.csv", "hypotheses.csv"}
        for v in csvs.values():
            assert v.startswith("\ufeff")
        assert len(build_meta_ad_links("비누 그라인더")) == 4
        assert st.delete_project(saved.project_id) is True
        assert st.get_project(saved.project_id) is None
    print("[PASS] Standalone SQLite CRUD + CSV export + Meta link builder passed")
    print("[ALL PASS] Validation Lab verification succeeded.")


if __name__ == "__main__":
    main()
