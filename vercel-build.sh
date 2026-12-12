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

# Fail the deploy now if the R2 bucket settings are wrong, rather than when
# the first student opens an activity.
python manage.py check_storage

# Only production builds may migrate the production database. A preview build
# migrates only when Neon's preview branching has given it its own database
# branch. Each Neon branch has its own endpoint (the "ep-..." part of the
# host), so we compare this build's endpoint with the production one, which
# EDURANDOM_PRODUCTION_DB_HOST records (set it for Production and Preview).
# It can be the full host from Neon's Connect dialog, pooled or not, or just
# the endpoint id. If it's unset, or the endpoints match, previews never migrate.

# "ep-cool-dawn-123456-pooler.ap-southeast-2.aws.neon.tech" -> "ep-cool-dawn-123456"
endpoint_id() {
    printf '%s' "$1" | sed -e 's#^[a-z]*://##' -e 's#^.*@##' -e 's#[.:/].*$##' -e 's#-pooler$##'
}

if [ "$VERCEL_ENV" != "production" ]; then
    this_ep=$(endpoint_id "${PGHOST:-$DATABASE_URL}")
    prod_ep=$(endpoint_id "$EDURANDOM_PRODUCTION_DB_HOST")
    if [ -z "$prod_ep" ] || [ -z "$this_ep" ] || [ "$this_ep" = "$prod_ep" ]; then
        echo "Skipping migrations: this $VERCEL_ENV build may be using the production database."
        exit 0
    fi
    echo "Preview build on its own Neon branch ($this_ep): running migrations there."
fi

python manage.py migrate --noinput
python manage.py createcachetable

# Prepare the sandbox that runs educators' scripts (R and Python installed in a
# Vercel Sandbox snapshot). Only rebuilds when tool/sandbox.py's recipe changes,
# and never fails the deploy. Uses this build's Vercel OIDC token.
python manage.py prepare_sandbox
