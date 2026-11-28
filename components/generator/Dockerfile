FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/components/generator

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgeos-c1v5 libexpat1 curl && rm -rf /var/lib/apt/lists/*

COPY components/generator/pyproject.toml /app/components/generator/pyproject.toml
COPY components/generator/routing /app/components/generator/routing
COPY components/generator/simulation /app/components/generator/simulation
COPY components/shared /app/components/shared
COPY contracts /app/contracts
COPY docs/exports /app/docs/exports

RUN pip install --no-cache-dir -e /app/components/generator

COPY components/generator/app /app/components/generator/app
COPY components/ui/design-system.css /app/components/generator/app/static/design-system.css
COPY components/ui/htmx.min.js /app/components/generator/app/static/htmx.min.js
COPY components/ui/htmx.LICENSE /app/components/generator/app/static/htmx.LICENSE

RUN mkdir -p /data/route-cache /data/staging

EXPOSE 8081

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "/app/components/generator", "--host", "0.0.0.0", "--port", "8081"]
