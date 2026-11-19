"""Write the API's OpenAPI schema beside the web app, and the web app's types made from it.

    uv run python scripts/api_types.py           (mise run api-types)
    uv run python scripts/api_types.py --check   the committed two are the API's (lint, and
                                                 the commit hook when the API or core changes)

The schema is the API's own (FastAPI, from its pydantic models), so the screen's types
cannot drift from the API: a model changed without them fails the check. The hook runs it
because no test module imports the models it reads (otherwise a field added to QuerySpec
could reach main with stale types).
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from application.settings import Settings
from knoria_api.app import create_app

ROOT = Path(__file__).parents[1]
SCHEMA = ROOT / "packages/apps/web/src/lib/api/openapi.json"
TYPES = SCHEMA.parent / "schema.gen.ts"


def schema() -> dict[str, Any]:
    return create_app(Settings(auth_mode="dev")).openapi()


class TypesNotMade(Exception):
    """openapi-typescript did not run: most often the web app's dependencies are not
    installed in this worktree."""


def write(schema_path: Path, types_path: Path) -> None:
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(schema(), ensure_ascii=False, indent=1) + "\n"
    schema_path.write_text(text, encoding="utf-8")
    made = subprocess.run(
        [
            *("pnpm", "--filter", "@knoria/web", "exec", "openapi-typescript"),
            *(str(schema_path), "-o", str(types_path)),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if made.returncode:
        raise TypesNotMade((made.stderr or made.stdout).strip())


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


def main(argv: list[str]) -> int:
    try:
        if argv == ["--check"]:
            if found := stale():
                print(f"api-types: {', '.join(found)} are not the API's; run: mise run api-types")
                return 1
            print("api-types: the schema and the types are the API's")
            return 0
        write(SCHEMA, TYPES)
    except TypesNotMade as error:
        print("api-types: the web app's types could not be made; if its dependencies are not")
        print("installed in this worktree, run: pnpm install --frozen-lockfile")
        print("\n".join(str(error).splitlines()[-5:]))
        return 1
    print(SCHEMA, TYPES)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
