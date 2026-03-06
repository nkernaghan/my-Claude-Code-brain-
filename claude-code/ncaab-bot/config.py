"""
Central configuration. All constants and environment variables live here.
"""
import os
from dotenv import load_dotenv

load_dotenv()

# --- API credentials ---
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "")

# --- Season ---
SEASON_YEAR = int(os.getenv("SEASON_YEAR", "2026"))  # 2026 = 2025-26 season

# --- Storage ---
DB_PATH = os.path.join(os.path.dirname(__file__), "data", "ncaab.db")
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")

# --- ESPN (no auth required) ---
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
ESPN_CDN  = "https://cdn.espn.com/core/mens-college-basketball"

# --- The Odds API ---
ODDS_API_BASE = "https://api.the-odds-api.com/v4"
ODDS_SPORT    = "basketball_ncaab"
ODDS_REGIONS  = "us"
ODDS_MARKETS  = "spreads,totals,h2h"
ODDS_BOOKS    = ["draftkings", "fanduel", "betmgm", "caesars"]

# --- Bart Torvik ---
TORVIK_BASE = "https://barttorvik.com"

# --- Analysis params ---
FORM_GAMES = 10          # "last N" window
MIN_CONFIDENCE = 40      # minimum confidence score to show lean
HIGH_CONFIDENCE = 70     # threshold for "strong lean" label

# --- Request headers (be a polite scraper) ---
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
}
