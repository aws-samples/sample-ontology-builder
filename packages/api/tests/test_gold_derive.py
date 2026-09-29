"""Gold derivation costs what its models charge, and stops before it passes its ceiling:
each call is priced from the usage Bedrock reports (cache writes and reads apart), the
next is asked only while the spend so far and what that writer's call has cost stay
under `--max-usd`, and the catalog is a cache point so the questions after the first
read it rather than write it again."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import gold_derive
finally:
    sys.path.pop(0)

SONNET, OPUS = gold_derive.MODEL_A, gold_derive.MODEL_B


def usage(fresh=0, written=0, read=0, out=0):
    return {
        "inputTokens": fresh,
        "cacheWriteInputTokens": written,
        "cacheReadInputTokens": read,
        "outputTokens": out,
    }


def test_a_call_is_priced_from_its_usage_cache_writes_and_reads_apart():
    per_million = gold_derive.PRICES[SONNET]
    cost = gold_derive.priced(SONNET, usage(fresh=1_000_000, out=1_000_000))
    assert cost == pytest.approx(per_million.input + per_million.output)
    written = gold_derive.priced(SONNET, usage(written=1_000_000))
    read = gold_derive.priced(SONNET, usage(read=1_000_000))
    assert written == pytest.approx(per_million.input * 1.25)
    assert read == pytest.approx(per_million.input * 0.1)


def test_a_model_with_no_price_is_refused_before_any_call():
    with pytest.raises(SystemExit, match="no price"):
        gold_derive.Meter(1.0).estimate("some.other-model", "x" * 10)


class Client:
    """Bedrock: answers every question with one SQL, the first call of each model
    writing the cached catalog, the later ones reading it."""

    def __init__(self):
        self.requests = []
        self.seen = set()

    def converse(self, **request):
        self.requests.append(request)
        model = request["modelId"]
        first = model not in self.seen
        self.seen.add(model)
        spent = usage(fresh=200, written=100_000 if first else 0, read=0 if first else 100_000)
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"input": {"answerable": True, "sql": "SELECT 1"}}}]
                }
            },
            # As Bedrock reports it: a total and cache details beside the counts.
            "usage": {
                **spent,
                "outputTokens": 500,
                "totalTokens": 1,
                "cacheDetails": [{"inputTokens": 1, "ttl": "5m"}],
            },
        }


def derive(tmp_path, monkeypatch, cases, max_usd):
    from knoria_core.knowledge.model import KnowledgeSnapshot

    client = Client()
    monkeypatch.setattr(gold_derive, "_client", lambda: client)
    snapshot = tmp_path / "s.json"
    snapshot.write_text(
        KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at="2026-07-01T00:00:00Z",
            analysis_runs=[],
            tables=[],
            joins=[],
            code_domains=[],
            concepts=[],
            metrics=[],
        ).model_dump_json()
    )
    questions = tmp_path / "q.jsonl"
    questions.write_text(
        "".join(json.dumps({"id": f"q{i}", "question": f"질문 {i}"}) + "\n" for i in range(cases))
    )
    args = SimpleNamespace(
        snapshot=str(snapshot),
        cases=str(questions),
        out=str(tmp_path / "out"),
        model_a=SONNET,
        model_b=OPUS,
        limit=None,
        no_samples=True,
        today="2026-07-30",
        max_usd=max_usd,
    )
    code = gold_derive.derive(args)
    lines = (tmp_path / "out" / "derived.jsonl").read_text().splitlines()
    return code, [json.loads(line) for line in lines], client


def test_the_catalog_is_a_cache_point_and_every_call_is_priced(tmp_path, monkeypatch):
    code, lines, client = derive(tmp_path, monkeypatch, 3, 100.0)
    assert code == 0 and [line["id"] for line in lines] == ["q0", "q1", "q2"]
    assert all({"cachePoint": {"type": "default"}} in r["system"] for r in client.requests)
    # Opus takes no forced tool: both writers are asked to call it, alike.
    assert {r["toolConfig"]["toolChoice"]["auto"] == {} for r in client.requests} == {True}
    # The first question writes each writer's cache; the later ones read it for less.
    first, later = lines[0]["a"]["usd"], lines[1]["a"]["usd"]
    assert first > later > 0


def test_derivation_stops_before_the_call_that_could_pass_the_ceiling(tmp_path, monkeypatch):
    _, lines, _ = derive(tmp_path, monkeypatch, 3, 100.0)
    spent = [line["a"]["usd"] + line["b"]["usd"] for line in lines]
    # A ceiling the first question fits under, and not a second at the first's price.
    ceiling = spent[0] + spent[1] / 2
    code, stopped, _ = derive(tmp_path, monkeypatch, 3, ceiling)
    assert code == 2 and [line["id"] for line in stopped] == ["q0"]
    assert sum(line["a"]["usd"] + line["b"]["usd"] for line in stopped) <= ceiling
