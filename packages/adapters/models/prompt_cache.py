"""Converse cache controls. Actual hits and billed TTLs come from response usage.

AWS prompt-caching documentation checked 2026-10-18. Long TTL is experimental, never
the default. No assumed cache hit, no prewarming model call.
"""

from copy import deepcopy
from typing import Any

from core.bedrock import model
from core.query.execution_policy import policy

# Explicitly verified models. Unknown profiles keep the provider's current behavior;
# a long TTL isn't added to a model we haven't checked.
LONG_TTL = frozenset(
    {
        "anthropic.claude-sonnet-5-5",
        "anthropic.claude-opus-5-5",
        "anthropic.claude-haiku-5-5",
        "anthropic.claude-sonnet-4-6",
        "anthropic.claude-opus-4-6-v1",
    }
)


def request_with_ttl(request: dict[str, Any]) -> dict[str, Any]:
    if policy().ttl != "1h" or model(request.get("modelId", "")) not in LONG_TTL:
        return request
    result = deepcopy(request)
    blocks = [
        *result.get("toolConfig", {}).get("tools", []),
        *result.get("system", []),
        *(b for m in result.get("messages", []) for b in m.get("content", [])),
    ]
    points = [b["cachePoint"] for b in blocks if "cachePoint" in b]
    # A caller that already fills its model's four slots retains those slots.
    if len(points) > 4:
        return request
    for point in points:
        point["ttl"] = "1h"
    return result
