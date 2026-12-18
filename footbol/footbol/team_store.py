"""Small SQLite store for stable teams and replaceable form summaries."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from footbol.metrics import summarize_fixture_h2h, summarize_team_form
from footbol.models import ScrapedFixture, TeamForm


def _stable_id(prefix: str, source: str) -> str:
    digest = hashlib.sha256(source.strip().casefold().encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:20]}"


@dataclass(frozen=True)
class StoredTeamForm:
    """One saved team summary, with the identity needed to use it again."""

    team_name: str
    competition_name: str
    form: "TeamForm"


class TeamStore:
    """Persist identity separately from the small form record it owns."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._create_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _create_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS competitions (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    updated_at_epoch INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS teams (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source_team_url TEXT NOT NULL,
                    updated_at_epoch INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS team_competitions (
                    team_id TEXT NOT NULL,
                    competition_id TEXT NOT NULL,
                    updated_at_epoch INTEGER NOT NULL,
                    PRIMARY KEY (team_id, competition_id),
                    FOREIGN KEY (team_id) REFERENCES teams(id),
                    FOREIGN KEY (competition_id) REFERENCES competitions(id)
                );

                CREATE TABLE IF NOT EXISTS team_forms (
                    team_id TEXT NOT NULL,
                    competition_id TEXT NOT NULL,
                    last_match_date TEXT,
                    home_form_points REAL NOT NULL,
                    away_loss_form_points REAL NOT NULL,
                    general_form_points REAL NOT NULL,
                    home_scored_hits_5 INTEGER NOT NULL,
                    home_conceded_hits_2 INTEGER NOT NULL,
                    away_scored_hits_2 INTEGER NOT NULL,
                    away_conceded_hits_5 INTEGER NOT NULL,
                    refreshed_at_epoch INTEGER NOT NULL,
                    PRIMARY KEY (team_id, competition_id),
                    FOREIGN KEY (team_id) REFERENCES teams(id),
                    FOREIGN KEY (competition_id) REFERENCES competitions(id)
                );

                CREATE TABLE IF NOT EXISTS fixture_h2h (
                    fixture_id TEXT PRIMARY KEY,
                    home_team_id TEXT NOT NULL,
                    away_team_id TEXT NOT NULL,
                    home_points REAL NOT NULL,
                    away_points REAL NOT NULL,
                    over_05_hits INTEGER NOT NULL,
                    sample_size INTEGER NOT NULL,
                    refreshed_at_epoch INTEGER NOT NULL,
                    FOREIGN KEY (home_team_id) REFERENCES teams(id),
                    FOREIGN KEY (away_team_id) REFERENCES teams(id)
                );
                """
            )
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(team_forms)")
            }
            # Existing private databases used a misleading column name. The
            # stored values are recalculated on the next fixture refresh, but
            # rename the column now so every new read has the correct meaning.
            if (
                "away_form_points" in columns
                and "away_loss_form_points" not in columns
            ):
                connection.execute(
                    "ALTER TABLE team_forms RENAME COLUMN away_form_points "
                    "TO away_loss_form_points"
                )

    def load_current_form(self, source_team_url: str) -> StoredTeamForm | None:
        """Return the latest saved summary for one source team URL.

        The daily job uses this only after a successful job on the previous
        calendar day.  A missed day uses a full source refresh instead.
        """

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT
                    teams.name,
                    competitions.name,
                    team_forms.team_id,
                    team_forms.competition_id,
                    team_forms.last_match_date,
                    team_forms.home_form_points,
                    team_forms.away_loss_form_points,
                    team_forms.general_form_points,
                    team_forms.home_scored_hits_5,
                    team_forms.home_conceded_hits_2,
                    team_forms.away_scored_hits_2,
                    team_forms.away_conceded_hits_5,
                    team_forms.refreshed_at_epoch
                FROM teams
                JOIN team_forms ON team_forms.team_id = teams.id
                JOIN competitions ON competitions.id = team_forms.competition_id
                WHERE teams.source_team_url = ?
                ORDER BY team_forms.refreshed_at_epoch DESC
                LIMIT 1
                """,
                (source_team_url,),
            ).fetchone()
        if row is None:
            return None

        return StoredTeamForm(
            team_name=str(row[0]),
            competition_name=str(row[1]),
            form=TeamForm(
                team_id=str(row[2]),
                competition_id=str(row[3]),
                last_match_date=str(row[4]) if row[4] is not None else None,
                home_form_points=float(row[5]),
                away_loss_form_points=float(row[6]),
                general_form_points=float(row[7]),
                home_scored_hits_5=int(row[8]),
                home_conceded_hits_2=int(row[9]),
                away_scored_hits_2=int(row[10]),
                away_conceded_hits_5=int(row[11]),
                refreshed_at_epoch=int(row[12]),
            ),
        )

    def sync_fixture(
        self,
        fixture: ScrapedFixture,
        *,
        refresh_team_forms: bool = True,
        _connection: sqlite3.Connection | None = None,
    ) -> ScrapedFixture:
        """Save the current fixture records.

        A full source refresh replaces both team summaries.  A normal daily
        run keeps the already refreshed team summaries and only saves the new
        fixture-specific head-to-head record.
        """

        now = int(time.time())
        competition_key = fixture.comp or "unknown competition"
        competition_id = _stable_id("competition", competition_key)
        home_source = fixture.home_team_url or f"{competition_key}|{fixture.home_name}"
        away_source = fixture.away_team_url or f"{competition_key}|{fixture.away_name}"
        fixture_source = fixture.fixture_url or (
            f"{fixture.match_day}|{competition_key}|{fixture.home_name}|{fixture.away_name}"
        )
        home_id = _stable_id("team", home_source)
        away_id = _stable_id("team", away_source)
        fixture_id = _stable_id("fixture", fixture_source)

        if refresh_team_forms:
            home_form = summarize_team_form(
                fixture.home_history,
                fixture.home_name,
                home_id,
                competition_id,
                refreshed_at_epoch=now,
            )
            away_team_form = summarize_team_form(
                fixture.away_history,
                fixture.away_name,
                away_id,
                competition_id,
                refreshed_at_epoch=now,
            )
        else:
            home_form = fixture.home_team_form
            away_team_form = fixture.away_team_form
            if home_form is None or away_team_form is None:
                raise ValueError("Saved team forms are required when refresh is disabled.")
            if (
                home_form.team_id != home_id
                or away_team_form.team_id != away_id
                or home_form.competition_id != competition_id
                or away_team_form.competition_id != competition_id
            ):
                raise ValueError("Saved team form does not match this fixture identity.")
        h2h = summarize_fixture_h2h(
            fixture.h2h_rows,
            fixture_id,
            home_id,
            away_id,
            fixture.home_name,
            refreshed_at_epoch=now,
        )

        # A caller that has many fixtures can pass one connection.  This keeps
        # all fixture writes in one SQLite transaction instead of opening and
        # committing a transaction for every fixture.
        connection_context = (
            self._connect() if _connection is None else nullcontext(_connection)
        )
        with connection_context as connection:
            connection.execute(
                """
                INSERT INTO competitions (id, name, source_key, updated_at_epoch)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    source_key = excluded.source_key,
                    updated_at_epoch = excluded.updated_at_epoch
                """,
                (competition_id, fixture.comp, competition_key, now),
            )
            for team_id, name, source_url in (
                (home_id, fixture.home_name, home_source),
                (away_id, fixture.away_name, away_source),
            ):
                connection.execute(
                    """
                    INSERT INTO teams (id, name, source_team_url, updated_at_epoch)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        source_team_url = excluded.source_team_url,
                        updated_at_epoch = excluded.updated_at_epoch
                    """,
                    (team_id, name, source_url, now),
                )
                connection.execute(
                    """
                    INSERT INTO team_competitions (team_id, competition_id, updated_at_epoch)
                    VALUES (?, ?, ?)
                    ON CONFLICT(team_id, competition_id) DO UPDATE SET
                        updated_at_epoch = excluded.updated_at_epoch
                    """,
                    (team_id, competition_id, now),
                )

            if refresh_team_forms:
                for form in (home_form, away_team_form):
                    connection.execute(
                        """
                        INSERT INTO team_forms (
                            team_id, competition_id, last_match_date,
                            home_form_points, away_loss_form_points, general_form_points,
                            home_scored_hits_5, home_conceded_hits_2,
                            away_scored_hits_2, away_conceded_hits_5, refreshed_at_epoch
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(team_id, competition_id) DO UPDATE SET
                            last_match_date = excluded.last_match_date,
                            home_form_points = excluded.home_form_points,
                            away_loss_form_points = excluded.away_loss_form_points,
                            general_form_points = excluded.general_form_points,
                            home_scored_hits_5 = excluded.home_scored_hits_5,
                            home_conceded_hits_2 = excluded.home_conceded_hits_2,
                            away_scored_hits_2 = excluded.away_scored_hits_2,
                            away_conceded_hits_5 = excluded.away_conceded_hits_5,
                            refreshed_at_epoch = excluded.refreshed_at_epoch
                        """,
                        (
                            form.team_id,
                            form.competition_id,
                            form.last_match_date,
                            form.home_form_points,
                            form.away_loss_form_points,
                            form.general_form_points,
                            form.home_scored_hits_5,
                            form.home_conceded_hits_2,
                            form.away_scored_hits_2,
                            form.away_conceded_hits_5,
                            form.refreshed_at_epoch,
                        ),
                    )

            connection.execute(
                """
                INSERT INTO fixture_h2h (
                    fixture_id, home_team_id, away_team_id, home_points,
                    away_points, over_05_hits, sample_size, refreshed_at_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fixture_id) DO UPDATE SET
                    home_team_id = excluded.home_team_id,
                    away_team_id = excluded.away_team_id,
                    home_points = excluded.home_points,
                    away_points = excluded.away_points,
                    over_05_hits = excluded.over_05_hits,
                    sample_size = excluded.sample_size,
                    refreshed_at_epoch = excluded.refreshed_at_epoch
                """,
                (
                    h2h.fixture_id,
                    h2h.home_team_id,
                    h2h.away_team_id,
                    h2h.home_points,
                    h2h.away_points,
                    h2h.over_05_hits,
                    h2h.sample_size,
                    h2h.refreshed_at_epoch,
                ),
            )

        fixture.fixture_id = fixture_id
        fixture.home_team_id = home_id
        fixture.away_team_id = away_id
        fixture.home_team_form = home_form
        fixture.away_team_form = away_team_form
        fixture.fixture_h2h = h2h
        return fixture

    def sync_fixtures(
        self,
        fixtures: list[tuple[ScrapedFixture, bool]],
    ) -> list[ScrapedFixture]:
        """Save many scraped fixtures in one transaction.

        Page downloads still happen in parallel.  Only this small database
        section is serialized, which avoids SQLite write conflicts and makes a
        large refresh much faster than one commit per fixture.
        """

        saved: list[ScrapedFixture] = []
        with self._connect() as connection:
            for fixture, refresh_team_forms in fixtures:
                saved.append(
                    self.sync_fixture(
                        fixture,
                        refresh_team_forms=refresh_team_forms,
                        _connection=connection,
                    )
                )
        return saved
