"""The only module that talks to Claude. Uses the Claude Agent SDK (your Claude Code login).

`run_structured` sends a prompt plus optional images and returns a dict matching a JSON schema.
Images are sent inline as base64 content blocks, so the agent needs no tools at all.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from pathlib import Path
from typing import Any, AsyncIterator

from claude_agent_sdk import ClaudeAgentOptions, RateLimitEvent, ResultMessage, query

from . import config

_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


# Fraction of each subscription window used, as last reported: {"five_hour": 0.04, "seven_day": 0.01}
usage: dict[str, float] = {}


class LLMError(RuntimeError):
    pass


def _note_usage(event: RateLimitEvent) -> None:
    for name, w in (event.rate_limit_info.raw.get("unifiedWindows") or {}).items():
        if w.get("utilization") is not None:
            usage[name] = float(w["utilization"])


def _image_block(path: Path) -> dict[str, Any]:
    media = _MEDIA.get(path.suffix.lower())
    if media is None:
        raise ValueError(f"unsupported image type: {path}")
    data = base64.standard_b64encode(path.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


async def _messages(prompt: str, images: list[Path]) -> AsyncIterator[dict[str, Any]]:
    content = [_image_block(p) for p in images] + [{"type": "text", "text": prompt}]
    yield {
        "type": "user",
        "message": {"role": "user", "content": content},
        "parent_tool_use_id": None,
        "session_id": "default",
    }


def _parse_json(text: str) -> Any:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(raw)


async def run_structured(
    prompt: str,
    schema: dict[str, Any],
    *,
    system: str,
    images: list[Path] | None = None,
    model: str | None = None,
    effort: str | None = None,
) -> dict[str, Any]:
    """Run one Claude call and return JSON matching `schema`."""
    options = ClaudeAgentOptions(
        system_prompt=system,
        model=model or config.MODEL,
        tools=[],                    # no built-in tools: images arrive inline
        setting_sources=[],          # isolation: ignore user/project settings, hooks, CLAUDE.md
        max_turns=4,
        output_format={"type": "json_schema", "schema": schema},
        effort=effort,
    )

    result: ResultMessage | None = None

    async def _run() -> None:
        nonlocal result
        async for msg in query(prompt=_messages(prompt, images or []), options=options):
            if isinstance(msg, ResultMessage):
                result = msg
            elif isinstance(msg, RateLimitEvent):
                _note_usage(msg)

    try:
        await asyncio.wait_for(_run(), timeout=config.LLM_TIMEOUT_S)
    except asyncio.TimeoutError as e:
        raise LLMError(f"Claude call timed out after {config.LLM_TIMEOUT_S}s") from e

    if result is None:
        raise LLMError("no result message from Claude")
    if result.is_error:
        raise LLMError(f"Claude error ({result.subtype}): {result.errors or result.result}")
    if result.structured_output is not None:
        return result.structured_output
    if result.result:
        try:
            return _parse_json(result.result)
        except (ValueError, json.JSONDecodeError) as e:
            raise LLMError(f"could not parse JSON from: {result.result[:500]}") from e
    raise LLMError("empty result from Claude")


def run_structured_sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return asyncio.run(run_structured(*args, **kwargs))
