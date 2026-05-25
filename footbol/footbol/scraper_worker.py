"""Worker 1: scrape Soccerway and push fixtures to the queue."""

from __future__ import annotations

import sys
import time
from queue import Queue

from footbol.browser import fetch_html_headless
from footbol.html_parse import (
    absolute_soccerway_url,
    discover_competition_links,
    discover_fixture_links,
    extract_team_paths_from_fixture,
    parse_h2h_page,
    parse_team_matches_page,
    to_day_match,
)
from footbol.models import ScrapedFixture
from footbol.state_store import save_fixture_cache


def _scrape_fixture(
    fixture_path: str, match_day: str, day_match: str
) -> ScrapedFixture:
    fixture_url = absolute_soccerway_url(fixture_path)
    fixture_html = fetch_html_headless(fixture_url, 10000)
    home_path, away_path = extract_team_paths_from_fixture(fixture_html)
    home_url = absolute_soccerway_url(home_path) + "/matches/"
    away_url = absolute_soccerway_url(away_path) + "/matches/"

    home_history = parse_team_matches_page(
        fetch_html_headless(home_url, 8000), day_match
    )
    away_history = parse_team_matches_page(
        fetch_html_headless(away_url, 8000), day_match
    )
    h2h_url = fixture_url + "head2head/"
    h2h_rows = parse_h2h_page(fetch_html_headless(h2h_url, 8000), day_match)

    return ScrapedFixture(
        fixture_url=fixture_url,
        match_day=match_day,
        home_team_url=home_url,
        away_team_url=away_url,
        home_name=home_history.home_name,
        away_name=home_history.away_name,
        comp=home_history.comp or away_history.comp,
        home_history=home_history.rows,
        away_history=away_history.rows,
        h2h_rows=h2h_rows,
        last_checked_epoch=int(time.time()),
    )


def _collect_fixture_paths(match_day: str) -> list[str]:
    day_url = f"https://ng.soccerway.com/matches/{match_day}"
    day_html = fetch_html_headless(day_url, 10000)
    unique: set[str] = set(discover_fixture_links(day_html, match_day))
    for competition in discover_competition_links(day_html):
        comp_html = fetch_html_headless(absolute_soccerway_url(competition), 12000)
        unique.update(discover_fixture_links(comp_html, match_day))
    return sorted(unique)


def run_scraper_worker(
    queue: Queue, match_day: str, data_dir: str, *, done_sentinel: object
) -> None:
    try:
        day_match = to_day_match(match_day)
        paths = _collect_fixture_paths(match_day)
        print(f"[scraper] found {len(paths)} fixtures", file=sys.stderr)
        for path in paths:
            try:
                fixture = _scrape_fixture(path, match_day, day_match)
                save_fixture_cache(data_dir, fixture)
                queue.put(fixture)
                print(f"[scraper] queued {path}", file=sys.stderr)
            except Exception as exc:
                print(f"[scraper] skip {path}: {exc}", file=sys.stderr)
    except Exception as exc:
        print(f"[scraper] fatal: {exc}", file=sys.stderr)
    finally:
        queue.put(done_sentinel)
