"""The one place that talks to Claude. It is only asked to read, never to write prose."""
from __future__ import annotations

import json

import anthropic

from .. import config


class LLMError(RuntimeError):
    pass


def ask_json(system: str, content: str, schema: dict) -> dict:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=240.0)
    try:
        with client.beta.messages.stream(
            model=config.EXTRACT_MODEL,
            max_tokens=32000,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIStatusError as exc:
        raise LLMError(f"The AI service returned an error ({exc.status_code}).") from exc
    except (anthropic.APIConnectionError, ValueError) as exc:
        raise LLMError("The AI service could not be reached or sent an unreadable reply.") from exc
    if message.stop_reason != "end_turn":
        raise LLMError(f"The AI service did not finish ({message.stop_reason}).")
    try:
        return json.loads("".join(b.text for b in message.content if b.type == "text"))
    except json.JSONDecodeError as exc:
        raise LLMError("The AI service sent an unreadable reply.") from exc
