"""Turn completed result CSV files into private historical record input."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from footbol.backtest import normalise_date
from footbol.league_scope import is_supported_competition


_DATE_KEYS = ("date",)
_HOME_KEYS = ("hometeam", "home", "home_team")
_AWAY_KEYS = ("awayteam", "away", "away_team")
_HOME_GOAL_KEYS = ("fthg", "hg", "homegoals", "home_goals", "home_score")
_AWAY_GOAL_KEYS = ("ftag", "ag", "awaygoals", "away_goals", "away_score")
_SEASON_KEYS = ("season", "year")
_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
_DOWNLOAD_CHUNK_BYTES = 64 * 1024


def _value(row: dict[str, str | None], names: Iterable[str]) -> str | None:
    """Find a CSV value by a supported, case-insensitive column name."""

    normalised = {
        key.strip().casefold(): (value or "").strip()
        for key, value in row.items()
        if isinstance(key, str)
    }
    for name in names:
        if name in normalised:
            return normalised[name]
    return None


def _goal(value: str, location: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise ValueError(f"{location} has an invalid whole-number score.") from error
    if number < 0:
        raise ValueError(f"{location} has a negative score.")
    return number


def _read_manifest(path: Path) -> tuple[str, list[dict[str, Any]], dict[str, str]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"Could not read source manifest: {path}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Source manifest is not valid JSON: {error.msg}") from error

    if not isinstance(document, dict):
        raise ValueError("Source manifest must be a JSON object.")
    sources = document.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("Source manifest needs a non-empty sources list.")
    season = document.get("season")
    raw_provenance = document.get("provenance", {})
    if not isinstance(raw_provenance, dict):
        raise ValueError("Source manifest provenance must be a JSON object.")
    provenance: dict[str, str] = {}
    for key in ("provider", "licence", "termsUrl"):
        value = raw_provenance.get(key)
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Source manifest provenance {key} must be non-empty text.")
            provenance[key] = value.strip()
    return (
        season.strip() if isinstance(season, str) and season.strip() else "Historical record",
        sources,
        provenance,
    )


def _source_path(manifest_path: Path, relative_file: str) -> Path:
    """Return a result-file path that remains inside the manifest folder."""

    candidate = Path(relative_file)
    if candidate.is_absolute():
        raise ValueError("A source file path must be relative to the source manifest.")
    root = manifest_path.parent.resolve()
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise ValueError("A source file path cannot leave the source manifest folder.") from error
    return resolved


def _download_url(url: str, destination: Path) -> int:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("A historical result download URL must be a complete HTTPS URL.")

    request = Request(
        url,
        headers={"User-Agent": "Goal-Rollover/1.0 historical-result-import"},
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.download")
    written = 0
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 - URL is manifest controlled.
            status = getattr(response, "status", 200)
            if status != 200:
                raise ValueError(f"The result source returned HTTP {status}.")
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or not final_url.netloc:
                raise ValueError("The result source redirected away from HTTPS.")
            with temporary.open("wb") as output:
                while True:
                    chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > _MAX_DOWNLOAD_BYTES:
                        raise ValueError("The result source is larger than the 25 MB safety limit.")
                    output.write(chunk)
        if not written:
            raise ValueError("The result source returned an empty file.")
        temporary.replace(destination)
    except (HTTPError, URLError, OSError) as error:
        temporary.unlink(missing_ok=True)
        raise ValueError(f"Could not download result source: {error}") from error
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return written


def download_historical_results(manifest_file: str | Path) -> dict[str, int | str]:
    """Download manifest result files from approved HTTPS result sources.

    The manifest deliberately supplies the URLs. This code does not choose or
    scrape a provider, because the operator must confirm that they may use the
    provider's data in this product.
    """

    manifest_path = Path(manifest_file)
    season, sources, _ = _read_manifest(manifest_path)
    downloaded = 0
    skipped_without_url = 0
    total_bytes = 0

    for index, source in enumerate(sources, start=1):
        if not isinstance(source, dict):
            raise ValueError(f"Source {index} must be a JSON object.")
        competition = source.get("competition")
        relative_file = source.get("file")
        url = source.get("url")
        if not isinstance(competition, str) or not competition.strip():
            raise ValueError(f"Source {index} needs a competition name.")
        if not is_supported_competition(competition.strip()):
            raise ValueError(f"Source {index} is outside the configured scope: {competition}.")
        if not isinstance(relative_file, str) or not relative_file.strip():
            raise ValueError(f"Source {index} needs a CSV file path.")
        if url is None or (isinstance(url, str) and not url.strip()):
            skipped_without_url += 1
            continue
        if not isinstance(url, str):
            raise ValueError(f"Source {index} has an invalid result URL.")
        total_bytes += _download_url(url.strip(), _source_path(manifest_path, relative_file.strip()))
        downloaded += 1

    return {
        "season": season,
        "downloaded": downloaded,
        "skippedWithoutUrl": skipped_without_url,
        "bytes": total_bytes,
    }


def _read_source(
    path: Path,
    competition: str,
    row_season: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    try:
        handle = path.open(encoding="utf-8-sig", newline="")
    except OSError as error:
        raise ValueError(f"Could not read completed result file: {path}") from error

    fixtures: list[dict[str, Any]] = []
    skipped = 0
    with handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no CSV header row.")
        for line_number, row in enumerate(reader, start=2):
            if not row or not any((value or "").strip() for value in row.values()):
                continue
            if row_season is not None:
                source_season = _value(row, _SEASON_KEYS)
                if source_season != row_season:
                    continue
            date = _value(row, _DATE_KEYS)
            home = _value(row, _HOME_KEYS)
            away = _value(row, _AWAY_KEYS)
            home_goals = _value(row, _HOME_GOAL_KEYS)
            away_goals = _value(row, _AWAY_GOAL_KEYS)
            location = f"{path}:{line_number}"
            if date is None or home is None or away is None:
                raise ValueError(
                    f"{location} needs Date, HomeTeam, and AwayTeam columns."
                )
            if not date or not home or not away:
                raise ValueError(f"{location} has an empty date or team name.")
            if home_goals is None or away_goals is None:
                raise ValueError(f"{location} needs FTHG and FTAG score columns.")
            if not home_goals and not away_goals:
                skipped += 1
                continue
            if not home_goals or not away_goals:
                raise ValueError(f"{location} has only one completed score.")
            fixtures.append(
                {
                    "competition": competition,
                    "date": normalise_date(date),
                    "home": home,
                    "away": away,
                    "homeGoals": _goal(home_goals, location),
                    "awayGoals": _goal(away_goals, location),
                }
            )
    return fixtures, skipped


def import_historical_results(
    manifest_file: str | Path,
    output_file: str | Path,
) -> dict[str, int | str]:
    """Create one private JSON file from a manifest of completed result CSVs."""

    manifest_path = Path(manifest_file)
    season, sources, provenance = _read_manifest(manifest_path)
    fixtures: list[dict[str, Any]] = []
    skipped_incomplete = 0
    duplicates = 0
    known: dict[tuple[str, str, str, str], tuple[int, int]] = {}

    for index, source in enumerate(sources, start=1):
        if not isinstance(source, dict):
            raise ValueError(f"Source {index} must be a JSON object.")
        competition = source.get("competition")
        relative_file = source.get("file")
        if not isinstance(competition, str) or not competition.strip():
            raise ValueError(f"Source {index} needs a competition name.")
        competition = competition.strip()
        if not is_supported_competition(competition):
            raise ValueError(f"Source {index} is outside the configured scope: {competition}.")
        if not isinstance(relative_file, str) or not relative_file.strip():
            raise ValueError(f"Source {index} needs a CSV file path.")

        row_season = source.get("rowSeason")
        if row_season is not None and (
            not isinstance(row_season, str) or not row_season.strip()
        ):
            raise ValueError(f"Source {index} rowSeason must be non-empty text.")

        source_path = _source_path(manifest_path, relative_file)
        rows, skipped = _read_source(
            source_path,
            competition,
            row_season.strip() if isinstance(row_season, str) else None,
        )
        skipped_incomplete += skipped
        for fixture in rows:
            key = (
                fixture["competition"],
                fixture["date"],
                fixture["home"].casefold(),
                fixture["away"].casefold(),
            )
            score = (fixture["homeGoals"], fixture["awayGoals"])
            old_score = known.get(key)
            if old_score is not None:
                if old_score != score:
                    raise ValueError(f"Duplicate fixture has different scores: {fixture['home']} v {fixture['away']}.")
                duplicates += 1
                continue
            known[key] = score
            fixtures.append(fixture)

    fixtures.sort(key=lambda item: (item["date"], item["competition"], item["home"], item["away"]))
    destination = Path(output_file)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.tmp")
    temporary.write_text(
        json.dumps(
            {
                "season": season,
                "provenance": provenance,
                "fixtures": fixtures,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(destination)
    return {
        "season": season,
        "fixtures": len(fixtures),
        "skippedIncomplete": skipped_incomplete,
        "duplicateFixtures": duplicates,
        "sourceFiles": len(sources),
    }
