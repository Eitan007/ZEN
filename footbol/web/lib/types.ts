export type SlipMode = "minimum" | "maximum" | "balanced";
export type SlipStatus = "open" | "won" | "lost";

export type Prediction = {
  id: string;
  fixtureId: string;
  home: string;
  away: string;
  competition: string;
  country: string;
  division: string;
  date?: string;
  time?: string;
  market: "HOME_HANDICAP" | "HOME_WIN" | "HOME_WIN_DRAW" | "OVER_GOALS" | "OVER_05_GOALS";
  marketLine?: number;
  pick: string;
  scoreLabel: string;
  score: number;
  odds: number;
  oddsProvider?: string;
};

export type Slip = {
  date: string;
  status: SlipStatus;
  mode: SlipMode;
  stake: number;
  combinedOdds: number;
  potentialPayout: number;
  payout?: number;
  balanceAfter?: number;
  reserveBalanceBefore?: number;
  activeRolloverBefore?: number;
  balanceBefore?: number;
  reserveBalanceAfterFunding?: number;
  activeRolloverAfterFunding?: number;
  balanceAfterFunding?: number;
  reserveBalanceAfter?: number;
  activeRolloverAfter?: number;
  stakeSource?: "reserve" | "rollover";
  streakId?: string;
  streakStartDate?: string;
  settledAt?: string;
  publishedAt?: string;
  outcomes?: Array<{ pickId?: string; score?: string; won: boolean }>;
  selections: Prediction[];
  options?: Partial<Record<SlipMode, Slip>>;
  rules?: {
    threshold?: number;
    minimumCombinedOdds?: number;
    candidatePool?: number;
    maximumLegs?: number;
    maximumCombinedOdds?: number;
    goalsMarketLine?: number;
    modelVersion?: string;
    mode?: SlipMode;
  };
};

export type RolloverStreak = {
  id: string;
  startDate?: string;
  endDate?: string | null;
  status: "active" | "completed" | "ended";
  length: number;
  wins: number;
  steps: Array<{
    date?: string;
    status: SlipStatus;
    stake?: number;
    payout?: number;
    balanceAfter?: number;
  }>;
};

export type EquityPoint = {
  date: string;
  balance: number;
  status?: SlipStatus | "opening";
  slipId?: string;
};

export type ModeLedger = {
  mode: SlipMode;
  baseStake: number;
  startingReserve?: number;
  reserveBalance?: number;
  activeRollover?: number;
  balance: number;
  currentSlip?: Slip | null;
  history: Slip[];
  streaks?: RolloverStreak[];
  equity?: EquityPoint[];
};

export type Dashboard = {
  updatedAt: string;
  threshold: number;
  currency?: string;
  baseStake: number;
  startingReserve?: number;
  reserveBalance?: number;
  activeRollover?: number;
  balance: number;
  predictions: Prediction[];
  currentSlip?: Slip | null;
  history: Slip[];
  streaks?: RolloverStreak[];
  ledgers?: Partial<Record<SlipMode, ModeLedger>>;
  odds?: {
    status: "live" | "unavailable" | "waiting";
    provider?: string;
    reason?: string;
    regions?: string;
    sports?: string[];
    creditsUsed?: number;
    failedSports?: string[];
  };
};

/** A completed, past prediction. Historical odds use the configured market values. */
export type HistoricalPrediction = {
  id: string;
  fixtureId: string;
  date: string;
  home: string;
  away: string;
  competition: string;
  country: string;
  division: string;
  market: "HOME_HANDICAP" | "HOME_WIN" | "HOME_WIN_DRAW" | "OVER_GOALS" | "OVER_05_GOALS";
  marketLine?: number;
  pick: string;
  scoreLabel: string;
  score: number;
  won: boolean;
  odds?: number;
  oddsSource?: string;
};

export type HistoricalMarketSummary = {
  predictions: number;
  hits: number;
  hitRate: number;
};

/** A past-result record. Money fields use configured market odds and stakes. */
export type HistoricalSlip = {
  id: string;
  date: string;
  mode: SlipMode;
  legs: number;
  averageScore: number;
  status: "won" | "lost";
  selections: HistoricalPrediction[];
  outcomes: Array<{ pickId: string; won: boolean }>;
  combinedOdds?: number;
  stake?: number;
  potentialPayout?: number;
  payout?: number;
  balanceBefore?: number;
  balanceAfter?: number;
  stakeSource?: "reserve" | "rollover";
  oddsSource?: string;
  streakId?: string;
  streakStartDate?: string;
};

export type HistoricalSlipSummary = {
  slips: number;
  wins: number;
  winRate: number;
};

export type HistoricalReplay = {
  version: number;
  label: string;
  generatedAt: string;
  season: string;
  provenance?: {
    provider?: string;
    licence?: string;
    termsUrl?: string;
  };
  scope: string;
  period: { start: string; end: string };
  threshold: number;
  goalsMarketLine?: number;
  sourceFixtures: number;
  ignoredFixtures: number;
  fixtures: number;
  totalPredictions: number;
  hits: number;
  hitRate: number;
  markets: Partial<Record<HistoricalPrediction["market"], HistoricalMarketSummary>>;
  predictions: HistoricalPrediction[];
  historicalSlips?: HistoricalSlip[];
  historicalSlipSummary?: Partial<Record<SlipMode, HistoricalSlipSummary>>;
  ledger?: {
    currency?: string;
    baseStake?: number;
    startingReserve?: number;
    assumedOdds?: Record<string, number>;
    oddsSource?: string;
    continuationMode?: SlipMode;
    maxStreakSlips?: number;
    endingReserve?: number;
    endingRollover?: number;
    endingBalance?: number;
    seededToLiveLedger?: boolean;
  };
};
