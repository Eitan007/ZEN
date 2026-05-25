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


@dataclass
class AnalysisRow:
    home: str
    away: str
    comp: str
    goal_percent: float = 0.0
    win_percent: float = 0.0
    table_diff: float = 0.0
    home_form: float = 0.0
    away_form: float = 0.0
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
    csv_path: str = ""
