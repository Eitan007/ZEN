"""Small, private SportyBet odds-feed adapter.

SportyBet pages can change their HTML and often render data in the browser.
The daily job therefore accepts either a saved scrape or a URL.  Both are
normalised to the same event shape used by the exporter.  A saved scrape is
recommended for repeatable runs and for testing.
"""

from __future__ import annotations

import json
import re
from typing import Any


def _events_from_document(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        return [item for item in document if isinstance(item, dict)]
    if not isinstance(document, dict):
        return []
    for key in ("events", "matches", "fixtures", "data"):
        value = document.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            nested = _events_from_document(value)
            if nested:
                return nested
    return []


def _price(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 1 else None


def _normalise_event(item: dict[str, Any]) -> dict[str, Any] | None:
    home = item.get("home_team") or item.get("homeTeam") or item.get("home")
    away = item.get("away_team") or item.get("awayTeam") or item.get("away")
    if not isinstance(home, str) or not isinstance(away, str) or not home.strip() or not away.strip():
        return None
    home = home.strip()
    away = away.strip()
    if isinstance(item.get("bookmakers"), list):
        # Already in the Odds API-compatible shape.  The exporter only uses
        # the market names and does not care which provider created them.
        return {
            **item,
            "home_team": home,
            "away_team": away,
            "sport_key": item.get("sport_key", "soccer_sportybet"),
        }

    handicap = _price(
        item.get("home_handicap_odds")
        or item.get("homeHandicapOdds")
        or item.get("handicap_odds")
    )
    home_win = _price(
        item.get("home_win_odds")
        or item.get("homeWinOdds")
        or item.get("match_winner_home_odds")
    )
    home_win_draw = _price(
        item.get("home_win_draw_odds")
        or item.get("homeWinDrawOdds")
        or item.get("home_or_draw_odds")
        or item.get("homeOrDrawOdds")
        or item.get("double_chance_home_draw_odds")
    )
    over05 = _price(
        item.get("over_0_5_odds")
        or item.get("over05Odds")
        or item.get("over_goals_odds")
    )
    markets: list[dict[str, Any]] = []
    if home_win is not None:
        markets.append({
            "key": "h2h",
            "outcomes": [{"name": home, "price": home_win}],
        })
    if home_win_draw is not None:
        markets.append({
            "key": "double_chance",
            "outcomes": [{"name": "Home or Draw", "price": home_win_draw}],
        })
    if handicap is not None:
        markets.append({
            "key": "home_handicap",
            "outcomes": [{"name": home, "point": 2.0, "price": handicap}],
        })
    if over05 is not None:
        markets.append({
            "key": "totals",
            "outcomes": [{"name": "Over", "point": 0.5, "price": over05}],
        })
    if not markets:
        return None
    return {
        "sport_key": "soccer_sportybet",
        "home_team": home,
        "away_team": away,
        "commence_time": item.get("commence_time") or item.get("commenceTime") or item.get("date"),
        "bookmakers": [{
            "key": "sportybet",
            "title": item.get("bookmaker") or "SportyBet",
            "markets": markets,
        }],
    }


def normalise_events(document: Any) -> list[dict[str, Any]]:
    """Convert JSON or a JSON-like scrape to provider-neutral events."""
    return [event for item in _events_from_document(document) if (event := _normalise_event(item))]


def parse_html(document: str) -> list[dict[str, Any]]:
    """Parse a simple exported SportyBet HTML scrape.

    The attributes are intentionally explicit.  A scraper can create them
    from SportyBet's rendered cards without depending on fragile class names:
    ``data-home-team``, ``data-away-team``, ``data-home-win-odds``,
    ``data-home-win-draw-odds``, ``data-handicap-home-odds`` and
    ``data-over-0-5-odds``.
    """
    tag_pattern = re.compile(r'<[^>]+>', re.I)
    attr = lambda name: re.compile(rf'{name}=["\']([^"\']+)["\']', re.I)
    home_attr = attr("data-home-team")
    away_attr = attr("data-away-team")
    handicap_attr = attr("data-handicap-home-odds")
    home_win_attr = attr("data-home-win-odds")
    home_win_draw_attr = attr("data-home-win-draw-odds")
    home_or_draw_attr = attr("data-home-or-draw-odds")
    over_attr = attr("data-over-0-5-odds")
    events = []
    for tag in tag_pattern.findall(document):
        home_match = home_attr.search(tag)
        away_match = away_attr.search(tag)
        if not home_match or not away_match:
            continue
        handicap_match = handicap_attr.search(tag)
        home_win_match = home_win_attr.search(tag)
        home_win_draw_match = home_win_draw_attr.search(tag) or home_or_draw_attr.search(tag)
        over_match = over_attr.search(tag)
        home, away = home_match.group(1), away_match.group(1)
        handicap = handicap_match.group(1) if handicap_match else ""
        over05 = over_match.group(1) if over_match else ""
        item = {"home_team": home, "away_team": away}
        if handicap:
            item["home_handicap_odds"] = handicap
        if home_win_match:
            item["home_win_odds"] = home_win_match.group(1)
        if home_win_draw_match:
            item["home_win_draw_odds"] = home_win_draw_match.group(1)
        if over05:
            item["over_0_5_odds"] = over05
        event = _normalise_event(item)
        if event:
            events.append(event)
    return events


def parse_payload(payload: bytes) -> list[dict[str, Any]]:
    text = payload.decode("utf-8", errors="replace")
    try:
        return normalise_events(json.loads(text))
    except json.JSONDecodeError:
        # Some site exports put the useful JSON inside a script tag.
        for candidate in re.findall(r'<script[^>]*>(.*?)</script>', text, re.I | re.S):
            try:
                events = normalise_events(json.loads(candidate.strip()))
            except json.JSONDecodeError:
                continue
            if events:
                return events
        return parse_html(text)
