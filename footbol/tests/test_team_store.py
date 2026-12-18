import sqlite3
import tempfile
import unittest
from pathlib import Path

from footbol.metrics import analyze_fixture
from footbol.models import GameRow, ScrapedFixture
from footbol.scraper_worker import _can_reuse_saved_forms
from footbol.team_store import TeamStore


class TeamStoreTests(unittest.TestCase):
    def test_migrates_old_away_form_column(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "team_data.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    """
                    CREATE TABLE team_forms (
                        team_id TEXT NOT NULL,
                        competition_id TEXT NOT NULL,
                        last_match_date TEXT,
                        home_form_points REAL NOT NULL,
                        away_form_points REAL NOT NULL,
                        general_form_points REAL NOT NULL,
                        home_scored_hits_5 INTEGER NOT NULL,
                        home_conceded_hits_2 INTEGER NOT NULL,
                        away_scored_hits_2 INTEGER NOT NULL,
                        away_conceded_hits_5 INTEGER NOT NULL,
                        refreshed_at_epoch INTEGER NOT NULL,
                        PRIMARY KEY (team_id, competition_id)
                    )
                    """
                )

            TeamStore(database)

            with sqlite3.connect(database) as connection:
                columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(team_forms)")
                }
            self.assertIn("away_loss_form_points", columns)
            self.assertNotIn("away_form_points", columns)

    def make_fixture(self) -> ScrapedFixture:
        return ScrapedFixture(
            fixture_url="https://example.test/fixtures/arsenal-chelsea",
            match_day="2026/11/24",
            home_team_url="https://example.test/teams/arsenal/matches/",
            away_team_url="https://example.test/teams/chelsea/matches/",
            home_name="Arsenal",
            away_name="Chelsea",
            comp="England - Premier League",
            home_history=[
                GameRow("Arsenal", "Alpha", "2 - 0", 2, "2026-11-22"),
                GameRow("Arsenal", "Beta", "1 - 1", 0, "2026-11-15"),
                GameRow("Arsenal", "Gamma", "0 - 1", -1, "2026-11-08"),
            ],
            away_history=[
                GameRow("City", "Chelsea", "0 - 2", -2, "2026-11-21"),
                GameRow("United", "Chelsea", "1 - 1", 0, "2026-11-14"),
            ],
            h2h_rows=[
                GameRow("Arsenal", "Chelsea", "1 - 0", 1, "2026-05-20"),
                GameRow("Chelsea", "Arsenal", "0 - 2", -2, "2026-02-18"),
            ],
        )

    def test_team_id_links_form_and_h2h_feeds_calculation(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "team_data.sqlite3"
            fixture = self.make_fixture()
            TeamStore(database).sync_fixture(fixture)

            self.assertTrue(fixture.home_team_id)
            self.assertTrue(fixture.away_team_id)
            self.assertEqual(fixture.home_team_form.team_id, fixture.home_team_id)
            self.assertEqual(fixture.away_team_form.team_id, fixture.away_team_id)
            self.assertEqual(fixture.home_team_form.last_match_date, "2026-11-22")
            # Chelsea won once and drew once away. For Arsenal to win at home,
            # that gives Chelsea's away-loss form 0 + 0.5, not 1 + 0.5.
            self.assertEqual(fixture.away_team_form.away_loss_form_points, 0.5)
            self.assertEqual(fixture.fixture_h2h.home_points, 2.0)
            # Both 1-0 and 2-0 count for the separate H2H goals signal.
            self.assertEqual(fixture.fixture_h2h.over_05_hits, 2)

            with sqlite3.connect(database) as connection:
                connection.execute("PRAGMA foreign_keys = ON")
                team_ids = {
                    row[0] for row in connection.execute("SELECT id FROM teams")
                }
                form_team_ids = {
                    row[0] for row in connection.execute("SELECT team_id FROM team_forms")
                }
                self.assertEqual(form_team_ids, team_ids)
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)

            expected = analyze_fixture(fixture)
            # The score must use attached team/h2h summaries, not re-read raw
            # cache rows after the store has prepared them.
            fixture.home_history = []
            fixture.away_history = []
            fixture.h2h_rows = []
            actual = analyze_fixture(fixture)
            self.assertEqual(actual.win_percent, expected.win_percent)
            self.assertEqual(actual.goal_percent, expected.goal_percent)
            self.assertEqual(actual.h2h_form, 2.0)

    def test_sync_replaces_one_team_form_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "team_data.sqlite3"
            fixture = self.make_fixture()
            store = TeamStore(database)
            store.sync_fixture(fixture)
            home_id = fixture.home_team_id

            fixture.home_history = [
                GameRow("Arsenal", "New Team", "0 - 3", -3, "2026-11-23")
            ]
            store.sync_fixture(fixture)

            with sqlite3.connect(database) as connection:
                count = connection.execute(
                    "SELECT COUNT(*) FROM team_forms WHERE team_id = ?", (home_id,)
                ).fetchone()[0]
                form_points = connection.execute(
                    "SELECT home_form_points FROM team_forms WHERE team_id = ?",
                    (home_id,),
                ).fetchone()[0]
            self.assertEqual(count, 1)
            self.assertEqual(form_points, 0.0)

    def test_normal_daily_run_reuses_form_and_replaces_fixture_h2h(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "team_data.sqlite3"
            store = TeamStore(database)
            fixture = self.make_fixture()
            store.sync_fixture(fixture)
            old_home_date = fixture.home_team_form.last_match_date
            old_away_date = fixture.away_team_form.last_match_date

            next_fixture = self.make_fixture()
            next_fixture.fixture_url = "https://example.test/fixtures/arsenal-chelsea-next"
            next_fixture.match_day = "2026/11/25"
            next_fixture.home_history = []
            next_fixture.away_history = []
            next_fixture.home_team_form = fixture.home_team_form
            next_fixture.away_team_form = fixture.away_team_form
            next_fixture.h2h_rows = [
                GameRow("Arsenal", "Chelsea", "2 - 0", 2, "2026-11-24"),
                GameRow("Chelsea", "Arsenal", "1 - 1", 0, "2026-05-20"),
            ]
            store.sync_fixture(next_fixture, refresh_team_forms=False)

            self.assertEqual(next_fixture.home_team_form.last_match_date, old_home_date)
            self.assertEqual(next_fixture.away_team_form.last_match_date, old_away_date)
            self.assertEqual(next_fixture.fixture_h2h.home_points, 1.5)
            self.assertEqual(next_fixture.fixture_h2h.over_05_hits, 2)

    def test_saved_form_reuse_requires_same_competition_on_fixture_page(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = TeamStore(Path(temporary) / "team_data.sqlite3")
            fixture = self.make_fixture()
            store.sync_fixture(fixture)

            reused = _can_reuse_saved_forms(
                "England - Premier League", store,
                fixture.home_team_url, fixture.away_team_url,
            )
            cup_fixture = _can_reuse_saved_forms(
                "England - FA Cup", store,
                fixture.home_team_url, fixture.away_team_url,
            )

            self.assertIsNotNone(reused)
            self.assertIsNone(cup_fixture)


if __name__ == "__main__":
    unittest.main()
