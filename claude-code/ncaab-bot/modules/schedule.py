"""
Fetches today's (or a given date's) NCAAB schedule from the ESPN API.
No API key required.

ESPN scoreboard endpoint returns Division I games with basic odds when available.
"""
import os
import sys
from datetime import datetime, date
from typing import Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import ESPN_BASE, HEADERS
from modules.database import get_connection


def fetch_schedule(target_date: Optional[date] = None) -> list[dict]:
    """
    Pull the NCAAB schedule for target_date (defaults to today).
    Returns a list of game dicts.

    NOTE: ESPN groups=50 filters to Division I. limit=200 captures full slates.
    """
    if target_date is None:
        target_date = date.today()

    date_str = target_date.strftime("%Y%m%d")
    url = f"{ESPN_BASE}/scoreboard"
    params = {
        "groups": 50,       # D-I only
        "limit": 200,
        "dates": date_str,
    }

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"[schedule] ESPN fetch failed: {e}")
        return []

    games = []
    for event in data.get("events", []):
        game = _parse_event(event)
        if game:
            games.append(game)

    print(f"[schedule] Found {len(games)} games for {target_date}")
    return games


def _parse_event(event: dict) -> Optional[dict]:
    """Parse a single ESPN event into our game dict format."""
    competitions = event.get("competitions", [])
    if not competitions:
        return None
    comp = competitions[0]

    competitors = comp.get("competitors", [])
    if len(competitors) < 2:
        return None

    # ESPN labels one competitor 'home' and one 'away'
    home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
    away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])

    home_team = home.get("team", {})
    away_team = away.get("team", {})

    # Venue
    venue_data = comp.get("venue", {})
    venue = venue_data.get("fullName", "Unknown")
    neutral = comp.get("neutralSite", False)

    # Status
    status_data = event.get("status", {}).get("type", {})
    status = status_data.get("name", "scheduled").lower()

    # Scores (only present when game is in progress or complete)
    home_score = _safe_int(home.get("score"))
    away_score = _safe_int(away.get("score"))

    # ESPN sometimes embeds basic odds on the competition object
    espn_odds = comp.get("odds", [{}])[0] if comp.get("odds") else {}
    embedded_spread = espn_odds.get("spread")       # e.g. -4.5 (from home perspective)
    embedded_total  = espn_odds.get("overUnder")

    game_date = event.get("date", "")[:10]  # ISO date only

    return {
        "id":              event.get("id", ""),
        "game_date":       game_date,
        "home_team_id":    home_team.get("id", ""),
        "home_team_name":  home_team.get("displayName", home_team.get("name", "")),
        "home_team_abbr":  home_team.get("abbreviation", ""),
        "away_team_id":    away_team.get("id", ""),
        "away_team_name":  away_team.get("displayName", away_team.get("name", "")),
        "away_team_abbr":  away_team.get("abbreviation", ""),
        "venue":           venue,
        "neutral_site":    1 if neutral else 0,
        "status":          status,
        "home_score":      home_score,
        "away_score":      away_score,
        "espn_spread":     embedded_spread,
        "espn_total":      embedded_total,
    }


def save_games(games: list[dict]) -> None:
    """Upsert games into the database."""
    if not games:
        return
    conn = get_connection()
    cur = conn.cursor()
    for g in games:
        cur.execute("""
            INSERT INTO games
                (id, game_date, home_team_id, home_team_name,
                 away_team_id, away_team_name, venue, neutral_site, status,
                 home_score, away_score)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status     = excluded.status,
                home_score = excluded.home_score,
                away_score = excluded.away_score,
                fetched_at = datetime('now')
        """, (
            g["id"], g["game_date"],
            g["home_team_id"], g["home_team_name"],
            g["away_team_id"], g["away_team_name"],
            g["venue"], g["neutral_site"], g["status"],
            g["home_score"], g["away_score"],
        ))
    conn.commit()
    conn.close()
    print(f"[schedule] Saved {len(games)} games to DB.")


def get_games_for_date(target_date: Optional[date] = None) -> list[dict]:
    """Retrieve saved games for a date from the DB."""
    if target_date is None:
        target_date = date.today()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM games WHERE game_date = ?",
        (target_date.isoformat(),)
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def _safe_int(val) -> Optional[int]:
    try:
        return int(val)
    except (TypeError, ValueError):
        return None
