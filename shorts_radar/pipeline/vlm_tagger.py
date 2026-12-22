from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from config.schema import ExtractedFrame, HookAnalysis, ShortItem

logger = logging.getLogger(__name__)

PROMPT_TEMPLATE = """당신은 20/30대 타깃 숏폼 바이럴 분석가입니다.
아래 영상 메타데이터와 초반 핵심 프레임을 보고 JSON 스키마에 맞춰 분석하세요.

- 플랫폼: {platform}
- 채널/작성자: {author}
- 제목: {title}
- 조회수: {views:,} / 좋아요: {likes:,} / 댓글: {comments:,}
- Outlier 배수: {outlier_ratio}x

지침:
1. hook_type은 반드시 ["질문형", "충격반전", "공감썰", "정보리스트", "비교", "시각자극"] 중 하나만 선택하세요.
2. overlay_text는 초반 0~3초 프레임에 보이는 핵심 자막/문구를 정확히 옮겨 적으세요(없으면 빈 문자열).
3. has_face는 초반 프레임에 사람 얼굴이 보이면 true, 아니면 false.
4. pacing은 화면 전환 및 연출 속도감을 ["빠름", "보통", "느림"] 중 하나로 선택하세요.
5. target_fit_2030은 20/30대 관심도 적합성 점수(1~5 정수).
6. why_viral_one_line은 왜 이 영상이 초반 시선을 끌고 바이럴되는지 한국어 한 줄로 요약하세요.
"""


def _build_prompt(item: ShortItem) -> str:
    return PROMPT_TEMPLATE.format(
        platform=item.platform,
        author=item.author,
        title=item.title,
        views=item.views,
        likes=item.likes,
        comments=item.comments,
        outlier_ratio=item.outlier_ratio,
    )


def analyze_hooks(
    item: ShortItem,
    frames: list[ExtractedFrame],
    tagger: str = "none",
    ollama_model: str = "qwen3-vl:2b-instruct",
    gemini_model: str = "gemini-3.8-flash",
) -> tuple[Optional[HookAnalysis], Optional[str]]:
    """
    Analyze extracted hook frames using the selected VLM backend (`ollama`, `gemini`, or `none`).
    Returns (HookAnalysis | None, error_message | None).
    """
    if tagger == "none":
        return None, None

    if not frames:
        return None, "No frames extracted to analyze."

    prompt = _build_prompt(item)

    if tagger == "ollama":
        try:
            import ollama

            host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
            client = ollama.Client(host=host, timeout=30.0)
            hook_images = [f.path for f in frames[:3]]

            resp = client.chat(
                model=ollama_model,
                messages=[
                    {
                        "role": "user",
                        "content": prompt,
                        "images": hook_images,
                    }
                ],
                format=HookAnalysis.model_json_schema(),
                options={"temperature": 0},
            )
            raw_content = resp["message"]["content"]
            parsed = HookAnalysis.model_validate_json(raw_content)
            return parsed, None
        except Exception as exc:
            logger.warning("[vlm:ollama] Analysis failed for %s: %s", item.item_id, exc)
            return None, f"ollama({ollama_model}) error: {exc}"

    if tagger == "gemini":
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            msg = "GEMINI_API_KEY is not set."
            logger.warning("[vlm:gemini] %s", msg)
            return None, msg

        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            parts: list[object] = [prompt]
            for f in frames[:2]:
                img_bytes = Path(f.path).read_bytes()
                parts.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))

            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=HookAnalysis,
                temperature=0.0,
            )
            resp = client.models.generate_content(
                model=gemini_model,
                contents=parts,
                config=config,
            )
            parsed = HookAnalysis.model_validate_json(resp.text)
            return parsed, None
        except Exception as exc:
            logger.warning("[vlm:gemini] Analysis failed for %s: %s", item.item_id, exc)
            return None, f"gemini({gemini_model}) error: {exc}"

    return None, f"Unknown tagger: {tagger}"
