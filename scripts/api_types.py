"""Write the API's OpenAPI schema beside the web app, and the web app's types made from it.

    uv run python scripts/api_types.py           (mise run api-types)
    uv run python scripts/api_types.py --check   the committed two are the API's (lint, and
                                                 the commit hook when the API or core changes)

The schema is the API's own (FastAPI, from its pydantic models), so the screen's types
cannot drift from the API: a model changed without them fails the check. The hook runs it
because no test module imports the models it reads (a field added to QuerySpec reached main
with stale types, 2026-10-03).
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from knoria_api.app import create_app
from knoria_api.settings import Settings

ROOT = Path(__file__).parents[1]
SCHEMA = ROOT / "packages/web/src/lib/api/openapi.json"
TYPES = SCHEMA.parent / "schema.gen.ts"


def schema() -> dict[str, Any]:
    return create_app(Settings(auth_mode="dev")).openapi()


def write(schema_path: Path, types_path: Path) -> None:
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(schema(), ensure_ascii=False, indent=1) + "\n"
    schema_path.write_text(text, encoding="utf-8")
    subprocess.run(
        [
            *("pnpm", "--filter", "@knoria/web", "exec", "openapi-typescript"),
            *(str(schema_path), "-o", str(types_path)),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )


def stale() -> list[str]:
    """The committed files that differ from what the API makes now."""
    with tempfile.TemporaryDirectory(prefix="api-types-") as folder:
        made = Path(folder)
        write(made / SCHEMA.name, made / TYPES.name)
        return [
            str(path.relative_to(ROOT))
            for path in (SCHEMA, TYPES)
            if not path.is_file() or path.read_bytes() != (made / path.name).read_bytes()
        ]


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        if found := stale():
            print(f"api-types: {', '.join(found)} are not the API's; run: mise run api-types")
            sys.exit(1)
        print("api-types: the schema and the types are the API's")
        sys.exit(0)
    write(SCHEMA, TYPES)
    print(SCHEMA, TYPES)
