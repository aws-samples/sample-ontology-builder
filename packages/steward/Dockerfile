# The knowledge steward on Bedrock AgentCore Runtime (linux/arm64). Built from the repo
# root: the steward runs the same knoria-core and knoria-api code as the API, installed
# from the workspace lock.
FROM public.ecr.aws/docker/library/python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.0 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY packages/core packages/core
COPY packages/api packages/api
COPY packages/steward packages/steward
RUN uv sync --frozen --no-dev --package knoria-steward --no-editable

ENV PATH=/app/.venv/bin:$PATH
EXPOSE 8080
CMD ["python", "-m", "knoria_steward.main"]
