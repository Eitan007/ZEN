from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class FixtureStatus(Enum):
    SCHEDULED = "scheduled"
    FINISHED = "finished"


@dataclass
class GameRow:
    home: str
    away: str
    score: str
    goal_diff: Optional[int] = None
    # This is the source date of the completed game, when the source gives
    # one. It lets a form record say how fresh its numbers are.
    date: str = ""


@dataclass
class TeamForm:
    """The small, current form summary for one team in one competition.

    ``team_id`` is the link back to the stable team record. The summary is
    replaced on refresh; it is not a growing archive of old matches.
    """

    team_id: str
    competition_id: str
    last_match_date: str | None
    home_form_points: float
    # This is deliberately the away team's *loss* form. The current fixture
    # predicts a home win, so an away loss supports that prediction.
    away_loss_form_points: float
    general_form_points: float
    home_scored_hits_5: int
    home_conceded_hits_2: int
    away_scored_hits_2: int
    away_conceded_hits_5: int
    refreshed_at_epoch: int


@dataclass
class FixtureH2H:
    """The current fixture's two-game head-to-head summary.

    It belongs to the fixture, not permanently to either team. Points are
    always from the current home team's point of view.
    """

    fixture_id: str
    home_team_id: str
    away_team_id: str
    home_points: float
    away_points: float
    # H2H signal only. It is separate from the public goals odds market.
    over_05_hits: int
    sample_size: int
    refreshed_at_epoch: int


@dataclass
class ScrapedFixture:
    fixture_url: str
    match_day: str
    home_team_url: str
    away_team_url: str
    home_name: str
    away_name: str
    comp: str
    status: FixtureStatus = FixtureStatus.SCHEDULED
    final_score: str = ""
    last_checked_epoch: int = 0
    home_history: list[GameRow] = field(default_factory=list)
    away_history: list[GameRow] = field(default_factory=list)
    h2h_rows: list[GameRow] = field(default_factory=list)
    # Stable private IDs are set by TeamStore after the fixture is scraped.
    # They make the team -> team_form link explicit in the saved data.
    fixture_id: str = ""
    home_team_id: str = ""
    away_team_id: str = ""
    home_team_form: TeamForm | None = None
    away_team_form: TeamForm | None = None
    fixture_h2h: FixtureH2H | None = None


@dataclass
class AnalysisRow:
    home: str
    away: str
    comp: str
    goal_percent: float = 0.0
    win_percent: float = 0.0
    table_diff: float = 0.0
    home_form: float = 0.0
    away_loss_form: float = 0.0
    home_gen_form: float = 0.0
    h2h_home_name: str = "NaN"
    h2h_form: float = 0.0
    home_gf: int = 0
    away_ga: int = 0
    home_ga: int = 0
    away_gf: int = 0
    h2h_goals: int = 0


@dataclass
class GlobalState:
    last_update_epoch: int = 0
    # Written only after the complete daily job succeeds. This is separate
    # from last_update_epoch, which is also changed by the five-hour updater.
    last_successful_daily_job_date: str = ""
    csv_path: str = ""
    # The day represented by csv_path. It keeps old catch-up rows out of
    # today's public dashboard.
    match_day: str = ""
