FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/themis

COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --no-create-home themis

COPY app ./app
COPY alembic.ini .
COPY migrations ./migrations

USER themis
EXPOSE 8000
CMD ["python", "-m", "app.server"]
