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

# Only production builds may migrate the production database. A preview build
# migrates only when Neon's preview branching has given it its own database
# branch. We can tell because its PGHOST differs from the production host,
# which EDURANDOM_PRODUCTION_DB_HOST records (set it for Production and Preview).
# If that's unset, or the hosts match, previews never migrate.
if [ "$VERCEL_ENV" != "production" ]; then
    if [ -z "$EDURANDOM_PRODUCTION_DB_HOST" ] || [ -z "$PGHOST" ] || [ "$PGHOST" = "$EDURANDOM_PRODUCTION_DB_HOST" ]; then
        echo "Skipping migrations: this $VERCEL_ENV build may be using the production database."
        exit 0
    fi
    echo "Preview build on its own Neon branch ($PGHOST): running migrations there."
fi

python manage.py migrate --noinput
python manage.py createcachetable
