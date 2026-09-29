"""Write the API's OpenAPI schema beside the web app, for its types to be made from.

    uv run python scripts/api_types.py   (mise run api-types also makes the types)

The schema is the API's own (FastAPI, from its pydantic models); a test fails when the
committed one no longer matches, so the screen's types cannot drift from the API.
"""

import json
from pathlib import Path
from typing import Any

from knoria_api.app import create_app
from knoria_api.settings import Settings

SCHEMA = Path(__file__).parents[1] / "packages/web/src/lib/api/openapi.json"


def schema() -> dict[str, Any]:
    return create_app(Settings(auth_mode="dev")).openapi()


if __name__ == "__main__":
    SCHEMA.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA.write_text(json.dumps(schema(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(SCHEMA)
