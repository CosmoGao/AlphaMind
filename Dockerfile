FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN python -m pip install --no-cache-dir uv==0.12.7
COPY pyproject.toml uv.lock LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache
COPY src src
COPY alembic.ini ./
COPY alembic alembic
RUN uv sync --frozen --no-dev --no-editable --no-cache
ENV PATH="/app/.venv/bin:${PATH}"
ARG ALPHAMIND_BUILD_COMMIT
ENV ALPHAMIND_BUILD_COMMIT=${ALPHAMIND_BUILD_COMMIT}
USER 10001:10001
CMD ["sh", "-ec", "alembic upgrade head && exec uvicorn alphamind.api.app:app --host 0.0.0.0 --port 8000 --no-access-log"]
