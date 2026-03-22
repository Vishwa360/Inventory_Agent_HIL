FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install uv

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY data ./data

RUN uv sync --frozen

ENV PATH="/app/.venv/bin:${PATH}"

EXPOSE 8080

CMD ["uv", "run", "uvicorn", "inventory_email_agent.api:app", "--host", "0.0.0.0", "--port", "8080"]
