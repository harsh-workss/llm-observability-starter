
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.14.0 mcp-grafana==2.10.0

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

# Copy the complete workspace so uv can resolve the local SDK dependency.
COPY pyproject.toml uv.lock ./
COPY sdk ./sdk
COPY demo ./demo

# Install the demo application and its workspace dependencies.
RUN uv sync --frozen --no-dev --package llm-obs-demo

EXPOSE 8000

CMD ["/app/.venv/bin/uvicorn", "demo.server:app", "--host", "0.0.0.0", "--port", "8000"]
