"""Compare decisions by their grounded references, not reworded display labels."""

import json

from core.query.spec import Clarification


def decision_key(choice: Clarification) -> str | None:
    if not choice.options or any(not option.refers for option in choice.options):
        return None  # An ungrounded question is not a known repeated decision.
    options = sorted(
        json.dumps(
            [
                sorted(r.model_dump_json() for r in option.refers),
                option.meaning.strip(),
                *([option.join_path.model_dump()] if option.join_path else []),
            ],
            ensure_ascii=False,
        )
        for option in choice.options
    )
    return json.dumps(
        [
            choice.kind,
            choice.term.casefold().strip() if choice.kind == "term" else "",
            sorted(options),
        ],
        ensure_ascii=False,
    )
