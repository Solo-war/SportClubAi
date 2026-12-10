FROM python:3.12-slim
WORKDIR /app
COPY backend/pyproject.toml /tmp/project/pyproject.toml
RUN pip install --no-cache-dir /tmp/project
COPY backend /app/backend
