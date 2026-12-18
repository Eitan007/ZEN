"""Form / goal / H2H calculations (ported from metrics.cpp)."""

from __future__ import annotations

from datetime import datetime
import re
import time

from footbol.html_parse import parse_score_pair
from footbol.models import AnalysisRow, FixtureH2H, GameRow, ScrapedFixture, TeamForm

_SCORE_RE = re.compile(r"(\d+)\s*[-:]\s*(\d+)")


def _form_points(diff: int) -> float:
    if diff > 0:
        return 1.0
    if diff < 0:
        return 0.0
    return 0.5


def _sum_form(rows: list[GameRow]) -> float:
    total = 0.0
    for row in rows:
        if row.goal_diff is None:
            continue
        total += _form_points(row.goal_diff)
    return total


def _general_form(rows: list[GameRow], home_name: str) -> float:
    total = 0.0
    for row in rows:
        score = _parse_score(row.score)
        if score is None:
            continue
        diff = score[0] - score[1]
        if row.home == home_name:
            total += _form_points(diff)
        elif row.away == home_name:
            if diff > 0:
                total += 0.0
            elif diff < 0:
                total += 1.0
            else:
                total += 0.5
    return total


def _team_form_points(rows: list[GameRow], team_name: str) -> float:
    """Give win/draw/loss points from this team's point of view."""

    total = 0.0
    for row in rows:
        score = _parse_score(row.score)
        if score is None:
            continue
        if row.home == team_name:
            difference = score[0] - score[1]
        elif row.away == team_name:
            difference = score[1] - score[0]
        else:
            continue
        total += _form_points(difference)
    return total


def _away_loss_form_points(rows: list[GameRow], team_name: str) -> float:
    """Give away loss/draw/win scores for a home-win prediction.

    An away loss gives 1 point, a draw gives 0.5 points, and an away win
    gives 0 points. It measures how much the away team supports the current
    home team's win prediction.
    """

    total = 0.0
    for row in rows:
        score = _parse_score(row.score)
        if score is None or row.away != team_name:
            continue
        if score[1] < score[0]:
            total += 1.0
        elif score[1] == score[0]:
            total += 0.5
    return total


def _parse_score(score: str) -> tuple[int, int] | None:
    return parse_score_pair(score)


def _filter_home(rows: list[GameRow], team: str, n: int) -> list[GameRow]:
    out: list[GameRow] = []
    for row in rows:
        if row.home == team:
            out.append(row)
        if len(out) >= n:
            break
    return out


def _filter_away(rows: list[GameRow], team: str, n: int) -> list[GameRow]:
    out: list[GameRow] = []
    for row in rows:
        if row.away == team:
            out.append(row)
        if len(out) >= n:
            break
    return out


def _h2h_form_value(rows: list[GameRow], home_name: str) -> tuple[float, str]:
    if not rows:
        return 0.0, "NaN"

    diffs: list[float] = []
    same_home = len(rows) > 1 and rows[0].home == rows[-1].home

    if same_home:
        for row in rows:
            diffs.append(float(row.goal_diff) if row.goal_diff is not None else -1)
    else:
        if rows[0].goal_diff is not None:
            diffs.append(float(rows[0].goal_diff))
        if len(rows) > 1 and rows[1].goal_diff is not None:
            diffs.append(float(-rows[1].goal_diff))

    result = 0.0
    for value in diffs:
        if value > 0:
            result += 1.0
        elif value < 0:
            result += 0.0
        elif value == 0:
            result += 0.5

    h2h_home = rows[0].home
    if h2h_home not in home_name and home_name not in h2h_home:
        result = 2.0 - result
    return result, h2h_home


def _h2h_goal_count(rows: list[GameRow]) -> int:
    total = 0
    for row in rows:
        parsed = _parse_score(row.score)
        # This is the H2H goals signal, not the public goals market. A 1-0 or
        # 2-0 meeting counts because it has at least one total goal.
        if parsed and parsed[0] + parsed[1] >= 1:
            total += 1
    return total


def _latest_match_date(rows: list[GameRow]) -> str | None:
    """Return the newest source date, when the source supplied one."""

    known: list[tuple[datetime, str]] = []
    fallback: list[str] = []
    for row in rows:
        if not row.date:
            continue
        fallback.append(row.date)
        for format_string in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                known.append((datetime.strptime(row.date, format_string), row.date))
                break
            except ValueError:
                continue
    if known:
        return max(known, key=lambda item: item[0])[1]
    return fallback[0] if fallback else None


def summarize_team_form(
    rows: list[GameRow],
    team_name: str,
    team_id: str,
    competition_id: str,
    *,
    refreshed_at_epoch: int | None = None,
) -> TeamForm:
    """Make the replaceable current form record for one team."""

    home_rows = _filter_home(rows, team_name, 5)
    away_rows = _filter_away(rows, team_name, 5)
    home_scored = sum(
        1 for row in home_rows if (score := _parse_score(row.score)) and score[0] > 0
    )
    home_conceded = sum(
        1
        for row in home_rows[:2]
        if (score := _parse_score(row.score)) and score[1] > 0
    )
    away_scored = sum(
        1
        for row in away_rows[:2]
        if (score := _parse_score(row.score)) and score[1] > 0
    )
    away_conceded = sum(
        1
        for row in away_rows
        if (score := _parse_score(row.score)) and score[0] > 0
    )
    return TeamForm(
        team_id=team_id,
        competition_id=competition_id,
        last_match_date=_latest_match_date(rows),
        home_form_points=_team_form_points(home_rows, team_name),
        away_loss_form_points=_away_loss_form_points(away_rows, team_name),
        general_form_points=_general_form(rows[:5], team_name),
        home_scored_hits_5=home_scored,
        home_conceded_hits_2=home_conceded,
        away_scored_hits_2=away_scored,
        away_conceded_hits_5=away_conceded,
        refreshed_at_epoch=refreshed_at_epoch or int(time.time()),
    )


def summarize_fixture_h2h(
    rows: list[GameRow],
    fixture_id: str,
    home_team_id: str,
    away_team_id: str,
    home_name: str,
    *,
    refreshed_at_epoch: int | None = None,
) -> FixtureH2H:
    """Make this fixture's small, current head-to-head record.

    The result always describes the *current* home team, even when that team
    was away in an older meeting.
    """

    selected = rows[-2:]
    home_points = 0.0
    over_05_hits = 0
    for row in selected:
        score = _parse_score(row.score)
        if score is None:
            continue
        home_goals, away_goals = score
        if home_goals + away_goals >= 1:
            over_05_hits += 1
        if row.home == home_name:
            difference = home_goals - away_goals
        elif row.away == home_name:
            difference = away_goals - home_goals
        else:
            # Ignore a malformed row rather than guessing a team direction.
            continue
        home_points += _form_points(difference)

    return FixtureH2H(
        fixture_id=fixture_id,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        home_points=home_points,
        away_points=float(len(selected)) - home_points,
        over_05_hits=over_05_hits,
        sample_size=len(selected),
        refreshed_at_epoch=refreshed_at_epoch or int(time.time()),
    )


def analyze_fixture(fixture: ScrapedFixture) -> AnalysisRow:
    # A normal pipeline attaches these records from TeamStore first. The
    # fallback keeps direct function calls and older cache files usable.
    home_record = fixture.home_team_form or summarize_team_form(
        fixture.home_history,
        fixture.home_name,
        fixture.home_team_id,
        fixture.comp,
    )
    away_record = fixture.away_team_form or summarize_team_form(
        fixture.away_history,
        fixture.away_name,
        fixture.away_team_id,
        fixture.comp,
    )
    h2h_record = fixture.fixture_h2h or summarize_fixture_h2h(
        fixture.h2h_rows,
        fixture.fixture_id,
        fixture.home_team_id,
        fixture.away_team_id,
        fixture.home_name,
    )

    home_form = home_record.home_form_points
    away_loss_form = away_record.away_loss_form_points
    home_gen_form = home_record.general_form_points
    home_gf = home_record.home_scored_hits_5
    home_ga = home_record.home_conceded_hits_2
    away_ga = away_record.away_conceded_hits_5
    away_gf = away_record.away_scored_hits_2
    h2h_form = h2h_record.home_points
    h2h_goals = h2h_record.over_05_hits
    h2h_home_name = fixture.home_name if h2h_record.sample_size else "NaN"

    goal_percent = (
        (home_gf + away_ga + home_ga + away_gf + h2h_goals) / 16.0
    ) * 100.0
    win_percent = (
        ((2.0 * home_form) + (2.0 * away_loss_form) + home_gen_form) / 25.0
        + 0.125 * h2h_form
    ) / 1.25 * 100.0

    return AnalysisRow(
        home=fixture.home_name,
        away=fixture.away_name,
        comp=fixture.comp,
        goal_percent=goal_percent,
        win_percent=win_percent,
        table_diff=0.0,
        home_form=home_form,
        away_loss_form=away_loss_form,
        home_gen_form=home_gen_form,
        h2h_home_name=h2h_home_name,
        h2h_form=h2h_form,
        home_gf=home_gf,
        away_ga=away_ga,
        home_ga=home_ga,
        away_gf=away_gf,
        h2h_goals=h2h_goals,
    )
