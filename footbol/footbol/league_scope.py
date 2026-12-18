"""Competition-name helpers.

The source competition label must match one configured label after basic
normalisation. Set FOOTBOL_COMPETITIONS to semicolon-separated source labels
if it uses different words. The scraper may also keep unknown competition
labels, so it can ingest every fixture shown for a day.
"""

from __future__ import annotations

import unicodedata

from footbol.config import string_list


DEFAULT_COMPETITIONS = (
    "England - Premier League",
    "England - Championship",
    "Spain - Primera División",
    "Spain - Segunda División",
    "Italy - Serie A",
    "Italy - Serie B",
    "Germany - Bundesliga",
    "Germany - 2. Bundesliga",
    "France - Ligue 1",
    "France - Ligue 2",
    "Brazil - Serie A",
    "Brazil - Serie B",
    "Argentina - Primera División",
    "Argentina - Primera Nacional",
    "Chile - Primera División",
    "Chile - Primera B",
    "England - FA Cup",
    "Spain - Copa del Rey",
    "Italy - Coppa Italia",
    "Germany - DFB-Pokal",
    "France - Coupe de France",
    "Brazil - Copa do Brasil",
    "Argentina - Copa Argentina",
    "Chile - Copa Chile",
)


def _normalise(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(
        character.casefold()
        for character in decomposed
        if character.isalnum() and not unicodedata.combining(character)
    )


def configured_competitions() -> tuple[str, ...]:
    return string_list("FOOTBOL_COMPETITIONS", "competitions.supported", DEFAULT_COMPETITIONS, ";")


def _competition_parts(value: str) -> set[str]:
    """Return the country and league words, independent of their order."""

    return {
        _normalise(part)
        for part in value.replace("—", "-").replace(":", "-").split("-")
        if _normalise(part)
    }


def _matches_configured_name(source: str, configured: str) -> bool:
    source_normal = _normalise(source)
    configured_normal = _normalise(configured)
    excluded_words = ("women", "female", "u19", "u20", "u21", "u23", "youth", "reserve")
    if any(_normalise(word) in source_normal for word in excluded_words):
        return False
    if source_normal == configured_normal:
        return True

    # The current source writes headings such as "Premier League ENGLAND"
    # and "ENGLAND: Premier League".  The configuration writes
    # "England - Premier League".  In all three forms, the two name parts
    # are the same.
    source_parts = _competition_parts(source)
    configured_parts = _competition_parts(configured)
    if source_parts == configured_parts:
        return True

    # Date-page headings can have no separator, for example
    # "Premier League ENGLAND". Match both configured name parts then.
    configured_words = [part.strip() for part in configured.split("-") if part.strip()]
    if len(configured_words) >= 2:
        country = _normalise(configured_words[0])
        league = _normalise("-".join(configured_words[1:]))
        if country and league and country in source_normal and league in source_normal:
            return True

    aliases = {
        _normalise("Spain - Primera División"): {
            _normalise("Spain - LaLiga"),
            _normalise("Spain - La Liga"),
        },
        _normalise("Argentina - Primera División"): {
            _normalise("Argentina - Liga Profesional"),
            _normalise("Argentina - Liga Profesional Argentina"),
        },
        _normalise("Spain - Segunda División"): {
            _normalise("Spain - LaLiga 2"), _normalise("Spain - Segunda"),
        },
        _normalise("Germany - 2. Bundesliga"): {
            _normalise("Germany - Bundesliga 2"),
        },
    }
    return source_normal in aliases.get(configured_normal, set())


def canonical_competition(competition: str) -> str:
    """Return the configured competition name for a source label, if known."""

    for configured in configured_competitions():
        if _matches_configured_name(competition, configured):
            return configured
    return ""


def is_supported_competition(competition: str) -> bool:
    return bool(canonical_competition(competition))
