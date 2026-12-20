#!/usr/bin/env bash
# Scheduled refresh for CinemaScope, run by launchd on the Mac mini (see ops/install-macmini.sh).
# Pull -> optional metadata refresh (when keys exist) -> README stats -> commit -> push -> deploy.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if [[ -n "${CINEMASCOPE_PYTHON:-}" ]]; then
  PY="$CINEMASCOPE_PYTHON"
elif [[ -x ".venv/bin/python3" ]]; then
  PY=".venv/bin/python3"
else
  PY="python3"
fi

# Optional owner-managed API keys (mode 600, outside repo): TMDB_API_KEY, OMDB_API_KEY
ENV_FILE="${CINEMASCOPE_ENV_FILE:-$HOME/.config/cinemascope/env}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') =="
git pull --ff-only origin main

if [[ -n "${TMDB_API_KEY:-}" || -n "${OMDB_API_KEY:-}" ]]; then
  "$PY" scripts/data_harvester.py --skip-letterboxd || echo "metadata harvest skipped after error"
  "$PY" scripts/fetch_assets.py || echo "poster refresh skipped after error"
else
  echo "No TMDB/OMDB keys in $ENV_FILE; skipping metadata harvest."
fi

"$PY" scripts/update_readme.py
git add data/ assets/ README.md
if git commit -q -m "Data refresh $(date '+%Y-%m-%d %H:%M') (Mac mini)"; then
  git push -q origin main
  git push -q public main || echo "public push skipped"
fi
bash deploy.sh
