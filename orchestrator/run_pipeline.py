from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ORCH_ROOT = Path(__file__).resolve().parent
REPO_ROOT = ORCH_ROOT.parent
if str(ORCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCH_ROOT))

from dotenv import load_dotenv

from core.pipeline import WorkflowOrchestrator
from core.query_engine import load_yaml_safe
from core.storage import UnifiedStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def main() -> None:
    load_dotenv(REPO_ROOT / "trend-scout" / ".env")
    load_dotenv(ORCH_ROOT / ".env", override=True)

    parser = argparse.ArgumentParser(description="Headless TrendFlow pipeline runner (cron / Task Scheduler)")
    parser.add_argument("--mode", choices=["full", "reanalyze", "demo_replay"], default="full")
    parser.add_argument("--queries", default="", help="Comma-separated user seed queries")
    parser.add_argument("--capture-mode", choices=["yt-dlp", "browser"], default="yt-dlp")
    parser.add_argument("--tagger", choices=["auto", "gemini", "ollama", "heuristic"], default="auto")
    parser.add_argument("--no-channels", action="store_true")
    parser.add_argument("--max-search-queries", type=int, default=3)
    parser.add_argument("--max-capture", type=int, default=6)
    args = parser.parse_args()

    cfg = load_yaml_safe(ORCH_ROOT / "config" / "workflow.yaml")
    store = UnifiedStore(ORCH_ROOT / "storage")
    orch = WorkflowOrchestrator(store, cfg)

    user_q = [q.strip() for q in args.queries.split(",") if q.strip()] if args.queries else None
    summary = orch.run(
        mode=args.mode,
        user_queries=user_q,
        include_channels=not args.no_channels,
        capture_mode=args.capture_mode,
        tagger_mode=args.tagger,
        max_search_queries=args.max_search_queries,
        max_capture_items=args.max_capture,
    )
    print("\n=== Pipeline Summary ===")
    print(f"Run ID   : {summary.run_id}")
    print(f"Backend  : {summary.storage_backend}")
    print(f"Counts   : {summary.counts}")
    print(f"Cost USD : {summary.costs_usd}\n")


if __name__ == "__main__":
    main()
