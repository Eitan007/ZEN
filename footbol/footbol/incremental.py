"""Slide-window history updates (ported from incremental.cpp)."""

from __future__ import annotations

from footbol.browser import fetch_html_headless
from footbol.constants import MAX_HISTORY_ROWS
from footbol.html_parse import parse_team_completed_results
from footbol.models import FixtureStatus, GameRow, ScrapedFixture


def same_game(a: GameRow, b: GameRow) -> bool:
    return a.home == b.home and a.away == b.away and a.score == b.score


def prepend_unique_rows(
    history: list[GameRow], fresh: list[GameRow], max_rows: int
) -> None:
    merged: list[GameRow] = []
    for row in fresh:
        if not any(same_game(row, existing) for existing in history):
            merged.append(row)
    merged.extend(history)
    history[:] = merged[:max_rows]


def fetch_recent_team_results(team_url: str, max_rows: int) -> list[GameRow]:
    html = fetch_html_headless(team_url, 8000)
    return parse_team_completed_results(html, max_rows)


def refresh_team_history_incremental(
    team_url: str, history: list[GameRow], max_rows: int
) -> None:
    fresh = fetch_recent_team_results(team_url, max_rows)
    prepend_unique_rows(history, fresh, max_rows)


def trim_h2h_to_last_two(h2h_rows: list[GameRow]) -> None:
    if len(h2h_rows) > 2:
        del h2h_rows[:-2]


def apply_finished_match_to_histories(
    fixture: ScrapedFixture, result: GameRow
) -> None:
    home_view = GameRow(
        home=result.home,
        away=result.away,
        score=result.score,
        goal_diff=result.goal_diff if result.goal_diff is not None else 0,
    )
    away_diff = -result.goal_diff if result.goal_diff is not None else None
    away_view = GameRow(
        home=result.home,
        away=result.away,
        score=result.score,
        goal_diff=away_diff,
    )

    prepend_unique_rows(fixture.home_history, [home_view], MAX_HISTORY_ROWS)
    prepend_unique_rows(fixture.away_history, [away_view], MAX_HISTORY_ROWS)
    prepend_unique_rows(fixture.h2h_rows, [result], 2)
    trim_h2h_to_last_two(fixture.h2h_rows)

    fixture.final_score = result.score
    fixture.status = FixtureStatus.FINISHED
