"""Worker 1: scrape Soccerway and push fixtures to the queue."""

from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from queue import Queue

from footbol.browser import fetch_html_direct, fetch_html_headless
from footbol.constants import MAX_HISTORY_ROWS
from footbol.html_parse import (
    FixtureLink,
    absolute_soccerway_url,
    discover_fixture_links_with_competitions,
    extract_fixture_teams,
    parse_h2h_page,
    parse_team_completed_results,
    team_name_from_results,
    to_day_match,
)
from footbol.league_scope import canonical_competition
from footbol.models import ScrapedFixture
from footbol.state_store import save_fixture_cache
from footbol.team_store import StoredTeamForm, TeamStore


def _normalise_source_text(value: str) -> str:
    return "".join(character.casefold() for character in value if character.isalnum())


def _can_reuse_saved_forms(
    fixture_html: str,
    team_store: TeamStore,
    home_url: str,
    away_url: str,
    fixture_competition: str = "",
) -> tuple[StoredTeamForm, StoredTeamForm] | None:
    """Return saved forms only when this source page proves their competition.

    This protects the form store from being used for a cup fixture involving
    two teams that also play in a supported league.  If the source page is
    unclear, the caller does a complete refresh instead.
    """

    home_saved = team_store.load_current_form(home_url)
    away_saved = team_store.load_current_form(away_url)
    if home_saved is None or away_saved is None:
        return None
    if home_saved.competition_name != away_saved.competition_name:
        return None
    if fixture_competition:
        saved_competition = canonical_competition(fixture_competition) or fixture_competition.strip()
        if saved_competition != home_saved.competition_name:
            return None
    else:
        competition_text = _normalise_source_text(home_saved.competition_name)
        if not competition_text or competition_text not in _normalise_source_text(fixture_html):
            return None
    return home_saved, away_saved


def _scrape_fixture(
    fixture_path: str,
    match_day: str,
    day_match: str,
    *,
    competition: str,
    team_store: TeamStore,
    refresh_team_histories: bool,
) -> tuple[ScrapedFixture, bool]:
    fixture_url = absolute_soccerway_url(fixture_path)
    fixture_html = fetch_html_headless(fixture_url, 10000)
    (home_path, displayed_home_name), (away_path, displayed_away_name) = (
        extract_fixture_teams(fixture_html)
    )
    home_url = absolute_soccerway_url(home_path)
    away_url = absolute_soccerway_url(away_path)
    # Keep the configured spelling when it is known.  For every other
    # competition, keep Soccerway's heading so the fixture is still stored.
    canonical_comp = canonical_competition(competition) or competition.strip()
    if not canonical_comp:
        raise RuntimeError("Fixture has no competition heading")

    # Current fixture pages include recent completed H2H rows in the page.
    h2h_rows = parse_h2h_page(fixture_html, day_match)

    if not refresh_team_histories:
        saved_forms = _can_reuse_saved_forms(
            fixture_html, team_store, home_url, away_url, canonical_comp
        )
        if saved_forms is not None:
            home_saved, away_saved = saved_forms
            return (
                ScrapedFixture(
                    fixture_url=fixture_url,
                    match_day=match_day,
                    home_team_url=home_url,
                    away_team_url=away_url,
                    home_name=home_saved.team_name,
                    away_name=away_saved.team_name,
                    comp=home_saved.competition_name,
                    h2h_rows=h2h_rows,
                    home_team_form=home_saved.form,
                    away_team_form=away_saved.form,
                    last_checked_epoch=int(time.time()),
                ),
                False,
            )

    home_history = parse_team_completed_results(
        fetch_html_direct(home_url), MAX_HISTORY_ROWS, canonical_comp
    )
    away_history = parse_team_completed_results(
        fetch_html_direct(away_url), MAX_HISTORY_ROWS, canonical_comp
    )
    if not home_history or not away_history:
        raise RuntimeError("No completed team results were available from the source.")
    home_name = team_name_from_results(home_path, home_history) or displayed_home_name
    away_name = team_name_from_results(away_path, away_history) or displayed_away_name
    return (
        ScrapedFixture(
            fixture_url=fixture_url,
            match_day=match_day,
            home_team_url=home_url,
            away_team_url=away_url,
            home_name=home_name,
            away_name=away_name,
            comp=canonical_comp,
            home_history=home_history,
            away_history=away_history,
            h2h_rows=h2h_rows,
            last_checked_epoch=int(time.time()),
        ),
        True,
    )


def _collect_fixture_paths(match_day: str) -> list[FixtureLink]:
    day_url = f"https://ng.soccerway.com/matches/{match_day}"
    day_html = fetch_html_headless(day_url, 10000)
    return discover_fixture_links_with_competitions(day_html)


def _scraper_worker_count() -> int:
    try:
        return max(1, min(int(os.getenv("FOOTBOL_SCRAPER_WORKERS", "8")), 32))
    except ValueError:
        return 8


def run_scraper_worker(
    queue: Queue,
    match_day: str,
    data_dir: str,
    *,
    done_sentinel: object,
    refresh_team_histories: bool = True,
    result: dict[str, int | bool] | None = None,
) -> None:
    summary: dict[str, int | bool] = {
        "found": 0,
        "attempted": 0,
        "queued": 0,
        "skipped_outside_scope": 0,
        "failed": 0,
        "fatal": False,
    }
    try:
        day_match = to_day_match(match_day)
        team_store = TeamStore(f"{data_dir}/team_data.sqlite3")
        links = _collect_fixture_paths(match_day)
        summary["found"] = len(links)
        summary["attempted"] = len(links)
        workers = min(_scraper_worker_count(), max(1, len(links)))
        print(f"[scraper] found {len(links)} fixtures; using {workers} workers", file=sys.stderr)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="soccerway") as pool:
            jobs = {
                pool.submit(
                    _scrape_fixture,
                    link.path,
                    match_day,
                    day_match,
                    competition=link.competition,
                    team_store=team_store,
                    refresh_team_histories=refresh_team_histories,
                ): link
                for link in links
            }
            scraped: list[tuple[ScrapedFixture, bool, str]] = []
            for job in as_completed(jobs):
                link = jobs[job]
                try:
                    fixture, refreshed_forms = job.result()
                    scraped.append((fixture, refreshed_forms, link.path))
                except Exception as exc:
                    summary["failed"] = int(summary["failed"]) + 1
                    print(f"[scraper] skip {link.path}: {exc}", file=sys.stderr)
            # Downloads run in parallel, then all SQLite writes use one
            # transaction. This is faster and avoids per-fixture write locks.
            saved = team_store.sync_fixtures(
                [(fixture, refreshed_forms) for fixture, refreshed_forms, _ in scraped]
            )
            for fixture, (_, refreshed_forms, path) in zip(saved, scraped):
                save_fixture_cache(data_dir, fixture)
                queue.put(fixture)
                summary["queued"] = int(summary["queued"]) + 1
                source = "refreshed forms" if refreshed_forms else "saved forms"
                print(f"[scraper] queued {path} ({source})", file=sys.stderr)
    except Exception as exc:
        summary["fatal"] = True
        print(f"[scraper] fatal: {exc}", file=sys.stderr)
    finally:
        if result is not None:
            result.update(summary)
        queue.put(done_sentinel)
