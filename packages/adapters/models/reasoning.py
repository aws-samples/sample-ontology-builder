"""Prepare public conversation content without replaying provider-bound private reasoning."""

import base64
import copy
from typing import Any


def storable(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A response's blocks as a turn keeps them: JSON. Redacted reasoning comes as bytes
    (Converse's blob); it is never replayed (without_reasoning), so it is kept as base64
    text, or the turn could not be written at all (its record is JSON)."""
    if not any("reasoningContent" in block for block in content):
        return content
    kept = []
    for block in content:
        reasoning = block.get("reasoningContent")
        if isinstance(reasoning, dict) and isinstance(reasoning.get("redactedContent"), bytes):
            block = {
                **block,
                "reasoningContent": {
                    **reasoning,
                    "redactedContent": base64.b64encode(reasoning["redactedContent"]).decode(),
                },
            }
        kept.append(block)
    return kept


def without_reasoning(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the stored transcript intact; signatures belong to the request that made them.

    Tool selection, structured composition and context compaction can all change that
    request's prefix. Public text and tool calls/results carry the conversation forward;
    signed or redacted reasoning is never replayed under another prefix. Remove an empty
    message instead of retaining its invalid signature just to give it content.
    """
    if not any("reasoningContent" in block for m in messages for block in m.get("content", [])):
        return messages
    prepared = []
    for original in messages:
        message = copy.deepcopy(original)
        message["content"] = [
            block for block in message.get("content", []) if "reasoningContent" not in block
        ]
        if not any("cachePoint" not in block for block in message["content"]):
            continue
        # Removing a reasoning-only response can leave consecutive user messages.
        # Keep their content in order rather than sending an empty assistant response.
        if prepared and prepared[-1].get("role") == message.get("role"):
            prepared[-1]["content"].extend(message["content"])
        else:
            prepared.append(message)
    return prepared
