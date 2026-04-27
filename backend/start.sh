#!/usr/bin/env bash
# Render startup script.
# Runs migrations, seeds data, then starts Celery worker + beat in the
# background before handing off to gunicorn in the foreground.
# All three processes share the same dyno on Render's free tier.
set -e

echo "==> Running migrations..."
python manage.py migrate --noinput

echo "==> Seeding data..."
python manage.py seed

echo "==> Collecting static files..."
python manage.py collectstatic --noinput

echo "==> Starting Celery worker (background)..."
celery -A payout_engine worker --loglevel=info --concurrency=2 &

echo "==> Starting Celery beat (background)..."
celery -A payout_engine beat --loglevel=info &

echo "==> Starting gunicorn..."
exec gunicorn payout_engine.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers 2 \
    --timeout 120 \
    --access-logfile -
