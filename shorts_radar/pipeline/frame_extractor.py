from __future__ import annotations

import io
import logging
import shutil
from pathlib import Path
from typing import Literal

import cv2
import imagehash
import numpy as np
import requests
import yt_dlp
from PIL import Image
from scenedetect import ContentDetector, SceneManager, open_video
from yt_dlp.utils import DownloadError

from config.schema import ExtractedFrame, ShortItem

logger = logging.getLogger(__name__)

HOOK_TIMESTAMPS_SEC = [0.5, 1.5, 3.0]


def check_ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _find_browser_executable() -> str | None:
    for candidate in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _yt_dlp_base_opts() -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
    }
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
        opts["remote_components"] = ["ejs:github"]
    return opts


def _download_tmp_video(item: ShortItem, tmp_dir: Path) -> Path:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"{item.platform}_{item.item_id}"
    out_tmpl = str(tmp_dir / f"{base_name}.%(ext)s")

    ydl_opts = {
        **_yt_dlp_base_opts(),
        "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
        "merge_output_format": "mp4",
        "outtmpl": out_tmpl,
        "overwrites": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([item.url])

    mp4_path = tmp_dir / f"{base_name}.mp4"
    if mp4_path.exists():
        return mp4_path

    candidates = sorted(tmp_dir.glob(f"{base_name}.*"))
    for cand in candidates:
        if cand.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}:
            return cand

    raise FileNotFoundError(f"Downloaded video file not found for {base_name}")


def _compute_blur_and_phash_pil(pil_img: Image.Image) -> tuple[float, imagehash.ImageHash]:
    rgb = np.array(pil_img.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    ph = imagehash.phash(pil_img)
    return blur_var, ph


def _compute_blur_and_phash(bgr_frame) -> tuple[float, imagehash.ImageHash, Image.Image]:
    rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    blur_var, ph = _compute_blur_and_phash_pil(pil_img)
    return blur_var, ph, pil_img


def _grab_frame_at_sec(cap: cv2.VideoCapture, ts_sec: float, fps: float, total_frames: int):
    if fps <= 0 or total_frames <= 0:
        return None
    target_idx = min(max(int(round(ts_sec * fps)), 0), total_frames - 1)
    cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
    ok, frame = cap.read()
    if not ok or frame is None:
        return None
    return frame


def _dedup_and_save(
    sampled: list[dict],
    out_dir: Path,
    max_frames: int,
    phash_threshold: int,
) -> list[ExtractedFrame]:
    kept: list[dict] = []
    skipped: list[dict] = []
    for cand in sampled:
        if len(kept) >= max_frames:
            break
        is_dup = any((cand["phash"] - k["phash"]) <= phash_threshold for k in kept)
        if not is_dup:
            kept.append(cand)
        else:
            skipped.append(cand)

    # Guarantee 3..6 frames when non-identical frames are available
    if len(kept) < 3 and skipped:
        skipped.sort(
            key=lambda c: min((c["phash"] - k["phash"]) for k in kept) if kept else 99,
            reverse=True,
        )
        for cand in skipped:
            if len(kept) >= 3:
                break
            if all((cand["phash"] - k["phash"]) > 0 for k in kept):
                kept.append(cand)

    kept.sort(key=lambda x: x["ts_sec"])

    results: list[ExtractedFrame] = []
    for idx, item_f in enumerate(kept[:max_frames], start=1):
        fname = f"frame_{idx:02d}_{item_f['ts_sec']:.2f}s.jpg"
        fpath = out_dir / fname
        item_f["pil"].save(fpath, format="JPEG", quality=88)
        results.append(
            ExtractedFrame(
                path=str(fpath),
                timestamp_sec=float(item_f["ts_sec"]),
                source=item_f["source"],
                blur_score=float(item_f["blur"]),
            )
        )
    return results


def _extract_from_youtube_storyboard(
    item: ShortItem,
    out_dir: Path,
    max_frames: int,
    phash_threshold: int,
) -> list[ExtractedFrame]:
    """
    Fallback when YouTube blocks raw MP4/browser streams (datacenter/cloud IPs without PO token):
    extracts timestamped tiles from the highest-resolution YouTube storyboard (`sb0`).
    """
    ydl_opts = {**_yt_dlp_base_opts(), "skip_download": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(item.url, download=False)

    sb_formats = [
        f
        for f in (info.get("formats") or [])
        if (f.get("ext") == "mhtml" or "storyboard" in str(f.get("format_note", "")).lower())
        and f.get("fragments")
    ]
    if not sb_formats:
        return []

    sb_formats.sort(key=lambda f: int(f.get("width") or 0) * int(f.get("height") or 0), reverse=True)
    sb = sb_formats[0]
    rows = int(sb.get("rows") or 1)
    cols = int(sb.get("columns") or 1)
    tile_w = int(sb.get("width") or 101)
    tile_h = int(sb.get("height") or 180)
    fragments = sb.get("fragments") or []

    all_tiles: list[dict] = []
    elapsed = 0.0
    for frag in fragments:
        frag_url = frag.get("url")
        frag_dur = float(frag.get("duration") or 0.0)
        if not frag_url:
            continue
        resp = requests.get(frag_url, timeout=15)
        resp.raise_for_status()
        sheet = Image.open(io.BytesIO(resp.content)).convert("RGB")

        sheet_w, sheet_h = sheet.size
        actual_cols = max(sheet_w // max(tile_w, 1), 1)
        actual_rows = max(sheet_h // max(tile_h, 1), 1)
        per_tile_sec = frag_dur / max(actual_rows * actual_cols, 1)

        idx_in_frag = 0
        for r in range(actual_rows):
            for c in range(actual_cols):
                ts_sec = round(elapsed + idx_in_frag * per_tile_sec, 2)
                idx_in_frag += 1
                if item.duration_sec > 0 and ts_sec > item.duration_sec:
                    continue
                crop = sheet.crop((c * tile_w, r * tile_h, (c + 1) * tile_w, (r + 1) * tile_h))
                if np.array(crop).mean() < 3.0:
                    continue
                blur_var, ph = _compute_blur_and_phash_pil(crop)
                all_tiles.append(
                    {
                        "ts_sec": ts_sec,
                        "source": "hook" if ts_sec <= 3.5 else "scene",
                        "blur": round(blur_var, 1),
                        "phash": ph,
                        "pil": crop,
                    }
                )
        elapsed += frag_dur

    if not all_tiles:
        return []

    sampled: list[dict] = []
    for target in HOOK_TIMESTAMPS_SEC:
        closest = min(all_tiles, key=lambda t: abs(t["ts_sec"] - target))
        if closest not in sampled:
            sampled.append({**closest, "source": "hook"})
    for frac in (0.25, 0.45, 0.65, 0.85):
        target_t = (item.duration_sec or elapsed) * frac
        closest = min(all_tiles, key=lambda t: abs(t["ts_sec"] - target_t))
        if closest not in sampled:
            sampled.append(closest)

    return _dedup_and_save(sampled, out_dir, max_frames=max_frames, phash_threshold=phash_threshold)


def _extract_via_browser(
    item: ShortItem,
    out_dir: Path,
    max_frames: int,
    phash_threshold: int,
) -> tuple[list[ExtractedFrame], str | None]:
    """
    Captures screenshots directly from the rendered <video> element in headless Chrome
    without downloading an MP4 file.
    """
    from playwright.sync_api import sync_playwright

    exe_path = _find_browser_executable()
    launch_kwargs: dict = {
        "headless": True,
        "args": [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--mute-audio",
            "--autoplay-policy=no-user-gesture-required",
        ],
    }
    if exe_path:
        launch_kwargs["executable_path"] = exe_path

    sampled: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(item.url, wait_until="domcontentloaded", timeout=25000)

            # Wait for an active <video> element with decoded dimensions
            try:
                page.wait_for_function(
                    """() => {
                        const vids = [...document.querySelectorAll('video')];
                        return vids.some(v => v.readyState >= 2 && v.videoWidth > 0 && v.getBoundingClientRect().width > 50);
                    }""",
                    timeout=10000,
                )
            except Exception as exc:
                if item.platform == "youtube":
                    note = (
                        "브라우저 <video> 스트림 로드 실패(클라우드 IP Video unavailable 제한 등)로 "
                        "스토리보드(sb0) 키프레임으로 대체 추출함 (로컬 PC에서는 브라우저 <video> 직접 캡처)"
                    )
                    logger.warning("[frames:browser] %s_%s: %s", item.platform, item.item_id, note)
                    frames = _extract_from_youtube_storyboard(
                        item, out_dir, max_frames, phash_threshold
                    )
                    return frames, note
                raise RuntimeError(f"Browser failed to load playable <video> for {item.url}: {exc}") from exc

            # Pick the largest visible <video>, pause it, and hide Shorts UI overlays if present
            duration = float(
                page.evaluate(
                    """() => {
                        const vids = [...document.querySelectorAll('video')].filter(
                            v => v.videoWidth > 0 && v.getBoundingClientRect().width > 50
                        );
                        vids.sort((a, b) => {
                            const ra = a.getBoundingClientRect();
                            const rb = b.getBoundingClientRect();
                            return (rb.width * rb.height) - (ra.width * ra.height);
                        });
                        const target = vids[0];
                        target.dataset.radarTarget = '1';
                        target.muted = true;
                        target.pause();

                        // Hide common Shorts player overlay controls so frames stay clean
                        const overlaySelectors = [
                            'ytd-reel-player-overlay-renderer',
                            '.ytp-chrome-bottom',
                            '.ytp-gradient-bottom',
                            '.ytp-gradient-top',
                            '.reel-player-overlay-actions',
                            '[class*="BottomControls"]',
                        ];
                        for (const sel of overlaySelectors) {
                            document.querySelectorAll(sel).forEach(el => {
                                el.style.visibility = 'hidden';
                            });
                        }
                        return Number.isFinite(target.duration) ? target.duration : 0;
                    }"""
                )
            )
            eff_duration = duration if duration > 0 else float(item.duration_sec or 15.0)

            targets: list[tuple[float, str]] = []
            for t in HOOK_TIMESTAMPS_SEC:
                clamped = round(min(t, max(eff_duration - 0.15, 0.1)), 2)
                targets.append((clamped, "hook"))
            if eff_duration > 4.0:
                for frac in (0.28, 0.48, 0.68, 0.85):
                    targets.append((round(eff_duration * frac, 2), "scene"))

            video_loc = page.locator("video[data-radar-target='1']").first
            seen_ts: set[float] = set()
            for ts_sec, src in targets:
                if ts_sec in seen_ts:
                    continue
                seen_ts.add(ts_sec)

                page.evaluate(
                    """(targetSec) => new Promise((resolve) => {
                        const v = document.querySelector("video[data-radar-target='1']");
                        if (!v) return resolve(false);
                        let done = false;
                        const finish = () => {
                            if (done) return;
                            done = true;
                            requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)));
                        };
                        v.addEventListener('seeked', finish, { once: true });
                        v.currentTime = targetSec;
                        setTimeout(finish, 1800);
                    })""",
                    ts_sec,
                )

                png_bytes = video_loc.screenshot(type="png")
                pil_img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
                blur_var, ph = _compute_blur_and_phash_pil(pil_img)
                sampled.append(
                    {
                        "ts_sec": ts_sec,
                        "source": src,
                        "blur": round(blur_var, 1),
                        "phash": ph,
                        "pil": pil_img,
                    }
                )
        finally:
            browser.close()

    results = _dedup_and_save(
        sampled, out_dir=out_dir, max_frames=max_frames, phash_threshold=phash_threshold
    )
    logger.info(
        "[frames:browser] %s_%s: captured %d frames via Playwright (0 MP4 downloaded)",
        item.platform,
        item.item_id,
        len(results),
    )
    return results, "브라우저 <video> 영역 직접 캡처 모드 (MP4 미다운로드)"


def extract_keyframes(
    item: ShortItem,
    tmp_dir: Path,
    frames_root: Path,
    max_frames: int = 6,
    phash_threshold: int = 6,
    capture_mode: Literal["yt-dlp", "browser"] = "yt-dlp",
) -> tuple[list[ExtractedFrame], str | None]:
    """
    Extract 3..6 deduplicated keyframes into frames_root/{platform}_{item_id}/.
    - capture_mode='yt-dlp': downloads <=720p MP4, extracts 0.5/1.5/3.0s + PySceneDetect, deletes MP4.
    - capture_mode='browser': opens URL in headless Chrome via Playwright and screenshots <video> directly.
    """
    out_dir = frames_root / f"{item.platform}_{item.item_id}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if capture_mode == "browser":
        return _extract_via_browser(
            item=item,
            out_dir=out_dir,
            max_frames=max_frames,
            phash_threshold=phash_threshold,
        )

    if not check_ffmpeg_available():
        logger.warning(
            "ffmpeg not found in PATH! Some yt-dlp streams may fail to merge. "
            "Install ffmpeg locally (e.g., brew install ffmpeg / sudo apt-get install ffmpeg)."
        )

    try:
        _download_tmp_video(item, tmp_dir)
    except DownloadError as exc:
        if "403" in str(exc) and item.platform == "youtube":
            note = (
                "YouTube 영상 스트림 HTTP 403(클라우드 IP 제한/PO Token 미설정)으로 "
                "스토리보드(sb0) 키프레임으로 대체 추출함 (로컬 PC에서는 720p MP4 직접 추출)"
            )
            logger.warning("[frames] %s_%s: %s", item.platform, item.item_id, note)
            for leftover in tmp_dir.glob(f"{item.platform}_{item.item_id}.*"):
                leftover.unlink(missing_ok=True)
            frames = _extract_from_youtube_storyboard(item, out_dir, max_frames, phash_threshold)
            return frames, note
        raise

    video_path = None
    for cand in sorted(tmp_dir.glob(f"{item.platform}_{item.item_id}.*")):
        if cand.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}:
            video_path = cand
            break

    if video_path is None:
        raise FileNotFoundError(f"Downloaded video missing for {item.platform}_{item.item_id}")

    try:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"OpenCV failed to open video: {video_path}")

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = total_frames / fps if fps > 0 and total_frames > 0 else float(item.duration_sec or 10.0)

        candidates: list[tuple[float, str]] = []
        for t in HOOK_TIMESTAMPS_SEC:
            clamped = round(min(t, max(duration - 0.15, 0.1)), 2)
            candidates.append((clamped, "hook"))

        try:
            video_obj = open_video(str(video_path))
            scene_manager = SceneManager()
            scene_manager.add_detector(ContentDetector(threshold=27.0))
            scene_manager.detect_scenes(video_obj, show_progress=False)
            scene_list = scene_manager.get_scene_list()
            for start_tc, end_tc in scene_list:
                s_sec = float(start_tc.get_seconds())
                e_sec = float(end_tc.get_seconds())
                pick_sec = round(min(s_sec + 0.25, (s_sec + e_sec) / 2.0), 2)
                if pick_sec > 3.2:
                    candidates.append((pick_sec, "scene"))
        except Exception as exc:
            logger.warning("[frames] PySceneDetect failed for %s: %s", item.item_id, exc)

        if duration > 4.0:
            for frac in (0.35, 0.55, 0.75, 0.90):
                candidates.append((round(duration * frac, 2), "scene"))

        sampled: list[dict] = []
        seen_ts: set[float] = set()
        for ts_sec, src in candidates:
            if ts_sec in seen_ts:
                continue
            seen_ts.add(ts_sec)
            frame = _grab_frame_at_sec(cap, ts_sec, fps, total_frames)
            if frame is None:
                continue
            blur_var, ph, pil_img = _compute_blur_and_phash(frame)
            sampled.append(
                {
                    "ts_sec": ts_sec,
                    "source": src,
                    "blur": round(blur_var, 1),
                    "phash": ph,
                    "pil": pil_img,
                }
            )
        cap.release()

        results = _dedup_and_save(
            sampled, out_dir=out_dir, max_frames=max_frames, phash_threshold=phash_threshold
        )
        logger.info(
            "[frames] %s_%s: saved %d frames (from %d candidates)",
            item.platform,
            item.item_id,
            len(results),
            len(sampled),
        )
        return results, None
    finally:
        for leftover in tmp_dir.glob(f"{item.platform}_{item.item_id}.*"):
            try:
                leftover.unlink()
            except OSError as exc:
                logger.warning("[frames] Failed to remove temp file %s: %s", leftover, exc)
