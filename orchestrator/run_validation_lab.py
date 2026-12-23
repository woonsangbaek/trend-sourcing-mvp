from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ORCH_ROOT = Path(__file__).resolve().parent
REPO_ROOT = ORCH_ROOT.parent
if str(ORCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCH_ROOT))

from dotenv import load_dotenv

from core.validation_lab import (
    ValidationLabStore,
    ValidationProject,
    analyze_reviews,
    build_meta_ad_links,
    build_starter_sample_project,
    export_project_csvs,
    generate_hypothesis_drafts,
    parse_bulk_reviews,
)


def main() -> None:
    load_dotenv(REPO_ROOT / "trend-scout" / ".env")
    load_dotenv(ORCH_ROOT / ".env", override=True)

    parser = argparse.ArgumentParser(
        description="Standalone TrendFlow Validation Lab (Meta Ads + Verbatim Reviews + 3 SKU Bundle Hypotheses)"
    )
    parser.add_argument("--storage", default=str(ORCH_ROOT / "storage"), help="Storage directory for validation_lab.db")
    parser.add_argument("--list", action="store_true", help="List saved validation projects")
    parser.add_argument("--new", default="", help="Create a new project with this name")
    parser.add_argument("--keyword", default="", help="Category search keyword for Meta Ad Library links")
    parser.add_argument("--seed-demo", action="store_true", help="Create an explicitly labeled starter example project")
    parser.add_argument("--project", default="", help="Target project_id")
    parser.add_argument("--import-reviews", default="", help="Path to UTF-8 text/TSV file of raw 1-3 star reviews")
    parser.add_argument("--platform", choices=["naver", "coupang", "other"], default="naver")
    parser.add_argument("--analyze", action="store_true", help="Classify reviews & generate top-3 SKU hypothesis drafts")
    parser.add_argument("--use-llm", action="store_true", help="Use Gemini API for review tagging (requires GEMINI_API_KEY)")
    parser.add_argument("--export-csv", default="", help="Directory to write meta_ads.csv, reviews.csv, hypotheses.csv")
    parser.add_argument("--meta-links", action="store_true", help="Print KR Meta Ad Library pre-filtered links")
    args = parser.parse_args()

    store = ValidationLabStore(Path(args.storage))

    if args.meta_links:
        for link in build_meta_ad_links(args.keyword or "살림템"):
            print(f"- {link['label']}: {link['url']}")
        return

    if args.seed_demo:
        proj = store.save_project(build_starter_sample_project())
        print(f"Created example project: {proj.project_id} | {proj.name}")
        return

    if args.new:
        proj = store.save_project(ValidationProject(name=args.new, category_keyword=args.keyword or args.new))
        print(f"Created project: {proj.project_id} | {proj.name}")
        for link in build_meta_ad_links(proj.category_keyword):
            print(f"  - {link['label']}: {link['url']}")
        return

    if args.list or not args.project:
        projects = store.list_projects()
        print(f"Validation Lab DB: {store.db_path} ({len(projects)} project(s))")
        for p in projects:
            qual = sum(1 for a in p.meta_ads if a.qualified_30d_d2c)
            print(f"  - {p.project_id} | {p.name} | Meta {len(p.meta_ads)}(자격 {qual}) | 리뷰 {len(p.reviews)} | 가설 {len(p.hypotheses)}")
        return

    proj = store.get_project(args.project)
    if not proj:
        print(f"Project not found: {args.project}", file=sys.stderr)
        sys.exit(1)

    if args.import_reviews:
        raw_txt = Path(args.import_reviews).read_text(encoding="utf-8")
        added = parse_bulk_reviews(raw_txt, default_platform=args.platform)
        proj.reviews.extend(added)
        proj = store.save_project(proj)
        print(f"Imported {len(added)} review(s) into {proj.project_id}")

    if args.analyze:
        analyzed, summary = analyze_reviews(proj.reviews, use_llm=args.use_llm)
        proj.reviews = analyzed
        proj.hypotheses = generate_hypothesis_drafts(proj)
        proj = store.save_project(proj)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"\nGenerated {len(proj.hypotheses)} SKU hypothesis draft(s):")
        for h in proj.hypotheses:
            print(f"  - {h.one_line_hypothesis} | 이익 ₩{h.contribution_margin_krw:,} ({h.margin_pct}%) | BE ROAS {h.breakeven_roas}x")

    if args.export_csv:
        out_dir = Path(args.export_csv)
        out_dir.mkdir(parents=True, exist_ok=True)
        files = export_project_csvs(proj)
        for fname, content in files.items():
            target = out_dir / f"{proj.project_id}_{fname}"
            target.write_text(content, encoding="utf-8")
            print(f"Wrote {target}")


if __name__ == "__main__":
    main()
