# Goal Rollover

ZEN has two separate parts:

1. A **private daily job** on your computer. It gets fixtures and live odds,
   calculates predictions, and keeps the real rollover record in SQLite.
2. A **Next.js website on Vercel**. It shows published JSON files only.

Visitors never connect to your computer, the odds provider, or the private
SQLite database. Your odds key never goes into the website.

## How the data moves

```text
Your scheduled computer
  scrape -> calculate -> live odds -> private SQLite ledger
                                          |
                                          v
                dashboard.json + site.json + optional backtest.json
                                          |
                                          v
              protected Vercel sync -> Vercel Blob -> visitor browser
```

The website does not run the scraper, use your odds key, or open your private
SQLite file. It has two small server routes. One reads the public JSON files.
The other accepts a protected upload from your computer. After the first
deployment, the daily job replaces the JSON files without a new deployment:

- `/data/dashboard.json` — predictions, live prices, current slip, and history.
- `/data/site.json` — optional public contact email and donation link.
- `/data/backtest.json` — optional past-season history. It contains real match
  results plus configured market odds, stakes, payouts, and balance records.
  It is separate from the live ledger until explicitly seeded.

Vercel Blob stores these three public documents. The upload route requires a
secret token. The browser reads them through the website route. This means a
daily JSON update does not rebuild the website and does not expose your
computer to visitors.

## Private setup

Install the job on the computer that holds your cache and daily schedule:

```bash
pip install -e .
cp .env.example .env
```

Set your real private values in `.env`:

```bash
FOOTBOL_ODDS_PROVIDER=sportybet
FOOTBOL_SPORTYBET_ODDS_URL=https://your-private-sportybet-export.example/feed
# Or use a private saved export instead of a URL:
# FOOTBOL_ODDS_FILE=/private/path/sportybet-latest.json
FOOTBOL_BASE_STAKE=100
FOOTBOL_STARTING_RESERVE=1000
FOOTBOL_MAX_SLIP_LEGS=8
FOOTBOL_DEFAULT_SLIP_MODE=balanced
FOOTBOL_STATIC_DATA_DIR=/path/that/your-static-host/publishes/data
FOOTBOL_BACKTEST_SOURCE_FILE=/private/path/2025-26-completed-fixtures.json
FOOTBOL_BACKTEST_OUTPUT_FILE=/path/that/your-static-host/publishes/data/backtest.json
FOOTBOL_CONTACT_EMAIL=hello@your-domain.example
# Keep false until you want the donation card to appear on the public site.
FOOTBOL_DONATIONS_ENABLED=false
FOOTBOL_DONATION_URL=https://your-donation-page.example
FOOTBOL_DONATION_BANK=Your-bank-name
FOOTBOL_DONATION_ACCOUNT=Your-public-account-number
FOOTBOL_DONATION_HOLDER=Your-account-name

# Vercel deployment. Use your real Vercel subdomain and the same secret that
# you added to Vercel project settings.
FOOTBOL_VERCEL_SYNC_URL=https://zen.example.com/api/admin/sync
FOOTBOL_SYNC_TOKEN=<the-same-long-random-secret>
ZEN_DATA_PREFIX=zen-data
```

Contact and donation values are private job settings, not source-code
settings. The daily job copies the contact email into public `site.json`.
It copies donation details only when `FOOTBOL_DONATIONS_ENABLED=true`.
Do not add API keys, passwords, or other secret payment details to these values.

`FOOTBOL_STATIC_DATA_DIR` is the local folder from which the job reads the
three files before it sends them to Vercel. Never upload result CSV files,
SQLite, or `.env`.

The private `data/rollover.sqlite3` file stays on the job computer. It saves
the exact selections, odds, rules, and model version for each day. This keeps
old slips correct if the scoring system changes later.

The money record has two parts. The reserve is money not currently on a
slip. The active rollover is the current slip stake. A win replaces the
active amount with its payout. A loss makes the active amount zero. The next
streak starts only when the reserve can provide the base stake.

Test the configured private odds source before the first daily run:

```bash
footbol odds-status
```

This command reports whether the source works and how many events it returned.
It never prints a secret or the configured source URL.

## Deploy the website to Vercel

Create a Vercel project with `footbol/web` as the project root. Use the
Next.js preset. Add a Vercel Blob store to this project. Vercel then creates
`BLOB_READ_WRITE_TOKEN` for the project. Add this second secret yourself:

```text
FOOTBOL_SYNC_TOKEN=<long-random-secret>
ZEN_DATA_PREFIX=zen-data
```

The same `FOOTBOL_SYNC_TOKEN` must be in your local `.env`. Do not commit it.
Deploy once after adding these variables. The API routes are then available at
`/api/data/dashboard.json` and `/api/admin/sync`.

Build locally when you change the website code:

```bash
cd web
npm ci
npm run build
```

`npm run build` checks the production app. Vercel builds and deploys the app
from the `footbol/web` folder. Do not upload `web/out` for this setup.

### Add a subdomain

In Vercel, open **Project settings → Domains** and add a name such as
`zen.example.com`. Vercel shows the DNS record that it needs. At your domain
registrar, add that exact record, usually a CNAME for `zen` pointing to the
Vercel target shown on screen. Wait for DNS verification, then open the
subdomain. The exact target can differ, so use the value Vercel displays.

For a local first build, create the data files before `npm run build`:

```bash
cd ..
footbol publish-static data "Match Analysis 2026-11-23.csv" web/public/data
```

## Run the daily job

Run this once each day with your scheduler:

```bash
footbol daily-static 2026/11/23 data "Match Analysis 2026-11-23.csv" /path/that/your-static-host/publishes/data
```

For a local scheduler, use the included runner instead. It prevents two jobs
from running at the same time, so an accidental duplicate schedule cannot use
extra live-odds credits:

```bash
scripts/run-daily.sh 2026/11/23 data "Match Analysis 2026-11-23.csv" /path/that/your-static-host/publishes/data
```

With no arguments, it uses today's local date, `data`, the matching analysis
CSV name, and the public folder from `config.json`. A cron example is below;
choose a local time after the in-scope matches have finished:

```cron
30 10 * * * cd /your/private/footbol && scripts/run-daily.sh >> logs/daily.log 2>&1
```

The computer must be powered on and connected at the scheduled time. If it is
off, start the job later. The missed-day check then catches up before it
publishes the new board.

The job writes the public JSON files only after the private work succeeds,
then sends them to Vercel when `FOOTBOL_VERCEL_SYNC_URL` is configured. A
failed upload leaves the previous Vercel data in place and returns an error.

If a source problem made today's board incomplete, run the same command once
with `--force`. It rebuilds the team form and replaces today's public board.
It keeps the existing slip for that date, so it does not create a second slip.
The command refuses a date older than the last successful daily job. Use the
historical record command for past seasons instead.

It scrapes fixtures, updates the calculations, gets the configured live odds,
settles yesterday's slip when results exist, creates today's rollover slip,
and replaces the normal public JSON files safely. It does not rebuild the
website.

Useful commands:

```bash
footbol scrape 2026/11/23
footbol update
footbol publish-static data "Match Analysis 2026-11-23.csv" web/public/data
footbol export-web data "Match Analysis 2026-11-23.csv" web/local/dashboard.json
# Send already-created JSON files without running the scraper:
footbol sync-vercel web/public/data
```

## Historical past-season record

This is a past-result accuracy check and a historical slip record. It shows
which past predictions qualified, which mode selections were grouped together,
and whether each group was correct. Because old bookmaker odds are not
available, it uses the configured market odds for that period. The money fields
show the resulting historical ledger.

Keep the completed-result CSV files in a private folder outside `web/public`
and outside the static-host upload folder. Each CSV needs date, home-team,
away-team, home-goal, and away-goal columns. The importer accepts the common
names `Date`, `HomeTeam`/`Home`, `AwayTeam`/`Away`, and `FTHG`/`HG` plus
`FTAG`/`AG`. Empty score rows are ignored because those fixtures were not
completed. For one CSV that contains many seasons, add `rowSeason` to that
source entry to keep only the requested season.

Copy [the example source list](examples/historical-sources-2025-26.example.json)
to your private folder. Add result files from a provider whose licence permits
this use. Record its name, licence, and terms URL in `provenance`. The public
the history keeps that record, so visitors can see where its past results came from.
Each `file` path is relative to the source list. If the provider allows direct
downloading, add its HTTPS `url` and run this first:

```bash
footbol download-results private-data/historical-sources-2025-26.json
```

The download command does not select, scrape, or hide a data source. It only
downloads URLs that you put in the private source list. Then run:

```bash
footbol import-results private-data/historical-sources-2025-26.json private-data/2025-26-completed-fixtures.json
footbol backtest private-data/2025-26-completed-fixtures.json
```

The first command combines and checks completed results. The second command
uses the same scoring rules as the daily job. For each date, it calculates all
predictions before it adds that date's results. This prevents future results
from affecting an earlier date. The website shows the generated report on
History. The historical slips also appear in the same record timeline as live
slips. They stay separate from the live balance and rollover ledger by default.
To continue the selected history mode into an empty live ledger, use
`--seed-ledger`. The command refuses to overwrite a ledger that already has
slips.
Without a custom output path, the report updates both `web/public/data` and
the already-built `web/out/data` copy, so the static site can show it without
another website build.

### Private API-Football import

If you have a direct API-Football account, the project can make the private
completed-result file for you. Add its key only to footbol/.env:

    FOOTBOL_FOOTBALL_API_KEY=your-private-api-football-key

Then run:

    footbol fetch-api-football-results private-data/api-football-2025-completed-fixtures.json 2025
    footbol backtest private-data/api-football-2025-completed-fixtures.json

Or run both steps with the checked-in helper:

    scripts/run-historical-replay.sh 2025

If this command stops with `Missing API-Football key`, no historical record has
been made. Add the key, or provide a completed-results manifest first. The
script never fills the report with invented matches.

For a manifest of licensed CSV sources, pass the manifest as the third
argument. The helper downloads only the HTTPS URLs listed in that manifest,
imports the completed rows, and then builds the history:

    scripts/run-historical-replay.sh 2025 private-data/2025-26-completed-fixtures.json private-data/historical-sources-2025-26.json

You can also set `FOOTBOL_HISTORY_MANIFEST` instead of passing the third
argument. A manifest does not need an API-Football key.

The helper stops before making a request when no API-Football key is present.
If the completed-fixtures file already exists, it uses that file and does not
need the key. It keeps the completed fixtures in `private-data/` and writes
only the result-only report to the public data folder.

The import asks API-Football only for completed fixtures in the configured
league scope. It saves the small fields needed for the history, not the full
provider response and never the key. The private source file is ignored by
Git. Check that your API-Football plan covers the requested season and leagues
before running it.

## Predictions and odds

One fixture can create separate prediction cards:

- Home +2 handicap: `WIN_PERCENT >= 80` and a live handicap price.
- Home team to win: `WIN_PERCENT >= 80` and a live home-win price.
- Home team to win or draw: `WIN_PERCENT >= 80` and a live double-chance price.
- Over 0.5 goals: `GOAL_PERCENT >= 80` and a live totals price.

The default live feed is SportyBet. The private daily job reads decimal prices
for those exact markets. No odds are estimated. A public card appears only when its
own score passes the rule and the feed supplies a live price for it. The three
home-result cards are separate choices, but the slip generator allows at most
one card from a fixture. The H2H
goals signal is separate: a past 2-0 game counts as a signal because it had a
goal, and it can therefore win an Over 0.5 goals bet.

The source scope includes the first and second divisions, plus the configured
national cups, in England, Spain, Italy, Germany, France, Brazil, Argentina,
and Chile. Set
`FOOTBOL_COMPETITIONS` to a
semicolon-separated list of source competition labels if the scraper uses
different names. SportyBet is selected by `FOOTBOL_ODDS_PROVIDER=sportybet`.
Set `FOOTBOL_SPORTYBET_ODDS_URL` to a private rendered export URL, or set
`FOOTBOL_ODDS_FILE` to a private saved export. The exporter first tries a
normal request and then uses Chromium when the page needs JavaScript. Keep
the source private. The old Odds API adapter remains only as an explicit
legacy provider and is not used by the default daily job.

Each stored team form belongs to one stable team ID and one competition ID.
It holds only the current summary and its `last_match_date`, not a growing
copy of every past match. The job stores its last *successful* daily date.
If that date was yesterday, it reads today’s fixture and reuses the stored
team form only when the fixture page confirms the same competition. It still
refreshes that fixture’s H2H data. If either saved record is missing or the
competition is unclear, it safely fetches and replaces that team’s form.
If any days were missed, it fetches and replaces all needed team summaries.
It never appends duplicate records. The away-form score is an **away-loss**
score: away loss = 1, draw = 0.5, away win = 0. It supports the current
home-win pick.
Head-to-head is different: it belongs to one scheduled fixture, not either
team. The job refreshes that fixture's latest two meetings and uses the
fixture H2H result in that fixture's prediction.

The slip engine considers the top 20 qualifying predictions. It saves three
choices and uses at most one market from each fixture:

- **Low exposure**: fewest selections that reach combined odds of `1.18`.
- **Higher return**: highest sampled combined odds, up to `4.00`.
- **Balanced**: a middle choice for count, odds, and score.

When a daily slip is first made, its exact picks, live provider prices, and
rules are frozen in the private SQLite record. Its history is then published
as read-only output for the website.

Set `FOOTBOL_MAXIMUM_COMBINED_ODDS` to change the `4.00` limit. The limit is
saved with each slip, so old history remains correct.
