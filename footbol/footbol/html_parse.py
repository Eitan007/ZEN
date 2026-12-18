"""Parse Soccerway HTML (ported from html_parse.cpp)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import unquote, urlparse

from footbol.league_scope import canonical_competition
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
_MODERN_FINISHED_SCORE_RE = re.compile(
    r'<div class="duelParticipant__score">[\s\S]*?'
    r'<div class="detailScore__wrapper"><span>(\d+)</span>'
    r'<span class="detailScore__divider">-</span><span>(\d+)</span>'
    r'[\s\S]*?<span class="fixedHeaderDuel__detailStatus">Full-time</span>',
    re.I,
)
_SUMMARY_RESULTS_RE = re.compile(
    r'cjs\.initialFeeds\["summary-results"\]\s*=\s*\{\s*data:\s*`(.*?)`',
    re.S,
)
_VOID_HTML_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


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


@dataclass(frozen=True)
class FixtureLink:
    """A fixture link with the competition heading shown beside it."""

    path: str
    competition: str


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


def _class_tokens(attrs: dict[str, str]) -> set[str]:
    return set(attrs.get("class", "").split())


class _FixtureDayParser(HTMLParser):
    """Read the current source's date-page card layout."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.heading_depth: int | None = None
        self.heading_text: list[str] = []
        self.competition = ""
        self.event_depth: int | None = None
        self.event_path = ""
        self.links: list[FixtureLink] = []

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID_HTML_TAGS:
            self.depth += 1
        attrs = {key: value or "" for key, value in attrs_list}
        classes = _class_tokens(attrs)
        if tag == "div" and "headerLeague__wrapper" in classes:
            self.heading_depth = self.depth
            self.heading_text = []
        if tag == "div" and "event__match" in classes and self.event_depth is None:
            self.event_depth = self.depth
            self.event_path = ""
        if self.event_depth is not None and tag == "a":
            href = attrs.get("href", "")
            if "/match/" in href and not self.event_path:
                self.event_path = href

    def handle_data(self, data: str) -> None:
        if self.heading_depth is not None:
            self.heading_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if (
            tag == "div"
            and self.event_depth is not None
            and self.depth == self.event_depth
        ):
            if self.event_path and self.competition:
                self.links.append(FixtureLink(self.event_path, self.competition))
            self.event_depth = None
            self.event_path = ""
        if (
            tag == "div"
            and self.heading_depth is not None
            and self.depth == self.heading_depth
        ):
            self.competition = _collapse_ws(" ".join(self.heading_text))
            self.heading_depth = None
            self.heading_text = []
        if tag not in _VOID_HTML_TAGS:
            self.depth -= 1


class _FixtureTeamsParser(HTMLParser):
    """Read home and away team links from a current fixture card."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.side = ""
        self.side_depth: int | None = None
        self.values: dict[str, dict[str, object]] = {
            "home": {"path": "", "text": []},
            "away": {"path": "", "text": []},
        }

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID_HTML_TAGS:
            self.depth += 1
        attrs = {key: value or "" for key, value in attrs_list}
        classes = _class_tokens(attrs)
        # Soccerway changed its fixture header from ``event__*Participant``
        # cards to ``duelParticipant__*`` cards.  Accept both layouts so a
        # normal source redesign does not make the daily job lose every game.
        if tag == "div" and (
            "event__homeParticipant" in classes
            or "duelParticipant__home" in classes
        ):
            self.side, self.side_depth = "home", self.depth
        elif tag == "div" and (
            "event__awayParticipant" in classes
            or "duelParticipant__away" in classes
        ):
            self.side, self.side_depth = "away", self.depth
        if self.side and tag == "a" and "/team/" in attrs.get("href", ""):
            self.values[self.side]["path"] = attrs["href"]

    def handle_data(self, data: str) -> None:
        if self.side:
            self.values[self.side]["text"].append(data)  # type: ignore[index]

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self.side_depth is not None and self.depth == self.side_depth:
            self.side = ""
            self.side_depth = None
        if tag not in _VOID_HTML_TAGS:
            self.depth -= 1

    def teams(self) -> tuple[tuple[str, str], tuple[str, str]] | None:
        home = self.values["home"]
        away = self.values["away"]
        home_path = str(home["path"])
        away_path = str(away["path"])
        if not home_path or not away_path:
            return None
        return (
            (home_path, _collapse_ws(" ".join(home["text"]))),  # type: ignore[index]
            (away_path, _collapse_ws(" ".join(away["text"]))),  # type: ignore[index]
        )


class _H2HParser(HTMLParser):
    """Read completed head-to-head rows from a current fixture page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.row_depth: int | None = None
        self.row: dict[str, object] | None = None
        self.field = ""
        self.field_depth: int | None = None
        self.rows: list[GameRow] = []

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID_HTML_TAGS:
            self.depth += 1
        attrs = {key: value or "" for key, value in attrs_list}
        classes = _class_tokens(attrs)
        if tag == "a" and "h2h__row" in classes:
            self.row_depth = self.depth
            self.row = {"date": [], "home": [], "away": [], "scores": []}
            return
        if self.row is None:
            return
        field = ""
        if "wclH2h__date" in classes:
            field = "date"
        elif "h2h__homeParticipant" in classes:
            field = "home"
        elif "h2h__awayParticipant" in classes:
            field = "away"
        elif attrs.get("data-testid") == "wcl-tableScore":
            field = "score"
        if field:
            self.field = field
            self.field_depth = self.depth

    def handle_data(self, data: str) -> None:
        if self.row is None or not self.field:
            return
        if self.field == "score":
            self.row["scores"].append(data)  # type: ignore[index]
        else:
            self.row[self.field].append(data)  # type: ignore[index]

    def handle_endtag(self, tag: str) -> None:
        if self.row is not None and self.field_depth is not None and self.depth == self.field_depth:
            self.field = ""
            self.field_depth = None
        if tag == "a" and self.row is not None and self.row_depth == self.depth:
            scores = [value.strip() for value in self.row["scores"] if value.strip()]  # type: ignore[index]
            home = _collapse_ws(" ".join(self.row["home"]))  # type: ignore[index]
            away = _collapse_ws(" ".join(self.row["away"]))  # type: ignore[index]
            if len(scores) >= 2 and home and away:
                score = f"{scores[0]} - {scores[1]}"
                if parse_score_pair(score):
                    self.rows.append(
                        GameRow(
                            home=home,
                            away=away,
                            score=score,
                            goal_diff=goal_diff_from_score(score),
                            date=_collapse_ws(" ".join(self.row["date"])),  # type: ignore[index]
                        )
                    )
            self.row_depth = None
            self.row = None
            self.field = ""
            self.field_depth = None
        if tag not in _VOID_HTML_TAGS:
            self.depth -= 1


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


def discover_fixture_links_with_competitions(html: str) -> list[FixtureLink]:
    """Return current date-page fixtures and their visible league headings."""

    parser = _FixtureDayParser()
    parser.feed(html)
    parser.close()
    unique: dict[str, FixtureLink] = {}
    for link in parser.links:
        unique.setdefault(link.path, link)
    return sorted(unique.values(), key=lambda link: link.path)


def discover_fixture_links(html: str, match_day: str) -> list[str]:
    modern = discover_fixture_links_with_competitions(html)
    if modern:
        return [link.path for link in modern]
    needle = f"/matches/{match_day}"
    return [
        link
        for link in _extract_hrefs(html, needle)
        if "event" not in link
    ]


def extract_fixture_teams(html: str) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return ``((home path, home name), (away path, away name))``."""

    parser = _FixtureTeamsParser()
    parser.feed(html)
    parser.close()
    teams = parser.teams()
    if teams is not None:
        return teams

    # Legacy source pages used a different class name.
    paths = [m.group(1) for m in _TEAM_TITLE_HREF_RE.finditer(html)]
    names = [_collapse_ws(m.group(1)) for m in _TEAM_TITLE_TEXT_RE.finditer(html)]
    if len(paths) < 2:
        raise RuntimeError("Could not find home/away team links on fixture page.")
    return (
        (paths[0], names[0] if names else ""),
        (paths[1], names[1] if len(names) > 1 else ""),
    )


def extract_team_paths_from_fixture(html: str) -> tuple[str, str]:
    home, away = extract_fixture_teams(html)
    return home[0], away[0]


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
                date=raw.date,
            )
        )
    return history


def parse_h2h_page(html: str, day_match: str) -> list[GameRow]:
    parser = _H2HParser()
    parser.feed(html)
    parser.close()
    if parser.rows:
        # The page lists newest first. Metrics expects old-to-new order so it
        # can take the latest two safely.
        return list(reversed(parser.rows[:2]))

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
                date=raw.date,
            )
        )
    if len(completed) > 2:
        completed = completed[-2:]
    return completed


def _feed_value(fields: list[tuple[str, str]], code: str) -> str:
    for field_code, value in fields:
        if field_code == code:
            return value
    return ""


def _feed_value_after(fields: list[tuple[str, str]], start: int, code: str) -> str:
    for field_code, value in fields[start:]:
        if field_code == code:
            return value
    return ""


def _feed_index(fields: list[tuple[str, str]], code: str) -> int:
    for index, (field_code, _) in enumerate(fields):
        if field_code == code:
            return index
    return -1


def _source_epoch_to_date(value: str) -> str:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError):
        return ""


def _modern_completed_results(html: str, competition: str = "") -> list[GameRow]:
    """Read Soccerway's compact ``summary-results`` data feed.

    It contains the same completed results that the rendered team-page cards
    show, but it is present in the normal HTML response.  Each match stores
    the away team first, then the home team.
    """

    match = _SUMMARY_RESULTS_RE.search(html)
    if not match:
        return []

    rows: list[GameRow] = []
    current_competition = ""
    for event in match.group(1).split("~"):
        fields: list[tuple[str, str]] = []
        for part in event.split("¬"):
            if "÷" not in part:
                continue
            code, value = part.split("÷", 1)
            fields.append((code, value))
        source_competition = _feed_value(fields, "ZA")
        if source_competition:
            current_competition = source_competition
        if not _feed_value(fields, "AA"):
            continue
        # A team page also contains cup and friendly results.  Form for a
        # Premier League fixture must use Premier League games only.
        if (
            competition
            and canonical_competition(current_competition) != competition
        ):
            continue
        away_index = _feed_index(fields, "AF")
        home_index = _feed_index(fields, "AE")
        if away_index < 0 or home_index < 0:
            continue
        away = _feed_value_after(fields, away_index, "AF")
        home = _feed_value_after(fields, home_index, "AE")
        away_score = _feed_value_after(fields, away_index, "AS")
        home_score = _feed_value_after(fields, home_index, "AS")
        score = f"{home_score} - {away_score}"
        if not home or not away or not parse_score_pair(score):
            continue
        rows.append(
            GameRow(
                home=home,
                away=away,
                score=score,
                goal_diff=goal_diff_from_score(score),
                date=_source_epoch_to_date(_feed_value(fields, "AD")),
            )
        )
    return rows


def parse_team_completed_results(
    html: str, max_rows: int, competition: str = ""
) -> list[GameRow]:
    """Return recent completed results, optionally for one configured league."""

    canonical = canonical_competition(competition) if competition else ""
    modern = _modern_completed_results(html, canonical)
    if modern:
        return modern[:max_rows]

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
                date=raw.date,
            )
        )
        if len(rows) >= max_rows:
            break
    return rows


def team_name_from_results(team_path: str, rows: list[GameRow]) -> str:
    """Use the source's result-feed spelling for one current team link."""

    path = urlparse(team_path).path.rstrip("/")
    slug = unquote(path.split("/")[-2] if "/team/" in path else "")
    target = _normalise_name(slug)
    if not target:
        return ""

    candidates = {row.home for row in rows} | {row.away for row in rows}

    def score(name: str) -> tuple[int, int]:
        value = _normalise_name(name)
        if value == target:
            return (4, len(value))
        if value and (value in target or target in value):
            return (3, len(value))
        overlap = len(set(value.split()) & set(target.split()))
        return (overlap, len(value))

    best = max(candidates, key=score, default="")
    return best if score(best)[0] else ""


def _normalise_name(value: str) -> str:
    return " ".join(
        piece for piece in re.sub(r"[^a-z0-9]+", " ", value.casefold()).split() if piece
    )


def parse_fixture_result(html: str) -> GameRow | None:
    modern_score = _MODERN_FINISHED_SCORE_RE.search(html)
    if modern_score:
        (home_path, home_name), (away_path, away_name) = extract_fixture_teams(html)
        if home_path and away_path and home_name and away_name:
            score = f"{modern_score.group(1)} - {modern_score.group(2)}"
            return GameRow(
                home=home_name,
                away=away_name,
                score=score,
                goal_diff=goal_diff_from_score(score),
            )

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
