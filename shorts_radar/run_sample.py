from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any

import yaml

from collectors import instagram_reels, tiktok_trending, youtube_shorts
from config.schema import SampleResult, ShortItem
from pipeline.frame_extractor import check_ffmpeg_available, extract_keyframes
from pipeline.sample_report import generate_report
from pipeline.viral_filter import filter_and_store
from pipeline.vlm_tagger import analyze_hooks

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("shorts_radar")

ROOT_DIR = Path(__file__).resolve().parent
STORAGE_DIR = ROOT_DIR / "storage"
DB_PATH = STORAGE_DIR / "radar.db"
TMP_VIDEOS_DIR = STORAGE_DIR / "tmp_videos"
FRAMES_DIR = STORAGE_DIR / "frames"
REPORT_PATH = STORAGE_DIR / "reports" / "sample.html"


def load_config(config_path: Path) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def main() -> None:
    parser = argparse.ArgumentParser(description="shorts_radar MVP end-to-end sample runner")
    parser.add_argument(
        "--platforms",
        default="youtube",
        help="Comma-separated platforms: youtube,instagram,tiktok (default: youtube)",
    )
    parser.add_argument(
        "--tagger",
        choices=["none", "ollama", "gemini"],
        default="none",
        help="VLM tagger backend (default: none)",
    )
    parser.add_argument(
        "--ollama-model",
        default="qwen3-vl:2b-instruct",
        help="Ollama VLM model name (default: qwen3-vl:2b-instruct)",
    )
    parser.add_argument(
        "--gemini-model",
        default="gemini-3.8-flash",
        help="Gemini model name (default: gemini-3.8-flash)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=3,
        help="Max filtered samples per platform to extract/tag (default: 3)",
    )
    parser.add_argument(
        "--capture-mode",
        choices=["yt-dlp", "browser"],
        default="yt-dlp",
        help="Keyframe extraction mode: yt-dlp (MP4+PySceneDetect) or browser (Playwright <video> screenshot)",
    )
    parser.add_argument(
        "--config",
        default=str(ROOT_DIR / "config" / "seeds.yaml"),
        help="Path to seeds YAML config",
    )
    args = parser.parse_args()

    if args.capture_mode == "yt-dlp" and not check_ffmpeg_available():
        logger.warning(
            "ffmpeg is NOT installed in PATH. Please install ffmpeg locally "
            "(macOS: brew install ffmpeg | Ubuntu: sudo apt-get install ffmpeg)."
        )

    cfg = load_config(Path(args.config))
    platforms = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]

    raw_items: list[ShortItem] = []
    if "youtube" in platforms:
        raw_items.extend(youtube_shorts.collect(cfg))
    if "instagram" in platforms:
        raw_items.extend(instagram_reels.collect(cfg))
    if "tiktok" in platforms:
        raw_items.extend(tiktok_trending.collect(cfg))

    selected_items, stats = filter_and_store(
        raw_items=raw_items,
        cfg=cfg,
        db_path=DB_PATH,
        limit_override=args.limit,
    )

    print("\n=== shorts_radar 수집 및 필터 요약 ===")
    print(f"- 원시 수집 건수: {stats['raw_collected']}건 (배치 고유 {stats['unique_in_batch']}건)")
    print(f"- SQLite(radar.db) 누적 아이템: {stats['db_total_items']}건 / 스냅샷: {stats['db_total_snapshots']}건")
    print(f"- 필터 통과 건수: {stats['filter_passed_total']}건 (선정 {stats['selected_for_extraction']}건)")

    sample_results: list[SampleResult] = []
    for item in selected_items:
        frames, extraction_note = extract_keyframes(
            item=item,
            tmp_dir=TMP_VIDEOS_DIR,
            frames_root=FRAMES_DIR,
            max_frames=6,
            phash_threshold=6,
            capture_mode=args.capture_mode,
        )
        analysis, err = analyze_hooks(
            item=item,
            frames=frames,
            tagger=args.tagger,
            ollama_model=args.ollama_model,
            gemini_model=args.gemini_model,
        )
        sample_results.append(
            SampleResult(
                item=item,
                frames=frames,
                analysis=analysis,
                tagger_used=args.tagger,
                tagger_error=err,
                extraction_note=extraction_note,
            )
        )

    report_file = generate_report(
        results=sample_results,
        stats=stats,
        output_path=REPORT_PATH,
        tagger_mode=args.tagger,
    )

    leftover_mp4s = list(TMP_VIDEOS_DIR.glob("*")) if TMP_VIDEOS_DIR.exists() else []
    print(f"- 추출 완료 샘플: {len(sample_results)}건")
    print(f"- 임시 영상 폴더 잔여 파일: {len(leftover_mp4s)}건 ({TMP_VIDEOS_DIR})")
    print(f"- HTML 리포트 생성: {report_file}\n")


if __name__ == "__main__":
    main()
