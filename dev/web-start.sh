#!/bin/sh
# Start the edurandom web app for local development.
set -e
python manage.py migrate --noinput
python manage.py createcachetable
python manage.py createsuperuser --noinput 2>/dev/null || true
python manage.py load_example
exec python manage.py runserver 0.0.0.0:8000
