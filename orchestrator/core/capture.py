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

from core.models import CaptureBundle, CapturedFrame, VideoItem

logger = logging.getLogger(__name__)
HOOK_TIMESTAMPS = [0.5, 1.5, 3.0]


def _yt_dlp_base_opts() -> dict:
    opts: dict = {"quiet": True, "no_warnings": True}
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
        opts["remote_components"] = ["ejs:github"]
    return opts


def _find_browser() -> str | None:
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _blur_and_phash(pil_img: Image.Image) -> tuple[float, imagehash.ImageHash]:
    arr = np.array(pil_img.convert("RGB"))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return round(blur, 1), imagehash.phash(pil_img)


def _dedup_and_save(
    sampled: list[dict],
    out_dir: Path,
    platform: str,
    item_id: str,
    max_frames: int,
    phash_threshold: int,
    min_blur_warning: float,
) -> list[CapturedFrame]:
    kept: list[dict] = []
    skipped: list[dict] = []
    for cand in sampled:
        if len(kept) >= max_frames:
            break
        if any((cand["phash"] - k["phash"]) <= phash_threshold for k in kept):
            skipped.append(cand)
        else:
            kept.append(cand)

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
    frames: list[CapturedFrame] = []
    for idx, f in enumerate(kept[:max_frames], start=1):
        fname = f"frame_{idx:02d}_{f['ts_sec']:.2f}s.jpg"
        f["pil"].save(out_dir / fname, format="JPEG", quality=88)
        frames.append(
            CapturedFrame(
                filename=fname,
                rel_url=f"/media/frames/{platform}_{item_id}/{fname}",
                timestamp_sec=float(f["ts_sec"]),
                source=f["source"],
                blur_score=float(f["blur"]),
                sharpness_ok=float(f["blur"]) >= min_blur_warning,
            )
        )
    return frames


def _extract_storyboard(
    video: VideoItem,
    out_dir: Path,
    max_frames: int,
    phash_threshold: int,
    min_blur_warning: float,
) -> list[CapturedFrame]:
    with yt_dlp.YoutubeDL({**_yt_dlp_base_opts(), "skip_download": True}) as ydl:
        info = ydl.extract_info(video.url, download=False)
    sb_formats = [
        f
        for f in (info.get("formats") or [])
        if (f.get("ext") == "mhtml" or "storyboard" in str(f.get("format_note", "")).lower())
        and f.get("fragments")
    ]
    if not sb_formats:
        # Last-resort high-res thumbnail so UI always shows an authentic frame
        if video.thumbnail_url:
            resp = requests.get(video.thumbnail_url, timeout=10)
            if resp.status_code == 200:
                img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                blur, _ = _blur_and_phash(img)
                fname = "frame_01_0.00s.jpg"
                img.save(out_dir / fname, format="JPEG", quality=88)
                return [
                    CapturedFrame(
                        filename=fname,
                        rel_url=f"/media/frames/{video.platform}_{video.item_id}/{fname}",
                        timestamp_sec=0.0,
                        source="hook",
                        blur_score=blur,
                        sharpness_ok=blur >= min_blur_warning,
                    )
                ]
        return []

    sb_formats.sort(key=lambda f: int(f.get("width") or 0) * int(f.get("height") or 0), reverse=True)
    sb = sb_formats[0]
    tile_w = int(sb.get("width") or 101)
    tile_h = int(sb.get("height") or 180)
    all_tiles: list[dict] = []
    elapsed = 0.0
    for frag in sb.get("fragments") or []:
        url = frag.get("url")
        dur = float(frag.get("duration") or 0.0)
        if not url:
            continue
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        sheet = Image.open(io.BytesIO(resp.content)).convert("RGB")
        sw, sh = sheet.size
        cols = max(sw // max(tile_w, 1), 1)
        rows = max(sh // max(tile_h, 1), 1)
        per_tile = dur / max(rows * cols, 1)
        idx = 0
        for r in range(rows):
            for c in range(cols):
                ts = round(elapsed + idx * per_tile, 2)
                idx += 1
                if video.duration_sec > 0 and ts > video.duration_sec:
                    continue
                crop = sheet.crop((c * tile_w, r * tile_h, (c + 1) * tile_w, (r + 1) * tile_h))
                if np.array(crop).mean() < 3.0:
                    continue
                blur, ph = _blur_and_phash(crop)
                all_tiles.append(
                    {
                        "ts_sec": ts,
                        "source": "hook" if ts <= 3.5 else "scene",
                        "blur": blur,
                        "phash": ph,
                        "pil": crop,
                    }
                )
        elapsed += dur

    if not all_tiles:
        return []

    sampled: list[dict] = []
    for target in HOOK_TIMESTAMPS:
        closest = min(all_tiles, key=lambda t: abs(t["ts_sec"] - target))
        if closest not in sampled:
            sampled.append({**closest, "source": "hook"})
    for frac in (0.28, 0.50, 0.72, 0.88):
        target_t = (video.duration_sec or elapsed) * frac
        closest = min(all_tiles, key=lambda t: abs(t["ts_sec"] - target_t))
        if closest not in sampled:
            sampled.append(closest)

    return _dedup_and_save(
        sampled,
        out_dir=out_dir,
        platform=video.platform,
        item_id=video.item_id,
        max_frames=max_frames,
        phash_threshold=phash_threshold,
        min_blur_warning=min_blur_warning,
    )


def _capture_browser(
    video: VideoItem,
    out_dir: Path,
    max_frames: int,
    phash_threshold: int,
    min_blur_warning: float,
) -> CaptureBundle:
    from playwright.sync_api import sync_playwright

    exe = _find_browser()
    kwargs: dict = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-dev-shm-usage", "--mute-audio", "--autoplay-policy=no-user-gesture-required"],
    }
    if exe:
        kwargs["executable_path"] = exe

    sampled: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**kwargs)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(video.url, wait_until="domcontentloaded", timeout=25000)
            try:
                page.wait_for_function(
                    """() => [...document.querySelectorAll('video')].some(v => v.readyState >= 2 && v.videoWidth > 0)""",
                    timeout=9000,
                )
            except Exception:
                if video.platform == "youtube":
                    frames = _extract_storyboard(
                        video, out_dir, max_frames, phash_threshold, min_blur_warning
                    )
                    return CaptureBundle(
                        platform=video.platform,
                        item_id=video.item_id,
                        capture_mode="storyboard_fallback",
                        frames=frames,
                        note="클라우드 IP YouTube 재생 제한으로 스토리보드(sb0) 키프레임 자동 대체 추출 (로컬 PC에서는 브라우저 <video> 직접 캡처)",
                    )
                return CaptureBundle(
                    platform=video.platform,
                    item_id=video.item_id,
                    capture_mode="none",
                    frames=[],
                    note="브라우저 <video> 로드 실패",
                )

            duration = float(
                page.evaluate(
                    """() => {
                        const vids = [...document.querySelectorAll('video')].filter(v => v.videoWidth > 0);
                        vids.sort((a,b) => (b.clientWidth*b.clientHeight)-(a.clientWidth*a.clientHeight));
                        const target = vids[0];
                        target.dataset.tfTarget = '1';
                        target.muted = true;
                        target.pause();
                        ['ytd-reel-player-overlay-renderer', '.ytp-chrome-bottom', '.ytp-gradient-bottom', '.ytp-gradient-top'].forEach(sel => {
                            document.querySelectorAll(sel).forEach(el => el.style.visibility = 'hidden');
                        });
                        return Number.isFinite(target.duration) ? target.duration : 0;
                    }"""
                )
            )
            eff = duration if duration > 0 else float(video.duration_sec or 15.0)
            targets = [(round(min(t, max(eff - 0.15, 0.1)), 2), "hook") for t in HOOK_TIMESTAMPS]
            targets.extend([(round(eff * f, 2), "scene") for f in (0.32, 0.58, 0.82) if eff > 4.0])
            loc = page.locator("video[data-tf-target='1']").first
            seen: set[float] = set()
            for ts, src in targets:
                if ts in seen:
                    continue
                seen.add(ts)
                page.evaluate(
                    """(sec) => new Promise(res => {
                        const v = document.querySelector("video[data-tf-target='1']");
                        if (!v) return res();
                        let done = false;
                        const fin = () => { if (!done) { done = true; requestAnimationFrame(() => requestAnimationFrame(res)); } };
                        v.addEventListener('seeked', fin, { once: true });
                        v.currentTime = sec;
                        setTimeout(fin, 1600);
                    })""",
                    ts,
                )
                img = Image.open(io.BytesIO(loc.screenshot(type="png"))).convert("RGB")
                blur, ph = _blur_and_phash(img)
                sampled.append({"ts_sec": ts, "source": src, "blur": blur, "phash": ph, "pil": img})
        finally:
            browser.close()

    frames = _dedup_and_save(
        sampled, out_dir, video.platform, video.item_id, max_frames, phash_threshold, min_blur_warning
    )
    return CaptureBundle(
        platform=video.platform,
        item_id=video.item_id,
        capture_mode="browser",
        frames=frames,
        note="브라우저 <video> 영역 직접 캡처 완료 (원본 MP4 미저장)",
    )


def capture_video_frames(
    video: VideoItem,
    frames_root: Path,
    tmp_dir: Path,
    mode: Literal["browser", "yt-dlp"] = "yt-dlp",
    max_frames: int = 5,
    phash_threshold: int = 6,
    min_blur_warning: float = 35.0,
) -> CaptureBundle:
    out_dir = frames_root / f"{video.platform}_{video.item_id}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if mode == "browser":
        return _capture_browser(video, out_dir, max_frames, phash_threshold, min_blur_warning)

    tmp_dir.mkdir(parents=True, exist_ok=True)
    base = f"{video.platform}_{video.item_id}"
    try:
        ydl_opts = {
            **_yt_dlp_base_opts(),
            "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
            "merge_output_format": "mp4",
            "outtmpl": str(tmp_dir / f"{base}.%(ext)s"),
            "overwrites": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([video.url])
    except DownloadError as exc:
        for f in tmp_dir.glob(f"{base}.*"):
            f.unlink(missing_ok=True)
        if video.platform == "youtube":
            frames = _extract_storyboard(video, out_dir, max_frames, phash_threshold, min_blur_warning)
            return CaptureBundle(
                platform=video.platform,
                item_id=video.item_id,
                capture_mode="storyboard_fallback",
                frames=frames,
                note=f"YouTube MP4 스트림 제한({str(exc)[:60]})으로 스토리보드(sb0) 자동 대체 추출",
            )
        raise

    vpath = next((p for p in sorted(tmp_dir.glob(f"{base}.*")) if p.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}), None)
    if vpath is None:
        return CaptureBundle(
            platform=video.platform,
            item_id=video.item_id,
            capture_mode="none",
            frames=[],
            note="임시 영상 파일을 찾지 못함",
        )
    try:
        cap = cv2.VideoCapture(str(vpath))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        dur = total_f / fps if fps > 0 and total_f > 0 else float(video.duration_sec or 10.0)
        targets = [(round(min(t, max(dur - 0.15, 0.1)), 2), "hook") for t in HOOK_TIMESTAMPS]
        try:
            sm = SceneManager()
            sm.add_detector(ContentDetector(threshold=27.0))
            sm.detect_scenes(open_video(str(vpath)), show_progress=False)
            for s_tc, e_tc in sm.get_scene_list():
                pick = round(min(float(s_tc.get_seconds()) + 0.25, (float(s_tc.get_seconds()) + float(e_tc.get_seconds())) / 2.0), 2)
                if pick > 3.2:
                    targets.append((pick, "scene"))
        except Exception:
            pass
        for frac in (0.35, 0.60, 0.85):
            if dur > 4.0:
                targets.append((round(dur * frac, 2), "scene"))

        sampled: list[dict] = []
        seen: set[float] = set()
        for ts, src in targets:
            if ts in seen:
                continue
            seen.add(ts)
            idx = min(max(int(round(ts * fps)), 0), max(total_f - 1, 0))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, bgr = cap.read()
            if not ok or bgr is None:
                continue
            img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            blur, ph = _blur_and_phash(img)
            sampled.append({"ts_sec": ts, "source": src, "blur": blur, "phash": ph, "pil": img})
        cap.release()
        frames = _dedup_and_save(
            sampled, out_dir, video.platform, video.item_id, max_frames, phash_threshold, min_blur_warning
        )
        return CaptureBundle(
            platform=video.platform,
            item_id=video.item_id,
            capture_mode="yt-dlp",
            frames=frames,
            note="720p MP4 키프레임 추출 완료 (원본 MP4 즉시 삭제됨)",
        )
    finally:
        for f in tmp_dir.glob(f"{base}.*"):
            f.unlink(missing_ok=True)
