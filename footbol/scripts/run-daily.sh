#!/usr/bin/env bash
# Run exactly one private Footbol daily job.  This script is intended for a
# local scheduler such as cron, systemd, or a task scheduler.
set -Eeuo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
project_dir="$(cd -- "$script_dir/.." && pwd)"
cd "$project_dir"

force=()
arguments=()
for argument in "$@"; do
  if [[ "$argument" == "--force" ]]; then
    force=("--force")
  else
    arguments+=("$argument")
  fi
done

if (( ${#arguments[@]} > 4 )); then
  echo "Usage: scripts/run-daily.sh [YYYY/MM/DD] [data_dir] [csv] [site_data_dir] [--force]" >&2
  exit 1
fi

match_day="${arguments[0]:-$(date +%Y/%m/%d)}"
data_dir="${arguments[1]:-data}"
csv_path="${arguments[2]:-Match Analysis ${match_day//\//-}.csv}"
site_data_dir="${arguments[3]:-}"
lock_dir="$data_dir/.daily-static.lock"

mkdir -p -- "$data_dir"
if ! mkdir -- "$lock_dir" 2>/dev/null; then
  lock_pid=""
  if [[ -r "$lock_dir/pid" ]]; then
    lock_pid="$(<"$lock_dir/pid")"
  fi
  if [[ "$lock_pid" =~ ^[0-9]+$ ]] && kill -0 "$lock_pid" 2>/dev/null; then
    echo "A daily job is already running (PID $lock_pid). No second odds request was made." >&2
  else
    echo "Daily job lock exists at $lock_dir. Check it before removing it." >&2
  fi
  exit 1
fi

cleanup_lock() {
  rm -f -- "$lock_dir/pid"
  rmdir -- "$lock_dir"
}
trap cleanup_lock EXIT HUP INT TERM
printf '%s\n' "$$" > "$lock_dir/pid"

command=(footbol daily-static "$match_day" "$data_dir" "$csv_path")
if [[ -n "$site_data_dir" ]]; then
  command+=("$site_data_dir")
fi
command+=("${force[@]}")

"${command[@]}"
