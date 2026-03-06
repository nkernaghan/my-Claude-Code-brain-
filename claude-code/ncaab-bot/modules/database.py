"""
SQLite database setup. All bot data is stored here for review and reproducibility.
Run init_db() once before using any other module.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    """Return a connection to the SQLite database. Creates the file if needed."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row   # rows behave like dicts
    conn.execute("PRAGMA journal_mode=WAL")  # better concurrent reads
    return conn


def init_db():
    """Create all tables if they don't already exist."""
    conn = get_connection()
    cur = conn.cursor()

    # ---------- Games ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS games (
            id              TEXT PRIMARY KEY,
            game_date       TEXT NOT NULL,
            home_team_id    TEXT,
            home_team_name  TEXT,
            away_team_id    TEXT,
            away_team_name  TEXT,
            venue           TEXT,
            neutral_site    INTEGER DEFAULT 0,
            status          TEXT DEFAULT 'scheduled',
            home_score      INTEGER,
            away_score      INTEGER,
            fetched_at      TEXT DEFAULT (datetime('now'))
        )
    """)

    # ---------- Odds (one row per fetch — tracks line movement) ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS odds (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id     TEXT,
            fetched_at  TEXT DEFAULT (datetime('now')),
            sportsbook  TEXT,
            spread      REAL,       -- from home team's perspective (negative = home favored)
            home_ml     INTEGER,
            away_ml     INTEGER,
            total       REAL,
            FOREIGN KEY (game_id) REFERENCES games(id)
        )
    """)

    # ---------- Team efficiency (from Bart Torvik) ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_stats (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            team_name   TEXT,
            torvik_name TEXT,       -- exact name as it appears on Torvik
            season      INTEGER,
            fetched_at  TEXT DEFAULT (datetime('now')),
            rank        INTEGER,
            wins        INTEGER,
            losses      INTEGER,
            adj_o       REAL,       -- adjusted offensive efficiency (pts per 100 poss)
            adj_d       REAL,       -- adjusted defensive efficiency
            adj_t       REAL,       -- adjusted tempo (possessions per 40 min)
            barthag     REAL,       -- power rating (prob of beating avg D1 team)
            -- Four Factors (offense)
            efg_pct     REAL,       -- effective field goal %
            to_pct      REAL,       -- turnover rate
            or_pct      REAL,       -- offensive rebounding %
            ft_rate     REAL,       -- free throw rate (FTA/FGA)
            -- Four Factors (defense / opponent)
            opp_efg     REAL,
            opp_to      REAL,
            opp_or      REAL,
            opp_ft      REAL,
            -- Shot profile
            two_pct     REAL,       -- 2-pt %
            three_pct   REAL,       -- 3-pt %
            three_rate  REAL        -- 3-pt attempt rate
        )
    """)

    # ---------- Game logs (individual game results per team) ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS game_logs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id         TEXT,
            team_name       TEXT,
            game_id         TEXT,
            game_date       TEXT,
            opponent_id     TEXT,
            opponent_name   TEXT,
            location        TEXT,   -- 'home' / 'away' / 'neutral'
            team_score      INTEGER,
            opp_score       INTEGER,
            result          TEXT,   -- 'W' or 'L'
            margin          INTEGER,
            opp_rank        INTEGER,    -- opponent KenPom/Torvik rank if available
            covered         INTEGER,    -- 1=covered, 0=not covered, NULL=unknown
            fetched_at      TEXT DEFAULT (datetime('now'))
        )
    """)

    # ---------- Injuries ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS injuries (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id         TEXT,
            team_name       TEXT,
            player_name     TEXT,
            position        TEXT,
            status          TEXT,   -- 'Out' / 'Questionable' / 'Day-To-Day' / 'Suspended'
            injury_type     TEXT,
            details         TEXT,
            fetched_at      TEXT DEFAULT (datetime('now'))
        )
    """)

    # ---------- Reports (full text saved for later review) ----------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reports (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id             TEXT,
            report_date         TEXT,
            projected_spread    REAL,
            projected_total     REAL,
            confidence_score    REAL,
            lean                TEXT,
            report_text         TEXT,
            created_at          TEXT DEFAULT (datetime('now'))
        )
    """)

    conn.commit()
    conn.close()
    print("Database initialized.")


def dict_from_row(row) -> dict:
    """Convert a sqlite3.Row to a plain dict."""
    return dict(zip(row.keys(), tuple(row)))
