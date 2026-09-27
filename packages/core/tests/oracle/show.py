"""Print one example (seed) of the survey: the spec, the rows, both answers and the SQL."""

import json

from oracle.engine import differ
from oracle.generator import Example, RandomChooser, example


def spec_text(ex: Example) -> str:
    return json.dumps(ex.spec.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)


def world_text(ex: Example) -> str:
    w = ex.world
    lines = [f"features: {sorted(w.features)}"]
    for t in w.snapshot.tables:
        cols = [c.name + ("*" if c.excludes_rows_when else "") for c in t.columns]
        lines.append(f"{t.id} {t.role} key={t.key_columns} cols={cols}")
        for r in w.rows.get(t.id, []):
            lines.append(f"    {r}")
    return "\n".join(lines)


def show(seed: int | None = None, ex: Example | None = None, sql: bool = False) -> str:
    ex = ex or example(RandomChooser(seed))
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    lines = [
        f"seed {seed}: {out.kind} {out.detail}",
        "spec: " + spec_text(ex),
        world_text(ex),
    ]
    if out.expected is not None:
        lines.append(f"interpreter {out.expected.labels}:")
        lines += [f"    {r.values} {'' if r.required else '(optional)'}" for r in out.expected.rows]
    if out.actual is not None:
        lines.append("duckdb:")
        lines += [f"    {r}" for r in out.actual]
    if out.refusal:
        lines.append("refusal: " + out.refusal)
    if sql and out.sql:
        lines.append(out.sql)
    return "\n".join(lines)
