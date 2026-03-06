"""
Recent form analysis using ESPN's team schedule endpoint.

Computes for each team's last N games:
  - Record (W-L)
  - Average points scored and allowed
  - ATS record (if spread data available)
  - Trend: improving / declining / inconsistent / stable
  - Strength of competition (opponent rank where known)
"""
import os
import sys
from typing import Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import ESPN_BASE, HEADERS, FORM_GAMES, SEASON_YEAR
from modules.database import get_connection


def fetch_team_game_log(team_id: str, year: int = SEASON_YEAR) -> list[dict]:
    """
    Fetch a team's full season schedule/results from ESPN.
    Returns a list of game dicts, most recent first.

    NOTE: Only completed games have scores. Future games are included but skipped.
    """
    url = f"{ESPN_BASE}/teams/{team_id}/schedule"
    params = {"season": year}

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        print(f"[recent_form] ESPN schedule fetch failed for team {team_id}: {e}")
        return []

    games = []
    for event in data.get("events", []):
        game = _parse_schedule_event(event, team_id)
        if game:
            games.append(game)

    # Sort by date descending (most recent first)
    games.sort(key=lambda g: g["game_date"], reverse=True)
    return games


def _parse_schedule_event(event: dict, team_id: str) -> Optional[dict]:
    """Parse a single schedule event from ESPN team schedule response."""
    comps = event.get("competitions", [])
    if not comps:
        return None
    comp = comps[0]

    # Skip games not yet played
    status = comp.get("status", {}).get("type", {})
    if not status.get("completed", False):
        return None

    competitors = comp.get("competitors", [])
    if len(competitors) < 2:
        return None

    # Find this team vs the opponent
    my_team = next((c for c in competitors if c.get("id") == str(team_id)), None)
    opp     = next((c for c in competitors if c.get("id") != str(team_id)), None)

    if not my_team or not opp:
        # Fallback: use home/away
        my_team = competitors[0]
        opp     = competitors[1]

    location = my_team.get("homeAway", "home")
    neutral  = comp.get("neutralSite", False)
    if neutral:
        location = "neutral"

    try:
        # ESPN returns score as either a plain string, an int, or a dict {"value": X}
        raw_mine = my_team.get("score", 0)
        raw_opp  = opp.get("score", 0)
        if isinstance(raw_mine, dict):
            raw_mine = raw_mine.get("value", raw_mine.get("displayValue", 0))
        if isinstance(raw_opp, dict):
            raw_opp = raw_opp.get("value", raw_opp.get("displayValue", 0))
        team_score = int(float(raw_mine))
        opp_score  = int(float(raw_opp))
    except (TypeError, ValueError):
        return None

    result = "W" if team_score > opp_score else "L"
    margin = team_score - opp_score

    opp_team = opp.get("team", {})
    # Opponent rank from ESPN (curatedRank or seed)
    opp_rank = None
    if opp.get("curatedRank", {}).get("current"):
        opp_rank = opp["curatedRank"]["current"]

    game_date = event.get("date", "")[:10]

    return {
        "game_id":       event.get("id", ""),
        "game_date":     game_date,
        "opponent_id":   opp_team.get("id", ""),
        "opponent_name": opp_team.get("displayName", opp_team.get("name", "")),
        "location":      location,
        "team_score":    team_score,
        "opp_score":     opp_score,
        "result":        result,
        "margin":        margin,
        "opp_rank":      opp_rank,
    }


def save_game_logs(team_id: str, team_name: str, games: list[dict]) -> None:
    """Upsert game log rows for a team."""
    if not games:
        return
    conn = get_connection()
    cur = conn.cursor()
    for g in games:
        # Use (team_id, game_id) as natural unique key
        cur.execute("""
            INSERT OR IGNORE INTO game_logs
                (team_id, team_name, game_id, game_date, opponent_id, opponent_name,
                 location, team_score, opp_score, result, margin, opp_rank)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            str(team_id), team_name,
            g["game_id"], g["game_date"],
            g["opponent_id"], g["opponent_name"],
            g["location"], g["team_score"], g["opp_score"],
            g["result"], g["margin"], g.get("opp_rank"),
        ))
    conn.commit()
    conn.close()


def analyze_recent_form(games: list[dict], n: int = FORM_GAMES) -> dict:
    """
    Compute form metrics over the last N completed games.

    Returns a dict with:
      - record (W-L string)
      - wins, losses
      - avg_scored, avg_allowed, avg_margin
      - trend: 'improving' / 'declining' / 'inconsistent' / 'stable'
      - quality_wins: games vs ranked opponents
      - home_record, away_record, neutral_record
    """
    recent = games[:n]
    if not recent:
        return {"error": "No completed games found"}

    wins   = sum(1 for g in recent if g["result"] == "W")
    losses = len(recent) - wins

    avg_scored  = round(sum(g["team_score"] for g in recent) / len(recent), 1)
    avg_allowed = round(sum(g["opp_score"]  for g in recent) / len(recent), 1)
    avg_margin  = round(sum(g["margin"]     for g in recent) / len(recent), 1)

    # Location splits
    home_games    = [g for g in recent if g["location"] == "home"]
    away_games    = [g for g in recent if g["location"] == "away"]
    neutral_games = [g for g in recent if g["location"] == "neutral"]

    def _record(glist):
        w = sum(1 for g in glist if g["result"] == "W")
        return f"{w}-{len(glist)-w}" if glist else "0-0"

    # Quality wins: games where opponent is ranked (top 100 Torvik/ESPN)
    quality_wins = [
        g for g in recent
        if g["result"] == "W" and g.get("opp_rank") and g["opp_rank"] <= 100
    ]

    # Trend: compare first half vs second half scoring margins
    trend = _compute_trend(recent)

    # Strength filter: what % of last N came against ranked opponents?
    ranked_games = [g for g in recent if g.get("opp_rank") and g["opp_rank"] <= 100]
    pct_vs_ranked = round(len(ranked_games) / len(recent) * 100) if recent else 0

    return {
        "games_analyzed": len(recent),
        "record":         f"{wins}-{losses}",
        "wins":           wins,
        "losses":         losses,
        "avg_scored":     avg_scored,
        "avg_allowed":    avg_allowed,
        "avg_margin":     avg_margin,
        "trend":          trend,
        "home_record":    _record(home_games),
        "away_record":    _record(away_games),
        "neutral_record": _record(neutral_games),
        "quality_wins":   len(quality_wins),
        "pct_vs_ranked":  pct_vs_ranked,
        "games":          recent,   # raw game list for shared-opponent lookups
    }


def _compute_trend(games: list[dict]) -> str:
    """
    Compare margins in the first half of games vs the second half.
    Positive delta = improving, negative = declining, noisy = inconsistent.
    """
    if len(games) < 4:
        return "insufficient data"

    half = len(games) // 2
    # games are sorted most-recent first, so games[:half] = recent
    recent_half = games[:half]
    older_half  = games[half:]

    recent_avg = sum(g["margin"] for g in recent_half) / len(recent_half)
    older_avg  = sum(g["margin"] for g in older_half)  / len(older_half)

    delta = recent_avg - older_avg

    # High variance in margins = inconsistent
    margins = [g["margin"] for g in games]
    variance = max(margins) - min(margins)

    if variance > 40:
        return "inconsistent"
    elif delta > 5:
        return "improving"
    elif delta < -5:
        return "declining"
    else:
        return "stable"


def format_form_summary(team_name: str, form: dict) -> str:
    """Return a one-paragraph plain-English form summary."""
    if "error" in form:
        return f"{team_name}: {form['error']}"

    trend_desc = {
        "improving":         "playing better recently",
        "declining":         "trending downward",
        "inconsistent":      "showing inconsistent results",
        "stable":            "playing consistently",
        "insufficient data": "limited data available",
    }.get(form["trend"], form["trend"])

    lines = [
        f"Last {form['games_analyzed']} games: {form['record']} record | "
        f"Avg score: {form['avg_scored']:.0f}-{form['avg_allowed']:.0f} "
        f"(margin: {form['avg_margin']:+.1f})"
    ]

    if form["home_record"] != "0-0":
        lines.append(f"  Home: {form['home_record']}  Away: {form['away_record']}  Neutral: {form['neutral_record']}")

    lines.append(
        f"  Trend: {trend_desc.capitalize()}. "
        f"Quality wins vs ranked opponents: {form['quality_wins']}. "
        f"{form['pct_vs_ranked']}% of recent games came vs ranked opponents."
    )

    return "\n".join(lines)
