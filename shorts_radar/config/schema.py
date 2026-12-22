from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class ShortItem(BaseModel):
    platform: Literal["youtube", "instagram", "tiktok"]
    item_id: str
    url: str
    author: str = ""
    title: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    upload_ts: int = 0
    duration_sec: float = 0.0
    velocity_per_hr: float = 0.0
    outlier_ratio: float = 0.0
    engagement_rate: float = 0.0


class HookAnalysis(BaseModel):
    hook_type: Literal["질문형", "충격반전", "공감썰", "정보리스트", "비교", "시각자극"]
    overlay_text: str = Field(
        default="",
        description="초반 0~3초 화면에 보이는 자막/오버레이 텍스트 요약",
    )
    has_face: bool = Field(
        description="초반 훅 프레임에 인물 얼굴 클로즈업/등장 여부",
    )
    pacing: Literal["빠름", "보통", "느림"]
    target_fit_2030: int = Field(
        ge=1,
        le=5,
        description="20/30대 타깃 적합도 점수 (1~5)",
    )
    why_viral_one_line: str = Field(
        description="이 숏폼이 바이럴되는 핵심 이유 한 줄 요약",
    )


class ExtractedFrame(BaseModel):
    path: str
    timestamp_sec: float
    source: Literal["hook", "scene"]
    blur_score: float = 0.0


class SampleResult(BaseModel):
    item: ShortItem
    frames: list[ExtractedFrame] = Field(default_factory=list)
    analysis: Optional[HookAnalysis] = None
    tagger_used: str = "none"
    tagger_error: Optional[str] = None
    extraction_note: Optional[str] = None
