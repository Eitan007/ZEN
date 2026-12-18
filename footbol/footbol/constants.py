CSV_HEADER = (
    "HOME,AWAY,COMP,GOAL_PERCENT,WIN_PERCENT,TABLE DIFF,HOME_FORM,AWAY_LOSS_FORM,"
    "HOME_GEN_FORM,H2HOME_NAME,H2H_FORM,HOME_GF,AWAY_GA,HOME_GA,AWAY_GF,"
    "H2H_GOALS"
)

# A small source snapshot. It covers the five home, five away, and five
# general results without letting every cached fixture become an archive.
MAX_HISTORY_ROWS = 20
UPDATER_INTERVAL_SECONDS = 5 * 60 * 60
DEFAULT_DATA_DIR = "data"

CHROMIUM_CANDIDATES = (
    "chromium-browser",
    "chromium",
    "google-chrome-stable",
    "google-chrome",
)
