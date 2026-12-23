from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Verified Gemini API models & agents (from https://aistudio.google.com/docs/models)
GEMINI_MODELS: list[dict[str, Any]] = [
    {
        "id": "gemini-3.5-flash-lite",
        "label": "Gemini 3.5 Flash-Lite",
        "kind": "generate",
        "tier": "fast",
        "est_cost_usd": 0.0003,
        "recommended": True,
        "note": "최신 초저가·고속 기본 모델 (추출/증강 권장)",
    },
    {
        "id": "gemini-3.8-flash",
        "label": "Gemini 3.8 Flash",
        "kind": "generate",
        "tier": "balanced",
        "est_cost_usd": 0.0012,
        "recommended": False,
        "note": "복잡한 상품 OCR·자막 분석에 강한 고성능 Flash",
    },
    {
        "id": "gemini-helium",
        "label": "Gemini Helium",
        "kind": "generate",
        "tier": "balanced",
        "est_cost_usd": 0.0015,
        "recommended": False,
        "note": "대량 병렬 처리용 균형형 Gemini 4 모델",
    },
    {
        "id": "gemini-4-neon",
        "label": "Gemini 4 Neon",
        "kind": "generate",
        "tier": "high",
        "est_cost_usd": 0.0035,
        "recommended": False,
        "note": "고지능·고속 프론티어 모델",
    },
    {
        "id": "gemini-4-carbon",
        "label": "Gemini 4 Carbon",
        "kind": "generate",
        "tier": "max",
        "est_cost_usd": 0.006,
        "recommended": False,
        "note": "최고 추론 성능 (정밀 리스크/상품 판별)",
    },
    {
        "id": "gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash-Lite (Legacy)",
        "kind": "generate",
        "tier": "legacy",
        "est_cost_usd": 0.0004,
        "recommended": False,
        "note": "기존 사용 이력이 있는 계정 전용 레거시 모델",
    },
    {
        "id": "deep-research-preview-04-2026",
        "label": "Gemini Deep Research",
        "kind": "agent_deep_research",
        "tier": "research",
        "est_cost_usd": 0.35,
        "recommended": False,
        "note": "Interactions API 비동기 심층 리서치 (~80회 웹검색, 출처 포함 리포트)",
    },
    {
        "id": "deep-research-max-preview-04-2026",
        "label": "Gemini Deep Research Max",
        "kind": "agent_deep_research",
        "tier": "research_max",
        "est_cost_usd": 1.20,
        "recommended": False,
        "note": "최대 범위 경쟁사·소싱 실사 리서치 (~160회 웹검색, 비용 주의)",
    },
]

MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in GEMINI_MODELS}


def get_model_info(model_id: str) -> dict[str, Any]:
    return MODEL_MAP.get(
        model_id,
        {
            "id": model_id,
            "label": model_id,
            "kind": "agent_deep_research" if model_id.startswith("deep-research") else "generate",
            "est_cost_usd": 0.001,
            "note": "커스텀 지정 모델",
        },
    )


def is_deep_research_agent(model_id: str) -> bool:
    info = get_model_info(model_id)
    return info.get("kind") == "agent_deep_research" or model_id.startswith("deep-research")


def estimate_call_cost(model_id: str) -> float:
    return float(get_model_info(model_id).get("est_cost_usd", 0.0004))


def _extract_interaction_text(interaction: Any) -> str:
    """Safely pulls final report text from a google-genai Interactions API response."""
    steps = getattr(interaction, "steps", None) or []
    chunks: list[str] = []
    for step in reversed(steps):
        contents = getattr(step, "content", None) or []
        for c in contents:
            txt = getattr(c, "text", None)
            if txt:
                chunks.append(str(txt))
        if chunks:
            break
    if chunks:
        return "\n\n".join(chunks)

    outputs = getattr(interaction, "outputs", None) or []
    for out in outputs:
        txt = getattr(out, "text", None)
        if txt:
            chunks.append(str(txt))
    return "\n\n".join(chunks)


def start_deep_research(
    prompt: str,
    agent_id: str = "deep-research-preview-04-2026",
) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY가 설정되어 있지 않습니다. orchestrator/.env에 키를 추가해 주세요.")
    if not is_deep_research_agent(agent_id):
        agent_id = "deep-research-preview-04-2026"

    from google import genai

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    interaction = client.interactions.create(
        input=prompt,
        agent=agent_id,
        background=True,
    )
    status = str(getattr(interaction, "status", "in_progress") or "in_progress")
    return {
        "interaction_id": str(getattr(interaction, "id", "")),
        "agent_id": agent_id,
        "status": status,
        "estimated_cost_usd": estimate_call_cost(agent_id),
    }


def poll_deep_research(interaction_id: str) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY가 설정되어 있지 않습니다.")

    from google import genai

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    interaction = client.interactions.get(interaction_id)
    status = str(getattr(interaction, "status", "unknown") or "unknown")
    report_text = _extract_interaction_text(interaction) if status == "completed" else ""
    err_obj = getattr(interaction, "error", None)
    error_msg = str(err_obj) if err_obj else None
    return {
        "interaction_id": interaction_id,
        "status": status,
        "report_markdown": report_text,
        "error": error_msg,
    }


def cancel_deep_research(interaction_id: str) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY가 설정되어 있지 않습니다.")

    from google import genai

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    res = client.interactions.cancel(interaction_id)
    return {
        "interaction_id": interaction_id,
        "status": str(getattr(res, "status", "cancelled") or "cancelled"),
    }
