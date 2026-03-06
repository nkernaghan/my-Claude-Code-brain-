"""
Team efficiency stats from Sports-Reference CBB.
No API key required. Public data, no JS wall.

Primary source: https://www.sports-reference.com/cbb/seasons/men/{year}-advanced-school-stats.html

Fetches:
  - SRS (Simple Rating System — comparable to adj margin)
  - SOS (Strength of Schedule)
  - Pace (possessions per 40 min)
  - ORtg (Offensive Rating — pts per 100 poss, unadjusted)
  - eFG%, TOV%, ORB%, FT/FGA (Four Factors, offense)
  - FTr, 3PAr (shot profile)

Defensive / opponent stats:
  Fetched from the opponent-stats companion page.

NOTE: ORtg here is raw (not schedule-adjusted like KenPom/Torvik).
For schedule-adjusted data, a KenPom subscription is the gold standard.
"""
import os
import sys
import time
from difflib import get_close_matches
from typing import Optional

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import HEADERS, SEASON_YEAR
from modules.database import get_connection

SREF_BASE = "https://www.sports-reference.com/cbb/seasons/men"

# Session-level cache to avoid re-fetching within the same run
_stats_cache: dict[int, list[dict]] = {}

# ESPN team name -> Sports-Reference team name (for common mismatches)
TEAM_ALIASES: dict[str, str] = {
    "vcu":                     "virginia commonwealth",
    "unlv":                    "nevada-las vegas",
    "uic":                     "illinois-chicago",
    "uic flames":              "illinois-chicago",
    "uab":                     "alabama-birmingham",
    "utsa":                    "texas-san antonio",
    "unc":                     "north carolina",
    "smu":                     "southern methodist",
    "lsu":                     "lsu",
    "byu":                     "brigham young",
    "tcu":                     "texas christian",
    "ucf":                     "central florida",
    "uconn":                   "connecticut",
    "fiu":                     "florida international",
    "fau":                     "florida atlantic",
    "niu":                     "northern illinois",
    "wku":                     "western kentucky",
    "ole miss":                "mississippi",
    "uc davis":                "california-davis",
    "uc riverside":            "california-riverside",
    "uc irvine":               "california-irvine",
    "uc santa barbara":        "california-santa barbara",
    "ut martin":               "tennessee-martin",
    "utrgv":                   "texas-rio grande valley",
    "csun":                    "cal state northridge",
    "csuf":                    "cal state fullerton",
    "csu bakersfield":         "cal state bakersfield",
    "southeastern louisiana":  "southeastern louisiana",
    "siu edwardsville":        "southern illinois edwardsville",
    "iupui":                   "iupui",
    "ipfw":                    "fort wayne",
    "vmi":                     "virginia military",
    "umkc":                    "missouri-kansas city",
    "umbc":                    "maryland-baltimore county",
    "umes":                    "maryland-eastern shore",
    "uncg":                    "unc greensboro",
    "uncw":                    "unc wilmington",
    "seattle u":               "seattle",
    "st. john's":              "st. john's (ny)",
    "miami (oh)":              "miami (oh)",
    "miami (fl)":              "miami (fl)",
    "louisiana":               "louisiana",
    "central connecticut":     "central connecticut state",
    "pitt":                    "pittsburgh",
    "a&m-corpus christi":      "texas a&m-corpus christi",
    "tamu-cc":                 "texas a&m-corpus christi",
    "west georgia":            "west georgia",
    "queens university":       "queens (nc)",
}


def fetch_all_team_stats(year: int = SEASON_YEAR) -> list[dict]:
    """
    Fetch all D-I team stats from Sports-Reference.
    Merges offensive advanced stats with opponent (defensive) stats.
    Returns a list of team stat dicts.
    """
    if year in _stats_cache:
        return _stats_cache[year]

    off_stats = _fetch_advanced_stats(year, table="adv_school_stats")
    def_stats = _fetch_advanced_stats(year, table="adv_opp_stats")

    if not off_stats:
        print(f"[team_stats] Could not fetch stats from Sports-Reference for year={year}")
        return []

    # Merge defensive stats into offensive by team name
    def_by_name = {s["team_name"].lower(): s for s in def_stats}

    merged = []
    for team in off_stats:
        name_key = team["team_name"].lower()
        def_row  = def_by_name.get(name_key, {})
        team["opp_efg"]  = def_row.get("efg_pct")
        team["opp_to"]   = def_row.get("to_pct")
        team["opp_or"]   = def_row.get("or_pct")
        team["opp_ft"]   = def_row.get("ft_rate")
        team["opp_ortg"] = def_row.get("adj_o")    # opponent ORtg = defensive rating
        merged.append(team)

    _stats_cache[year] = merged
    print(f"[team_stats] Fetched {len(merged)} teams from Sports-Reference (year={year}).")
    return merged


def _fetch_advanced_stats(year: int, table: str) -> list[dict]:
    """
    Scrape a specific stats table from Sports-Reference.
    table: 'adv_school_stats' (offensive) or 'adv_opp_stats' (defensive)
    """
    url = f"{SREF_BASE}/{year}-advanced-school-stats.html"

    try:
        time.sleep(1.5)   # polite delay — Sports-Reference rate limits aggressively
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[team_stats] Sports-Reference fetch failed: {e}")
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    tbl  = soup.find("table", id=table)
    if not tbl:
        # Sometimes the opp table is on a different page
        if table == "adv_opp_stats":
            return _fetch_opp_stats_page(year)
        print(f"[team_stats] Table '{table}' not found on page.")
        return []

    return _parse_table(tbl, is_opp=(table == "adv_opp_stats"))


def _fetch_opp_stats_page(year: int) -> list[dict]:
    """Opponent stats may live on a separate URL."""
    url = f"{SREF_BASE}/{year}-opponent-stats.html"
    try:
        time.sleep(1.5)
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
    except requests.RequestException:
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    for tbl_id in ["adv_opp_stats", "opp_school_stats", "basic_opp_stats"]:
        tbl = soup.find("table", id=tbl_id)
        if tbl:
            return _parse_table(tbl, is_opp=True)
    return []


def _parse_table(table, is_opp: bool = False) -> list[dict]:
    """Parse an HTML stats table into a list of dicts."""
    rows = table.find_all("tr")
    if len(rows) < 2:
        return []

    # Build header index from the second header row (row index 1)
    headers = [th.get_text(strip=True) for th in rows[1].find_all("th")]

    stats = []
    rank = 0
    for row in rows[2:]:
        cells = row.find_all(["td", "th"])
        if not cells:
            continue

        vals = [c.get_text(strip=True) for c in cells]
        if not vals or vals[0] == "Rk" or not vals[0]:
            continue   # skip repeated headers and blank rows

        # Map values to a dict by header position
        row_dict = {}
        for i, h in enumerate(headers):
            if i < len(vals):
                row_dict[h] = vals[i]

        school = row_dict.get("School", "").strip()
        # Sports-Reference appends 'NCAA' or footnote markers — strip them
        school = school.replace("NCAA", "").strip().rstrip("*").strip()
        if not school:
            continue

        rank += 1
        s = {
            "rank":       rank,
            "team_name":  school,
            "wins":       _safe_int(row_dict.get("W")),
            "losses":     _safe_int(row_dict.get("L")),
            "srs":        _safe_float(row_dict.get("SRS")),
            "sos":        _safe_float(row_dict.get("SOS")),
            "adj_t":      _safe_float(row_dict.get("Pace")),
            "adj_o":      _safe_float(row_dict.get("ORtg")),   # raw ORtg
            "adj_d":      None,    # no direct DRtg on this page
            "efg_pct":    _safe_float(row_dict.get("eFG%")),
            "to_pct":     _safe_float(row_dict.get("TOV%")),
            "or_pct":     _safe_float(row_dict.get("ORB%")),
            "ft_rate":    _safe_float(row_dict.get("FT/FGA") or row_dict.get("FTr")),
            "three_rate": _safe_float(row_dict.get("3PAr")),
            "ts_pct":     _safe_float(row_dict.get("TS%")),
        }
        stats.append(s)

    return stats


def save_team_stats(stats: list[dict], year: int = SEASON_YEAR) -> None:
    """Upsert team stats into DB."""
    if not stats:
        return
    conn = get_connection()
    cur  = conn.cursor()
    for s in stats:
        cur.execute("""
            INSERT INTO team_stats
                (team_name, torvik_name, season, rank, wins, losses,
                 adj_o, adj_d, adj_t, barthag,
                 efg_pct, to_pct, or_pct, ft_rate,
                 opp_efg, opp_to, opp_or, opp_ft,
                 three_rate)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            s.get("team_name"), s.get("team_name"), year,
            s.get("rank"), s.get("wins"), s.get("losses"),
            s.get("adj_o"), s.get("adj_d"), s.get("adj_t"), s.get("srs"),
            s.get("efg_pct"), s.get("to_pct"), s.get("or_pct"), s.get("ft_rate"),
            s.get("opp_efg"), s.get("opp_to"), s.get("opp_or"), s.get("opp_ft"),
            s.get("three_rate"),
        ))
    conn.commit()
    conn.close()
    print(f"[team_stats] Saved {len(stats)} team stat rows.")


def get_team_stats(team_name: str, year: int = SEASON_YEAR) -> Optional[dict]:
    """
    Lookup team stats by name.
    Priority: alias map → exact match → fuzzy match.
    """
    all_stats = fetch_all_team_stats(year)
    if not all_stats:
        return None

    all_names = [s["team_name"] for s in all_stats]

    # 1. Alias map — resolves known ESPN<->Sports-Reference mismatches
    normalized_input = _normalize_name(team_name)
    # Try both the full ESPN name and the normalized version in the alias map
    alias_target = TEAM_ALIASES.get(team_name.lower()) or TEAM_ALIASES.get(normalized_input)
    if alias_target:
        for s in all_stats:
            if s["team_name"].lower() == alias_target:
                return s

    # 2. Exact match (case-insensitive)
    for s in all_stats:
        if s["team_name"].lower() == team_name.lower():
            return s

    # 3. Normalized exact match
    normalized_all = [_normalize_name(n) for n in all_names]
    for i, norm in enumerate(normalized_all):
        if norm == normalized_input:
            return all_stats[i]

    # 4. Fuzzy match — handles "North Carolina Tar Heels" vs "North Carolina"
    # Raise cutoff for short tokens to avoid VCU<->TCU style collisions
    cutoff = 0.85 if len(normalized_input) <= 5 else 0.60
    matches = get_close_matches(normalized_input, normalized_all, n=1, cutoff=cutoff)
    if matches:
        idx = normalized_all.index(matches[0])
        matched_stat = all_stats[idx]
        # Sanity check: first two chars must agree
        if len(normalized_input) > 2 and normalized_input[:2] != normalized_all[idx][:2]:
            print(f"[team_stats] Rejected suspicious match: '{team_name}' -> '{matched_stat['team_name']}'")
            return None
        return matched_stat

    print(f"[team_stats] No stats found for '{team_name}'")
    return None


def get_matchup_edges(home_stats: Optional[dict], away_stats: Optional[dict]) -> list[str]:
    """
    Compare two teams' efficiency and Four Factors.
    Returns a list of plain-English matchup edge strings.
    """
    edges = []
    if not home_stats or not away_stats:
        return ["Matchup edge analysis unavailable — missing efficiency data."]

    home = home_stats
    away = away_stats

    # --- Overall rating edge (SRS-based) ---
    if home.get("srs") is not None and away.get("srs") is not None:
        diff = home["srs"] - away["srs"]
        if abs(diff) >= 5:
            better = home["team_name"] if diff > 0 else away["team_name"]
            edges.append(f"Overall quality edge: {better} (SRS gap: {abs(diff):.1f} pts)")

    # --- Offensive efficiency ---
    if home.get("adj_o") and away.get("adj_o"):
        diff = home["adj_o"] - away["adj_o"]
        if abs(diff) >= 5:
            better = home["team_name"] if diff > 0 else away["team_name"]
            edges.append(f"Offensive efficiency edge: {better} (ORtg gap: {abs(diff):.1f} pts/100)")

    # --- Pace mismatch ---
    if home.get("adj_t") and away.get("adj_t"):
        diff = abs(home["adj_t"] - away["adj_t"])
        if diff >= 3.0:
            fast = home["team_name"] if home["adj_t"] > away["adj_t"] else away["team_name"]
            slow = away["team_name"] if home["adj_t"] > away["adj_t"] else home["team_name"]
            edges.append(f"Pace mismatch: {fast} wants to run, {slow} prefers slower pace (gap: {diff:.1f} poss/40)")

    # --- Turnover battle ---
    if home.get("to_pct") and away.get("opp_to"):
        if home["to_pct"] > 20 and away.get("opp_to", 0) > 18:
            edges.append(f"{home['team_name']} gives it away too often ({home['to_pct']:.1f}% TO rate) — {away['team_name']} forces turnovers")
    if away.get("to_pct") and home.get("opp_to"):
        if away["to_pct"] > 20 and home.get("opp_to", 0) > 18:
            edges.append(f"{away['team_name']} gives it away too often ({away['to_pct']:.1f}% TO rate) — {home['team_name']} forces turnovers")

    # --- Rebounding ---
    if home.get("or_pct") and away.get("opp_or"):
        if home["or_pct"] > 33 and away.get("opp_or", 0) > 27:
            edges.append(f"{home['team_name']} dominates the offensive glass ({home['or_pct']:.1f}% ORB%) vs a soft rebounding defense")
    if away.get("or_pct") and home.get("opp_or"):
        if away["or_pct"] > 33 and home.get("opp_or", 0) > 27:
            edges.append(f"{away['team_name']} dominates the offensive glass ({away['or_pct']:.1f}% ORB%) vs a soft rebounding defense")

    # --- Three-point reliance ---
    if home.get("three_rate") and away.get("opp_efg"):
        if home["three_rate"] > 0.42:
            edges.append(f"{home['team_name']} is three-heavy ({home['three_rate']*100:.0f}% of shots) — high variance, weather-dependent")
    if away.get("three_rate"):
        if away["three_rate"] > 0.42:
            edges.append(f"{away['team_name']} is three-heavy ({away['three_rate']*100:.0f}% of shots) — high variance, weather-dependent")

    # --- Free throw rate ---
    if home.get("ft_rate") and away.get("opp_ft"):
        if home["ft_rate"] > 0.40:
            edges.append(f"{home['team_name']} draws fouls at a high rate — advantageous in close games")

    if not edges:
        edges.append("No standout matchup edges identified from available stats.")

    return edges


# --- helpers ---

def _normalize_name(name: str) -> str:
    """
    Normalize team name for fuzzy matching across data sources.
    ESPN uses full names ('Duke Blue Devils'); Sports-Reference uses short names ('Duke').
    We strip common mascot suffixes so both reduce to the school name.
    """
    name = name.lower().strip()
    # Strip common mascot / nickname suffixes
    mascots = [
        "runnin' bulldogs", "fighting illini", "crimson tide", "tar heels",
        "blue devils", "jayhawks", "wildcats", "bulldogs", "tigers", "bears",
        "eagles", "hawks", "wolves", "cougars", "panthers", "lions", "rams",
        "hornets", "broncos", "mustangs", "patriots", "pirates", "knights",
        "spartans", "trojans", "razorbacks", "longhorns", "gators", "hurricanes",
        "seminoles", "wolverines", "buckeyes", "hoosiers", "boilermakers",
        "hawkeyes", "huskers", "cornhuskers", "cyclones", "sooners", "cowboys",
        "mountaineers", "beavers", "ducks", "huskies", "utes", "buffaloes",
        "sun devils", "coyotes", "lumberjacks", "aggies", "toreros", "aztecs",
        "matadors", "49ers", "anteaters", "highlanders", "roadrunners", "red raiders",
        "golden eagles", "golden flashes", "golden bears", "golden gophers",
        "fighting irish", "fighting hawks", "running rebels", "rebels",
        "demon deacons", "blue hens", "camels", "colonels", "commodores",
        "scarlet knights", "penguins", "zips", "mocs", "bisons", "bruins",
        "cardinals", "cavaliers", "terrapins", "terps", "volunteers", "vols",
        "yellow jackets", "ramblin' wreck", "orange", "big red",
        "red storm", "red foxes", "red hawks", "redhawks",
        "friars", "monks", "greyhounds", "grenadiers", "falcons",
        "thunderbirds", "racers", "raiders",
    ]
    for mascot in mascots:
        if name.endswith(" " + mascot):
            name = name[: -(len(mascot) + 1)]
            break
    return name.strip()


def _safe_float(val) -> Optional[float]:
    try:
        return float(str(val).replace("%", "").strip())
    except (TypeError, ValueError):
        return None


def _safe_int(val) -> Optional[int]:
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None
