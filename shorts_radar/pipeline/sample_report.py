from __future__ import annotations

import base64
import html
import json
from datetime import datetime, timezone
from pathlib import Path

from config.schema import SampleResult


def _img_to_data_uri(img_path: str) -> str:
    data = Path(img_path).read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _platform_badge(platform: str) -> tuple[str, str]:
    mapping = {
        "youtube": ("YouTube Shorts", "#dc2626"),
        "instagram": ("Instagram Reels", "#db2777"),
        "tiktok": ("TikTok", "#0f172a"),
    }
    return mapping.get(platform, (platform, "#475569"))


def generate_report(
    results: list[SampleResult],
    stats: dict[str, int],
    output_path: Path,
    tagger_mode: str,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")

    cards_html: list[str] = []
    for res in results:
        item = res.item
        badge_label, badge_color = _platform_badge(item.platform)
        upload_str = (
            datetime.fromtimestamp(item.upload_ts, tz=timezone.utc)
            .astimezone()
            .strftime("%Y-%m-%d %H:%M")
            if item.upload_ts > 0
            else "N/A"
        )

        # Filmstrip HTML
        filmstrip_items: list[str] = []
        for frame in res.frames:
            uri = _img_to_data_uri(frame.path)
            src_label = "HOOK" if frame.source == "hook" else "SCENE"
            filmstrip_items.append(
                f"""
                <div class="frame-card">
                  <img src="{uri}" alt="{frame.timestamp_sec:.2f}s" />
                  <div class="frame-meta">
                    <span class="ts">{frame.timestamp_sec:.2f}s</span>
                    <span class="src src-{frame.source}">{src_label}</span>
                  </div>
                </div>
                """
            )
        filmstrip_html = "\n".join(filmstrip_items) if filmstrip_items else "<p class='muted'>추출된 프레임 없음</p>"

        # VLM JSON Panel
        if res.analysis is not None:
            analysis_json = html.escape(
                json.dumps(res.analysis.model_dump(), ensure_ascii=False, indent=2)
            )
            vlm_html = f"""
            <div class="vlm-summary">
              <div class="vlm-chips">
                <span class="chip chip-primary">{html.escape(res.analysis.hook_type)}</span>
                <span class="chip">페이싱: {html.escape(res.analysis.pacing)}</span>
                <span class="chip">얼굴: {"있음" if res.analysis.has_face else "없음"}</span>
                <span class="chip">2030 적합도: {res.analysis.target_fit_2030}/5</span>
              </div>
              <p class="vlm-line"><strong>바이럴 포인트:</strong> {html.escape(res.analysis.why_viral_one_line)}</p>
              <p class="vlm-line"><strong>초반 자막:</strong> {html.escape(res.analysis.overlay_text or "(감지된 자막 없음)")}</p>
            </div>
            <pre class="json-box">{analysis_json}</pre>
            """
        elif res.tagger_error:
            vlm_html = f"""
            <div class="vlm-placeholder warn">
              <strong>Tagger 오류 ({html.escape(res.tagger_used)}):</strong>
              <p>{html.escape(res.tagger_error)}</p>
            </div>
            """
        else:
            vlm_html = f"""
            <div class="vlm-placeholder">
              <strong>Tagger: {html.escape(res.tagger_used)}</strong>
              <p>스모크 테스트 모드입니다. <code>--tagger ollama</code> 또는 <code>--tagger gemini</code>로 실행하면 HookAnalysis JSON이 채워집니다.</p>
            </div>
            """

        cards_html.append(
            f"""
            <article class="card">
              <div class="card-header">
                <div class="title-row">
                  <span class="badge" style="background:{badge_color};">{html.escape(badge_label)}</span>
                  <span class="author">@{html.escape(item.author)}</span>
                  <span class="upload-time">업로드: {html.escape(upload_str)} · {item.duration_sec:.0f}초</span>
                </div>
                <h2 class="video-title">
                  <a href="{html.escape(item.url)}" target="_blank" rel="noopener noreferrer">
                    {html.escape(item.title or item.item_id)}
                  </a>
                </h2>
                <div class="metrics-row">
                  <div class="metric"><span>조회수</span><strong>{item.views:,}</strong></div>
                  <div class="metric"><span>시간당 속도</span><strong>{item.velocity_per_hr:,.0f}/h</strong></div>
                  <div class="metric highlight"><span>Outlier 배수</span><strong>{item.outlier_ratio:.2f}x</strong></div>
                  <div class="metric"><span>좋아요</span><strong>{item.likes:,}</strong></div>
                  <div class="metric"><span>댓글</span><strong>{item.comments:,}</strong></div>
                  <div class="metric"><span>참여율</span><strong>{item.engagement_rate * 100:.2f}%</strong></div>
                </div>
              </div>

              <div class="card-body">
                <div class="filmstrip-section">
                  <h3>추출 키프레임 ({len(res.frames)}장)</h3>
                  {f'<p class="muted" style="margin:0 0 8px;font-size:12px;">ℹ️ {html.escape(res.extraction_note)}</p>' if res.extraction_note else ""}
                  <div class="filmstrip">
                    {filmstrip_html}
                  </div>
                </div>
                <div class="vlm-section">
                  <h3>VLM 훅 분석</h3>
                  {vlm_html}
                </div>
              </div>
            </article>
            """
        )

    doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>shorts_radar — 샘플 검증 리포트</title>
  <style>
    :root {{
      --bg: #f4f5f7;
      --surface: #ffffff;
      --surface-alt: #f8fafc;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #64748b;
      --accent: #2563eb;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Pretendard", "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .container {{
      max-width: 1320px;
      margin: 0 auto;
      padding: 28px 20px 60px;
    }}
    .page-header {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px 24px;
      margin-bottom: 20px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 16px;
    }}
    .page-header h1 {{
      margin: 0 0 4px;
      font-size: 22px;
      letter-spacing: -0.02em;
    }}
    .sub {{
      margin: 0;
      color: var(--muted);
      font-size: 13px;
    }}
    .kpi-bar {{
      display: flex;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .kpi {{
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 8px 14px;
      font-size: 12px;
      color: var(--muted);
    }}
    .kpi strong {{
      display: block;
      font-size: 16px;
      color: var(--text);
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px 24px;
      margin-bottom: 18px;
      box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }}
    .title-row {{
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 8px;
    }}
    .badge {{
      color: #fff;
      font-size: 11px;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 999px;
    }}
    .author {{
      font-weight: 600;
      font-size: 13px;
      color: var(--text);
    }}
    .upload-time {{
      font-size: 12px;
      color: var(--muted);
    }}
    .video-title {{
      margin: 0 0 12px;
      font-size: 17px;
      font-weight: 700;
    }}
    .video-title a {{
      color: var(--text);
      text-decoration: none;
    }}
    .video-title a:hover {{
      color: var(--accent);
      text-decoration: underline;
    }}
    .metrics-row {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
      gap: 10px;
      margin-bottom: 16px;
    }}
    .metric {{
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 12px;
    }}
    .metric span {{
      display: block;
      font-size: 11px;
      color: var(--muted);
    }}
    .metric strong {{
      font-size: 15px;
      color: var(--text);
    }}
    .metric.highlight {{
      background: #eff6ff;
      border-color: #bfdbfe;
    }}
    .metric.highlight strong {{
      color: #1d4ed8;
    }}
    .card-body {{
      display: grid;
      grid-template-columns: 1.55fr 1fr;
      gap: 20px;
      align-items: start;
    }}
    @media (max-width: 960px) {{
      .card-body {{
        grid-template-columns: 1fr;
      }}
    }}
    h3 {{
      margin: 0 0 10px;
      font-size: 13px;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
    }}
    .filmstrip {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(125px, 1fr));
      gap: 10px;
    }}
    .frame-card {{
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      background: #0f172a;
    }}
    .frame-card img {{
      width: 100%;
      aspect-ratio: 9 / 16;
      object-fit: cover;
      display: block;
    }}
    .frame-meta {{
      background: var(--surface-alt);
      padding: 4px 8px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 11px;
      border-top: 1px solid var(--border);
    }}
    .ts {{ font-weight: 700; color: var(--text); }}
    .src {{ font-size: 10px; font-weight: 700; padding: 1px 5px; border-radius: 4px; }}
    .src-hook {{ background: #dbeafe; color: #1d4ed8; }}
    .src-scene {{ background: #e2e8f0; color: #334155; }}
    .vlm-summary {{
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      margin-bottom: 10px;
    }}
    .vlm-chips {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 8px;
    }}
    .chip {{
      font-size: 11px;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 6px;
      background: #e2e8f0;
      color: #1e293b;
    }}
    .chip-primary {{
      background: #1d4ed8;
      color: #ffffff;
    }}
    .vlm-line {{
      margin: 4px 0;
      font-size: 13px;
    }}
    .json-box {{
      margin: 0;
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 12px;
      overflow-x: auto;
      color: #334155;
    }}
    .vlm-placeholder {{
      background: var(--surface-alt);
      border: 1px dashed #cbd5e1;
      border-radius: 8px;
      padding: 14px;
      font-size: 13px;
      color: var(--muted);
    }}
    .vlm-placeholder.warn {{
      background: #fef2f2;
      border-color: #fecaca;
      color: #991b1b;
    }}
    .muted {{ color: var(--muted); font-size: 13px; }}
  </style>
</head>
<body>
  <div class="container">
    <header class="page-header">
      <div>
        <h1>shorts_radar — 샘플 검증 리포트</h1>
        <p class="sub">생성 시각: {html.escape(generated_at)} · Tagger 모드: <strong>{html.escape(tagger_mode)}</strong></p>
      </div>
      <div class="kpi-bar">
        <div class="kpi"><span>원시 수집</span><strong>{stats.get("raw_collected", 0)}건</strong></div>
        <div class="kpi"><span>필터 통과</span><strong>{stats.get("filter_passed_total", 0)}건</strong></div>
        <div class="kpi"><span>리포트 선정</span><strong>{len(results)}건</strong></div>
        <div class="kpi"><span>DB 누적 스냅샷</span><strong>{stats.get("db_total_snapshots", 0)}건</strong></div>
      </div>
    </header>
    {"".join(cards_html) if cards_html else "<div class='card'><p class='muted'>필터를 통과한 샘플 영상이 없습니다.</p></div>"}
  </div>
</body>
</html>
"""
    output_path.write_text(doc, encoding="utf-8")
    return output_path
