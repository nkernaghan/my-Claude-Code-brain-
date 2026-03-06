"""
Shared-opponent comparison.

Given the last-N game logs for Team A and Team B, find common opponents
and compare how each team performed against them. This is one of the most
reliable signals for comparing teams that haven't played each other.

Only uses actual game data — never infers or invents results.
"""
from typing import Optional
from difflib import get_close_matches


def find_common_opponents(
    team_a_games: list[dict],
    team_b_games: list[dict],
    cutoff: float = 0.70,
) -> list[str]:
    """
    Return a list of opponent names that appear in both teams' game logs.
    Uses fuzzy matching to handle name variations (e.g. 'Kansas State' vs 'Kansas St.').
    """
    a_opps = {g["opponent_name"] for g in team_a_games if g.get("opponent_name")}
    b_opps = {g["opponent_name"] for g in team_b_games if g.get("opponent_name")}

    b_opps_lower = {name.lower(): name for name in b_opps}
    common = []

    for a_opp in a_opps:
        # Exact match
        for b_opp_lower, b_opp_orig in b_opps_lower.items():
            if a_opp.lower() == b_opp_lower:
                common.append(b_opp_orig)
                break
        else:
            # Fuzzy match
            matches = get_close_matches(
                a_opp.lower(), list(b_opps_lower.keys()), n=1, cutoff=cutoff
            )
            if matches:
                common.append(b_opps_lower[matches[0]])

    return list(set(common))


def compare_vs_common(
    team_a_name: str,
    team_b_name: str,
    team_a_games: list[dict],
    team_b_games: list[dict],
    common_opponents: list[str],
    cutoff: float = 0.70,
) -> dict:
    """
    For each common opponent, pull each team's result and compare margins.

    Returns:
      - comparisons: list of per-opponent comparison dicts
      - team_a_avg_margin: Team A's average margin vs shared opponents
      - team_b_avg_margin: Team B's average margin vs shared opponents
      - edge: which team performed better and by how much
      - summary: plain-English paragraph
    """
    if not common_opponents:
        return {
            "found": False,
            "comparisons": [],
            "summary": "No common opponents found in recent game logs.",
        }

    comparisons = []

    for opp_name in common_opponents:
        a_result = _find_game_vs_opponent(team_a_games, opp_name, cutoff)
        b_result = _find_game_vs_opponent(team_b_games, opp_name, cutoff)

        if not a_result or not b_result:
            continue

        comparisons.append({
            "opponent":       opp_name,
            "team_a_result":  a_result,
            "team_b_result":  b_result,
            "margin_edge":    a_result["margin"] - b_result["margin"],
        })

    if not comparisons:
        return {
            "found": False,
            "comparisons": [],
            "summary": "Common opponents found but no matching game logs retrieved.",
        }

    a_margins = [c["team_a_result"]["margin"] for c in comparisons]
    b_margins = [c["team_b_result"]["margin"] for c in comparisons]

    a_avg = round(sum(a_margins) / len(a_margins), 1)
    b_avg = round(sum(b_margins) / len(b_margins), 1)

    edge_diff = a_avg - b_avg
    if abs(edge_diff) < 2:
        edge = f"Roughly even vs shared opponents (margin diff: {edge_diff:+.1f})"
    elif edge_diff > 0:
        edge = f"{team_a_name} outperformed {team_b_name} vs shared opponents by {edge_diff:+.1f} pts avg"
    else:
        edge = f"{team_b_name} outperformed {team_a_name} vs shared opponents by {abs(edge_diff):.1f} pts avg"

    summary = _build_summary(
        team_a_name, team_b_name, comparisons, a_avg, b_avg, edge
    )

    return {
        "found":             True,
        "comparisons":       comparisons,
        "team_a_avg_margin": a_avg,
        "team_b_avg_margin": b_avg,
        "edge":              edge,
        "games_compared":    len(comparisons),
        "summary":           summary,
    }


def _find_game_vs_opponent(
    games: list[dict], opp_name: str, cutoff: float
) -> Optional[dict]:
    """Find a team's most recent game against a given opponent (fuzzy name match)."""
    opp_lower = opp_name.lower()

    for game in games:
        game_opp = game.get("opponent_name", "").lower()
        if game_opp == opp_lower:
            return _format_result(game)

    # Fuzzy fallback
    all_names = [g.get("opponent_name", "").lower() for g in games]
    matches = get_close_matches(opp_lower, all_names, n=1, cutoff=cutoff)
    if matches:
        idx = all_names.index(matches[0])
        return _format_result(games[idx])

    return None


def _format_result(game: dict) -> dict:
    """Standardize a game log entry for comparison output."""
    location_label = {"home": "H", "away": "A", "neutral": "N"}.get(
        game.get("location", ""), "?"
    )
    return {
        "date":     game.get("game_date", ""),
        "result":   game.get("result", ""),
        "score":    f"{game.get('team_score', '?')}-{game.get('opp_score', '?')}",
        "margin":   game.get("margin", 0),
        "location": location_label,
    }


def _build_summary(
    team_a: str, team_b: str,
    comparisons: list[dict],
    a_avg: float, b_avg: float,
    edge: str,
) -> str:
    """Build a readable multi-line shared-opponent comparison summary."""
    lines = [
        f"Shared-opponent comparison ({len(comparisons)} common game(s)):",
        f"{'Opponent':<25} {'':>3} {'Date':>10}  {'Result':>6}  {'Margin':>7}  ||  {'':>3} {'Date':>10}  {'Result':>6}  {'Margin':>7}",
        f"{'':25} {team_a[:12]:>12}  {'':>20}  {team_b[:12]:>12}",
        "-" * 100,
    ]

    for c in comparisons:
        ar = c["team_a_result"]
        br = c["team_b_result"]
        lines.append(
            f"{c['opponent']:<25}  {ar['date']:>10}  "
            f"{ar['result']:>1}({ar['location']}) {ar['score']:>9}  "
            f"{ar['margin']:>+4}  ||  "
            f"{br['date']:>10}  "
            f"{br['result']:>1}({br['location']}) {br['score']:>9}  "
            f"{br['margin']:>+4}"
        )

    lines.append("-" * 100)
    lines.append(f"Avg margin — {team_a}: {a_avg:+.1f}  |  {team_b}: {b_avg:+.1f}")
    lines.append(f"Edge: {edge}")

    return "\n".join(lines)
