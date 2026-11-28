FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY components/core/pyproject.toml /app/pyproject.toml
COPY components/core/app /app/app
COPY components/shared /app/components/shared
COPY contracts/schemas/ground-truth-event.schema.json /app/app/ground-truth-event.schema.json
COPY components/ui/design-system.css /app/app/static/design-system.css
COPY components/ui/htmx.min.js /app/app/static/htmx.min.js
COPY components/ui/htmx.LICENSE /app/app/static/htmx.LICENSE
COPY components/core/alembic.ini /app/alembic.ini
COPY components/core/migrations /app/migrations

RUN pip install --no-cache-dir --upgrade pip==24.3.1 && \
    pip install --no-cache-dir -e .

EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
