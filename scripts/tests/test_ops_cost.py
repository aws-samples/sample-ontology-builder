"""knoria_ops cost: what the model cost by day, path and model, then by model, read back
from the Knoria metrics (cost_metrics.spend); a model without a price is said unpriced,
its uses counted and its dollars not."""

import sys
from pathlib import Path

from application.questions import cost_metrics
from application.questions.cost_metrics import Spent

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import knoria_ops
finally:
    sys.path.pop(0)

SONNET = "global.anthropic.claude-sonnet-5-5"
OPUS = "global.anthropic.claude-opus-5-5"
UNPRICED = "global.anthropic.claude-sonnet-9"
ROWS = [
    Spent("2026-10-09", "queryspec", SONNET, 3, 0.6, 0, 9_000),
    Spent("2026-10-09", "steward", OPUS, 1, 1.25, 0, 2_000),
    Spent("2026-10-10", "direct", UNPRICED, 2, None, 2, 0),
    Spent("2026-10-10", "queryspec", SONNET, 1, 0.2, 0, 1_000),
]


def test_the_cost_is_said_by_path_and_model_then_by_model(monkeypatch, capsys):
    read = []
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda service: service)
    monkeypatch.setattr(
        cost_metrics, "spend", lambda days, cloudwatch: read.append((days, cloudwatch)) or ROWS
    )
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "cost", "--days", "2"])

    knoria_ops.main()

    assert read == [(2, "cloudwatch")]
    out = capsys.readouterr().out.splitlines()
    assert any(SONNET in line and "$0.60" in line and "9,000" in line for line in out)
    assert any(UNPRICED in line and "- (+2 unpriced)" in line for line in out)
    by_model = out[out.index("by model, the last 2 days:") + 1 : -1]
    assert [line.split()[0] for line in by_model] == [OPUS, SONNET, UNPRICED]
    assert "4 uses  $0.80" in by_model[1] and "2 uses  - (+2 unpriced)" in by_model[2]
    assert out[-1] == "7 uses, $2.05 and 2 unpriced in the last 2 days"


def test_unknown_usage_remains_visible_in_the_cost_report(monkeypatch, capsys):
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda service: service)
    monkeypatch.setattr(
        cost_metrics,
        "spend",
        lambda days, cloudwatch: [
            Spent("2026-11-05", "agent_chat", SONNET, 2, 0.1, 0, 0, unknown=1)
        ],
    )
    monkeypatch.setattr(sys, "argv", ["knoria_ops", "cost", "--days", "2"])
    knoria_ops.main()
    out = capsys.readouterr().out
    assert "$0.10 (+1 usage unknown)" in out
    assert "2 uses, $0.10 and 1 usage unknown in the last 2 days" in out
