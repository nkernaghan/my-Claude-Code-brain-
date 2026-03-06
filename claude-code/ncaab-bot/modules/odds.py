"""
Odds ingestion and line-movement tracking via The Odds API.
Docs: https://the-odds-api.com/liveapi/guides/v4/

Each call saves a timestamped row so we can track opening vs current line.
Requires ODDS_API_KEY in .env.

Free tier: ~500 requests/month. One call per day is plenty for a daily report.
"""
import os
import sys
from difflib import get_close_matches
from typing import Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    ODDS_API_KEY, ODDS_API_BASE, ODDS_SPORT,
    ODDS_REGIONS, ODDS_MARKETS, ODDS_BOOKS, HEADERS
)
from modules.database import get_connection


def fetch_odds() -> list[dict]:
    """
    Fetch current NCAAB odds from The Odds API.
    Returns a list of game-odds dicts (one per event, averaged across books).

    If ODDS_API_KEY is missing, prints a warning and returns empty list.
    """
    if not ODDS_API_KEY:
        print("[odds] WARNING: ODDS_API_KEY not set. Skipping odds fetch.")
        print("       Get a free key at https://the-odds-api.com")
        return []

    url = f"{ODDS_API_BASE}/sports/{ODDS_SPORT}/odds"
    params = {
        "apiKey":  ODDS_API_KEY,
        "regions": ODDS_REGIONS,
        "markets": ODDS_MARKETS,
        "oddsFormat": "american",
        "bookmakers": ",".join(ODDS_BOOKS),
    }

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        remaining = resp.headers.get("x-requests-remaining", "?")
        print(f"[odds] Odds API requests remaining: {remaining}")
        resp.raise_for_status()
        raw = resp.json()
    except requests.RequestException as e:
        print(f"[odds] Odds API fetch failed: {e}")
        return []

    games = []
    for event in raw:
        parsed = _parse_event(event)
        if parsed:
            games.append(parsed)

    print(f"[odds] Fetched odds for {len(games)} games.")
    return games


def _parse_event(event: dict) -> Optional[dict]:
    """
    Parse a single Odds API event. Averages spread, total, and ML
    across all available bookmakers to get a consensus line.
    """
    home = event.get("home_team", "")
    away = event.get("away_team", "")
    commence = event.get("commence_time", "")[:10]
    odds_id = event.get("id", "")

    spreads, totals, home_mls, away_mls = [], [], [], []

    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            if market["key"] == "spreads":
                for outcome in market.get("outcomes", []):
                    if outcome["name"] == home:
                        spreads.append(outcome.get("point", 0))
            elif market["key"] == "totals":
                for outcome in market.get("outcomes", []):
                    if outcome["name"] == "Over":
                        totals.append(outcome.get("point", 0))
            elif market["key"] == "h2h":
                for outcome in market.get("outcomes", []):
                    if outcome["name"] == home:
                        home_mls.append(outcome.get("price", 0))
                    elif outcome["name"] == away:
                        away_mls.append(outcome.get("price", 0))

    # Need at least some data to be useful
    if not spreads and not totals:
        return None

    return {
        "odds_id":    odds_id,
        "game_date":  commence,
        "home_team":  home,
        "away_team":  away,
        "spread":     _avg(spreads),     # home team spread (negative = home favored)
        "total":      _avg(totals),
        "home_ml":    _avg_int(home_mls),
        "away_ml":    _avg_int(away_mls),
        "books_count": len(event.get("bookmakers", [])),
    }


def save_odds(odds_list: list[dict], game_id_map: dict) -> None:
    """
    Save odds rows to DB. game_id_map maps odds_team_pair -> ESPN game_id.
    Each save is timestamped, enabling line movement tracking.
    """
    if not odds_list:
        return
    conn = get_connection()
    cur = conn.cursor()
    saved = 0
    for o in odds_list:
        game_id = game_id_map.get(o["odds_id"], o["odds_id"])
        cur.execute("""
            INSERT INTO odds (game_id, sportsbook, spread, home_ml, away_ml, total)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            game_id,
            f"consensus_{o.get('books_count', 0)}_books",
            o.get("spread"),
            o.get("home_ml"),
            o.get("away_ml"),
            o.get("total"),
        ))
        saved += 1
    conn.commit()
    conn.close()
    print(f"[odds] Saved {saved} odds records.")


def get_line_movement(game_id: str) -> dict:
    """
    Return opening line (first recorded) vs current line (most recent) for a game.
    Flags games where the line moved >= 1.5 points.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT spread, total, home_ml, away_ml, fetched_at
        FROM odds
        WHERE game_id = ?
        ORDER BY fetched_at ASC
    """, (game_id,))
    rows = cur.fetchall()
    conn.close()

    if not rows:
        return {"available": False}

    opening = dict(rows[0])
    current = dict(rows[-1])

    spread_move = None
    if opening["spread"] is not None and current["spread"] is not None:
        spread_move = round(current["spread"] - opening["spread"], 1)

    total_move = None
    if opening["total"] is not None and current["total"] is not None:
        total_move = round(current["total"] - opening["total"], 1)

    big_move = abs(spread_move or 0) >= 1.5

    return {
        "available":    True,
        "opening_spread": opening["spread"],
        "current_spread": current["spread"],
        "spread_move":    spread_move,
        "opening_total":  opening["total"],
        "current_total":  current["total"],
        "total_move":     total_move,
        "big_move":       big_move,
        "fetches":        len(rows),
    }


def match_odds_to_espn(odds_list: list[dict], espn_games: list[dict]) -> dict:
    """
    Fuzzy-match Odds API team names to ESPN game IDs.
    Returns {odds_id: espn_game_id}.

    Team names differ across sources (e.g. "UNC" vs "North Carolina Tar Heels"),
    so we use difflib closest-match with a 0.6 cutoff.
    """
    espn_names = {}  # normalized_name -> game_id
    for g in espn_games:
        espn_names[_norm(g["home_team_name"])] = g["id"]
        espn_names[_norm(g["away_team_name"])] = g["id"]

    mapping = {}
    for o in odds_list:
        home_norm = _norm(o["home_team"])
        candidates = list(espn_names.keys())
        matches = get_close_matches(home_norm, candidates, n=1, cutoff=0.55)
        if matches:
            mapping[o["odds_id"]] = espn_names[matches[0]]

    return mapping


def get_latest_odds(game_id: str) -> Optional[dict]:
    """Return the most recently saved odds row for a game."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM odds WHERE game_id = ?
        ORDER BY fetched_at DESC LIMIT 1
    """, (game_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


# --- helpers ---

def _avg(values: list) -> Optional[float]:
    valid = [v for v in values if v is not None]
    if not valid:
        return None
    return round(sum(valid) / len(valid), 1)


def _avg_int(values: list) -> Optional[int]:
    avg = _avg(values)
    return int(avg) if avg is not None else None


def _norm(name: str) -> str:
    """Normalize team name for fuzzy matching."""
    replacements = {
        "state": "st",
        "university": "",
        "college": "",
        "the": "",
    }
    name = name.lower().strip()
    for old, new in replacements.items():
        name = name.replace(old, new)
    return " ".join(name.split())
