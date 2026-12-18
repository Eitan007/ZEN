"""Import completed historical fixtures from the private API-Football account.

The imported file contains only the small, completed-result fields needed by
the replay. It never contains the API key or the provider's full response.
Keep the output outside web/public.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from footbol.config import string as config_string
from footbol.config import value as config_value
from footbol.league_scope import configured_competitions


DEFAULT_BASE_URL = "https://v3.football.api-sports.io"
DEFAULT_LEAGUE_IDS = {
    "England - Premier League": 39,
    "England - Championship": 40,
    "Spain - Primera División": 140,
    "Italy - Serie A": 135,
    "Germany - Bundesliga": 78,
    "France - Ligue 1": 61,
    "Brazil - Serie A": 71,
    "Argentina - Primera División": 128,
    "Chile - Primera División": 265,
}
_MAX_RESPONSE_BYTES = 25 * 1024 * 1024
_MAX_PAGES_PER_LEAGUE = 50


def _season(value: str | None) -> str:
    if value and value.strip():
        return value.strip()
    return config_string(
        "FOOTBOL_HISTORY_SEASON", "backtest.api_football.season", "2025"
    )


def _base_url() -> str:
    # Keep the documented name first, but accept the earlier API_FOOTBALL
    # spelling too. This avoids making an existing private setup look empty.
    configured = os.getenv("FOOTBOL_FOOTBALL_API_URL", "").strip()
    if not configured:
        configured = os.getenv("FOOTBOL_API_FOOTBALL_URL", "").strip()
    if configured:
        return configured.rstrip("/")
    return config_string("FOOTBOL_FOOTBALL_API_URL", "backtest.api_football.base_url", DEFAULT_BASE_URL).rstrip("/")


def _league_ids() -> dict[str, int]:
    configured = config_value("backtest.api_football.league_ids", DEFAULT_LEAGUE_IDS)
    if not isinstance(configured, dict):
        raise ValueError("backtest.api_football.league_ids must be a JSON object.")

    result: dict[str, int] = {}
    for competition in configured_competitions():
        raw_id = configured.get(competition)
        if isinstance(raw_id, bool):
            raw_id = None
        try:
            league_id = int(raw_id)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"No valid API-Football league ID is configured for {competition!r}."
            ) from error
        if league_id <= 0:
            raise ValueError(
                f"No valid API-Football league ID is configured for {competition!r}."
            )
        result[competition] = league_id
    return result


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        raise RuntimeError(
            f"API-Football rejected the request ({error.code}). Check the private key, plan, and season."
        ) from error
    except URLError as error:
        raise RuntimeError("Could not reach API-Football. Check the internet connection.") from error
    except OSError as error:
        raise RuntimeError("Could not read the API-Football response.") from error
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise RuntimeError("API-Football sent a response that is too large.")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError("API-Football sent invalid JSON.") from error
    if not isinstance(document, dict):
        raise RuntimeError("API-Football sent an invalid response.")
    if document.get("errors"):
        raise RuntimeError("API-Football reported an error. Check the key, plan, league coverage, and season.")
    return document


def _whole_number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _completed_fixture(raw: object, competition: str) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    fixture = raw.get("fixture")
    teams = raw.get("teams")
    goals = raw.get("goals")
    score = raw.get("score")
    if not all(isinstance(item, dict) for item in (fixture, teams, goals)):
        return None

    status = fixture.get("status")
    if not isinstance(status, dict) or status.get("short") != "FT":
        return None
    fixture_id = fixture.get("id")
    date = fixture.get("date")
    home = teams.get("home")
    away = teams.get("away")
    if (
        isinstance(fixture_id, bool)
        or not date or not isinstance(date, str)
        or not isinstance(home, dict)
        or not isinstance(away, dict)
        or not isinstance(home.get("name"), str) or not home["name"].strip()
        or not isinstance(away.get("name"), str) or not away["name"].strip()
    ):
        return None

    full_time = score.get("fulltime") if isinstance(score, dict) else None
    home_goals = _whole_number(full_time.get("home")) if isinstance(full_time, dict) else None
    away_goals = _whole_number(full_time.get("away")) if isinstance(full_time, dict) else None
    if home_goals is None or away_goals is None:
        home_goals = _whole_number(goals.get("home"))
        away_goals = _whole_number(goals.get("away"))
    if home_goals is None or away_goals is None:
        return None

    return {
        "id": f"api-football-{fixture_id}",
        "competition": competition,
        "date": date[:10],
        "home": home["name"].strip(),
        "away": away["name"].strip(),
        "homeGoals": home_goals,
        "awayGoals": away_goals,
    }


def _write_json_atomically(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as temporary:
        json.dump(payload, temporary, ensure_ascii=False, indent=2)
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def fetch_api_football_results(
    output_file: str | Path, *, season: str | None = None
) -> dict[str, int | str]:
    """Fetch one completed season for the configured competition scope."""

    api_key = os.getenv("FOOTBOL_FOOTBALL_API_KEY", "").strip()
    if not api_key:
        api_key = os.getenv("FOOTBOL_API_FOOTBALL_KEY", "").strip()
    if not api_key:
        raise ValueError(
            "API-Football is not configured. Add FOOTBOL_FOOTBALL_API_KEY to .env."
        )

    selected_season = _season(season)
    if not selected_season.isdigit() or len(selected_season) != 4:
        raise ValueError("The API-Football season must be a four-digit start year, such as 2025.")

    fixtures: list[dict[str, Any]] = []
    skipped = 0
    requests = 0
    for competition, league_id in _league_ids().items():
        page = 1
        pages = 1
        while page <= pages:
            if page > _MAX_PAGES_PER_LEAGUE:
                raise RuntimeError(
                    f"API-Football returned too many pages for {competition}; import stopped safely."
                )
            query = urlencode(
                {"league": league_id, "season": selected_season, "status": "FT", "page": page}
            )
            request = Request(
                f"{_base_url()}/fixtures?{query}",
                headers={"x-apisports-key": api_key, "Accept": "application/json"},
            )
            document = _read_json(request)
            requests += 1
            response_rows = document.get("response")
            if not isinstance(response_rows, list):
                raise RuntimeError("API-Football response has no fixture list.")
            for row in response_rows:
                completed = _completed_fixture(row, competition)
                if completed is None:
                    skipped += 1
                else:
                    fixtures.append(completed)

            paging = document.get("paging")
            total = paging.get("total") if isinstance(paging, dict) else 1
            try:
                pages = int(total)
            except (TypeError, ValueError) as error:
                raise RuntimeError("API-Football response has invalid page information.") from error
            # An empty league response can report zero pages. The first
            # response was still valid, so stop after it rather than failing
            # the whole season import.
            if pages < 0:
                raise RuntimeError("API-Football response has invalid page information.")
            page += 1

    fixtures.sort(key=lambda item: (item["date"], item["competition"], item["id"]))
    _write_json_atomically(
        Path(output_file),
        {
            "season": selected_season,
            "provenance": {
                "provider": "API-Football",
                "licence": "Private API-Football account data; use is subject to the operator's plan and terms.",
                "termsUrl": "https://www.api-football.com/terms",
            },
            "fixtures": fixtures,
        },
    )
    return {
        "fixtures": len(fixtures),
        "skipped": skipped,
        "requests": requests,
        "season": selected_season,
    }
