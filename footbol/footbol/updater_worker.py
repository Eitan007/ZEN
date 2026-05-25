"""Periodic incremental refresh of cached fixtures."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

from footbol.browser import fetch_html_headless
from footbol.constants import DEFAULT_DATA_DIR, UPDATER_INTERVAL_SECONDS
from footbol.csv_store import upsert_analysis_row
from footbol.html_parse import parse_fixture_result
from footbol.incremental import (
    apply_finished_match_to_histories,
    refresh_team_history_incremental,
)
from footbol.metrics import analyze_fixture
from footbol.models import FixtureStatus, GlobalState
from footbol.state_store import (
    load_all_fixture_caches,
    load_global_state,
    save_fixture_cache,
    save_global_state,
)


def _now_epoch() -> int:
    return int(time.time())


def _log_catchup(state: GlobalState) -> None:
    if state.last_update_epoch == 0:
        print("[updater] first run — no previous update time", file=sys.stderr)
        return
    dt = datetime.fromtimestamp(state.last_update_epoch, tz=timezone.utc)
    print(
        f"[updater] catching up since last update: "
        f"{dt.strftime('%Y-%m-%d %H:%M:%S UTC')}",
        file=sys.stderr,
    )


def _update_one_fixture(fixture) -> None:
    fixture_html = fetch_html_headless(fixture.fixture_url, 10000)
    if fixture.status == FixtureStatus.SCHEDULED:
        result = parse_fixture_result(fixture_html)
        if result:
            apply_finished_match_to_histories(fixture, result)
            print(
                f"[updater] match finished: {fixture.home_name} vs "
                f"{fixture.away_name} ({result.score})",
                file=sys.stderr,
            )
        else:
            refresh_team_history_incremental(
                fixture.home_team_url, fixture.home_history, 30
            )
            refresh_team_history_incremental(
                fixture.away_team_url, fixture.away_history, 30
            )
    fixture.last_checked_epoch = _now_epoch()


def run_update_pass(data_dir: str = DEFAULT_DATA_DIR, csv_path: str = "") -> None:
    state = load_global_state(data_dir)
    if not csv_path:
        csv_path = state.csv_path or "Match Analysis.csv"
    _log_catchup(state)

    fixtures = load_all_fixture_caches(data_dir)
    print(f"[updater] refreshing {len(fixtures)} cached fixtures", file=sys.stderr)

    for fixture in fixtures:
        try:
            _update_one_fixture(fixture)
            row = analyze_fixture(fixture)
            upsert_analysis_row(csv_path, row)
            save_fixture_cache(data_dir, fixture)
            print(
                f"[updater] updated {fixture.home_name} vs {fixture.away_name}",
                file=sys.stderr,
            )
        except Exception as exc:
            print(
                f"[updater] skip {fixture.fixture_url}: {exc}",
                file=sys.stderr,
            )

    state.last_update_epoch = _now_epoch()
    state.csv_path = csv_path
    save_global_state(data_dir, state)
    print("[updater] pass complete", file=sys.stderr)


def run_updater_daemon(
    data_dir: str = DEFAULT_DATA_DIR, csv_path: str = ""
) -> None:
    hours = UPDATER_INTERVAL_SECONDS // 3600
    print(f"[updater] daemon started (every {hours} hours)", file=sys.stderr)
    while True:
        run_update_pass(data_dir, csv_path)
        print(f"[updater] sleeping {hours} hours...", file=sys.stderr)
        time.sleep(UPDATER_INTERVAL_SECONDS)
