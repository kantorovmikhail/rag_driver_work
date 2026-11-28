FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/components/analyzer

WORKDIR /app

COPY components/analyzer/pyproject.toml /app/components/analyzer/pyproject.toml
COPY components/analyzer/engine /app/components/analyzer/engine
COPY components/analyzer/app /app/components/analyzer/app
COPY components/ui/design-system.css /app/components/analyzer/app/static/design-system.css
COPY components/ui/htmx.min.js /app/components/analyzer/app/static/htmx.min.js
COPY components/ui/htmx.LICENSE /app/components/analyzer/app/static/htmx.LICENSE

RUN apt-get update \
    && apt-get install --no-install-recommends -y libexpat1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir -e "/app/components/analyzer[geography]"

RUN mkdir -p /data/analyzer-cache

EXPOSE 8082

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "/app/components/analyzer", "--host", "0.0.0.0", "--port", "8082"]
