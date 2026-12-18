"""Create a historical record from completed fixtures.

The record uses the configured generic market odds for every season replay.
This keeps the calculation consistent when old bookmaker prices are absent.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from footbol.config import positive_float, positive_int, string as config_string
from footbol.config import value as config_value
from footbol.league_scope import is_supported_competition
from footbol.metrics import analyze_fixture
from footbol.models import GameRow, ScrapedFixture
from footbol.web_export import static_site_data_destinations, write_static_site_document
from footbol.rollover_store import RolloverStore

DEFAULT_GOALS_MARKET_LINE = 0.5
DEFAULT_HOME_HANDICAP_LINE = 2.0
DEFAULT_MARKET_ODDS = 1.20


def _goals_market_line() -> float:
    return positive_float(
        "FOOTBOL_GOALS_MARKET_LINE", "prediction.goals_market_line", DEFAULT_GOALS_MARKET_LINE,
    )


def _home_handicap_line() -> float:
    return positive_float(
        "FOOTBOL_HOME_HANDICAP_LINE", "prediction.home_handicap_line", DEFAULT_HOME_HANDICAP_LINE,
    )


def _goals_market_id(line: float) -> str:
    return f"{line:g}".replace(".", "")


def _goals_market_label(line: float) -> str:
    return f"Over {line:g} goals"


def _market_odds(market: str) -> float:
    if market == "HOME_HANDICAP":
        new_path, old_path, env = "backtest.generic_odds.home_handicap_odds", "backtest.simulation.home_handicap_odds", "FOOTBOL_BACKTEST_HOME_HANDICAP_ODDS"
    elif market == "HOME_WIN":
        new_path, old_path, env = "backtest.generic_odds.home_win_odds", "backtest.simulation.home_win_odds", "FOOTBOL_BACKTEST_HOME_WIN_ODDS"
    elif market == "HOME_WIN_DRAW":
        new_path, old_path, env = "backtest.generic_odds.home_win_draw_odds", "backtest.simulation.home_win_draw_odds", "FOOTBOL_BACKTEST_HOME_WIN_DRAW_ODDS"
    else:
        new_path, old_path, env = "backtest.generic_odds.goals_odds", "backtest.simulation.goals_odds", "FOOTBOL_BACKTEST_GOALS_ODDS"
    path = new_path if config_value(new_path, None) is not None else old_path
    return round(positive_float(env, path, DEFAULT_MARKET_ODDS), 2)


def _stable_id(*parts: str) -> str:
    value = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(value).hexdigest()[:16]


def _read_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Each fixture needs a non-empty {field}.")
    return value.strip()


def normalise_date(value: object) -> str:
    """Return a completed-fixture date in the one format the replay uses."""

    raw = _read_text(value, "date")[:10]
    for date_format in (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d/%m/%y",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(raw, date_format).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Fixture date is not valid: {raw!r}.")


def _goal_value(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a whole number.")
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a whole number.") from error
    if number < 0:
        raise ValueError(f"{field} cannot be negative.")
    return number


def _goals(row: dict[str, Any]) -> tuple[int, int]:
    home_value = row.get("homeGoals", row.get("home_goals"))
    away_value = row.get("awayGoals", row.get("away_goals"))
    if home_value is not None and away_value is not None:
        return _goal_value(home_value, "homeGoals"), _goal_value(away_value, "awayGoals")

    score = row.get("score")
    if isinstance(score, str):
        pieces = score.replace(":", "-").split("-", 1)
        if len(pieces) == 2:
            return _goal_value(pieces[0].strip(), "score"), _goal_value(pieces[1].strip(), "score")
    raise ValueError("Each fixture needs homeGoals and awayGoals, or score such as '2-1'.")


def _source_document(source_path: Path) -> tuple[str, list[dict[str, Any]], dict[str, str]]:
    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"Could not read historical source file: {source_path}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Historical source file is not valid JSON: {error.msg}") from error

    if isinstance(source, list):
        return "Historical record", source, {}
    if not isinstance(source, dict):
        raise ValueError("Historical source must be a JSON object or a list of fixtures.")
    fixtures = source.get("fixtures")
    if not isinstance(fixtures, list):
        raise ValueError("Historical source needs a fixtures list.")
    season = source.get("season")
    raw_provenance = source.get("provenance", {})
    if not isinstance(raw_provenance, dict):
        raise ValueError("Historical source provenance must be a JSON object.")
    provenance = {
        key: value.strip()
        for key, value in raw_provenance.items()
        if key in {"provider", "licence", "termsUrl"} and isinstance(value, str) and value.strip()
    }
    return (
        season.strip() if isinstance(season, str) and season.strip() else "Historical record",
        fixtures,
        provenance,
    )


def _normalise_fixtures(source_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    fixtures: list[dict[str, Any]] = []
    ignored = 0
    for index, raw in enumerate(source_rows):
        if not isinstance(raw, dict):
            raise ValueError(f"Fixture {index + 1} must be a JSON object.")
        competition = _read_text(raw.get("competition"), "competition")
        if not is_supported_competition(competition):
            ignored += 1
            continue
        home = _read_text(raw.get("home"), "home")
        away = _read_text(raw.get("away"), "away")
        if home.casefold() == away.casefold():
            raise ValueError("A fixture cannot use the same home and away team.")
        home_goals, away_goals = _goals(raw)
        fixture_id = raw.get("id")
        if not isinstance(fixture_id, str) or not fixture_id.strip():
            fixture_id = _stable_id(competition, normalise_date(raw.get("date")), home, away, str(index))
        fixtures.append(
            {
                "id": fixture_id.strip(),
                "date": normalise_date(raw.get("date")),
                "competition": competition,
                "home": home,
                "away": away,
                "homeGoals": home_goals,
                "awayGoals": away_goals,
                "order": index,
            }
        )
    fixtures.sort(key=lambda item: (item["date"], item["order"]))
    return fixtures, ignored


def _team_history(rows: list[GameRow], team: str) -> list[GameRow]:
    """Return known team rows newest first, as the live form code expects."""

    return [row for row in reversed(rows) if row.home == team or row.away == team]


def _fixture_h2h(rows: list[GameRow], home: str, away: str) -> list[GameRow]:
    """Return prior pair meetings in date order, as the H2H code expects."""

    return [
        row
        for row in rows
        if (row.home == home and row.away == away) or (row.home == away and row.away == home)
    ]


def _competition_meta(competition: str) -> tuple[str, str]:
    country, separator, division = competition.partition(" - ")
    return country, division if separator else competition


def _prediction(
    fixture: dict[str, Any],
    *,
    market: str,
    pick: str,
    score_label: str,
    score: float,
    won: bool,
    market_line: float | None = None,
) -> dict[str, Any]:
    country, division = _competition_meta(fixture["competition"])
    if market == "HOME_HANDICAP":
        # Keep the compact historical ID used by the first replay format.
        # The market field and pick still state the actual +2 handicap.
        suffix = "home-win"
    elif market == "HOME_WIN":
        suffix = "home-win"
    elif market == "HOME_WIN_DRAW":
        suffix = "home-win-draw"
    else:
        suffix = f"over-{_goals_market_id(market_line or _goals_market_line())}-goals"
    result = {
        "id": f"{fixture['id']}-{suffix}",
        "fixtureId": fixture["id"],
        "date": fixture["date"],
        "home": fixture["home"],
        "away": fixture["away"],
        "competition": fixture["competition"],
        "country": country,
        "division": division,
        "market": market,
        "pick": pick,
        "scoreLabel": score_label,
        "score": round(score, 1),
        "won": won,
        "odds": _market_odds(market),
        "oddsSource": "configured market odds",
    }
    if market_line is not None:
        result["marketLine"] = market_line
    return result


def _market_summary(predictions: list[dict[str, Any]], market: str) -> dict[str, float | int]:
    selected = [prediction for prediction in predictions if prediction["market"] == market]
    hits = sum(1 for prediction in selected if prediction["won"])
    return {
        "predictions": len(selected),
        "hits": hits,
        "hitRate": round((hits / len(selected)) * 100, 1) if selected else 0.0,
    }


def _historical_slip_options(predictions: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Choose one market per fixture for each rollover selection mode.

    A fixture can qualify for both markets, but a historical slip uses only one
    market from a fixture.  The modes therefore remain useful as selection
    views while the replay stays honest about missing historical odds.
    """
    if not predictions:
        return {"minimum": [], "maximum": [], "balanced": []}
    pool_size = positive_int("FOOTBOL_SLIP_CANDIDATE_POOL", "slip.candidate_pool", 20)
    maximum_legs = positive_int("FOOTBOL_SLIP_MAXIMUM_LEGS", "slip.maximum_legs", 8)
    balanced_legs = positive_int("FOOTBOL_SLIP_BALANCED_TARGET_LEGS", "slip.balanced_target_legs", 3)
    ranked = sorted(predictions, key=lambda item: (-float(item["score"]), str(item["id"])))[:pool_size]
    one_per_fixture: dict[str, dict[str, Any]] = {}
    for prediction in ranked:
        current = one_per_fixture.get(str(prediction["fixtureId"]))
        if current is None or (float(prediction["score"]), str(prediction["id"])) > (
            float(current["score"]), str(current["id"])
        ):
            one_per_fixture[str(prediction["fixtureId"])] = prediction
    ordered = sorted(one_per_fixture.values(), key=lambda item: (-float(item["score"]), str(item["id"])))
    minimum_target = positive_float(
        "FOOTBOL_MINIMUM_COMBINED_ODDS", "slip.minimum_combined_odds", 1.18
    )
    minimum: list[dict[str, Any]] = []
    combined = 1.0
    for prediction in ordered:
        minimum.append(prediction)
        combined *= float(prediction["odds"])
        if combined >= minimum_target:
            break
    return {
        "minimum": minimum,
        "maximum": ordered[:maximum_legs],
        "balanced": ordered[:balanced_legs],
    }


def _historical_slip(
    date: str,
    mode: str,
    selections: list[dict[str, Any]],
    *,
    stake: float,
    balance_before: float,
    balance_after: float,
    payout: float,
    stake_source: str,
) -> dict[str, Any]:
    outcomes = [{"pickId": item["id"], "won": bool(item["won"])} for item in selections]
    from math import prod
    combined_odds = round(max(1.0, prod(float(item["odds"]) for item in selections)), 2)
    return {
        "id": _stable_id("historical-result-slip", date, mode),
        "date": date,
        "mode": mode,
        "legs": len(selections),
        "averageScore": round(sum(float(item["score"]) for item in selections) / len(selections), 1),
        "combinedOdds": combined_odds,
        "stake": round(stake, 2),
        "potentialPayout": round(stake * combined_odds, 2),
        "payout": round(payout, 2),
        "balanceBefore": round(balance_before, 2),
        "balanceAfter": round(balance_after, 2),
        "stakeSource": stake_source,
        "oddsSource": "configured market odds",
        # Keep this field for older data readers.  The web app does not show
        # it, and the public wording is simply "History".
        "oddsIsSimulated": True,
        "status": "won" if all(item["won"] for item in selections) else "lost",
        "selections": selections,
        "outcomes": outcomes,
    }


def _historical_slip_summary(slips: list[dict[str, Any]]) -> dict[str, dict[str, float | int]]:
    summary: dict[str, dict[str, float | int]] = {}
    for mode in ("minimum", "maximum", "balanced"):
        selected = [item for item in slips if item["mode"] == mode]
        wins = sum(1 for item in selected if item["status"] == "won")
        summary[mode] = {
            "slips": len(selected),
            "wins": wins,
            "winRate": round((wins / len(selected)) * 100, 1) if selected else 0.0,
        }
    return summary


def build_historical_replay(source_file: str | Path) -> dict[str, Any]:
    """Build a result-only historic replay from a private completed-fixtures file."""

    source_path = Path(source_file)
    season, source_rows, provenance = _source_document(source_path)
    fixtures, ignored = _normalise_fixtures(source_rows)
    if not fixtures:
        raise ValueError("The source has no completed fixtures in the configured competition scope.")

    threshold = positive_float("FOOTBOL_THRESHOLD", "prediction.threshold", 80.0)
    goals_market_line = _goals_market_line()
    home_handicap_line = _home_handicap_line()
    previous_by_competition: dict[str, list[GameRow]] = defaultdict(list)
    predictions: list[dict[str, Any]] = []
    predictions_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)

    position = 0
    while position < len(fixtures):
        date = fixtures[position]["date"]
        end = position
        while end < len(fixtures) and fixtures[end]["date"] == date:
            end += 1

        # Score every game on this date before adding any result from it. This
        # prevents an earlier kick-off from leaking into a later same-day pick.
        for fixture in fixtures[position:end]:
            previous = previous_by_competition[fixture["competition"]]
            home_id = _stable_id(fixture["competition"], fixture["home"])
            away_id = _stable_id(fixture["competition"], fixture["away"])
            historical_fixture = ScrapedFixture(
                fixture_url="",
                match_day=fixture["date"].replace("-", "/"),
                home_team_url="",
                away_team_url="",
                home_name=fixture["home"],
                away_name=fixture["away"],
                comp=fixture["competition"],
                fixture_id=fixture["id"],
                home_team_id=home_id,
                away_team_id=away_id,
                home_history=_team_history(previous, fixture["home"]),
                away_history=_team_history(previous, fixture["away"]),
                h2h_rows=_fixture_h2h(previous, fixture["home"], fixture["away"]),
            )
            analysis = analyze_fixture(historical_fixture)
            if analysis.win_percent >= threshold:
                for market, pick, won, market_line in (
                    (
                        "HOME_HANDICAP",
                        f"Home +{home_handicap_line:g} handicap",
                        fixture["homeGoals"] + home_handicap_line > fixture["awayGoals"],
                        home_handicap_line,
                    ),
                    (
                        "HOME_WIN",
                        "Home team to win",
                        fixture["homeGoals"] > fixture["awayGoals"],
                        None,
                    ),
                    (
                        "HOME_WIN_DRAW",
                        "Home team to win or draw",
                        fixture["homeGoals"] >= fixture["awayGoals"],
                        None,
                    ),
                ):
                    prediction = _prediction(
                        fixture,
                        market=market,
                        pick=pick,
                        score_label="Win score",
                        score=analysis.win_percent,
                        won=won,
                        market_line=market_line,
                    )
                    predictions.append(prediction)
                    predictions_by_date[date].append(prediction)
            if analysis.goal_percent >= threshold:
                prediction = _prediction(
                        fixture,
                    market="OVER_05_GOALS",
                        pick=_goals_market_label(goals_market_line),
                        score_label="Goals score",
                        score=analysis.goal_percent,
                        won=(fixture["homeGoals"] + fixture["awayGoals"]) >= 1,
                        market_line=goals_market_line,
                    )
                predictions.append(prediction)
                predictions_by_date[date].append(prediction)

        for fixture in fixtures[position:end]:
            previous_by_competition[fixture["competition"]].append(
                GameRow(
                    home=fixture["home"],
                    away=fixture["away"],
                    score=f"{fixture['homeGoals']}-{fixture['awayGoals']}",
                    goal_diff=fixture["homeGoals"] - fixture["awayGoals"],
                    date=fixture["date"],
                )
            )
        position = end

    hits = sum(1 for prediction in predictions if prediction["won"])
    base_stake = positive_float("FOOTBOL_BASE_STAKE", "rollover.base_stake", 100.0)
    starting_reserve = positive_float("FOOTBOL_STARTING_RESERVE", "rollover.starting_reserve", 1000.0)
    mode_slips: dict[str, list[dict[str, Any]]] = {"minimum": [], "maximum": [], "balanced": []}
    max_streak_slips = positive_int(
        "FOOTBOL_MAX_STREAK_SLIPS", "rollover.max_streak_slips", 4
    )
    mode_state: dict[str, dict[str, float | int]] = {
        mode: {"reserve": starting_reserve, "active": 0.0, "streak_slips": 0} for mode in mode_slips
    }
    from math import prod
    for date in sorted(predictions_by_date):
        options = _historical_slip_options(predictions_by_date[date])
        for mode, selections in options.items():
            if not selections:
                continue
            state = mode_state[mode]
            before = state["reserve"] + state["active"]
            if state["active"] > 0 and state["streak_slips"] >= max_streak_slips:
                state["reserve"] += state["active"]
                state["active"] = 0.0
                state["streak_slips"] = 0
            if state["active"] > 0:
                stake = state["active"]
                state["active"] = 0.0
                stake_source = "rollover"
            else:
                stake = min(base_stake, state["reserve"])
                state["reserve"] -= stake
                stake_source = "reserve"
            odds = max(1.0, prod(float(item["odds"]) for item in selections))
            won = all(bool(item["won"]) for item in selections)
            payout = round(stake * odds, 2) if won else 0.0
            if won:
                state["active"] = payout
                state["streak_slips"] += 1
            else:
                state["active"] = 0.0
                state["streak_slips"] = 0
            after = state["reserve"] + state["active"]
            mode_slips[mode].append(_historical_slip(
                date, mode, selections, stake=stake, balance_before=before,
                balance_after=after, payout=payout, stake_source=stake_source,
            ))
    historical_slips = [slip for mode in ("minimum", "maximum", "balanced") for slip in mode_slips[mode]]
    # Keep the four-slip rollover boundary in the public historical record.
    # A new streak starts after a loss or after the configured maximum length.
    for mode, slips in mode_slips.items():
        streak_number = 1
        streak_id: str | None = None
        streak_start: str | None = None
        streak_length = 0
        for slip in sorted(slips, key=lambda item: item["date"]):
            if streak_id is None or streak_length >= max_streak_slips:
                streak_id = f"{mode}-streak-{streak_number}"
                streak_number += 1
                streak_start = slip["date"]
                streak_length = 0
            slip["streakId"] = streak_id
            slip["streakStartDate"] = streak_start
            streak_length += 1
            if slip.get("status") == "lost":
                streak_id = None
                streak_start = None
                streak_length = 0
    continuation_path = (
        "backtest.generic_odds.continuation_mode"
        if config_value("backtest.generic_odds.continuation_mode", None) is not None
        else "backtest.simulation.continuation_mode"
    )
    continuation_mode = config_string("FOOTBOL_BACKTEST_CONTINUATION_MODE", continuation_path, "balanced")
    if continuation_mode not in mode_state:
        continuation_mode = "balanced"
    continuation = mode_state[continuation_mode]
    mode_ledgers = {
        mode: {
            "currency": config_string("FOOTBOL_CURRENCY", "rollover.currency", "EUR"),
            "baseStake": round(base_stake, 2),
            "startingReserve": round(starting_reserve, 2),
            "endingReserve": round(state["reserve"], 2),
            "endingRollover": round(state["active"], 2),
            "endingBalance": round(state["reserve"] + state["active"], 2),
            "slips": len(mode_slips[mode]),
        }
        for mode, state in mode_state.items()
    }
    return {
        "version": 4,
        "label": config_string(
            "FOOTBOL_BACKTEST_LABEL", "backtest.label", "Historical record"
        ),
        "generatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "season": season,
        "provenance": provenance,
        "scope": "Past-result accuracy and rollover history from completed fixtures.",
        "period": {"start": fixtures[0]["date"], "end": fixtures[-1]["date"]},
        "threshold": threshold,
        "goalsMarketLine": goals_market_line,
        "homeHandicapLine": home_handicap_line,
        "sourceFixtures": len(source_rows),
        "ignoredFixtures": ignored,
        "fixtures": len(fixtures),
        "totalPredictions": len(predictions),
        "hits": hits,
        "hitRate": round((hits / len(predictions)) * 100, 1) if predictions else 0.0,
        "markets": {
            "HOME_HANDICAP": _market_summary(predictions, "HOME_HANDICAP"),
            "HOME_WIN": _market_summary(predictions, "HOME_WIN"),
            "HOME_WIN_DRAW": _market_summary(predictions, "HOME_WIN_DRAW"),
            "OVER_05_GOALS": _market_summary(predictions, "OVER_05_GOALS"),
        },
        "predictions": predictions,
        "historicalSlips": historical_slips,
        "historicalSlipSummary": _historical_slip_summary(historical_slips),
        "modeLedgers": mode_ledgers,
        "ledger": {
            "currency": config_string("FOOTBOL_CURRENCY", "rollover.currency", "EUR"),
            "baseStake": round(base_stake, 2),
            "startingReserve": round(starting_reserve, 2),
            "assumedOdds": {
                "HOME_HANDICAP": _market_odds("HOME_HANDICAP"),
                "HOME_WIN": _market_odds("HOME_WIN"),
                "HOME_WIN_DRAW": _market_odds("HOME_WIN_DRAW"),
                "OVER_05_GOALS": _market_odds("OVER_05_GOALS"),
            },
            "oddsSource": "configured market odds",
            "continuationMode": continuation_mode,
            "maxStreakSlips": max_streak_slips,
            "endingReserve": round(continuation["reserve"], 2),
            "endingRollover": round(continuation["active"], 2),
            "endingBalance": round(continuation["reserve"] + continuation["active"], 2),
            "seededToLiveLedger": False,
        },
        # Legacy reader compatibility.  New code must use `ledger`; this
        # object is not rendered in the user interface.
        "simulation": {
            "oddsIsSimulated": True,
            "oddsSource": "configured historical simulation",
            "seededToLiveLedger": False,
        },
    }


def seed_rollover_ledger(payload: dict[str, Any], data_dir: str | Path) -> dict[str, Any]:
    """Copy one historical mode into an empty live ledger, once.

    This is explicit and safe: an existing ledger is never overwritten. The
    next daily job can then continue from the historical reserve and rollover.
    """
    ledger = payload.get("ledger") or payload.get("simulation")
    if not isinstance(ledger, dict):
        raise ValueError("Historical record has no ledger section to seed.")
    mode = str(ledger.get("continuationMode", "balanced"))
    slips = [item for item in payload.get("historicalSlips", []) if item.get("mode") == mode]
    if not slips:
        raise ValueError(f"Replay has no {mode} historical slips to seed.")
    root = Path(data_dir)
    store = RolloverStore(
        root / "rollover.sqlite3", root / "rollover_history.json",
        float(ledger["baseStake"]), float(ledger["startingReserve"]),
    )
    history = store.load()
    if history.get("slips"):
        raise ValueError("Live rollover ledger is not empty. Refusing to overwrite it.")
    next_streak = 1
    active_streak: str | None = None
    streak_start: str | None = None
    for slip in sorted(slips, key=lambda item: item["date"]):
        if active_streak is None:
            active_streak = f"streak-{next_streak}"
            next_streak += 1
            streak_start = slip["date"]
        slip["historical"] = True
        slip["streakId"] = active_streak
        slip["streakStartDate"] = streak_start
        slip["publishedAt"] = slip["date"] + "T00:00:00Z"
        if slip.get("status") == "lost":
            active_streak = None
            streak_start = None
    history.update({
        "baseStake": float(ledger["baseStake"]),
        "startingReserve": float(ledger["startingReserve"]),
        "reserveBalance": float(ledger["endingReserve"]),
        "activeRollover": float(ledger["endingRollover"]),
        "activeStreakId": active_streak,
        "nextStreakNumber": next_streak,
        "slips": slips,
    })
    store.save(history)
    ledger["seededToLiveLedger"] = True
    legacy_simulation = payload.get("simulation")
    if isinstance(legacy_simulation, dict):
        legacy_simulation["seededToLiveLedger"] = True
    return history


def export_historical_replay(
    source_file: str | Path,
    output_file: str | Path | None = None,
) -> dict[str, Any]:
    """Create the public replay JSON with an atomic file replacement."""

    payload = build_historical_replay(source_file)
    # Keep legacy fields in the in-memory builder for older callers, but do
    # not publish internal implementation labels to site visitors.
    public_payload = json.loads(json.dumps(payload))
    public_payload.pop("simulation", None)
    for slip in public_payload.get("historicalSlips", []):
        if isinstance(slip, dict):
            slip.pop("oddsIsSimulated", None)
    configured_output = config_string(
        "FOOTBOL_BACKTEST_OUTPUT_FILE", "backtest.output_file", ""
    )
    requested_output = Path(output_file or configured_output) if output_file or configured_output else None
    default_output = static_site_data_destinations()[0] / "backtest.json"

    # Writing to the normal source data folder means this is a normal static
    # publish.  Mirror it into web/out/data as well, so no extra site build is
    # needed after a historical report is generated.
    if requested_output is None or requested_output == default_output:
        write_static_site_document("backtest.json", public_payload)
    else:
        requested_output.parent.mkdir(parents=True, exist_ok=True)
        temporary = requested_output.with_name(f"{requested_output.name}.tmp")
        temporary.write_text(json.dumps(public_payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(requested_output)
    return public_payload
