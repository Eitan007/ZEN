"""Cache + global state on disk (same format as C++ .cache files)."""

from __future__ import annotations

from pathlib import Path

from footbol.constants import DEFAULT_DATA_DIR
from footbol.models import FixtureStatus, GameRow, GlobalState, ScrapedFixture


def _escape_field(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "\\n")


def _unescape_field(value: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            i += 1
            out.append(value[i])
        else:
            out.append(value[i])
        i += 1
    return "".join(out)


def _slug_from_url(url: str) -> str:
    slug = "".join(ch if ch.isalnum() else "_" for ch in url)
    return slug[:100]


def _write_rows(handle, section: str, rows: list[GameRow]) -> None:
    handle.write(section + "\n")
    for row in rows:
        gd = "" if row.goal_diff is None else str(row.goal_diff)
        handle.write(
            f"{_escape_field(row.home)}|{_escape_field(row.away)}|"
            f"{_escape_field(row.score)}|{gd}|{_escape_field(row.date)}\n"
        )


def _parse_row_line(line: str) -> GameRow | None:
    if not line or line.startswith("["):
        return None
    parts = [_unescape_field(p) for p in line.split("|")]
    if len(parts) < 3:
        return None
    gd = int(parts[3]) if len(parts) > 3 and parts[3] else None
    return GameRow(
        home=parts[0],
        away=parts[1],
        score=parts[2],
        goal_diff=gd,
        date=parts[4] if len(parts) > 4 else "",
    )


def load_global_state(data_dir: str = DEFAULT_DATA_DIR) -> GlobalState:
    path = Path(data_dir) / "global.state"
    state = GlobalState()
    if not path.exists():
        return state
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "last_update":
            state.last_update_epoch = int(value)
        elif key == "last_successful_daily_job_date":
            state.last_successful_daily_job_date = value
        elif key == "csv_path":
            state.csv_path = value
        elif key == "match_day":
            state.match_day = value
    return state


def save_global_state(data_dir: str, state: GlobalState) -> None:
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "global.state"
    path.write_text(
        f"last_update={state.last_update_epoch}\n"
        f"last_successful_daily_job_date={state.last_successful_daily_job_date}\n"
        f"csv_path={state.csv_path}\n"
        f"match_day={state.match_day}\n",
        encoding="utf-8",
    )


def cache_path_for_fixture(data_dir: str, fixture_url: str) -> Path:
    return Path(data_dir) / "cache" / f"{_slug_from_url(fixture_url)}.cache"


def save_fixture_cache(data_dir: str, fixture: ScrapedFixture) -> None:
    path = cache_path_for_fixture(data_dir, fixture.fixture_url)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        handle.write(f"fixture_url={_escape_field(fixture.fixture_url)}\n")
        handle.write(f"fixture_id={_escape_field(fixture.fixture_id)}\n")
        handle.write(f"match_day={fixture.match_day}\n")
        handle.write(f"home_team_url={_escape_field(fixture.home_team_url)}\n")
        handle.write(f"away_team_url={_escape_field(fixture.away_team_url)}\n")
        handle.write(f"home_team_id={_escape_field(fixture.home_team_id)}\n")
        handle.write(f"away_team_id={_escape_field(fixture.away_team_id)}\n")
        handle.write(f"home_name={_escape_field(fixture.home_name)}\n")
        handle.write(f"away_name={_escape_field(fixture.away_name)}\n")
        handle.write(f"comp={_escape_field(fixture.comp)}\n")
        status = (
            "finished"
            if fixture.status == FixtureStatus.FINISHED
            else "scheduled"
        )
        handle.write(f"status={status}\n")
        handle.write(f"final_score={_escape_field(fixture.final_score)}\n")
        handle.write(f"last_checked={fixture.last_checked_epoch}\n")
        _write_rows(handle, "[home_history]", fixture.home_history)
        _write_rows(handle, "[away_history]", fixture.away_history)
        _write_rows(handle, "[h2h]", fixture.h2h_rows)


def _load_section(lines: list[str], start: int) -> tuple[list[GameRow], int]:
    rows: list[GameRow] = []
    i = start + 1
    while i < len(lines):
        line = lines[i]
        if line.startswith("["):
            return rows, i
        row = _parse_row_line(line)
        if row:
            rows.append(row)
        i += 1
    return rows, i


def load_fixture_cache_file(path: Path) -> ScrapedFixture:
    lines = path.read_text(encoding="utf-8").splitlines()
    fixture = ScrapedFixture(
        fixture_url="",
        match_day="",
        home_team_url="",
        away_team_url="",
        home_name="",
        away_name="",
        comp="",
    )
    i = 0
    while i < len(lines):
        line = lines[i]
        if line == "[home_history]":
            fixture.home_history, i = _load_section(lines, i)
            continue
        if line == "[away_history]":
            fixture.away_history, i = _load_section(lines, i)
            continue
        if line == "[h2h]":
            fixture.h2h_rows, i = _load_section(lines, i)
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            value = _unescape_field(value)
            if key == "fixture_url":
                fixture.fixture_url = value
            elif key == "fixture_id":
                fixture.fixture_id = value
            elif key == "match_day":
                fixture.match_day = value
            elif key == "home_team_url":
                fixture.home_team_url = value
            elif key == "away_team_url":
                fixture.away_team_url = value
            elif key == "home_team_id":
                fixture.home_team_id = value
            elif key == "away_team_id":
                fixture.away_team_id = value
            elif key == "home_name":
                fixture.home_name = value
            elif key == "away_name":
                fixture.away_name = value
            elif key == "comp":
                fixture.comp = value
            elif key == "status":
                fixture.status = (
                    FixtureStatus.FINISHED
                    if value == "finished"
                    else FixtureStatus.SCHEDULED
                )
            elif key == "final_score":
                fixture.final_score = value
            elif key == "last_checked":
                fixture.last_checked_epoch = int(value) if value else 0
        i += 1
    return fixture


def load_all_fixture_caches(data_dir: str) -> list[ScrapedFixture]:
    cache_dir = Path(data_dir) / "cache"
    if not cache_dir.exists():
        return []
    fixtures: list[ScrapedFixture] = []
    for path in sorted(cache_dir.glob("*.cache")):
        try:
            fixtures.append(load_fixture_cache_file(path))
        except Exception as exc:
            print(f"[state] skip {path}: {exc}")
    return fixtures
