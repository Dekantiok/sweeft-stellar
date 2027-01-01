FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc python3-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --prefix=/install -r requirements.txt

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=builder /install /usr/local
COPY . .
COPY entrypoint.sh /entrypoint.sh
# Static assets at build time (build-only key/DB; runtime env overrides).
RUN chmod +x /entrypoint.sh && mkdir -p /app/media /app/data \
    && DJANGO_SECRET_KEY=build-only-not-used DJANGO_DB_ENGINE=sqlite \
       DJANGO_DB_PATH=/tmp/build.sqlite3 DJANGO_ALLOWED_HOSTS='*' \
       DJANGO_SETTINGS_MODULE=config.settings.production \
       python manage.py collectstatic --noinput

EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--worker-class", "gthread", "--workers", "1", "--threads", "4", "--timeout", "120", "--graceful-timeout", "60", "--access-logfile", "-", "--error-logfile", "-"]
