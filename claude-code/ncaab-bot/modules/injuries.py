"""
Injury and roster availability data from ESPN.

ESPN's injury endpoint is unofficial but returns structured player status data.
Portal / transfer data is NOT available from ESPN. Where we can't confirm status,
we say so clearly rather than inventing data.

Data sources:
  - ESPN team news (injuries flagged in headlines)
  - ESPN team roster with injury tags

IMPORTANT: If ESPN returns no injury data, we report "No injury data available"
rather than assuming all players are healthy. Always flag data gaps.
"""
import os
import re
import sys
from typing import Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import ESPN_BASE, HEADERS
from modules.database import get_connection


# ESPN injury status strings we care about
CRITICAL_STATUSES = {"Out", "Doubtful"}
QUESTIONABLE_STATUSES = {"Questionable", "Day-To-Day", "Suspended"}
WATCH_STATUSES = {"Probable"}


def fetch_team_injuries(team_id: str, team_name: str) -> list[dict]:
    """
    Fetch injury/availability data for a team from ESPN.
    Tries two endpoints: direct injury tag and team news.

    Returns a list of player status dicts.
    Data may be incomplete — caller should check the 'source_reliable' flag.
    """
    injuries = []

    # --- Method 1: ESPN team detail with injury info ---
    injuries += _fetch_from_team_detail(team_id, team_name)

    # --- Method 2: ESPN team news (injury-tagged articles) ---
    if not injuries:
        injuries += _fetch_from_team_news(team_id, team_name)

    if not injuries:
        print(f"[injuries] No injury data found for {team_name} (ESPN returned nothing).")
        return [{
            "player_name":     "UNKNOWN",
            "status":          "No data",
            "details":         "ESPN returned no injury information for this team.",
            "source_reliable": False,
            "team_name":       team_name,
            "team_id":         team_id,
        }]

    return injuries


def _fetch_from_team_detail(team_id: str, team_name: str) -> list[dict]:
    """Try ESPN's team endpoint which sometimes includes injury tags on roster."""
    url = f"{ESPN_BASE}/teams/{team_id}"
    params = {"enable": "roster,injuries"}

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException:
        return []

    injuries = []
    team_data = data.get("team", {})

    # Injuries array (when present)
    for inj in team_data.get("injuries", []):
        athlete = inj.get("athlete", {})
        injuries.append({
            "player_name":     athlete.get("displayName", "Unknown"),
            "position":        athlete.get("position", {}).get("abbreviation", ""),
            "status":          inj.get("status", "Unknown"),
            "injury_type":     inj.get("type", {}).get("text", ""),
            "details":         inj.get("shortComment", ""),
            "source_reliable": True,
            "team_name":       team_name,
            "team_id":         team_id,
        })

    # Also check roster for injury flags
    for player in team_data.get("athletes", []):
        status_obj = player.get("status", {})
        status_name = status_obj.get("name", "Active")
        if status_name not in ("Active", "active", ""):
            injuries.append({
                "player_name":     player.get("displayName", "Unknown"),
                "position":        player.get("position", {}).get("abbreviation", ""),
                "status":          status_name,
                "injury_type":     "",
                "details":         status_obj.get("description", ""),
                "source_reliable": True,
                "team_name":       team_name,
                "team_id":         team_id,
            })

    return injuries


def _fetch_from_team_news(team_id: str, team_name: str) -> list[dict]:
    """
    Parse ESPN team news for injury mentions.
    Less structured than the direct endpoint — flag as lower confidence.
    """
    url = f"{ESPN_BASE}/teams/{team_id}/news"
    params = {"limit": 20}

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException:
        return []

    injuries = []
    injury_keywords = r"\b(injured|injury|out|questionable|doubtful|suspended|sidelined|day-to-day|DTD|transfer|portal)\b"

    for article in data.get("articles", []):
        headline = article.get("headline", "")
        desc     = article.get("description", "")
        combined = f"{headline} {desc}"

        if re.search(injury_keywords, combined, re.IGNORECASE):
            injuries.append({
                "player_name":     _extract_player_name(headline),
                "position":        "",
                "status":          _extract_status(combined),
                "injury_type":     "",
                "details":         headline[:200],
                "source_reliable": False,   # news is unstructured
                "team_name":       team_name,
                "team_id":         team_id,
            })

    return injuries


def save_injuries(injuries: list[dict]) -> None:
    """Save injury records to DB."""
    if not injuries:
        return
    conn = get_connection()
    cur = conn.cursor()
    for inj in injuries:
        if inj.get("player_name") in ("UNKNOWN", None):
            continue
        cur.execute("""
            INSERT INTO injuries
                (team_id, team_name, player_name, position, status,
                 injury_type, details)
            VALUES (?,?,?,?,?,?,?)
        """, (
            inj.get("team_id", ""),
            inj.get("team_name", ""),
            inj.get("player_name", "Unknown"),
            inj.get("position", ""),
            inj.get("status", "Unknown"),
            inj.get("injury_type", ""),
            inj.get("details", ""),
        ))
    conn.commit()
    conn.close()


def assess_injury_impact(injuries: list[dict]) -> dict:
    """
    Rate the overall impact of the injury list on team strength.

    Returns:
      - impact_level: 'high' / 'moderate' / 'low' / 'unknown'
      - critical_players: list of Out/Doubtful players
      - questionable_players: list of Questionable/DTD players
      - notes: plain-English summary
    """
    if not injuries or (len(injuries) == 1 and not injuries[0].get("source_reliable")):
        return {
            "impact_level": "unknown",
            "critical_players": [],
            "questionable_players": [],
            "notes": "No reliable injury data available from ESPN.",
        }

    critical     = [i for i in injuries if i.get("status") in CRITICAL_STATUSES]
    questionable = [i for i in injuries if i.get("status") in QUESTIONABLE_STATUSES]

    if len(critical) >= 2:
        impact = "high"
    elif len(critical) == 1:
        impact = "moderate"
    elif questionable:
        impact = "low"
    else:
        impact = "minimal"

    notes_parts = []
    if critical:
        names = ", ".join(p["player_name"] for p in critical)
        notes_parts.append(f"Out/Doubtful: {names}")
    if questionable:
        names = ", ".join(p["player_name"] for p in questionable)
        notes_parts.append(f"Questionable/DTD: {names}")
    if not critical and not questionable:
        notes_parts.append("No significant injuries reported.")

    return {
        "impact_level":        impact,
        "critical_players":    critical,
        "questionable_players": questionable,
        "notes":               " | ".join(notes_parts) if notes_parts else "No injuries.",
    }


def format_injury_summary(team_name: str, impact: dict) -> str:
    """Return a plain-English injury summary line."""
    if impact["impact_level"] == "unknown":
        return f"{team_name} injury data: NOT AVAILABLE (verify manually before betting)"

    lines = [f"{team_name} injury report (impact: {impact['impact_level'].upper()}):"]

    for p in impact["critical_players"]:
        lines.append(f"  OUT/DOUBTFUL: {p['player_name']} ({p.get('position','')}) — {p.get('injury_type','') or p.get('details','')[:80]}")

    for p in impact["questionable_players"]:
        lines.append(f"  QUESTIONABLE: {p['player_name']} ({p.get('position','')}) — {p.get('details','')[:80]}")

    if not impact["critical_players"] and not impact["questionable_players"]:
        lines.append("  No significant injuries reported.")

    return "\n".join(lines)


# --- helpers ---

def _extract_player_name(text: str) -> str:
    """Heuristic: first two capitalized words are likely a player name."""
    words = text.split()
    caps = [w for w in words if w and w[0].isupper() and len(w) > 1]
    if len(caps) >= 2:
        return f"{caps[0]} {caps[1]}"
    return caps[0] if caps else "Unknown"


def _extract_status(text: str) -> str:
    """Map injury keywords to a status string."""
    text_lower = text.lower()
    if "out" in text_lower:
        return "Out"
    if "doubtful" in text_lower:
        return "Doubtful"
    if "questionable" in text_lower:
        return "Questionable"
    if "day-to-day" in text_lower or "dtd" in text_lower:
        return "Day-To-Day"
    if "suspended" in text_lower:
        return "Suspended"
    if "transfer" in text_lower or "portal" in text_lower:
        return "Transfer Portal"
    return "Injury mention"
