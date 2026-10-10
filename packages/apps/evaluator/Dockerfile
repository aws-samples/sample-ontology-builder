# The evaluation registration agent on Bedrock AgentCore Runtime (linux/arm64). Built from the repo
# root: the evaluator runs the same knoria-core, knoria-application, knoria-adapters and
# knoria-api code as the API (with the MCP contract knoria-api's chat routes use),
# installed from the workspace lock.
# Both images by digest: a build takes what was reviewed, not what the tag says today.
FROM public.ecr.aws/docker/library/python:3.14-slim@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d
COPY --from=ghcr.io/astral-sh/uv:0.12.0@sha256:606e70c71c852d03f611b1e56a195d08648507018a7057fab82c4974c4eae105 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY packages/core packages/core
COPY packages/application packages/application
COPY packages/adapters packages/adapters
COPY packages/mcp_contract packages/mcp_contract
COPY packages/apps/api packages/apps/api
COPY packages/apps/evaluator packages/apps/evaluator
RUN uv sync --frozen --no-dev --package knoria-evaluator --no-editable

ENV PATH=/app/.venv/bin:$PATH
EXPOSE 8080
CMD ["python", "-m", "knoria_evaluator.main"]
