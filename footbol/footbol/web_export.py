"""Create the public dashboard from private match data and a live odds feed.

This module is intentionally the boundary between the private daily job and
the public Next.js site.  It publishes only a static JSON document.  The
SQLite ledger, provider key, cached match pages, and team records stay on the
machine that runs the job.
"""

from __future__ import annotations

import csv
import copy
import hashlib
import json
import math
import os
import random
import re
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen

from footbol.config import positive_float as config_positive_float
from footbol.config import positive_int as config_positive_int
from footbol.config import string as config_string
from footbol.config import string_list as config_string_list
from footbol.browser import fetch_html_headless
from footbol.html_parse import parse_score_pair
from footbol.rollover_store import RolloverStore
from footbol.state_store import load_all_fixture_caches
from footbol.sportybet import normalise_events, parse_payload

THRESHOLD = 80.0
BASE_STAKE = 100.0
STARTING_RESERVE = 1000.0
MODEL_VERSION = "private-v2"
MIN_SLIP_ODDS = 1.18
TOP_PREDICTION_LIMIT = 20
DEFAULT_MAX_SLIP_LEGS = 8
DEFAULT_MAXIMUM_COMBINED_ODDS = 4.0
DEFAULT_SLIP_MODE = "balanced"
DEFAULT_GOALS_MARKET_LINE = 0.5
DEFAULT_HOME_HANDICAP_LINE = 2.0
SLIP_MODES = ("minimum", "maximum", "balanced")

# These are competition keys, not bookmaker regions. South American odds use
# the configured bookmaker region (``eu`` by default), just like Europe.
DEFAULT_ODDS_SPORTS = (
    "soccer_epl",
    "soccer_efl_champ",
    "soccer_spain_la_liga",
    "soccer_italy_serie_a",
    "soccer_germany_bundesliga",
    "soccer_france_ligue_one",
    "soccer_argentina_primera_division",
    "soccer_brazil_campeonato",
    "soccer_chile_campeonato",
)


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


def _positive_float(name: str, config_path: str, fallback: float) -> float:
    return config_positive_float(name, config_path, fallback)


def _positive_int(name: str, config_path: str, fallback: int) -> int:
    return config_positive_int(name, config_path, fallback)


def _historical_replay_file(data_root: Path) -> Path | None:
    """Find the replay that may initialise a fresh public ledger.

    Tests and private installations can point to a file explicitly.  The
    repository's public replay is used only for the repository data folder;
    this prevents an unrelated temporary ledger from silently importing the
    site's history.
    """
    configured = os.getenv("FOOTBOL_BACKTEST_FILE", "").strip()
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    candidates.append(data_root / "backtest.json")
    project_root = Path(__file__).resolve().parents[1]
    if data_root.resolve() == (project_root / "data").resolve():
        candidates.append(static_site_data_destinations()[0] / "backtest.json")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _seed_history_from_replay(history: dict[str, Any], data_root: Path, mode: str) -> bool:
    """Load one mode's verified historical slips into an empty ledger once."""
    if history.get("slips"):
        return False
    replay_file = _historical_replay_file(data_root)
    if replay_file is None:
        return False
    try:
        document = json.loads(replay_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(document, dict):
        return False
    slips = [
        copy.deepcopy(item)
        for item in document.get("historicalSlips", [])
        if isinstance(item, dict) and item.get("mode") == mode
    ]
    # The replay may have been produced by an older internal format.  Keep
    # those compatibility fields private when the slips enter the public
    # ledger.
    for slip in slips:
        slip.pop("oddsIsSimulated", None)
        slip.pop("simulation", None)
    if not slips:
        return False
    slips.sort(key=lambda item: str(item.get("date", "")))
    mode_ledger = document.get("modeLedgers", {}).get(mode)
    if not isinstance(mode_ledger, dict):
        legacy_ledger = document.get("ledger")
        mode_ledger = legacy_ledger if isinstance(legacy_ledger, dict) and legacy_ledger.get("continuationMode") == mode else {}
    if not mode_ledger:
        return False
    last = slips[-1]
    active_streak = last.get("streakId") if last.get("status") == "won" else None
    # Replays use IDs such as ``balanced-streak-37``.  Do not lose the
    # sequence number just because the mode is part of the prefix.
    streak_numbers = []
    for slip in slips:
        match = re.search(r"-(\d+)$", str(slip.get("streakId", "")))
        if match:
            streak_numbers.append(int(match.group(1)))
    max_streak = max(streak_numbers, default=0)
    history.update({
        "baseStake": float(mode_ledger.get("baseStake", history["baseStake"])),
        "startingReserve": float(mode_ledger.get("startingReserve", history["startingReserve"])),
        "reserveBalance": float(mode_ledger.get("endingReserve", history["startingReserve"])),
        "activeRollover": float(mode_ledger.get("endingRollover", 0.0)),
        "activeStreakId": active_streak,
        "nextStreakNumber": max_streak + 1,
        "slips": slips,
    })
    _rebuild_streaks(history)
    return True


def _threshold() -> float:
    return _positive_float("FOOTBOL_THRESHOLD", "prediction.threshold", THRESHOLD)


def _goals_market_line() -> float:
    return _positive_float(
        "FOOTBOL_GOALS_MARKET_LINE", "prediction.goals_market_line", DEFAULT_GOALS_MARKET_LINE,
    )


def _goals_market_id(line: float) -> str:
    return f"{line:g}".replace(".", "")


def _goals_market_label(line: float) -> str:
    return f"Over {line:g} goals"


def _home_handicap_line() -> float:
    return _positive_float(
        "FOOTBOL_HOME_HANDICAP_LINE", "prediction.home_handicap_line", DEFAULT_HOME_HANDICAP_LINE,
    )


def _home_handicap_label(line: float) -> str:
    return f"Home +{line:g} handicap"


def _model_version() -> str:
    return config_string("FOOTBOL_MODEL_VERSION", "prediction.model_version", MODEL_VERSION)


def _competition_meta(comp: str) -> tuple[str, str]:
    for separator in (" - ", " – ", ": "):
        if separator in comp:
            country, division = comp.split(separator, 1)
            return country.strip() or "International", division.strip() or comp
    return "International", comp or "League not known"


def _key(value: str) -> str:
    return "".join(character.lower() for character in value if character.isalnum())


def _fixture_key(home: str, away: str) -> tuple[str, str]:
    return _key(home), _key(away)


def _fixture_id(home: str, away: str, competition: str) -> str:
    readable = "-".join(part for part in (_key(home), _key(away), _key(competition)) if part)
    return readable or "fixture"


def _configured_odds_sports() -> tuple[str, ...]:
    return config_string_list("FOOTBOL_ODDS_SPORTS", "odds.sports", DEFAULT_ODDS_SPORTS, ",")


def _credit_value(response: Any, header_name: str) -> int | None:
    try:
        value = response.headers.get(header_name)
        return int(value) if value is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def _odds_api_url(base_url: str, path: str, api_key: str, **params: str) -> str:
    """Create a provider URL in one private-only place."""

    query = urlencode({"apiKey": api_key, **params})
    return f"{base_url}{path}?{query}"


def check_odds_connection() -> dict[str, int | None]:
    """Check a configured Odds API key without returning it or its URL."""

    api_key = os.getenv("FOOTBOL_ODDS_API_KEY")
    if not api_key:
        raise ValueError("FOOTBOL_ODDS_API_KEY is not configured")
    base_url = os.getenv(
        "FOOTBOL_ODDS_API_BASE", "https://api.the-odds-api.com/v4"
    ).rstrip("/")
    try:
        with urlopen(  # nosec B310 - configured HTTPS provider
            _odds_api_url(base_url, "/sports/", api_key), timeout=20
        ) as response:
            document = json.loads(response.read().decode("utf-8"))
            credits_remaining = _credit_value(response, "x-requests-remaining")
    except Exception as error:
        raise RuntimeError("The Odds API connection could not be checked") from error

    if not isinstance(document, list):
        raise RuntimeError("The Odds API returned an unexpected response")
    return {"sports": len(document), "creditsRemaining": credits_remaining}


def _load_odds_events() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load the configured private sportsbook feed.

    SportyBet is the default.  The old Odds API path remains available only
    when ``odds.provider`` is explicitly set to ``odds_api``.
    """
    provider = config_string("FOOTBOL_ODDS_PROVIDER", "odds.provider", "sportybet").strip().casefold()
    source_file = os.getenv("FOOTBOL_ODDS_FILE")
    if source_file:
        try:
            document = json.loads(Path(source_file).read_text(encoding="utf-8"))
            events = normalise_events(document) if provider == "sportybet" else (document if isinstance(document, list) else document.get("events", []))
            return events, {"status": "live", "provider": "SportyBet" if provider == "sportybet" else os.getenv("FOOTBOL_ODDS_PROVIDER", "Configured odds feed"), "source": "saved scrape"}
        except (OSError, json.JSONDecodeError, AttributeError):
            return [], {"status": "unavailable", "reason": "Saved odds could not load."}

    if provider == "sportybet":
        source_url = os.getenv("FOOTBOL_SPORTYBET_ODDS_URL") or config_string("FOOTBOL_SPORTYBET_ODDS_URL", "odds.url", "")
        if not source_url:
            return [], {"status": "unavailable", "provider": "SportyBet", "reason": "Set FOOTBOL_SPORTYBET_ODDS_URL or FOOTBOL_ODDS_FILE."}
        try:
            with urlopen(source_url, timeout=30) as response:  # nosec B310 - private configured feed
                payload = response.read()
            events = parse_payload(payload)
            # SportyBet can render the odds only after JavaScript runs.  Use
            # the installed headless browser as a fallback, not as the first
            # request, so simple exported feeds stay fast and deterministic.
            if not events:
                events = parse_payload(fetch_html_headless(source_url).encode("utf-8"))
            if not events:
                return [], {"status": "unavailable", "provider": "SportyBet", "reason": "SportyBet scrape returned no supported odds."}
            return events, {"status": "live", "provider": "SportyBet", "source": "configured scrape URL"}
        except Exception as error:
            print(f"[odds] SportyBet feed unavailable: {error}", file=sys.stderr)
            return [], {"status": "unavailable", "provider": "SportyBet", "reason": "SportyBet feed could not be refreshed."}

    api_key = os.getenv("FOOTBOL_ODDS_API_KEY")
    if not api_key:
        return [], {"status": "unavailable", "reason": "Live odds are not configured."}
    base_url = os.getenv("FOOTBOL_ODDS_API_BASE", "https://api.the-odds-api.com/v4").rstrip("/")
    regions = config_string("FOOTBOL_ODDS_REGIONS", "odds.regions", "eu")
    requested_sports = _configured_odds_sports()
    events: list[dict[str, Any]] = []
    failures: list[str] = []
    credits_used = 0
    credited_requests = 0

    for sport_key in requested_sports:
        try:
            with urlopen(  # nosec B310 - configured HTTPS provider
                _odds_api_url(
                    base_url,
                    f"/sports/{sport_key}/odds/",
                    api_key,
                    regions=regions,
                    markets="h2h,totals",
                    oddsFormat="decimal",
                ),
                timeout=20,
            ) as response:
                document = json.loads(response.read().decode("utf-8"))
                request_cost = _credit_value(response, "x-requests-last")
            if isinstance(document, list):
                events.extend(item for item in document if isinstance(item, dict))
            if request_cost is not None:
                credited_requests += 1
                credits_used += request_cost
        except Exception:  # A partial daily board is better than no board.
            failures.append(sport_key)
            print(f"[odds] {sport_key} unavailable", file=sys.stderr)

    if failures and not events:
        return [], {"status": "unavailable", "reason": "Live odds could not be refreshed.", "failedSports": failures}
    meta: dict[str, Any] = {"status": "live", "provider": "The Odds API", "regions": regions, "sports": list(requested_sports)}
    if credited_requests:
        meta["creditsUsed"] = credits_used
    if failures:
        meta["failedSports"] = failures
    return events, meta


def check_configured_odds_source() -> dict[str, Any]:
    """Check the default private sportsbook source without exposing secrets."""

    events, meta = _load_odds_events()
    result = dict(meta)
    result["events"] = len(events)
    if not events and result.get("status") != "live":
        raise RuntimeError(str(result.get("reason", "The configured odds source is unavailable.")))
    return result


def _live_odds_index() -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, Any]]:
    events, meta = _load_odds_events()
    index: dict[tuple[str, str], dict[str, Any]] = {}
    goals_market_line = _goals_market_line()
    preferred_bookmaker = _key(config_string("FOOTBOL_ODDS_BOOKMAKER", "odds.bookmaker", ""))
    for event in events:
        if not str(event.get("sport_key", "")).startswith("soccer_"):
            continue
        home, away = str(event.get("home_team", "")), str(event.get("away_team", ""))
        if not home or not away:
            continue
        books = event.get("bookmakers", [])
        if preferred_bookmaker:
            books = [
                book
                for book in books
                if isinstance(book, dict)
                and preferred_bookmaker
                in (
                    _key(str(book.get("key", ""))),
                    _key(str(book.get("title", ""))),
                )
            ]
        fallback_quote: dict[str, Any] | None = None
        for book in books:
            if not isinstance(book, dict):
                continue
            home_win: float | None = None
            home_win_draw: float | None = None
            home_handicap: float | None = None
            over_goals: float | None = None
            over_line: float | None = None
            for market in book.get("markets", []):
                if not isinstance(market, dict):
                    continue
                for outcome in market.get("outcomes", []):
                    if not isinstance(outcome, dict):
                        continue
                    try:
                        price = float(outcome.get("price"))
                    except (TypeError, ValueError):
                        continue
                    market_key = _key(str(market.get("key", "")))
                    outcome_name = _key(str(outcome.get("name", "")))
                    home_name = _key(home)
                    if market_key in ("h2h", "matchwinner", "1x2", "winner") and outcome_name == home_name:
                        home_win = price
                    if market_key in ("doublechance", "doublechance1x", "dc") and outcome_name in ("homeordraw", "draworhome", "1x", "homedraw"):
                        home_win_draw = price
                    if market_key in ("homehandicap", "asianhandicap", "spreads"):
                        try:
                            point = float(outcome.get("point", _home_handicap_line()))
                        except (TypeError, ValueError):
                            point = -999
                        if outcome_name == home_name and abs(point - _home_handicap_line()) < 0.001:
                            home_handicap = price
                    if market_key == "totals" and outcome_name == "over":
                        try:
                            point = float(outcome.get("point", -1))
                            is_target_over = abs(point - goals_market_line) < 0.001
                        except (TypeError, ValueError):
                            point = -1
                            is_target_over = False
                        if is_target_over:
                            over_goals = price
                            over_line = point
                        # Keep old saved Odds API boards readable. New SportyBet
                        # boards use 0.5, but a legacy 2.5 quote must not vanish.
                        elif over_goals is None and point > 0:
                            over_goals = price
                            over_line = point
            if home_handicap is not None or home_win is not None or home_win_draw is not None or over_goals is not None:
                quote = {
                    "homeWinOdds": _money(home_win) if home_win is not None else None,
                    "homeWinDrawOdds": _money(home_win_draw) if home_win_draw is not None else None,
                    "homeHandicapOdds": _money(home_handicap) if home_handicap is not None else None,
                    "homeHandicapLine": _home_handicap_line(),
                    "goalsOdds": _money(over_goals) if over_goals is not None else None,
                    "goalsMarketLine": over_line if over_line is not None else goals_market_line,
                    "provider": book.get("title") or meta.get("provider"),
                    "commenceTime": event.get("commence_time"),
                }
                # A bookmaker with both selected markets keeps the two odds
                # consistent.  If no one bookmaker has both, retain the first
                # usable quote so an independently qualified market can still
                # appear on the board.
                complete = (home_handicap is not None or home_win is not None or home_win_draw is not None) and over_goals is not None
                if complete:
                    fallback_quote = quote
                    break
                if fallback_quote is None:
                    fallback_quote = quote
        if fallback_quote:
            index[_fixture_key(home, away)] = fallback_quote
    return index, meta


def _read_analysis(
    csv_path: Path,
    odds: dict[tuple[str, str], dict[str, Any]],
    allowed: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """Read just this job's fixtures, never old rows left in a CSV."""
    if not csv_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with csv_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            home, away, comp = row.get("HOME", ""), row.get("AWAY", ""), row.get("COMP", "")
            if (home, away, comp) not in allowed:
                continue
            try:
                win_percent = float(row.get("WIN_PERCENT", 0))
                goal_percent = float(row.get("GOAL_PERCENT", 0))
            except (TypeError, ValueError):
                continue
            quote = odds.get(_fixture_key(home, away), {})
            country, division = _competition_meta(comp)
            rows.append({
                "id": _fixture_id(home, away, comp), "home": home, "away": away,
                "competition": comp, "country": country, "division": division,
                "winPercent": _money(win_percent), "goalPercent": _money(goal_percent),
                "homeWinOdds": quote.get("homeWinOdds"), "homeWinDrawOdds": quote.get("homeWinDrawOdds"),
                "homeHandicapOdds": quote.get("homeHandicapOdds"),
                "homeHandicapLine": quote.get("homeHandicapLine"), "goalsOdds": quote.get("goalsOdds"),
                "goalsMarketLine": quote.get("goalsMarketLine"),
                "oddsProvider": quote.get("provider"), "commenceTime": quote.get("commenceTime"),
            })
    return sorted(rows, key=lambda row: max(row["winPercent"], row["goalPercent"]), reverse=True)


def _cache_index(data_dir: str) -> dict[tuple[str, str, str], Any]:
    return {(fixture.match_day, fixture.home_name, fixture.away_name): fixture for fixture in load_all_fixture_caches(data_dir)}


def _qualifying_predictions(fixtures: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Publish every independent market that meets the public threshold."""
    predictions: list[dict[str, Any]] = []
    goals_market_line = _goals_market_line()
    for fixture in fixtures:
        common = {key: fixture.get(key) for key in ("home", "away", "competition", "country", "division", "date", "time", "oddsProvider")}
        common["fixtureId"] = fixture["id"]
        if fixture["winPercent"] >= _threshold():
            handicap_odds = fixture.get("homeHandicapOdds")
            if (handicap_odds or 0) > 1:
                handicap_line = float(fixture.get("homeHandicapLine") or _home_handicap_line())
                predictions.append({**common, "id": f"{fixture['id']}-home-handicap-{handicap_line:g}", "market": "HOME_HANDICAP", "marketFamily": "HOME_RESULT", "exclusiveGroup": f"{fixture['id']}:home-result", "marketLine": handicap_line, "pick": _home_handicap_label(handicap_line), "scoreLabel": "Win score", "score": fixture["winPercent"], "odds": handicap_odds})
            if (fixture.get("homeWinOdds") or 0) > 1:
                predictions.append({**common, "id": f"{fixture['id']}-home-win", "market": "HOME_WIN", "marketFamily": "HOME_RESULT", "exclusiveGroup": f"{fixture['id']}:home-result", "pick": "Home team to win", "scoreLabel": "Win score", "score": fixture["winPercent"], "odds": fixture["homeWinOdds"]})
            if (fixture.get("homeWinDrawOdds") or 0) > 1:
                predictions.append({**common, "id": f"{fixture['id']}-home-win-draw", "market": "HOME_WIN_DRAW", "marketFamily": "HOME_RESULT", "exclusiveGroup": f"{fixture['id']}:home-result", "pick": "Home team to win or draw", "scoreLabel": "Win score", "score": fixture["winPercent"], "odds": fixture["homeWinDrawOdds"]})
        if fixture["goalPercent"] >= _threshold() and (fixture.get("goalsOdds") or 0) > 1:
            saved_line = float(fixture.get("goalsMarketLine") or goals_market_line)
            market = "OVER_05_GOALS" if abs(saved_line - 0.5) < 0.001 else "OVER_GOALS"
            predictions.append({
                **common,
                "id": f"{fixture['id']}-over-{_goals_market_id(saved_line)}",
                "market": market,
                "marketFamily": "GOALS",
                "exclusiveGroup": f"{fixture['id']}:goals",
                "marketLine": saved_line,
                "pick": _goals_market_label(saved_line),
                "scoreLabel": "Goals score",
                "score": fixture["goalPercent"],
                "odds": fixture["goalsOdds"],
            })
    return sorted(predictions, key=lambda item: (-item["score"], -item["odds"], item["id"]))


def _slip_candidate_pool(predictions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Limit only the optimisation input, never the public prediction board."""
    limit = _positive_int("FOOTBOL_CANDIDATE_POOL", "slip.candidate_pool", TOP_PREDICTION_LIMIT)
    return predictions[:limit]


def _candidate_combinations(day: str, predictions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make repeatable, varied selections from the top twenty markets.

    A slip may have more than four legs. ``FOOTBOL_MAX_SLIP_LEGS`` (eight by
    default) is a public safety limit: without it, the "maximum odds" answer
    is always every possible fixture, which is not a useful slip.
    """
    if not predictions:
        return []
    max_legs = min(_positive_int("FOOTBOL_MAX_SLIP_LEGS", "slip.maximum_legs", DEFAULT_MAX_SLIP_LEGS), len(predictions))
    seed = int(hashlib.sha256(f"{day}:{'|'.join(item['id'] for item in predictions)}".encode()).hexdigest()[:16], 16)
    generator = random.Random(seed)
    candidates: dict[tuple[str, ...], dict[str, Any]] = {}

    def add(selections: list[dict[str, Any]]) -> None:
        if not selections or len(selections) > max_legs:
            return
        if len({item["fixtureId"] for item in selections}) != len(selections):
            return
        exclusive_groups = [item.get("exclusiveGroup") for item in selections]
        exclusive_groups = [group for group in exclusive_groups if group]
        if len(exclusive_groups) != len(set(exclusive_groups)):
            return
        combined = math.prod(float(item["odds"]) for item in selections)
        if combined < _positive_float("FOOTBOL_MINIMUM_COMBINED_ODDS", "slip.minimum_combined_odds", MIN_SLIP_ODDS):
            return
        identity = tuple(sorted(item["id"] for item in selections))
        candidates[identity] = {
            "selections": [dict(item) for item in selections],
            "combinedOdds": _money(combined),
            "averageScore": sum(float(item["score"]) for item in selections) / len(selections),
        }

    # For any number of legs, the highest-priced market per distinct fixture
    # gives the greatest product. This proves the smallest possible leg count
    # needed to reach the target.
    best_by_fixture: dict[str, dict[str, Any]] = {}
    for prediction in predictions:
        old = best_by_fixture.get(prediction["fixtureId"])
        if old is None or prediction["odds"] > old["odds"]:
            best_by_fixture[prediction["fixtureId"]] = prediction
    highest = sorted(best_by_fixture.values(), key=lambda item: (-item["odds"], -item["score"], item["id"]))
    accumulator: list[dict[str, Any]] = []
    for prediction in highest[:max_legs]:
        accumulator.append(prediction)
        add(accumulator)

    # Complete small cases exactly. The later sampling produces larger,
    # distinct combinations without making the daily job expensive.
    for size in range(1, min(3, max_legs, len(predictions)) + 1):
        for selection in combinations(predictions, size):
            add(list(selection))
    for _ in range(max(700, len(predictions) * 120)):
        grouped: dict[str, list[dict[str, Any]]] = {}
        for prediction in predictions:
            grouped.setdefault(prediction["fixtureId"], []).append(prediction)
        groups = list(grouped.values())
        generator.shuffle(groups)
        desired_legs = generator.randint(1, min(max_legs, len(groups)))
        selection = [generator.choice(group) for group in groups[:desired_legs]]
        add(selection)
    return list(candidates.values())


def _choose_slip_options(day: str, predictions: list[dict[str, Any]], stake: float) -> dict[str, dict[str, Any]]:
    candidates = _candidate_combinations(day, predictions)
    if not candidates:
        return {}
    maximum_combined_odds = _positive_float(
        "FOOTBOL_MAXIMUM_COMBINED_ODDS", "slip.maximum_combined_odds", DEFAULT_MAXIMUM_COMBINED_ODDS,
    )
    minimum = min(candidates, key=lambda item: (len(item["selections"]), item["combinedOdds"], -item["averageScore"]))
    capped_candidates = [
        item for item in candidates
        if item["combinedOdds"] <= maximum_combined_odds
    ]
    maximum = max(
        capped_candidates,
        key=lambda item: (item["combinedOdds"], -len(item["selections"]), item["averageScore"]),
        default=None,
    )
    balanced = min(candidates, key=lambda item: (
        abs(item["combinedOdds"] - _positive_float("FOOTBOL_BALANCED_TARGET_ODDS", "slip.balanced_target_odds", 1.28))
        + abs(len(item["selections"]) - _positive_int("FOOTBOL_BALANCED_TARGET_LEGS", "slip.balanced_target_legs", 3))
        * _positive_float("FOOTBOL_BALANCED_LEG_PENALTY", "slip.balanced_leg_penalty", 0.08)
        - item["averageScore"] / 1000,
        len(item["selections"]),
    ))
    rules = {
        "threshold": _threshold(),
        "minimumCombinedOdds": _positive_float("FOOTBOL_MINIMUM_COMBINED_ODDS", "slip.minimum_combined_odds", MIN_SLIP_ODDS),
        "candidatePool": _positive_int("FOOTBOL_CANDIDATE_POOL", "slip.candidate_pool", TOP_PREDICTION_LIMIT),
        "maximumLegs": _positive_int("FOOTBOL_MAX_SLIP_LEGS", "slip.maximum_legs", DEFAULT_MAX_SLIP_LEGS),
        "maximumCombinedOdds": maximum_combined_odds,
        "goalsMarketLine": _goals_market_line(),
        "homeHandicapLine": _home_handicap_line(),
        "modelVersion": _model_version(),
    }
    output: dict[str, dict[str, Any]] = {}
    for mode, candidate in (("minimum", minimum), ("maximum", maximum), ("balanced", balanced)):
        if candidate is None:
            continue
        output[mode] = {
            "mode": mode,
            "combinedOdds": candidate["combinedOdds"],
            "stake": _money(stake),
            "potentialPayout": _money(stake * candidate["combinedOdds"]),
            "selections": candidate["selections"],
            "rules": {**rules, "mode": mode},
        }
    return output


def _settle_open_slips(history: dict[str, Any], caches: dict[tuple[str, str, str], Any]) -> None:
    """Settle only when every frozen pick has a final score in the cache."""
    for slip in history.get("slips", []):
        if slip.get("status") != "open":
            continue
        matches = [(pick, caches.get((slip["date"], pick["home"], pick["away"]))) for pick in slip.get("selections", [])]
        if not matches or any(not fixture or not fixture.final_score for _, fixture in matches):
            continue
        outcomes: list[dict[str, Any]] = []
        won = True
        for pick, fixture in matches:
            score = parse_score_pair(fixture.final_score)
            if pick.get("market") == "HOME_HANDICAP":
                try:
                    handicap_line = float(pick.get("marketLine", slip.get("rules", {}).get("homeHandicapLine", _home_handicap_line())))
                except (TypeError, ValueError):
                    handicap_line = _home_handicap_line()
                selection_won = bool(score and score[0] + handicap_line > score[1])
            elif pick.get("market") == "HOME_WIN":
                selection_won = bool(score and score[0] > score[1])
            elif pick.get("market") == "HOME_WIN_DRAW":
                selection_won = bool(score and score[0] >= score[1])
            elif pick.get("market") == "OVER_GOALS":
                try:
                    market_line = float(pick.get("marketLine", slip.get("rules", {}).get("goalsMarketLine", _goals_market_line())))
                except (TypeError, ValueError):
                    market_line = _goals_market_line()
                selection_won = bool(score and sum(score) > market_line)
            elif pick.get("market") == "OVER_05_GOALS":
                selection_won = bool(score and sum(score) >= 1)
            else:
                selection_won = False
            outcomes.append({"pickId": pick.get("id"), "score": fixture.final_score, "won": selection_won})
            won = won and selection_won

        reserve = float(history["reserveBalance"])
        active_after = _money(float(slip["potentialPayout"])) if won else 0.0
        history["activeRollover"] = active_after
        if not won:
            history["activeStreakId"] = None
        slip.update({
            "status": "won" if won else "lost",
            "settledAt": datetime.now(timezone.utc).isoformat(),
            "outcomes": outcomes,
            "payout": active_after,
            "reserveBalanceAfter": _money(reserve),
            "activeRolloverAfter": active_after,
            "balanceAfter": _money(reserve + active_after),
        })


def _rebuild_streaks(history: dict[str, Any]) -> None:
    """Build a compact, inspectable streak timeline from frozen selected slips."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for slip in sorted(history.get("slips", []), key=lambda item: (item.get("date", ""), item.get("publishedAt", ""))):
        if slip.get("streakId"):
            grouped.setdefault(str(slip["streakId"]), []).append(slip)
    streaks: list[dict[str, Any]] = []
    for identifier, slips in grouped.items():
        latest = slips[-1]
        last_status = latest.get("status")
        max_streak_slips = _positive_int("FOOTBOL_MAX_STREAK_SLIPS", "rollover.max_streak_slips", 4)
        if last_status == "lost":
            streak_status = "ended"
        elif last_status == "open":
            streak_status = "active"
        elif len(slips) >= max_streak_slips and all(item.get("status") == "won" for item in slips):
            streak_status = "completed"
        else:
            streak_status = "active"
        streaks.append({
            "id": identifier,
            "startDate": slips[0].get("streakStartDate", slips[0].get("date")),
            "endDate": latest.get("date") if last_status == "lost" else None,
            "status": streak_status,
            "length": len(slips),
            "wins": sum(1 for slip in slips if slip.get("status") == "won"),
            "steps": [{
                "date": slip.get("date"), "status": slip.get("status"), "stake": slip.get("stake"),
                "payout": slip.get("payout"), "balanceAfter": slip.get("balanceAfter"),
            } for slip in slips],
        })
    history["streaks"] = sorted(streaks, key=lambda item: (item["startDate"] or "", item["id"]), reverse=True)


def _streak_identifier(mode: str, number: int) -> str:
    """Keep streak IDs unique when the three ledgers run independently."""
    return f"{mode}-streak-{number}"


def _new_slip(
    day: str,
    predictions: list[dict[str, Any]],
    history: dict[str, Any],
    mode: str | None = None,
) -> dict[str, Any] | None:
    """Start from reserve or carry forward an active payout into one new slip."""
    active_before = _money(float(history["activeRollover"]))
    reserve_before = _money(float(history["reserveBalance"]))

    # A winning run has a hard limit.  Return the last payout to reserve,
    # then start the next slip from the configured base stake.
    max_streak_slips = _positive_int(
        "FOOTBOL_MAX_STREAK_SLIPS", "rollover.max_streak_slips", 4
    )
    active_streak_id = history.get("activeStreakId")
    streak_slips = sum(
        1
        for slip in history.get("slips", [])
        if active_streak_id and slip.get("streakId") == active_streak_id
    )
    if active_before > 0 and streak_slips >= max_streak_slips:
        history["reserveBalance"] = _money(reserve_before + active_before)
        history["activeRollover"] = 0.0
        history["activeStreakId"] = None
        active_before = 0.0
        reserve_before = _money(float(history["reserveBalance"]))
    stake = active_before or _money(float(history["baseStake"]))
    options = _choose_slip_options(day, predictions, stake)
    selected_mode = (mode or config_string(
        "FOOTBOL_DEFAULT_SLIP_MODE", "slip.default_mode", DEFAULT_SLIP_MODE,
    )).casefold()
    if selected_mode not in SLIP_MODES:
        selected_mode = DEFAULT_SLIP_MODE
    selected = options.get(selected_mode)
    if not selected:
        return None

    if active_before:
        source = "rollover"
        streak_id = history.get("activeStreakId")
        if not streak_id:  # Safe migration for an old open ledger.
            streak_id = _streak_identifier(selected_mode, int(history["nextStreakNumber"]))
            history["nextStreakNumber"] = int(history["nextStreakNumber"]) + 1
            history["activeStreakId"] = streak_id
        streak_start = next((slip.get("streakStartDate", slip.get("date")) for slip in history.get("slips", []) if slip.get("streakId") == streak_id), day)
    else:
        if reserve_before < stake:
            return None
        source = "reserve"
        history["reserveBalance"] = _money(reserve_before - stake)
        history["activeRollover"] = stake
        streak_id = _streak_identifier(selected_mode, int(history["nextStreakNumber"]))
        history["nextStreakNumber"] = int(history["nextStreakNumber"]) + 1
        history["activeStreakId"] = streak_id
        streak_start = day

    reserve_after_funding = _money(float(history["reserveBalance"]))
    active_after_funding = _money(float(history["activeRollover"]))
    return {
        "date": day,
        "publishedAt": datetime.now(timezone.utc).isoformat(),
        "status": "open",
        "modelVersion": _model_version(),
        "mode": selected_mode,
        "stakeSource": source,
        "streakId": streak_id,
        "streakStartDate": streak_start,
        "reserveBalanceBefore": reserve_before,
        "activeRolloverBefore": active_before,
        "balanceBefore": _money(reserve_before + active_before),
        "reserveBalanceAfterFunding": reserve_after_funding,
        "activeRolloverAfterFunding": active_after_funding,
        "balanceAfterFunding": _money(reserve_after_funding + active_after_funding),
        **selected,
        "options": options,
    }


def _equity_points(history: dict[str, Any]) -> list[dict[str, Any]]:
    """Return dated balance points for one independent mode ledger."""
    points: list[dict[str, Any]] = [{
        "date": "opening",
        "balance": _money(float(history.get("startingReserve", 0.0))),
        "status": "opening",
    }]
    for slip in sorted(history.get("slips", []), key=lambda item: (item.get("date", ""), item.get("publishedAt", ""))):
        if slip.get("status") == "open" or not isinstance(slip.get("balanceAfter"), (int, float)):
            continue
        points.append({
            "date": str(slip.get("date", "")),
            "balance": _money(float(slip["balanceAfter"])),
            "status": slip.get("status"),
            "slipId": slip.get("streakId") or slip.get("date"),
        })
    return points


def _public_mode_ledger(mode: str, history: dict[str, Any], today: dict[str, Any] | None) -> dict[str, Any]:
    public_history = copy.deepcopy(list(reversed(history["slips"])))
    for slip in public_history:
        if isinstance(slip, dict):
            slip.pop("oddsIsSimulated", None)
            slip.pop("simulation", None)
    public_today = copy.deepcopy(today) if isinstance(today, dict) else today
    if isinstance(public_today, dict):
        public_today.pop("oddsIsSimulated", None)
        public_today.pop("simulation", None)
    return {
        "mode": mode,
        "baseStake": history["baseStake"],
        "startingReserve": history["startingReserve"],
        "reserveBalance": history["reserveBalance"],
        "activeRollover": history["activeRollover"],
        "balance": history["balance"],
        "currentSlip": public_today,
        "history": public_history,
        "streaks": history.get("streaks", []),
        "equity": _equity_points(history),
    }


def build_dashboard_payload(csv_path: str, data_dir: str, target_day: str | None = None) -> dict[str, Any]:
    """Settle old slips, build today's independent predictions, then publish."""
    caches = _cache_index(data_dir)
    day = target_day or max((fixture.match_day for fixture in caches.values() if fixture.match_day), default=datetime.now().strftime("%Y/%m/%d"))
    day_fixtures = [fixture for fixture in caches.values() if fixture.match_day == day]
    allowed = {(fixture.home_name, fixture.away_name, fixture.comp) for fixture in day_fixtures}
    odds, odds_meta = _live_odds_index()
    fixtures = _read_analysis(Path(csv_path), odds, allowed)
    dates = {(fixture.home_name, fixture.away_name, fixture.comp): fixture.match_day for fixture in day_fixtures}
    for fixture in fixtures:
        fixture["date"] = dates.get((fixture["home"], fixture["away"], fixture["competition"]), day)
        fixture["time"] = fixture.pop("commenceTime") or "Time to be confirmed"
    predictions = _qualifying_predictions(fixtures)
    slip_candidates = _slip_candidate_pool(predictions)

    data_root = Path(data_dir)
    base_stake = _positive_float("FOOTBOL_BASE_STAKE", "rollover.base_stake", BASE_STAKE)
    starting_reserve = _positive_float("FOOTBOL_STARTING_RESERVE", "rollover.starting_reserve", STARTING_RESERVE)
    mode_ledgers: dict[str, dict[str, Any]] = {}
    mode_today: dict[str, dict[str, Any] | None] = {}
    for mode in SLIP_MODES:
        suffix = "" if mode == DEFAULT_SLIP_MODE else f"-{mode}"
        legacy_suffix = "" if mode == DEFAULT_SLIP_MODE else f"_{mode}"
        store = RolloverStore(
            data_root / f"rollover{suffix}.sqlite3",
            data_root / f"rollover{legacy_suffix}_history.json",
            base_stake,
            starting_reserve,
        )
        history = store.load()
        # A fresh ledger continues from the published historical replay.  An
        # existing ledger is never replaced, so real live records remain safe.
        _seed_history_from_replay(history, data_root, mode)
        _settle_open_slips(history, caches)
        _rebuild_streaks(history)
        today = next(
            (slip for slip in history["slips"] if slip.get("date") == day and slip.get("mode") == mode),
            None,
        )
        if not today:
            today = _new_slip(day, slip_candidates, history, mode=mode)
            if today:
                history["slips"].append(today)
                _rebuild_streaks(history)
        store.save(history)
        mode_today[mode] = today
        mode_ledgers[mode] = _public_mode_ledger(mode, history, today)

    balanced = mode_ledgers[DEFAULT_SLIP_MODE]

    return {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "isDemo": False,
        "threshold": _threshold(),
        "currency": config_string("FOOTBOL_CURRENCY", "rollover.currency", "EUR"),
        "baseStake": balanced["baseStake"],
        "startingReserve": balanced["startingReserve"],
        "reserveBalance": balanced["reserveBalance"],
        "activeRollover": balanced["activeRollover"],
        "balance": balanced["balance"],
        "odds": odds_meta,
        "predictions": predictions,
        "currentSlip": balanced["currentSlip"],
        "history": balanced["history"],
        "streaks": balanced["streaks"],
        "ledgers": mode_ledgers,
    }


def initial_dashboard_payload() -> dict[str, Any]:
    """Return the honest public state before the first daily job succeeds.

    It deliberately contains no forecast, odds, slip, or invented history.
    The configured starting reserve is shown only as the account's opening
    value; it is not evidence of a past result.
    """
    base_stake = _positive_float("FOOTBOL_BASE_STAKE", "rollover.base_stake", BASE_STAKE)
    starting_reserve = _positive_float(
        "FOOTBOL_STARTING_RESERVE", "rollover.starting_reserve", STARTING_RESERVE
    )
    empty_ledgers = {
        mode: {
            "mode": mode,
            "baseStake": base_stake,
            "startingReserve": starting_reserve,
            "reserveBalance": starting_reserve,
            "activeRollover": 0.0,
            "balance": starting_reserve,
            "currentSlip": None,
            "history": [],
            "streaks": [],
            "equity": [{"date": "opening", "balance": starting_reserve, "status": "opening"}],
        }
        for mode in SLIP_MODES
    }
    return {
        "updatedAt": "",
        "isDemo": False,
        "threshold": _threshold(),
        "currency": config_string("FOOTBOL_CURRENCY", "rollover.currency", "EUR"),
        "baseStake": base_stake,
        "startingReserve": starting_reserve,
        "reserveBalance": starting_reserve,
        "activeRollover": 0.0,
        "balance": starting_reserve,
        "odds": {
            "status": "waiting",
            "provider": config_string("FOOTBOL_ODDS_PROVIDER", "odds.provider", "SportyBet"),
            "reason": "The private daily job has not published today's board yet.",
        },
        "predictions": [],
        "currentSlip": None,
        "history": [],
        "streaks": [],
        "ledgers": empty_ledgers,
    }


def _write_json(output: Path, document: dict[str, Any]) -> None:
    """Replace one public JSON file without exposing a partial document."""
    output.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(document, indent=2) + "\n"
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(serialized)
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(output)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def static_site_data_destinations(output_dir: str | None = None) -> tuple[Path, ...]:
    """Return the public data folders for a normal static-site publish.

    ``web/public/data`` is copied into ``web/out/data`` during a Next.js
    build.  A normal daily job must update both folders afterwards, because it
    deliberately does not rebuild the whole website.  An explicit
    ``output_dir`` is a host-managed target, so it stays the only destination.
    """
    if output_dir:
        return (Path(output_dir),)

    primary = Path(config_string(
        "FOOTBOL_STATIC_DATA_DIR", "publish.static_data_dir", "web/public/data"
    ))
    built_copy = config_string(
        "FOOTBOL_STATIC_OUTPUT_DATA_DIR",
        "publish.static_output_data_dir",
        "",
    )
    destinations = [primary]
    if built_copy:
        built_path = Path(built_copy)
        if built_path != primary:
            destinations.append(built_path)
    return tuple(destinations)


def write_static_site_document(
    filename: str,
    document: dict[str, Any],
    output_dir: str | None = None,
) -> None:
    """Atomically publish one named public document to every static copy.

    The filename is deliberately limited to one file.  A caller cannot use
    this public-data helper to write outside the configured data folders.
    """
    file_path = Path(filename)
    if file_path.name != filename or filename in {"", ".", ".."}:
        raise ValueError("A static public document needs a simple filename.")
    for destination in static_site_data_destinations(output_dir):
        _write_json(destination / filename, document)


def export_web_data(csv_path: str, data_dir: str, output_path: str, target_day: str | None = None) -> dict[str, Any]:
    payload = build_dashboard_payload(csv_path, data_dir, target_day)
    _write_json(Path(output_path), payload)
    return payload


def _public_site_settings() -> dict[str, Any]:
    """Return the deliberately public values from the private environment.

    Contact and donation details identify a real person or payment route.  They
    must not have a fallback in the shared ``config.json`` file, even when that
    file is currently ignored by Git.  This function is the one intentional
    point where the daily job copies those configured public details to the
    static website.
    """
    donations_enabled = os.getenv("FOOTBOL_DONATIONS_ENABLED", "").strip().casefold() in {
        "1", "true", "yes", "on"
    }
    donation = {
        "bankName": os.getenv("FOOTBOL_DONATION_BANK", "").strip(),
        "accountNumber": os.getenv("FOOTBOL_DONATION_ACCOUNT", "").strip(),
        "accountHolder": os.getenv("FOOTBOL_DONATION_HOLDER", "").strip(),
    } if donations_enabled else {
        "bankName": "",
        "accountNumber": "",
        "accountHolder": "",
    }
    return {
        "contactEmail": os.getenv("FOOTBOL_CONTACT_EMAIL", "").strip(),
        "donationsEnabled": donations_enabled,
        "donationUrl": os.getenv("FOOTBOL_DONATION_URL", "").strip() if donations_enabled else "",
        "donation": donation,
    }


def refresh_static_site_settings(output_dir: str | None = None) -> None:
    """Refresh public contact/support settings without changing the daily board."""
    write_static_site_document("site.json", _public_site_settings(), output_dir)


def write_static_site_data(payload: dict[str, Any], output_dir: str | None = None) -> None:
    """Write only safe public data. Private source and credentials never leave the job."""
    write_static_site_document("dashboard.json", payload, output_dir)
    write_static_site_document("site.json", _public_site_settings(), output_dir)


def initialize_static_site_data(output_dir: str | None = None) -> dict[str, Any]:
    """Publish a safe first-run state without calling a data or odds provider."""
    payload = initial_dashboard_payload()
    write_static_site_data(payload, output_dir)
    return payload


def publish_static_data(
    csv_path: str,
    data_dir: str,
    output_dir: str | None = None,
    target_day: str | None = None,
) -> dict[str, Any]:
    """Build the static files that the Next.js frontend fetches."""
    payload = build_dashboard_payload(csv_path, data_dir, target_day)
    write_static_site_data(payload, output_dir)
    return payload
