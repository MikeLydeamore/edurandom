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

# Preview builds (one per pull request) share the production database, so
# only production deploys may change its tables. A preview of a PR that adds
# a migration will error on pages that need the new tables until it's merged.
if [ "$VERCEL_ENV" != "production" ]; then
    echo "Skipping migrations: this is a $VERCEL_ENV build, and only production builds migrate the shared database."
    exit 0
fi

python manage.py migrate --noinput
python manage.py createcachetable
