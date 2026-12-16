ARG BASE_REGISTRY=
FROM ${BASE_REGISTRY}node:20-alpine AS frontend-build
WORKDIR /build
COPY package.json package-lock.json tailwind.config.js ./
RUN npm ci
COPY frontend ./frontend
RUN npm run build:css

FROM ${BASE_REGISTRY}python:3.11-slim AS python-deps
ENV VIRTUAL_ENV=/opt/venv
RUN python -m venv "$VIRTUAL_ENV"
COPY requirements.txt /tmp/requirements.txt
RUN "$VIRTUAL_ENV/bin/pip" install --no-cache-dir -r /tmp/requirements.txt

FROM ${BASE_REGISTRY}python:3.11-slim AS runtime
ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --system --create-home --uid 10001 appuser
WORKDIR /app
COPY --from=python-deps /opt/venv /opt/venv
COPY --chown=appuser:appuser . /app
COPY --from=frontend-build --chown=appuser:appuser /build/frontend/styles.css /app/frontend/styles.css
USER appuser
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
