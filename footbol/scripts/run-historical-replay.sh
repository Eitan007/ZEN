#!/usr/bin/env bash
# Fetch one completed season and build the result-only historical report.
# The API key is read by the Footbol CLI from footbol/.env or the environment.
set -Eeuo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
project_dir="$(cd -- "$script_dir/.." && pwd)"
cd "$project_dir"

season="${1:-${FOOTBOL_HISTORY_SEASON:-2025}}"
source_file="${2:-private-data/api-football-${season}-completed-fixtures.json}"
manifest_file="${3:-${FOOTBOL_HISTORY_MANIFEST:-}}"

# Reuse the checked-in imported season file when it is available. This keeps a
# paused job offline and avoids an unnecessary API request.
if [[ "$#" -lt 2 && ! -s "$source_file" && -s "private-data/${season}-26-completed-fixtures.json" ]]; then
  source_file="private-data/${season}-26-completed-fixtures.json"
fi

if [[ ! "$season" =~ ^[0-9]{4}$ ]]; then
  echo "Usage: scripts/run-historical-replay.sh [season-start-year] [private-results.json] [sources.json]" >&2
  echo "Example: scripts/run-historical-replay.sh 2025" >&2
  exit 2
fi

source_is_available=false
if [[ -s "$source_file" ]]; then
  source_is_available=true
fi

if [[ "$source_is_available" != true && -z "$manifest_file" && -z "${FOOTBOL_FOOTBALL_API_KEY:-}" && -z "${FOOTBOL_API_FOOTBALL_KEY:-}" ]]; then
  env_file="$project_dir/.env"
  if [[ ! -f "$env_file" ]] || ! grep -Eq '^[[:space:]]*(FOOTBOL_FOOTBALL_API_KEY|FOOTBOL_API_FOOTBALL_KEY)=[^[:space:]]' "$env_file"; then
    echo "Missing API-Football key. Add FOOTBOL_FOOTBALL_API_KEY to footbol/.env." >&2
    exit 1
  fi
fi

if [[ "$source_is_available" == true ]]; then
  echo "Using existing completed-fixtures file: $source_file"
elif [[ -n "$manifest_file" ]]; then
  echo "Importing completed fixtures from source manifest: $manifest_file"
  footbol download-results "$manifest_file"
  footbol import-results "$manifest_file" "$source_file"
else
  mkdir -p -- "$(dirname -- "$source_file")"
  echo "Fetching completed fixtures for season $season..."
  footbol fetch-api-football-results "$source_file" "$season"
fi
echo "Generating the historical replay..."
footbol backtest "$source_file"
echo "Historical replay is now available at web/public/data/backtest.json."
