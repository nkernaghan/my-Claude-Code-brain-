"""
Report generation module.

Produces structured, ranked daily reports in both terminal (colorized)
and plain-text file formats. All reports are saved to disk.

Report structure per game:
  - Header: matchup + odds
  - Market + model comparison
  - Injury summary
  - Last-10 form (both teams)
  - Shared-opponent comparison
  - Matchup edges
  - Confidence + lean
  - Plain-English explanation

Games are ranked by confidence score (high confidence first),
then by value-flag status.
"""
import os
import sys
from datetime import date
from typing import Optional

try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init(autoreset=True)
    HAS_COLOR = True
except ImportError:
    HAS_COLOR = False

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import REPORTS_DIR, HIGH_CONFIDENCE, MIN_CONFIDENCE
from modules.database import get_connection


def generate_game_report(game_data: dict) -> str:
    """
    Produce the full structured report text for a single game.
    game_data is the combined dict assembled by main.py from all modules.
    """
    proj      = game_data.get("projection", {})
    home      = game_data.get("home_team_name", "Home")
    away      = game_data.get("away_team_name", "Away")
    odds      = game_data.get("current_odds", {}) or {}
    movement  = game_data.get("line_movement", {}) or {}
    home_form = game_data.get("home_form", {}) or {}
    away_form = game_data.get("away_form", {}) or {}
    home_inj  = game_data.get("home_injury_impact", {}) or {}
    away_inj  = game_data.get("away_injury_impact", {}) or {}
    so        = game_data.get("shared_opponent", {}) or {}
    edges     = game_data.get("matchup_edges", [])
    neutral   = game_data.get("neutral_site", False)

    conf  = proj.get("confidence_score", 0)
    lines = []

    # =========================================================
    # HEADER
    # =========================================================
    sep = "=" * 72
    lines.append(sep)

    venue_tag = " [NEUTRAL]" if neutral else ""
    lines.append(f"  {away.upper()} @ {home.upper()}{venue_tag}")
    lines.append(f"  {game_data.get('game_date', '')}  |  {game_data.get('venue', '')}")
    lines.append(sep)

    # =========================================================
    # MARKET vs MODEL
    # =========================================================
    lines.append("")
    lines.append("ODDS & PROJECTION")
    lines.append("-" * 40)

    mkt_spread = proj.get("market_spread")
    mkt_total  = proj.get("market_total")
    mdl_spread = proj.get("projected_spread")
    mdl_total  = proj.get("projected_total")
    home_ml    = odds.get("home_ml")
    away_ml    = odds.get("away_ml")

    lines.append(f"  Market spread : {_fmt_spread(mkt_spread, home)}")
    lines.append(f"  Market total  : {mkt_total if mkt_total else 'N/A'}")
    lines.append(f"  Moneyline     : {home} {_fmt_ml(home_ml)} / {away} {_fmt_ml(away_ml)}")
    lines.append(f"  Model spread  : {_fmt_spread(mdl_spread, home)}")
    lines.append(f"  Model total   : {mdl_total if mdl_total else 'N/A'}")

    if proj.get("market_diff") is not None:
        diff = proj["market_diff"]
        flag = " <<< VALUE" if proj.get("value_flag") else ""
        lines.append(f"  Model vs line : {diff:+.1f} pts{flag}")

    # Line movement
    if movement.get("available"):
        lines.append("")
        lines.append("LINE MOVEMENT")
        lines.append("-" * 40)
        lines.append(f"  Opening spread: {_fmt_spread(movement.get('opening_spread'), home)}")
        lines.append(f"  Current spread: {_fmt_spread(movement.get('current_spread'), home)}")
        move = movement.get("spread_move")
        if move is not None:
            flag = " *** BIG MOVE" if movement.get("big_move") else ""
            lines.append(f"  Movement      : {move:+.1f} pts{flag}")
        t_move = movement.get("total_move")
        if t_move:
            lines.append(f"  Total movement: {t_move:+.1f}")
        lines.append(f"  Snapshots     : {movement.get('fetches', 1)}")
    else:
        lines.append("  Line movement : only one snapshot available (run bot daily to track)")

    # =========================================================
    # INJURIES
    # =========================================================
    lines.append("")
    lines.append("INJURY / ROSTER STATUS")
    lines.append("-" * 40)
    lines.append(_format_injury_block(home, home_inj))
    lines.append(_format_injury_block(away, away_inj))

    # =========================================================
    # LAST 10 GAMES
    # =========================================================
    lines.append("")
    lines.append("RECENT FORM (LAST 10 GAMES)")
    lines.append("-" * 40)
    lines.append(_format_form_block(home, home_form))
    lines.append("")
    lines.append(_format_form_block(away, away_form))

    # =========================================================
    # SHARED OPPONENTS
    # =========================================================
    lines.append("")
    lines.append("SHARED-OPPONENT COMPARISON")
    lines.append("-" * 40)
    if so.get("found"):
        lines.append(so.get("summary", ""))
    else:
        lines.append("  " + so.get("summary", "No common opponents in recent logs."))

    # =========================================================
    # MATCHUP EDGES
    # =========================================================
    lines.append("")
    lines.append("MATCHUP EDGES (EFFICIENCY / FOUR FACTORS)")
    lines.append("-" * 40)
    for edge in edges:
        lines.append(f"  • {edge}")

    # =========================================================
    # PROJECTION FACTORS
    # =========================================================
    lines.append("")
    lines.append("PROJECTION FACTOR LOG")
    lines.append("-" * 40)
    for item in proj.get("factor_log", []):
        lines.append(f"  {item}")

    # =========================================================
    # DATA GAPS
    # =========================================================
    gaps = proj.get("data_gaps", [])
    if gaps:
        lines.append("")
        lines.append("DATA GAPS (verify before acting)")
        lines.append("-" * 40)
        for gap in gaps:
            lines.append(f"  [!] {gap}")

    # =========================================================
    # CONFIDENCE + LEAN
    # =========================================================
    lines.append("")
    lines.append("CONFIDENCE & LEAN")
    lines.append("-" * 40)
    lines.append(f"  Confidence    : {conf}/100 — {proj.get('confidence_label', '')}")
    lines.append(f"  Lean          : {proj.get('lean', 'No lean')}")

    # =========================================================
    # PLAIN ENGLISH SUMMARY
    # =========================================================
    lines.append("")
    lines.append("SUMMARY")
    lines.append("-" * 40)
    lines.append(_plain_english_summary(home, away, proj, home_form, away_form, home_inj, away_inj, so))

    lines.append("")
    lines.append(sep)

    return "\n".join(lines)


def generate_daily_report(game_reports: list[dict], report_date: Optional[date] = None) -> str:
    """
    Combine all game reports into a ranked daily report.
    Games are sorted: value flags first, then by confidence descending.
    """
    if report_date is None:
        report_date = date.today()

    # Sort: value flag first, then confidence descending
    sorted_games = sorted(
        game_reports,
        key=lambda g: (
            -int(g.get("projection", {}).get("value_flag", False)),
            -g.get("projection", {}).get("confidence_score", 0),
        )
    )

    lines = []
    lines.append("=" * 72)
    lines.append(f"  NCAAB PREGAME RESEARCH REPORT — {report_date}")
    lines.append(f"  {len(game_reports)} game(s) analyzed")
    lines.append("=" * 72)
    lines.append("")

    # --- Quick rankings table ---
    lines.append("GAME RANKINGS (by confidence + value)")
    lines.append("-" * 72)
    header = f"{'#':<3} {'Matchup':<38} {'Spread':>7} {'Total':>6} {'Model':>7} {'Conf':>5} {'Lean'}"
    lines.append(header)
    lines.append("-" * 72)

    for i, g in enumerate(sorted_games, 1):
        proj     = g.get("projection", {})
        home     = g.get("home_team_name", "Home")[:18]
        away     = g.get("away_team_name", "Away")[:18]
        matchup  = f"{away} @ {home}"[:38]
        spread   = _fmt_spread(proj.get("market_spread"), "home", short=True)
        total    = str(proj.get("market_total") or "N/A")
        model    = _fmt_spread(proj.get("projected_spread"), "home", short=True)
        conf     = proj.get("confidence_score", 0)
        value    = " *" if proj.get("value_flag") else ""
        lean_short = _shorten_lean(proj.get("lean", ""))

        lines.append(
            f"{i:<3} {matchup:<38} {spread:>7} {total:>6} {model:>7} "
            f"{conf:>4}{value}  {lean_short}"
        )

    lines.append("")
    lines.append("  * = value flag (model differs from market by 2+ pts)")
    lines.append("")

    # --- Full game reports ---
    for g in sorted_games:
        conf = g.get("projection", {}).get("confidence_score", 0)
        if conf < MIN_CONFIDENCE:
            lines.append(
                f"\n[Skipping full report for {g.get('away_team_name')} @ "
                f"{g.get('home_team_name')} — confidence {conf}/100 below threshold]"
            )
            continue
        lines.append(generate_game_report(g))
        lines.append("")

    # =========================================================
    # BEST PICKS SUMMARY — printed at the very bottom
    # =========================================================
    lines.append("")
    lines.append("=" * 72)
    lines.append("  TODAY'S BEST PICKS")
    lines.append("=" * 72)
    lines.append("")

    # Candidates: clear lean, sufficient confidence, not a pick'em
    candidates = [
        g for g in sorted_games
        if g.get("projection", {}).get("confidence_score", 0) >= MIN_CONFIDENCE
        and "pick'em" not in g.get("projection", {}).get("lean", "").lower()
        and "no lean" not in g.get("projection", {}).get("lean", "").lower()
        and "insufficient" not in g.get("projection", {}).get("lean", "").lower()
    ]

    # Sort: value flags first, then confidence, then size of projected edge
    candidates.sort(key=lambda g: (
        -int(g.get("projection", {}).get("value_flag", False)),
        -g.get("projection", {}).get("confidence_score", 0),
        -abs(g.get("projection", {}).get("projected_spread") or 0),
    ))

    top_picks = candidates[:5]

    if not top_picks:
        lines.append("  No picks meet the minimum confidence threshold today.")
        lines.append("  Tip: add an Odds API key to unlock market comparison and value flags.")
    else:
        for i, g in enumerate(top_picks, 1):
            proj      = g.get("projection", {})
            home      = g.get("home_team_name", "Home")
            away      = g.get("away_team_name", "Away")
            home_form = g.get("home_form", {}) or {}
            away_form = g.get("away_form", {}) or {}
            home_inj  = g.get("home_injury_impact", {}) or {}
            away_inj  = g.get("away_injury_impact", {}) or {}
            so        = g.get("shared_opponent", {}) or {}

            lean       = proj.get("lean", "")
            conf       = proj.get("confidence_score", 0)
            mkt_spread = proj.get("market_spread")
            mdl_spread = proj.get("projected_spread")
            mkt_total  = proj.get("market_total")
            mdl_total  = proj.get("projected_total")
            value      = proj.get("value_flag", False)

            lines.append(f"  {'─' * 68}")
            lines.append(f"  PICK #{i}  {'[ VALUE FLAG ]' if value else ''}")
            lines.append(f"  {away} @ {home}")
            lines.append(f"  Confidence : {conf}/100 — {proj.get('confidence_label','')}")
            lines.append(f"  Lean       : {lean}")

            if mkt_spread is not None:
                diff = proj.get("market_diff", 0) or 0
                lines.append(
                    f"  Line       : {_fmt_spread(mkt_spread, home)}  |  "
                    f"Model: {_fmt_spread(mdl_spread, home)}  |  "
                    f"Diff: {diff:+.1f} pts"
                )
                lines.append(
                    f"  Total      : {mkt_total} (model: {mdl_total})"
                )
            else:
                lines.append(
                    f"  Model line : {_fmt_spread(mdl_spread, home)}  |  "
                    f"Model total: {mdl_total}  (no market line available yet)"
                )

            lines.append(f"  Why:")

            # Up to 3 supporting bullets
            bullets = []

            h_rec   = home_form.get("record", "?")
            a_rec   = away_form.get("record", "?")
            h_trend = home_form.get("trend", "?")
            a_trend = away_form.get("trend", "?")
            if h_rec != "?" or a_rec != "?":
                bullets.append(
                    f"Form — {home}: {h_rec} ({h_trend})  |  {away}: {a_rec} ({a_trend}) over last 10"
                )

            if so.get("found") and so.get("games_compared", 0) >= 2:
                bullets.append(
                    f"Shared opponents ({so['games_compared']} games): {so.get('edge', '')}"
                )

            h_inj_lvl = home_inj.get("impact_level", "unknown")
            a_inj_lvl = away_inj.get("impact_level", "unknown")
            if h_inj_lvl in ("high", "moderate"):
                bullets.append(
                    f"Injury alert ({home}, {h_inj_lvl}): {home_inj.get('notes','')[:80]}"
                )
            if a_inj_lvl in ("high", "moderate"):
                bullets.append(
                    f"Injury alert ({away}, {a_inj_lvl}): {away_inj.get('notes','')[:80]}"
                )
            if h_inj_lvl == "unknown" or a_inj_lvl == "unknown":
                bullets.append("Injury data unavailable — verify manually before acting")

            for b in bullets[:3]:
                lines.append(f"    • {b}")

            lines.append("")

    lines.append("  " + "─" * 68)
    lines.append("  This is a research tool, not a guarantee.")
    lines.append("  Always verify injury data independently. Never bet more than you can afford to lose.")
    lines.append("=" * 72)

    return "\n".join(lines)


def save_report(report_text: str, report_date: Optional[date] = None) -> str:
    """Write report to disk. Returns the file path."""
    if report_date is None:
        report_date = date.today()

    os.makedirs(REPORTS_DIR, exist_ok=True)
    filename = f"ncaab_report_{report_date}.txt"
    path = os.path.join(REPORTS_DIR, filename)

    with open(path, "w", encoding="utf-8") as f:
        f.write(report_text)

    print(f"[reporting] Report saved: {path}")
    return path


def save_report_to_db(game_data: dict) -> None:
    """Persist report metadata to the reports table."""
    proj = game_data.get("projection", {})
    conn = get_connection()
    cur  = conn.cursor()
    cur.execute("""
        INSERT INTO reports
            (game_id, report_date, projected_spread, projected_total,
             confidence_score, lean, report_text)
        VALUES (?,?,?,?,?,?,?)
    """, (
        game_data.get("id", ""),
        game_data.get("game_date", ""),
        proj.get("projected_spread"),
        proj.get("projected_total"),
        proj.get("confidence_score"),
        proj.get("lean"),
        generate_game_report(game_data),
    ))
    conn.commit()
    conn.close()


# --- Formatting helpers ---

def _fmt_spread(spread: Optional[float], home_name: str, short: bool = False) -> str:
    if spread is None:
        return "N/A"
    if short:
        return f"{spread:+.1f}"
    team = home_name if len(home_name) < 15 else "Home"
    if spread < 0:
        return f"{team} {spread:.1f}"
    elif spread > 0:
        return f"{team} +{spread:.1f}"
    else:
        return "PK"


def _fmt_ml(ml: Optional[int]) -> str:
    if ml is None:
        return "N/A"
    return f"+{ml}" if ml > 0 else str(ml)


def _format_injury_block(team_name: str, impact: dict) -> str:
    if not impact:
        return f"  {team_name}: No injury data"

    level = impact.get("impact_level", "unknown").upper()
    parts = [f"  {team_name} [{level}]:"]

    for p in impact.get("critical_players", []):
        parts.append(f"    OUT/DOUBTFUL: {p['player_name']} ({p.get('position','')}) — {p.get('details','')[:70]}")
    for p in impact.get("questionable_players", []):
        parts.append(f"    QUESTIONABLE: {p['player_name']} ({p.get('position','')}) — {p.get('details','')[:70]}")
    if not impact.get("critical_players") and not impact.get("questionable_players"):
        note = impact.get("notes", "No significant injuries")
        parts.append(f"    {note}")

    return "\n".join(parts)


def _format_form_block(team_name: str, form: dict) -> str:
    if not form or "error" in form:
        return f"  {team_name}: No form data available"

    lines = [
        f"  {team_name}: {form.get('record','?')} over last {form.get('games_analyzed','?')} games",
        f"    Avg score: {form.get('avg_scored','?'):.0f}-{form.get('avg_allowed','?'):.0f}  "
        f"(margin: {form.get('avg_margin', 0):+.1f})",
        f"    Home: {form.get('home_record','?')}  Away: {form.get('away_record','?')}  "
        f"Neutral: {form.get('neutral_record','?')}",
        f"    Trend: {form.get('trend','?').capitalize()}  |  "
        f"Quality wins (vs ranked): {form.get('quality_wins',0)}  |  "
        f"Pct vs ranked: {form.get('pct_vs_ranked',0)}%",
    ]

    # Show last 5 game results inline
    recent_5 = form.get("games", [])[:5]
    if recent_5:
        game_strs = []
        for g in recent_5:
            loc = {"home": "H", "away": "A", "neutral": "N"}.get(g.get("location",""), "?")
            game_strs.append(
                f"{g['result']}({loc}) vs {g['opponent_name'][:12]} "
                f"{g['team_score']}-{g['opp_score']}"
            )
        lines.append(f"    Last 5: {' | '.join(game_strs)}")

    return "\n".join(lines)


def _plain_english_summary(
    home: str, away: str, proj: dict,
    home_form: dict, away_form: dict,
    home_inj: dict, away_inj: dict,
    so: dict,
) -> str:
    """Build a 3-5 sentence plain-English summary of the lean and key factors."""
    parts = []

    # Form angle
    if home_form and away_form and "record" in home_form and "record" in away_form:
        parts.append(
            f"{home} is {home_form['record']} and {home_form.get('trend','?')} over the last "
            f"{home_form.get('games_analyzed','?')} games; {away} is {away_form['record']} "
            f"and {away_form.get('trend','?')}."
        )

    # Injury angle
    home_lvl = home_inj.get("impact_level", "unknown")
    away_lvl = away_inj.get("impact_level", "unknown")
    if home_lvl in ("high", "moderate") or away_lvl in ("high", "moderate"):
        if home_lvl in ("high", "moderate"):
            parts.append(f"{home} has a {home_lvl} injury impact: {home_inj.get('notes', '')}.")
        if away_lvl in ("high", "moderate"):
            parts.append(f"{away} has a {away_lvl} injury impact: {away_inj.get('notes', '')}.")

    # Shared opponent angle
    if so.get("found") and so.get("games_compared", 0) >= 2:
        parts.append(
            f"Across {so['games_compared']} common opponents, "
            f"the model found an edge of {so.get('edge','')}."
        )

    # Model vs market
    if proj.get("market_diff") is not None:
        diff = proj["market_diff"]
        mdl  = proj.get("projected_spread", 0)
        mkt  = proj.get("market_spread", 0)
        parts.append(
            f"The model projects {home} {mdl:+.1f} vs the market line of {mkt:+.1f} "
            f"({diff:+.1f} pts difference)."
        )

    # Lean
    parts.append(f"Lean: {proj.get('lean', 'No lean')} (confidence: {proj.get('confidence_score', 0)}/100).")

    # Disclaimer
    parts.append(
        "This is a research summary only. Verify all injury data independently before acting."
    )

    return "  " + "\n  ".join(parts)


def _shorten_lean(lean: str) -> str:
    """Truncate lean string for table display."""
    if not lean:
        return "—"
    return lean[:45] + "…" if len(lean) > 45 else lean
