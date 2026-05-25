"""Parse Soccerway HTML (ported from html_parse.cpp)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from footbol.models import GameRow

_TAG_RE = re.compile(r"<[^>]*>")
_WS_RE = re.compile(r"\s+")
_SCORE_RE = re.compile(r"(\d+)\s*[-:]\s*(\d+)")
_HREF_RE = re.compile(r'href="([^"]+)"')
_ROW_RE = re.compile(r"<tr[^>]*>([\s\S]*?)</tr>", re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", re.I)
_H2_LINK_RE = re.compile(
    r'<h2[^>]*>[\s\S]*?<a[^>]+href="([^"]*national/[^"]+)"', re.I
)
_TEAM_TITLE_HREF_RE = re.compile(r'team-title[\s\S]*?href="(/teams/[^"]+)"', re.I)
_SCORE_BLOCK_RE = re.compile(
    r"score-time[^>]*>[\s\S]*?(\d+)\s*[-:]\s*(\d+)", re.I
)
_TEAM_TITLE_TEXT_RE = re.compile(r"team-title[\s\S]*?>([^<]+)<", re.I)


@dataclass
class TeamHistory:
    comp: str
    home_name: str
    away_name: str
    rows: list[GameRow]


@dataclass
class _RawRow:
    date: str
    competition: str
    home: str
    score: str
    away: str


def _strip_tags(html: str) -> str:
    return _TAG_RE.sub(" ", html)


def _collapse_ws(value: str) -> str:
    return _WS_RE.sub(" ", value).strip()


def parse_score_pair(score: str) -> tuple[int, int] | None:
    match = _SCORE_RE.search(score)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def goal_diff_from_score(score: str) -> int | None:
    parsed = parse_score_pair(score)
    if not parsed:
        return None
    return parsed[0] - parsed[1]


def to_day_match(match_day: str) -> str:
    if len(match_day) < 10:
        return match_day
    return match_day[8:10] + match_day[4:8] + match_day[2:4]


def absolute_soccerway_url(path: str) -> str:
    if path.startswith("http"):
        return path
    if path.startswith("/"):
        return "https://ng.soccerway.com" + path
    return "https://ng.soccerway.com/" + path


def _extract_hrefs(html: str, must_contain: str) -> list[str]:
    links = [m.group(1) for m in _HREF_RE.finditer(html) if must_contain in m.group(1)]
    return sorted(set(links))


def _extract_raw_rows(html: str) -> list[_RawRow]:
    rows: list[_RawRow] = []
    for row_match in _ROW_RE.finditer(html):
        cells = [
            _collapse_ws(_strip_tags(c.group(1)))
            for c in _CELL_RE.finditer(row_match.group(1))
        ]
        if len(cells) < 4:
            continue
        if len(cells) >= 6 and parse_score_pair(cells[3]):
            rows.append(
                _RawRow(cells[0], cells[1], cells[2], cells[3], cells[4])
            )
        elif parse_score_pair(cells[2]):
            rows.append(_RawRow(cells[0], "", cells[1], cells[2], cells[3]))
    return rows


def discover_competition_links(html: str) -> list[str]:
    return sorted(set(m.group(1) for m in _H2_LINK_RE.finditer(html)))


def discover_fixture_links(html: str, match_day: str) -> list[str]:
    needle = f"/matches/{match_day}"
    return [
        link
        for link in _extract_hrefs(html, needle)
        if "event" not in link
    ]


def extract_team_paths_from_fixture(html: str) -> tuple[str, str]:
    paths = [m.group(1) for m in _TEAM_TITLE_HREF_RE.finditer(html)]
    if len(paths) < 2:
        raise RuntimeError("Could not find home/away team links on fixture page.")
    return paths[0], paths[1]


def parse_team_matches_page(html: str, day_match: str) -> TeamHistory:
    raw_rows = _extract_raw_rows(html)
    history = TeamHistory(comp="", home_name="", away_name="", rows=[])

    match_index = len(raw_rows)
    for i, raw in enumerate(raw_rows):
        if day_match in raw.date:
            match_index = i
            history.comp = raw.competition
            history.home_name = raw.home
            history.away_name = raw.away
            break

    if match_index == len(raw_rows):
        raise RuntimeError("Match day row not found on team page.")

    comp_rows = []
    for raw in raw_rows[:match_index]:
        if history.comp and history.comp not in raw.competition:
            continue
        comp_rows.append(raw)

    for raw in reversed(comp_rows):
        history.rows.append(
            GameRow(
                home=raw.home,
                away=raw.away,
                score=raw.score,
                goal_diff=goal_diff_from_score(raw.score),
            )
        )
    return history


def parse_h2h_page(html: str, day_match: str) -> list[GameRow]:
    completed: list[GameRow] = []
    for raw in _extract_raw_rows(html):
        if day_match in raw.date:
            break
        if not parse_score_pair(raw.score):
            continue
        completed.append(
            GameRow(
                home=raw.home,
                away=raw.away,
                score=raw.score,
                goal_diff=goal_diff_from_score(raw.score),
            )
        )
    if len(completed) > 2:
        completed = completed[-2:]
    return completed


def parse_team_completed_results(html: str, max_rows: int) -> list[GameRow]:
    rows: list[GameRow] = []
    for raw in _extract_raw_rows(html):
        if not parse_score_pair(raw.score):
            continue
        rows.append(
            GameRow(
                home=raw.home,
                away=raw.away,
                score=raw.score,
                goal_diff=goal_diff_from_score(raw.score),
            )
        )
        if len(rows) >= max_rows:
            break
    return rows


def parse_fixture_result(html: str) -> GameRow | None:
    match = _SCORE_BLOCK_RE.search(html)
    if not match:
        return None
    teams = [_collapse_ws(m.group(1)) for m in _TEAM_TITLE_TEXT_RE.finditer(html)]
    if len(teams) < 2:
        return None
    score = f"{match.group(1)} - {match.group(2)}"
    return GameRow(
        home=teams[0],
        away=teams[1],
        score=score,
        goal_diff=goal_diff_from_score(score),
    )
