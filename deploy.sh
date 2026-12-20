#!/usr/bin/env bash
# Publish CinemaScope to Cloudflare Pages (cinemascope.bhargav.fyi).
# Ships only browser-facing static assets; no server.py, scripts/, tests/, or exports.
#   bash deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
PROJECT="${CINEMASCOPE_PAGES_PROJECT:-bhargavcinemascope}"
dist="$(mktemp -d)"
trap 'rm -rf "$dist"' EXIT

cp index.html table.html style.css script.js favicon.ico "$dist/"
cp -R css js data assets "$dist/"

cat > "$dist/_headers" <<'H'
/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: DENY
/data/*
  Cache-Control: public, max-age=300
/assets/posters/*
  Cache-Control: public, max-age=86400
H

npx --yes wrangler pages deploy "$dist" --project-name "$PROJECT" --branch main --commit-dirty=true \
  || { echo "retrying upload once..."; sleep 5; npx --yes wrangler pages deploy "$dist" --project-name "$PROJECT" --branch main --commit-dirty=true; }
