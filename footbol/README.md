# footbol

Soccerway match analysis pipeline (Python). Same workflow as before: scrape → cache → calculate → CSV, with incremental updates every 5 hours.

## Requirements

- Python 3.10+
- Chromium or Google Chrome (`chromium`, `chromium-browser`, or `google-chrome`)

## Install

```bash
cd footbol
pip install -e .
```

## Commands

```bash
footbol scrape 2023/03/15
footbol update
footbol daemon
```

Or without install:

```bash
python -m footbol scrape 2023/03/15
```

## Data

- `data/cache/*.cache` — per-fixture histories (compatible with old C++ cache format)
- `data/global.state` — last update time + CSV path
- `Match Analysis YYYY-MM-DD.csv` — output
