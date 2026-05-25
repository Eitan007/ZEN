"""Form / goal / H2H calculations (ported from metrics.cpp)."""

from __future__ import annotations

import re

from footbol.html_parse import parse_score_pair
from footbol.models import AnalysisRow, GameRow, ScrapedFixture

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
        if row.goal_diff is None:
            continue
        diff = row.goal_diff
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
        if parsed and parsed[0] + parsed[1] >= 2:
            total += 1
    return total


def analyze_fixture(fixture: ScrapedFixture) -> AnalysisRow:
    home_home = _filter_home(fixture.home_history, fixture.home_name, 5)
    home_gen = fixture.home_history[:5]
    away_away = _filter_away(fixture.away_history, fixture.away_name, 5)

    home_form = _sum_form(home_home)
    away_form = _sum_form(away_away)
    home_gen_form = _general_form(home_gen, fixture.home_name)

    home_gf = sum(
        1 for row in home_home if (p := _parse_score(row.score)) and p[0] > 0
    )
    home_ga = sum(
        1
        for row in home_home[:2]
        if (p := _parse_score(row.score)) and p[1] > 0
    )
    away_ga = sum(
        1 for row in away_away if (p := _parse_score(row.score)) and p[0] > 0
    )
    away_gf = sum(
        1
        for row in away_away[:2]
        if (p := _parse_score(row.score)) and p[1] > 0
    )

    h2h_form, h2h_home_name = _h2h_form_value(fixture.h2h_rows, fixture.home_name)
    h2h_goals = _h2h_goal_count(fixture.h2h_rows)

    goal_percent = (
        (home_gf + away_ga + home_ga + away_gf + h2h_goals) / 16.0
    ) * 100.0
    win_percent = (
        ((2.0 * home_form) + (2.0 * away_form) + home_gen_form) / 25.0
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
        away_form=away_form,
        home_gen_form=home_gen_form,
        h2h_home_name=h2h_home_name,
        h2h_form=h2h_form,
        home_gf=home_gf,
        away_ga=away_ga,
        home_ga=home_ga,
        away_gf=away_gf,
        h2h_goals=h2h_goals,
    )
