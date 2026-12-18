import tempfile
import unittest
from unittest.mock import MagicMock, patch

from footbol.cli import run_daily_static, skipped_daily_job_days
from footbol.models import FixtureStatus, GlobalState
from footbol.state_store import load_global_state, save_global_state
from footbol.updater_worker import run_update_pass


class DailyJobStateTests(unittest.TestCase):
    def test_detects_days_missed_between_successful_runs(self):
        self.assertEqual(
            skipped_daily_job_days("2026/11/22", "2026/11/25"), 2
        )
        self.assertEqual(
            skipped_daily_job_days("2026/11/25", "2026/11/25"), 0
        )
        self.assertIsNone(skipped_daily_job_days("", "2026/11/25"))
        self.assertIsNone(skipped_daily_job_days("2026/11/26", "2026/11/25"))

    def test_persists_only_the_daily_job_completion_date(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/25"),
            )
            state = load_global_state(temporary)
            self.assertEqual(state.last_successful_daily_job_date, "2026/11/25")

    def test_failed_update_does_not_move_the_global_update_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_update_epoch=456, csv_path="old.csv"),
            )
            fixture = MagicMock(fixture_url="https://example.test/fixture")
            with patch("footbol.updater_worker.load_all_fixture_caches", return_value=[fixture]), patch(
                "footbol.updater_worker._update_one_fixture",
                side_effect=RuntimeError("source unavailable"),
            ), patch("footbol.updater_worker.TeamStore"):
                summary = run_update_pass(temporary, "new.csv")

            self.assertEqual(summary, {"fixtures": 1, "updated": 0, "failed": 1})
            state = load_global_state(temporary)
            self.assertEqual(state.last_update_epoch, 456)
            self.assertEqual(state.csv_path, "old.csv")

    def test_settled_fixture_does_not_replace_current_team_form(self):
        """Old finished caches must not overwrite fresher TeamStore records."""
        with tempfile.TemporaryDirectory() as temporary:
            fixture = MagicMock(status=FixtureStatus.FINISHED)
            with patch(
                "footbol.updater_worker.load_all_fixture_caches", return_value=[fixture]
            ), patch("footbol.updater_worker._update_one_fixture") as update_one, patch(
                "footbol.updater_worker.TeamStore"
            ) as team_store, patch("footbol.updater_worker.save_fixture_cache") as save_cache:
                summary = run_update_pass(temporary, "new.csv")

            self.assertEqual(summary, {"fixtures": 1, "updated": 0, "failed": 0})
            update_one.assert_not_called()
            team_store.return_value.sync_fixture.assert_not_called()
            save_cache.assert_not_called()

    def test_normal_daily_job_reuses_saved_forms_after_yesterday_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/24"),
            )
            with patch("footbol.cli.run_update", return_value=0) as update, patch(
                "footbol.cli.run_scrape", return_value=0
            ) as scrape, patch("footbol.cli.run_publish_static", return_value=0) as publish:
                result = run_daily_static(
                    [
                        "daily-static",
                        "2026/11/25",
                        temporary,
                        "today.csv",
                        "published-data",
                    ]
                )

            self.assertEqual(result, 0)
            update.assert_called_once_with(["update", temporary])
            scrape.assert_called_once_with(
                ["scrape", "2026/11/25", "today.csv", temporary],
                refresh_team_histories=False,
            )
            publish.assert_called_once_with(
                ["publish-static", temporary, "today.csv", "published-data"]
            )
            self.assertEqual(
                load_global_state(temporary).last_successful_daily_job_date,
                "2026/11/25",
            )

    def test_missed_daily_job_forces_full_form_refresh(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/22"),
            )
            with patch("footbol.cli.run_update", return_value=0), patch(
                "footbol.cli.run_scrape", return_value=0
            ) as scrape, patch("footbol.cli.run_publish_static", return_value=0):
                result = run_daily_static(
                    ["daily-static", "2026/11/25", temporary, "today.csv"]
                )

            self.assertEqual(result, 0)
            scrape.assert_called_once_with(
                ["scrape", "2026/11/25", "today.csv", temporary],
                refresh_team_histories=True,
            )

    def test_force_refresh_replaces_an_already_completed_board(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/25"),
            )
            with patch("footbol.cli.run_update", return_value=0), patch(
                "footbol.cli.run_scrape", return_value=0
            ) as scrape, patch("footbol.cli.run_publish_static", return_value=0):
                result = run_daily_static(
                    ["daily-static", "2026/11/25", temporary, "today.csv", "--force"]
                )

            self.assertEqual(result, 0)
            scrape.assert_called_once_with(
                ["scrape", "2026/11/25", "today.csv", temporary],
                refresh_team_histories=True,
            )

    def test_daily_job_refuses_a_day_before_the_last_successful_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/25"),
            )
            with patch("footbol.cli.run_update") as update, patch(
                "footbol.cli.run_scrape"
            ) as scrape, patch("footbol.cli.run_publish_static") as publish:
                result = run_daily_static(
                    ["daily-static", "2026/11/24", temporary, "old.csv"]
                )

            self.assertEqual(result, 1)
            update.assert_not_called()
            scrape.assert_not_called()
            publish.assert_not_called()
            self.assertEqual(
                load_global_state(temporary).last_successful_daily_job_date,
                "2026/11/25",
            )

    def test_failed_daily_job_keeps_old_success_date_for_a_safe_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            save_global_state(
                temporary,
                GlobalState(last_successful_daily_job_date="2026/11/24"),
            )
            with patch("footbol.cli.run_update", return_value=0), patch(
                "footbol.cli.run_scrape", return_value=1
            ), patch("footbol.cli.run_publish_static") as publish:
                result = run_daily_static(
                    ["daily-static", "2026/11/25", temporary, "today.csv"]
                )

            self.assertEqual(result, 1)
            publish.assert_not_called()
            self.assertEqual(
                load_global_state(temporary).last_successful_daily_job_date,
                "2026/11/24",
            )


if __name__ == "__main__":
    unittest.main()
