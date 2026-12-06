#!/bin/sh
# Start command on Render. Migrating first keeps the code and database in step after every deploy.
set -e

python manage.py migrate --noinput
# One worker, because a password check takes about 100 MB and the free plan has 512 MB.
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-10000}" --workers 1 --threads 4
