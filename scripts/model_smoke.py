"""Ask the configured model once with each request configuration the code sends it.

Unit tests answer with a fake model, so a setting the real model refuses (a sampling
parameter it no longer takes, a token limit above its own) passes them. This finds every
`inferenceConfig` the source passes to Converse, and the steward's BedrockModel limit,
and sends each to the model once with a one-word prompt.

    mise exec -- uv run python scripts/model_smoke.py [--model MODEL_ID]
"""

import argparse
import ast
import pathlib
import sys

import boto3

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [ROOT / "packages" / p / "src" for p in ("api", "core", "steward", "mcp")]


def configs() -> list[tuple[str, dict]]:
    """(where, inferenceConfig) for every literal the source passes to the model."""
    found = []
    for base in SOURCES:
        for path in sorted(base.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                where = f"{path.relative_to(ROOT)}:{node.lineno}"
                for kw in node.keywords:
                    if kw.arg == "inferenceConfig" and isinstance(kw.value, ast.Dict):
                        found.append((where, ast.literal_eval(kw.value)))
                    if kw.arg == "max_tokens" and getattr(node.func, "id", "") == "BedrockModel":
                        found.append((where, {"maxTokens": ast.literal_eval(kw.value)}))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5")
    args = parser.parse_args()
    client = boto3.client("bedrock-runtime")
    failed = 0
    for where, config in configs():
        try:
            client.converse(
                modelId=args.model,
                messages=[{"role": "user", "content": [{"text": "Reply with the word OK."}]}],
                inferenceConfig=config,
            )
            print(f"ok      {where}  {config}")
        except client.exceptions.ClientError as error:
            failed += 1
            print(f"REFUSED {where}  {config}  {error.response['Error']['Message'][:160]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
