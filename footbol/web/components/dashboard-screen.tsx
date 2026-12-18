"use client";

import Link from "next/link";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { FormEvent, PointerEvent as ReactPointerEvent, type ReactNode, useEffect, useMemo, useState } from "react";
import { SiteFooter } from "@/components/site-footer";
import type { Dashboard, EquityPoint, HistoricalReplay, HistoricalSlip, ModeLedger, Prediction, RolloverStreak, Slip, SlipMode } from "@/lib/types";

type Page = "how" | "today" | "history" | "contact";
type Theme = "dark" | "light";
type DonationDetails = { bankName: string; accountNumber: string; accountHolder: string };
type SiteSettings = { contactEmail: string; donationsEnabled: boolean; donationUrl: string; donation: DonationDetails };
const emptyDonation: DonationDetails = { bankName: "", accountNumber: "", accountHolder: "" };
const emptySiteSettings: SiteSettings = { contactEmail: "", donationsEnabled: false, donationUrl: "", donation: emptyDonation };

const motionPresets = {
  page: {
    initial: { opacity: 0, y: 20 },
    animate: { opacity: 1, y: 0 },
    exit: { opacity: 0, y: 20 },
    transition: { duration: 0.5, ease: "easeOut" as const },
  },
  contentSwap: {
    initial: { opacity: 0, y: 20 },
    animate: { opacity: 1, y: 0 },
    exit: { opacity: 0, y: -10 },
    transition: { duration: 0.4 },
  },
  modal: {
    initial: { opacity: 0, scale: 0.95, y: 16 },
    animate: { opacity: 1, scale: 1, y: 0 },
    exit: { opacity: 0, scale: 0.95, y: 12 },
    transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] },
  },
  success: {
    initial: { scale: 0 },
    animate: { scale: 1 },
    transition: { type: "spring" as const, stiffness: 300, damping: 18 },
  },
};

const labels: Record<SlipMode, string> = {
  minimum: "Low exposure",
  maximum: "Higher return",
  balanced: "Balanced",
};

const shortLabels: Record<SlipMode, string> = {
  minimum: "Min",
  maximum: "Max",
  balanced: "Balanced",
};

const slipModes: SlipMode[] = ["minimum", "maximum", "balanced"];

function getModeLedger(dashboard: Dashboard, mode: SlipMode): ModeLedger {
  const ledger = dashboard.ledgers?.[mode];
  if (ledger) return ledger;
  const history = dashboard.history.filter((slip) => slip.mode === mode);
  const currentSlip = dashboard.currentSlip?.mode === mode ? dashboard.currentSlip : null;
  const slips = currentSlip ? [...history, currentSlip] : history;
  return {
    mode,
    baseStake: dashboard.baseStake,
    startingReserve: dashboard.startingReserve,
    reserveBalance: dashboard.reserveBalance,
    activeRollover: dashboard.activeRollover,
    balance: dashboard.balance,
    currentSlip,
    history,
    streaks: buildModeStreaks(slips),
    equity: [],
  };
}

function currency(value: number | undefined, currencyCode = "EUR"): string {
  if (typeof value !== "number") return "—";
  const code = /^[A-Za-z]{3}$/.test(currencyCode) ? currencyCode.toUpperCase() : "EUR";
  return new Intl.NumberFormat("en-IE", { style: "currency", currency: code, maximumFractionDigits: 2 }).format(value);
}

function shortDate(value: string | undefined): string {
  if (!value) return "Today";
  const date = new Date(value.replace(/\//g, "-"));
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("en", { day: "numeric", month: "short" }).format(date);
}

function errorText(value: unknown): string {
  return value && typeof value === "object" && "error" in value && typeof value.error === "string"
    ? value.error
    : "We could not load the published board.";
}

function isHistoricalReplay(value: unknown): value is HistoricalReplay {
  if (!value || typeof value !== "object") return false;
  const replay = value as Partial<HistoricalReplay>;
  return typeof replay.version === "number"
    && typeof replay.label === "string"
    && typeof replay.totalPredictions === "number"
    && typeof replay.hits === "number"
    && typeof replay.hitRate === "number"
    && Array.isArray(replay.predictions)
    && Boolean(replay.markets);
}

export function DashboardScreen({ page }: { page: Page }) {
  const reduced = useReducedMotion();
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [historicalReplay, setHistoricalReplay] = useState<HistoricalReplay | null>(null);
  const [siteSettings, setSiteSettings] = useState<SiteSettings>(emptySiteSettings);
  const [error, setError] = useState<string | null>(null);
  const [theme, setTheme] = useState<Theme>("dark");
  const [selectedMode, setSelectedMode] = useState<SlipMode>("balanced");
  const [initialHandoffDone, setInitialHandoffDone] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setInitialHandoffDone(true), 2000);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    const saved = window.localStorage.getItem("zen-theme") ?? window.localStorage.getItem("goal-rollover-theme");
    if (saved === "light" || saved === "dark") setTheme(saved);
    const savedMode = window.localStorage.getItem("zen-slip-mode") ?? window.localStorage.getItem("goal-rollover-slip-mode");
    if (savedMode && slipModes.includes(savedMode as SlipMode)) setSelectedMode(savedMode as SlipMode);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem("zen-theme", theme);
  }, [theme]);

  useEffect(() => {
    window.localStorage.setItem("zen-slip-mode", selectedMode);
  }, [selectedMode]);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const response = await fetch(`/api/data/dashboard.json?updated=${Date.now()}`, { cache: "no-store" });
        const body: unknown = await response.json();
        if (!response.ok) throw body;
        if (active) setDashboard(body as Dashboard);
      } catch (reason) {
        if (active) setError(errorText(reason));
      }
    }

    async function loadSiteSettings() {
      try {
        const response = await fetch(`/api/data/site.json?updated=${Date.now()}`, { cache: "no-store" });
        const body: unknown = await response.json();
        if (!response.ok || !body || typeof body !== "object") return;
        const settings = body as { contactEmail?: unknown; donationsEnabled?: unknown; donationUrl?: unknown; donation?: unknown };
        const donation = settings.donation && typeof settings.donation === "object"
          ? settings.donation as Record<string, unknown>
          : {};
        if (active) {
          setSiteSettings({
            contactEmail: typeof settings.contactEmail === "string" ? settings.contactEmail : "",
            donationsEnabled: settings.donationsEnabled === true,
            donationUrl: typeof settings.donationUrl === "string" ? settings.donationUrl : "",
            donation: {
              bankName: typeof donation.bankName === "string" ? donation.bankName : "",
              accountNumber: typeof donation.accountNumber === "string" ? donation.accountNumber : "",
              accountHolder: typeof donation.accountHolder === "string" ? donation.accountHolder : "",
            },
          });
        }
      } catch {
        // Contact and donation details are optional published settings.
      }
    }

    async function loadHistoricalReplay() {
      try {
        const response = await fetch(`/api/data/backtest.json?updated=${Date.now()}`, { cache: "no-store" });
        const body: unknown = await response.json();
        if (active && response.ok && isHistoricalReplay(body)) setHistoricalReplay(body);
      } catch {
        // Historical records are optional until completed result files are imported.
      }
    }

    void load();
    void loadSiteSettings();
    void loadHistoricalReplay();
    return () => {
      active = false;
    };
  }, []);

  const animation = reduced
    ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } }
    : motionPresets.page;

  return (
    <main className="site-shell">
      <div className="ambient-orb ambient-orb-one" aria-hidden="true" />
      <div className="ambient-orb ambient-orb-two" aria-hidden="true" />
      <Header
        page={page}
        balance={dashboard ? getModeLedger(dashboard, selectedMode).balance : undefined}
        stake={dashboard ? getModeLedger(dashboard, selectedMode).baseStake : undefined}
        currencyCode={dashboard?.currency}
        mode={selectedMode}
        onModeChange={setSelectedMode}
        theme={theme}
        onThemeChange={() => setTheme((current) => current === "dark" ? "light" : "dark")}
        reduced={Boolean(reduced)}
      />
      <AnimatePresence mode="wait">
        <motion.section key={page} {...animation} className="page-wrap">
          {page === "contact" ? <Contact contactEmail={siteSettings.contactEmail} donationsEnabled={siteSettings.donationsEnabled} donationUrl={siteSettings.donationUrl} donation={siteSettings.donation} /> : page === "how" ? <HowItWorks /> : error ? <Unavailable message={error} /> : !dashboard || !initialHandoffDone ? <Loading /> : (
            <PageContent
              page={page}
              dashboard={dashboard}
              historicalReplay={historicalReplay}
              mode={selectedMode}
              onModeChange={setSelectedMode}
              contactEmail={siteSettings.contactEmail}
              donationsEnabled={siteSettings.donationsEnabled}
              donationUrl={siteSettings.donationsEnabled ? siteSettings.donationUrl : ""}
              donation={siteSettings.donationsEnabled ? siteSettings.donation : emptyDonation}
              reduced={Boolean(reduced)}
            />
          )}
        </motion.section>
      </AnimatePresence>
      {dashboard ? <SlipDock dashboard={dashboard} mode={selectedMode} reduced={Boolean(reduced)} /> : null}
      <SiteFooter />
    </main>
  );
}

function Header({
  page,
  balance,
  stake,
  currencyCode,
  mode,
  onModeChange,
  theme,
  onThemeChange,
  reduced,
}: {
  page: Page;
  balance?: number;
  stake?: number;
  currencyCode?: string;
  mode: SlipMode;
  onModeChange: (mode: SlipMode) => void;
  theme: Theme;
  onThemeChange: () => void;
  reduced: boolean;
}) {
  return (
    <header className="topbar">
      <Link className="brand" href="/" aria-label="ZEN home">
        <img className="brand-logo" src="/brand/logo.svg" alt="" />
        <span>ZEN</span>
      </Link>
      <nav aria-label="Main navigation">
        <Link className={page === "how" ? "active" : ""} href="/how"><span>How this works</span>{page === "how" ? <motion.span layoutId="nav-pill" className="nav-pill" /> : null}</Link>
        <Link className={page === "today" ? "active" : ""} href="/"><span>Today</span>{page === "today" ? <motion.span layoutId="nav-pill" className="nav-pill" /> : null}</Link>
        <Link className={page === "history" ? "active" : ""} href="/history"><span>History</span>{page === "history" ? <motion.span layoutId="nav-pill" className="nav-pill" /> : null}</Link>
        <Link className={page === "contact" ? "active" : ""} href="/contact"><span>Contact</span>{page === "contact" ? <motion.span layoutId="nav-pill" className="nav-pill" /> : null}</Link>
      </nav>
      <motion.button
        type="button"
        className="theme-toggle"
        aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
        title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
        onClick={onThemeChange}
        whileHover={reduced ? undefined : { y: -2 }}
        whileTap={reduced ? undefined : { scale: 0.98 }}
      >
        <span className="toggle-track" aria-hidden="true"><span className={`toggle-thumb ${theme === "light" ? "is-light" : ""}`} /></span>
      </motion.button>
      <div className="header-money">
        <div className="mode-switcher" role="group" aria-label="Balance mode">
          {slipModes.map((item) => (
            <button key={item} type="button" className={item === mode ? "active" : ""} aria-pressed={item === mode} onClick={() => onModeChange(item)} title={`${labels[item]} balance`}>
              <span>{shortLabels[item]}</span>
              {item === mode ? <motion.span layoutId="header-mode-pill" className="mode-pill" /> : null}
            </button>
          ))}
        </div>
        <span><small>Balance</small>{currency(balance, currencyCode)}</span>
        <span><small>Base bet</small>{currency(stake, currencyCode)}</span>
      </div>
    </header>
  );
}

function Loading() {
  return <div className="skeleton-board" role="status" aria-label="Loading today’s board">
    <span className="skeleton-line skeleton-kicker" />
    <span className="skeleton-line skeleton-title" />
    <span className="skeleton-line skeleton-copy" />
    <div className="skeleton-grid">{[0, 1, 2, 3].map((item) => <div className="skeleton-card" key={item}><span className="skeleton-line skeleton-card-line" /><span className="skeleton-line skeleton-card-line short" /></div>)}</div>
  </div>;
}

function Unavailable({ message }: { message: string }) {
  return (
    <div className="state-card">
      <span className="eyebrow">Not ready yet</span>
      <h1>Today’s board is waiting for its first update.</h1>
      <p>{message}</p>
    </div>
  );
}

function PageContent({
  page,
  dashboard,
  historicalReplay,
  mode,
  onModeChange,
  contactEmail,
  donationsEnabled,
  donationUrl,
  donation,
  reduced,
}: {
  page: Page;
  dashboard: Dashboard;
  historicalReplay: HistoricalReplay | null;
  mode: SlipMode;
  onModeChange: (mode: SlipMode) => void;
  contactEmail: string;
  donationsEnabled: boolean;
  donationUrl: string;
  donation: DonationDetails;
  reduced: boolean;
}) {
  if (page === "history") return <History dashboard={dashboard} replay={historicalReplay} mode={mode} onModeChange={onModeChange} reduced={reduced} />;
  if (page === "how") return <HowItWorks />;
  if (page === "contact") return <Contact contactEmail={contactEmail} donationsEnabled={donationsEnabled} donationUrl={donationUrl} donation={donation} />;
  return <Today dashboard={dashboard} mode={mode} reduced={reduced} />;
}

function HowItWorks() {
  return (
    <div className="how-layout">
      <section className="how-hero">
        <div>
          <span className="eyebrow">How this works</span>
          <h1>Simple signals for a busy match day.</h1>
          <p>ZEN reads football results and market data. Its scoring rules look for clear signals. ZEN does not place bets or promise a result.</p>
        </div>
        <div className="how-hero-visual" aria-hidden="true">
          <div className="how-orbit"><span>ZEN</span><i className="orbit-dot orbit-dot-one" /><i className="orbit-dot orbit-dot-two" /><i className="orbit-dot orbit-dot-three" /></div>
        </div>
      </section>

      <section className="how-section">
        <div className="how-section-heading"><span className="eyebrow">The daily flow</span><h2>From fixtures to a slip.</h2></div>
        <div className="how-grid">
          <HowCard number="01" title="Read the data" text="ZEN checks recent results, home and away form, goals, and past meetings." visual={<div className="how-visual how-visual-scan" aria-hidden="true"><span className="scan-bar scan-bar-one" /><span className="scan-bar scan-bar-two" /><span className="scan-bar scan-bar-three" /><i className="scan-dot" /></div>} />
          <HowCard number="02" title="Find clear picks" text="Each match receives a score. Only picks at or above the set threshold stay on the board." visual={<div className="how-visual how-visual-filter" aria-hidden="true"><span className="filter-funnel" /><span className="filter-chip">80%+</span></div>} />
          <HowCard number="03" title="Build three views" text="The same clear picks are arranged as low exposure, higher return, and balanced slips." visual={<div className="how-visual how-visual-slips" aria-hidden="true"><span /><span /><span /></div>} />
          <HowCard number="04" title="Track the result" text="When a slip settles, its stake, return, balance, and streak become part of history." visual={<div className="how-visual how-visual-track" aria-hidden="true"><i /><i /><i /><b /></div>} />
        </div>
      </section>

      <section className="how-section">
        <div className="how-section-heading"><span className="eyebrow">Markets</span><h2>What a pick can mean.</h2></div>
        <div className="how-market-grid">
          <div className="how-market"><span className="market-icon">W</span><strong>Home win</strong><p>The home team wins the match.</p></div>
          <div className="how-market"><span className="market-icon">D</span><strong>Win / draw</strong><p>The home team wins or the match is a draw.</p></div>
          <div className="how-market"><span className="market-icon">+2</span><strong>Home +2</strong><p>The home team gets a two-goal handicap.</p></div>
          <div className="how-market"><span className="market-icon">G</span><strong>Goals</strong><p>A configured goal line, such as Over 0.5 goals.</p></div>
        </div>
        <p className="how-note">The market list and odds come from the current site configuration.</p>
      </section>

      <section className="how-rollover panel">
        <div className="how-streak-visual" aria-hidden="true"><span /><span /><span /><span /><b>4</b></div>
        <div><span className="eyebrow">Rollover streaks</span><h2>Four slips. Then a fresh start.</h2><p>A base bet starts each streak. A winning return rolls into the next slip. After four slips, the streak closes and a new one starts from the base bet.</p></div>
      </section>

      <section className="how-section how-pages-section">
        <div className="how-section-heading"><span className="eyebrow">The rest of ZEN</span><h2>Three places to visit.</h2></div>
        <div className="how-pages">
          <Link className="how-page-link" href="/"><span>Today</span><small>See today’s clear signals and the slip widget.</small><b>Open →</b></Link>
          <Link className="how-page-link" href="/history"><span>History</span><small>Review settled slips, streaks, returns, and balance.</small><b>Open →</b></Link>
          <Link className="how-page-link" href="/contact"><span>Contact</span><small>Send feedback or learn how to support the project.</small><b>Open →</b></Link>
        </div>
      </section>

      <p className="how-note how-final-note">Scores are signals, not guarantees. Use betting information legally and responsibly.</p>
    </div>
  );
}

function HowCard({ number, title, text, visual }: { number: string; title: string; text: string; visual: ReactNode }) {
  return <article className="how-card"><div className="how-card-number">{number}</div>{visual}<h3>{title}</h3><p>{text}</p></article>;
}

function Today({ dashboard, mode, reduced }: { dashboard: Dashboard; mode: SlipMode; reduced: boolean }) {
  const ledger = getModeLedger(dashboard, mode);
  const [filter, setFilter] = useState("All leagues");
  const waitingForPublication = !dashboard.updatedAt;
  const leagues = useMemo(
    () => ["All leagues", ...Array.from(new Set(dashboard.predictions.map((item) => item.competition))).sort()],
    [dashboard.predictions],
  );
  const visible = filter === "All leagues"
    ? dashboard.predictions
    : dashboard.predictions.filter((prediction) => prediction.competition === filter);

  return (
    <>
      <section className="intro intro-today">
        <div>
          <span className="eyebrow">{waitingForPublication ? "Daily board" : "Today’s selections"}</span>
          <h1>{waitingForPublication ? "Waiting for today’s board." : "Only the clear signals."}</h1>
          <p>{waitingForPublication
            ? "The private daily job will publish qualified picks and exact odds after it finishes."
            : `Each card has a score of at least ${dashboard.threshold}% and current odds for its exact market.`}</p>
        </div>
      </section>

      <section className="stat-row" aria-label="Today summary">
        <Stat label="Qualified picks" value={String(dashboard.predictions.length)} />
        <Stat label="Slip target" value={`≥ ${ledger.currentSlip?.rules?.minimumCombinedOdds ?? 1.18}`} />
        <Stat label="Today’s stake" value={waitingForPublication ? "—" : currency(ledger.currentSlip?.stake, dashboard.currency)} />
      </section>

      <section className="board-head">
        <div>
          <span className="eyebrow">Prediction board</span>
          <h2>Individual picks</h2>
        </div>
        <label className="league-filter">
          <span className="sr-only">Filter by league</span>
          <select value={filter} onChange={(event) => setFilter(event.target.value)}>
            {leagues.map((league) => <option key={league}>{league}</option>)}
          </select>
        </label>
      </section>

      {visible.length ? (
        <div className="prediction-grid">
          {visible.map((prediction, index) => <PredictionCard key={prediction.id} prediction={prediction} index={index} reduced={reduced} />)}
        </div>
      ) : (
        <div className="empty-board">{waitingForPublication
          ? "No picks are shown before the daily job publishes the real board."
          : "No prediction meets the rule for this league today."}</div>
      )}

      {!waitingForPublication && <p className="quiet-note">Scores show a rule-based signal. They do not promise a result.</p>}
    </>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="stat"><span>{label}</span><strong>{value}</strong></div>;
}

function PredictionCard({ prediction, index, reduced }: { prediction: Prediction; index: number; reduced: boolean }) {
  const isGoals = prediction.market === "OVER_GOALS" || prediction.market === "OVER_05_GOALS";
  return (
    <motion.article
      className="prediction-card"
      initial={reduced ? { opacity: 0 } : { opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, delay: reduced ? 0 : index * 0.1 }}
      whileHover={reduced ? undefined : { y: -2 }}
    >
      <div className="card-meta"><span>{prediction.country}</span><span>{prediction.division}</span></div>
      <div className="teams"><strong>{prediction.home}</strong><span>vs</span><strong>{prediction.away}</strong></div>
      <div className="pick-line"><span className={isGoals ? "market-pill goals" : "market-pill"}>{isGoals ? "Goals" : "Win"}</span><span>{prediction.pick}</span></div>
      <div className="card-bottom">
        <span><small>{prediction.scoreLabel}</small><b>{prediction.score}%</b></span>
        <span><small>Odds</small><b>{prediction.odds.toFixed(2)}</b></span>
      </div>
    </motion.article>
  );
}

function SlipDock({ dashboard, mode: activeMode, reduced }: { dashboard: Dashboard; mode: SlipMode; reduced: boolean }) {
  const ledger = getModeLedger(dashboard, activeMode);
  // Never show the balanced root slip while another mode is selected.
  // Each mode has its own ledger and its own current slip.
  const fallback = ledger.currentSlip ?? (dashboard.currentSlip?.mode === activeMode ? dashboard.currentSlip : null);
  const options = fallback?.options ?? (fallback ? { [fallback.mode]: fallback } : {});
  const available = slipModes;
  const [mode, setMode] = useState<SlipMode>(
    available.includes(activeMode) ? activeMode : (fallback && available.includes(fallback.mode) ? fallback.mode : (available[0] ?? activeMode)),
  );
  useEffect(() => setMode(activeMode), [activeMode]);
  const [showStreak, setShowStreak] = useState(false);
  const [minimized, setMinimized] = useState(false);
  const slip = options[mode] ?? fallback;
  const isOfficialSlip = mode === activeMode;
  const streak = fallback
    ? (ledger.streaks?.find((item) => item.id === fallback.streakId)
      ?? buildModeStreaks([...ledger.history, fallback]).find((item) => item.id === fallback.streakId))
    : undefined;
  return (
    <motion.aside
      className={`slip-dock${minimized ? " is-minimized" : ""}`}
      layout
      initial={reduced ? { opacity: 0 } : motionPresets.modal.initial}
      animate={reduced ? { opacity: 1 } : motionPresets.modal.animate}
      transition={motionPresets.modal.transition}
      aria-label="Today’s rollover slip"
    >
      <AnimatePresence mode="wait" initial={false}>
        {minimized ? (
          <motion.button
            key="collapsed"
            type="button"
            className="slip-collapsed"
            aria-label="Expand today’s slip"
            onClick={() => setMinimized(false)}
            initial={reduced ? { opacity: 0 } : { opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, y: -8 }}
            transition={{ duration: 0.22, ease: "easeOut" }}
            whileHover={reduced ? undefined : { y: -2 }}
            whileTap={reduced ? undefined : { scale: 0.98 }}
          >
            <span className="slip-collapsed-label"><span className="slip-collapsed-dot" aria-hidden="true" />Today’s slip</span>
            <span className="slip-collapsed-meta">{slip ? `${slip.selections.length} · ${slip.combinedOdds.toFixed(2)}` : "Not published"}</span>
            <span className="slip-expand-icon" aria-hidden="true">↑</span>
          </motion.button>
        ) : (
          <motion.div
            key="expanded"
            className="slip-expanded"
            initial={reduced ? { opacity: 0 } : { opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, y: -8 }}
            transition={{ duration: 0.22, ease: "easeOut" }}
          >
            <div className="slip-topline">
              <span>Today’s slip <small className={isOfficialSlip ? "slip-role official" : "slip-role"}>{isOfficialSlip ? "Rollover" : "Preview"}</small></span>
              <span className="slip-actions">
                {streak ? <button type="button" className="streak-button" aria-expanded={showStreak} onClick={() => setShowStreak((visible) => !visible)}>Streak</button> : null}
                <Link href="/history">History</Link>
                <button type="button" className="slip-minimize" aria-label="Minimize today’s slip" onClick={() => setMinimized(true)} title="Minimize">−</button>
              </span>
            </div>
            <div className="slip-tabs" role="tablist" aria-label="Slip style">
              {available.map((item) => (
                <motion.button
                  key={item}
                  type="button"
                  role="tab"
                  aria-selected={mode === item}
                  className={mode === item ? "selected" : ""}
                  onClick={() => setMode(item)}
                  whileTap={reduced ? undefined : { scale: 0.98 }}
                >{shortLabels[item]}</motion.button>
              ))}
            </div>
            <AnimatePresence mode="wait">
              <motion.div
                key={mode}
                className="slip-content"
                initial={reduced ? { opacity: 0 } : motionPresets.contentSwap.initial}
                animate={reduced ? { opacity: 1 } : motionPresets.contentSwap.animate}
                exit={reduced ? { opacity: 0 } : motionPresets.contentSwap.exit}
                transition={motionPresets.contentSwap.transition}
              >
                {slip ? <>
                  <div className="slip-picks">{slip.selections.map((pick) => <span key={pick.id}>{pick.home} · {pick.pick}</span>)}</div>
                  <div className="slip-total"><span>{slip.selections.length} match{slip.selections.length === 1 ? "" : "es"}</span><b>{slip.combinedOdds.toFixed(2)} odds</b></div>
                  <div className="slip-payout"><span>Potential return</span><strong>{currency(slip.potentialPayout, dashboard.currency)}</strong></div>
                  {!isOfficialSlip ? <p className="slip-preview-note">Comparison only. It does not change today’s rollover.</p> : null}
                </> : <div className="slip-empty">No {labels[mode].toLowerCase()} slip published yet.</div>}
              </motion.div>
            </AnimatePresence>
            <AnimatePresence>
              {showStreak && streak ? <StreakPreview streak={streak} currencyCode={dashboard.currency} reduced={reduced} /> : null}
            </AnimatePresence>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.aside>
  );
}

function StreakPreview({ streak, currencyCode, reduced }: { streak: RolloverStreak; currencyCode?: string; reduced: boolean }) {
  return (
    <motion.div
      className="streak-preview"
      initial={reduced ? { opacity: 0 } : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={reduced ? { opacity: 0 } : { opacity: 0, y: -8 }}
      transition={{ duration: 0.25, ease: "easeOut" }}
    >
      <div className="streak-heading"><span>Current streak</span><strong>{streak.wins} win{streak.wins === 1 ? "" : "s"}</strong></div>
      <div className="streak-steps">
        {streak.steps.map((step, index) => (
          <div className={`streak-step ${step.status}`} key={`${step.date}-${index}`}>
            <span aria-hidden="true" />
            <div><b>{shortDate(step.date)}</b><small>{step.status === "open" ? "Pending" : step.status === "won" ? "Won" : "Lost"}</small></div>
            <strong>{currency(step.status === "won" ? step.payout : step.stake, currencyCode)}</strong>
          </div>
        ))}
      </div>
    </motion.div>
  );
}

type HistorySlip = Slip | HistoricalSlip;

function buildModeStreaks(slips: HistorySlip[]): RolloverStreak[] {
  const ordered = [...slips].sort((a, b) => a.date.localeCompare(b.date));
  const groups: HistorySlip[][] = [];
  let current: HistorySlip[] = [];
  let currentId: string | undefined;
  const flush = () => {
    if (current.length) groups.push([...current]);
    current = [];
    currentId = undefined;
  };
  ordered.forEach((slip) => {
    const slipId = "streakId" in slip && typeof slip.streakId === "string" ? slip.streakId : undefined;
    const idChanged = Boolean(current.length && slipId && currentId && slipId !== currentId);
    const legacyBoundary = Boolean(current.length && !slipId && currentId);
    const fourSlipBoundary = Boolean(current.length >= 4 && current.every((item) => item.status === "won"));
    if (idChanged || legacyBoundary || fourSlipBoundary) flush();
    current.push(slip);
    currentId = slipId ?? currentId;
    if (slip.status === "lost") flush();
  });
  flush();
  return groups.reverse().map((group, index) => {
    const last = group[group.length - 1];
    return {
      id: ("streakId" in group[0] && group[0].streakId) || `history-${group[0].date}-${index}`,
      startDate: group[0].date,
      endDate: last.status === "lost" ? last.date : null,
      status: last.status === "lost"
        ? "ended"
        : last.status === "open"
          ? "active"
          : group.length >= 4 && group.every((slip) => slip.status === "won")
            ? "completed"
            : "active",
      length: group.length,
      wins: group.filter((slip) => slip.status === "won").length,
      steps: group.map((slip) => ({
        date: slip.date,
        status: slip.status,
        stake: slip.stake,
        payout: slip.payout,
        balanceAfter: slip.balanceAfter,
      })),
    };
  });
}

function historySlipKey(slip: HistorySlip): string {
  const selectionKey = slip.selections.map((selection) => `${selection.id}:${selection.pick}:${selection.odds ?? ""}`).join("|");
  const slipId = "id" in slip ? slip.id : undefined;
  return [slipId ?? "", slip.mode, slip.date, slip.status, slip.combinedOdds, slip.stake, selectionKey].join("::");
}

function History({ dashboard, replay, mode, onModeChange, reduced }: { dashboard: Dashboard; replay: HistoricalReplay | null; mode: SlipMode; onModeChange: (mode: SlipMode) => void; reduced: boolean }) {
  const [selectedSlip, setSelectedSlip] = useState<HistorySlip | null>(null);
  const ledger = getModeLedger(dashboard, mode);
  const historicalSlips = (replay?.historicalSlips ?? []).filter((slip) => slip.mode === mode);
  const liveSlips = ledger.history.filter((slip) => slip.mode === mode);
  const currentSlip = ledger.currentSlip?.mode === mode ? ledger.currentSlip : null;
  const uniqueSlips = new Map<string, HistorySlip>();
  [...historicalSlips, ...liveSlips, ...(currentSlip ? [currentSlip] : [])].forEach((slip) => uniqueSlips.set(historySlipKey(slip), slip));
  const allSlips = [...uniqueSlips.values()].sort((a, b) => b.date.localeCompare(a.date));
  const settled = allSlips.filter((slip) => slip.status !== "open");
  const wins = settled.filter((slip) => slip.status === "won").length;
  const accuracy = settled.length ? Math.round((wins / settled.length) * 100) : 0;
  const streaks = buildModeStreaks(allSlips);
  const pointMap = new Map<string, EquityPoint>();
  pointMap.set("opening", { date: "opening", balance: replay?.ledger?.startingReserve ?? ledger.startingReserve ?? dashboard.startingReserve ?? 0, status: "opening" });
  historicalSlips.forEach((slip) => {
    if (typeof slip.balanceAfter === "number") pointMap.set(`historical-${slip.date}-${slip.id}`, { date: slip.date, balance: slip.balanceAfter, status: slip.status, slipId: slip.id });
  });
  (ledger.equity ?? []).forEach((point) => {
    if (point.date !== "opening") pointMap.set(`live-${point.date}-${point.slipId ?? ""}`, point);
  });
  const currentBalance = ledger.balance;
  const latestPoint = [...pointMap.values()].filter((point) => point.date !== "opening").sort((a, b) => a.date.localeCompare(b.date)).at(-1);
  if (!latestPoint || latestPoint.balance !== currentBalance) {
    pointMap.set(`live-current-${mode}`, { date: new Date().toISOString().slice(0, 10), balance: currentBalance, status: "open" });
  }
  const points = [...pointMap.values()].sort((a, b) => a.date === "opening" ? -1 : b.date === "opening" ? 1 : a.date.localeCompare(b.date));
  return (
    <>
      <section className="intro"><div><span className="eyebrow">History</span><h1>The {labels[mode].toLowerCase()} record.</h1><p>Each mode has its own balance, slips, streaks, and dated equity line.</p></div></section>
      <div className="history-mode-tabs" role="tablist" aria-label="History mode">
        {slipModes.map((item) => <button key={item} type="button" role="tab" aria-selected={mode === item} className={mode === item ? "active" : ""} onClick={() => onModeChange(item)}><span>{shortLabels[item]}</span>{mode === item ? <motion.span layoutId="history-mode-pill" className="mode-pill" /> : null}</button>)}
      </div>
      <section className="history-summary"><AnimatedStat label="Balance" value={currentBalance} format={(value) => currency(value, dashboard.currency)} reduced={reduced} /><AnimatedStat label="Settled slips" value={settled.length} format={(value) => String(Math.round(value))} reduced={reduced} /><AnimatedStat label="Accuracy" value={accuracy} format={(value) => `${Math.round(value)}%`} reduced={reduced} /></section>
      <section className="chart-card">
        <div className="section-title"><div><span className="eyebrow">{labels[mode]} equity</span><h2>Balance over time</h2><small>Move across the line to see its date and balance.</small></div><strong><AnimatedNumber value={currentBalance} format={(value) => currency(value, dashboard.currency)} reduced={reduced} /></strong></div>
        <EquityChart points={points} currencyCode={dashboard.currency} reduced={reduced} />
      </section>
      <section className="streak-list">
        <div className="section-title"><div><span className="eyebrow">{labels[mode]} streaks</span><h2>Every run, kept separate.</h2></div></div>
        {streaks.length ? streaks.map((streak, index) => <StreakCard key={streak.id} streak={streak} slips={allSlips} onSlipSelect={setSelectedSlip} currencyCode={dashboard.currency} index={index} reduced={reduced} />) : <div className="empty-board">No {labels[mode].toLowerCase()} streaks yet.</div>}
      </section>
      <AnimatePresence>{selectedSlip ? <SlipDetailModal slip={selectedSlip} currencyCode={dashboard.currency} onClose={() => setSelectedSlip(null)} reduced={reduced} /> : null}</AnimatePresence>
    </>
  );
}

function AnimatedNumber({ value, format, reduced }: { value: number; format: (value: number) => string; reduced: boolean }) {
  const [display, setDisplay] = useState(reduced ? value : 0);
  useEffect(() => {
    if (reduced) {
      setDisplay(value);
      return;
    }
    let frame = 0;
    const start = performance.now();
    const duration = 700;
    const tick = (now: number) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(value * eased);
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value, reduced]);
  return <>{format(display)}</>;
}

function AnimatedStat({ label, value, format, reduced }: { label: string; value: number; format: (value: number) => string; reduced: boolean }) {
  return <div className="stat"><span>{label}</span><strong><AnimatedNumber value={value} format={format} reduced={reduced} /></strong></div>;
}

function EquityChart({ points, currencyCode, reduced }: { points: EquityPoint[]; currencyCode?: string; reduced: boolean }) {
  const [hovered, setHovered] = useState<number | null>(null);
  if (points.length < 2) return <div className="empty-chart">No settled slips yet.</div>;
  const values = points.map((point) => point.balance);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(1, max - min);
  const coordinates = points.map((point, index) => ({
    x: points.length === 1 ? 50 : (index / (points.length - 1)) * 100,
    y: 92 - ((point.balance - min) / span) * 72,
  }));
  const active = hovered === null ? null : points[hovered];
  const updateHover = (event: ReactPointerEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    setHovered(Math.round(ratio * (points.length - 1)));
  };
  const activeCoordinate = hovered === null ? null : coordinates[hovered];
  const tooltipX = activeCoordinate ? Math.min(88, Math.max(12, activeCoordinate.x)) : 50;
  const tooltipY = activeCoordinate ? Math.min(86, Math.max(16, activeCoordinate.y)) : 50;
  return (
    <div className="equity-chart">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label="Balance over time" tabIndex={0} onPointerMove={updateHover} onPointerLeave={() => setHovered(null)} onFocus={() => setHovered(0)}>
        <defs><linearGradient id="equity-line" x1="0" x2="1"><stop stopColor="var(--violet)"/><stop offset="1" stopColor="var(--teal)"/></linearGradient></defs>
        <polyline points={coordinates.map(({ x, y }) => `${x},${y}`).join(" ")} fill="none" stroke="url(#equity-line)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
        {activeCoordinate ? <><line className="chart-crosshair" x1={activeCoordinate.x} x2={activeCoordinate.x} y1="8" y2="92" /><line className="chart-crosshair" x1="0" x2="100" y1={activeCoordinate.y} y2={activeCoordinate.y} /><circle className="chart-focus-dot" cx={activeCoordinate.x} cy={activeCoordinate.y} r="1.8" /></> : null}
      </svg>
      {active && activeCoordinate ? <div className="chart-tooltip" style={{ left: `${tooltipX}%`, top: `${tooltipY}%` }} role="status"><strong>{currency(active.balance, currencyCode)}</strong><span>{active.date === "opening" ? "Opening balance" : shortDate(active.date)}</span></div> : null}
      <div className="chart-axis"><span>{points[0].date === "opening" ? "Opening" : shortDate(points[0].date)}</span><span>{shortDate(points[points.length - 1].date)}</span></div>
      {!reduced ? <small className="chart-hint">Move across the line for details.</small> : null}
    </div>
  );
}

function StreakCard({ streak, slips, onSlipSelect, currencyCode, index, reduced }: { streak: RolloverStreak; slips: HistorySlip[]; onSlipSelect: (slip: HistorySlip) => void; currencyCode?: string; index: number; reduced: boolean }) {
  const status = streak.steps.some((step) => step.status === "open") ? "pending" : streak.status === "ended" ? "broke" : "completed";
  const statusClass = status === "completed" ? "won" : status === "broke" ? "lost" : "pending";
  const detailSlips = streak.steps.map((step) => slips.find((slip) => slip.date === step.date && slip.status === step.status && Math.abs((slip.stake ?? 0) - (step.stake ?? 0)) < 0.001) ?? null);
  return (
    <motion.article className="streak-card" initial={reduced ? { opacity: 0 } : { opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: reduced ? 0 : index * 0.08 }} whileHover={reduced ? undefined : { y: -2 }}>
      <div className="streak-card-heading"><div><span className="date-label">{shortDate(streak.startDate)}{streak.endDate ? ` – ${shortDate(streak.endDate)}` : " – now"}</span><h3>{streak.length} slip{streak.length === 1 ? "" : "s"} · {streak.wins} win{streak.wins === 1 ? "" : "s"}</h3></div><span className={`status ${statusClass}`}>{status === "completed" ? "Completed" : status === "broke" ? "Broke" : "Pending"}</span></div>
      <div className="streak-track">
        {streak.steps.map((step, stepIndex) => <button type="button" className={`streak-node ${step.status}`} key={`${step.date}-${stepIndex}`} disabled={!detailSlips[stepIndex]} onClick={() => { const slip = detailSlips[stepIndex]; if (slip) onSlipSelect(slip); }} aria-label={`Open ${shortDate(step.date)} slip`}><span aria-hidden="true" /><small>{shortDate(step.date)}</small><b>{currency(step.status === "won" ? step.payout : step.stake, currencyCode)}</b></button>)}
      </div>
    </motion.article>
  );
}

function SlipDetailModal({ slip, currencyCode, onClose, reduced }: { slip: HistorySlip; currencyCode?: string; onClose: () => void; reduced: boolean }) {
  const pending = slip.status === "open";
  const statusLabel = pending ? "Pending" : slip.status === "won" ? "Won" : "Lost";
  const modalAnimation = reduced ? { initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0 } } : motionPresets.modal;
  return (
    <motion.div className="modal-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.section className="slip-modal" {...modalAnimation} onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true" aria-label="Slip details">
        <div className="modal-header"><div><span className="eyebrow">Slip details</span><h2>{shortDate(slip.date)}</h2></div><button type="button" className="modal-close" onClick={onClose}>Close</button></div>
        <div className="modal-picks">{slip.selections.map((pick) => <div className="modal-pick" key={pick.id}><span>{pick.home} vs {pick.away}</span><span>{pick.pick}<b>{pick.odds?.toFixed(2) ?? "—"}</b></span></div>)}</div>
        <div className="modal-stats"><div><span>Status</span><strong className={`status ${pending ? "pending" : slip.status}`}>{statusLabel}</strong></div><div><span>Combined odds</span><strong>{slip.combinedOdds?.toFixed(2) ?? "—"}</strong></div><div><span>Stake</span><strong>{currency(slip.stake, currencyCode)}</strong></div><div><span>{pending ? "Potential return" : "Return"}</span><strong>{currency(pending ? slip.potentialPayout : slip.payout, currencyCode)}</strong></div></div>
      </motion.section>
    </motion.div>
  );
}

function Contact({ contactEmail, donationsEnabled, donationUrl, donation }: { contactEmail: string; donationsEnabled: boolean; donationUrl: string; donation: DonationDetails }) {
  const [notice, setNotice] = useState("");
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!contactEmail) {
      setNotice("Contact is not configured yet.");
      return;
    }
    const form = new FormData(event.currentTarget);
    const subject = String(form.get("subject") || "ZEN message");
    const message = String(form.get("message") || "");
    window.location.href = `mailto:${contactEmail}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(message)}`;
  };
  return (
    <section className="contact-layout">
      <div className="intro"><h1>Keep it simple.</h1></div>
      <div className="contact-grid">
        <form className="contact-card" onSubmit={submit}><h2>Send a message</h2><p className="contact-email">Email: {contactEmail ? <a href={`mailto:${contactEmail}`}>{contactEmail}</a> : "Not configured"}</p><label>Subject<input name="subject" required placeholder="What do you need?" /></label><label>Message<textarea name="message" required rows={5} placeholder="Write your message…" /></label><motion.button type="submit" className="primary-button" whileHover={{ y: -2 }} whileTap={{ scale: 0.98 }}>Open email</motion.button>{notice ? <p className="form-notice">{notice}</p> : null}</form>
        {donationsEnabled ? <aside className="support-card"><span className="eyebrow">Support the server</span><h2>Help keep it running.</h2><p>Support is optional. It helps pay for data, storage, and the daily job.</p>{donation.accountNumber ? <dl className="bank-details"><div><dt>Bank</dt><dd>{donation.bankName}</dd></div><div><dt>Account number</dt><dd>{donation.accountNumber}</dd></div><div><dt>Account name</dt><dd>{donation.accountHolder}</dd></div></dl> : donationUrl ? <motion.a className="primary-button" href={donationUrl} whileHover={{ y: -2 }} whileTap={{ scale: 0.98 }}>Support ZEN</motion.a> : <span className="disabled-button">Support details not configured</span>}{donation.accountNumber && donationUrl ? <motion.a className="text-link" href={donationUrl} whileHover={{ y: -2 }}>Other ways to support</motion.a> : null}</aside> : null}
      </div>
    </section>
  );
}
