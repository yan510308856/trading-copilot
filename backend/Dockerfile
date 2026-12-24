FROM python:3.12-slim
WORKDIR /workspace/backend
COPY pyproject.toml .
COPY app app
COPY alembic_or_migrations alembic_or_migrations
RUN pip install --no-cache-dir ".[rag]"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
