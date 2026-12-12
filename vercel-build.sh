#!/bin/sh
# Vercel runs this on every deploy, after installing requirements.txt and
# before the new version goes live (see vercel.json). Vercel collects static
# files by itself.
set -e

# Neon's Vercel integration sets DATABASE_URL (pooled) and
# DATABASE_URL_UNPOOLED (direct). Migrations should use the direct one.
if [ -n "$DATABASE_URL_UNPOOLED" ]; then
    export DATABASE_URL="$DATABASE_URL_UNPOOLED"
fi

if [ -z "$DATABASE_URL" ]; then
    echo "DATABASE_URL is not set: connect a Neon database to this Vercel project first." >&2
    exit 1
fi

python manage.py migrate --noinput
python manage.py createcachetable
