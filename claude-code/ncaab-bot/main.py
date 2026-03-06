#!/usr/bin/env python3
"""
NCAAB Pregame Research Bot — main entry point.

Usage:
  python main.py                     # analyze today's games
  python main.py --date 2025-03-06   # analyze a specific date
  python main.py --init              # initialize the database only
  python main.py --teams             # list teams in DB
  python main.py --game <game_id>    # show report for one game

Environment:
  ODDS_API_KEY — required for odds data (free tier at the-odds-api.com)
  SEASON_YEAR  — optional, defaults to 2025
"""
import argparse
import sys
from datetime import date, datetime

# Initialize DB before importing modules that use it
from modules.database import init_db

init_db()

from modules.schedule       import fetch_schedule, save_games, get_games_for_date
from modules.odds           import fetch_odds, save_odds, match_odds_to_espn, get_latest_odds, get_line_movement
from modules.team_stats     import fetch_all_team_stats, save_team_stats, get_team_stats, get_matchup_edges
from modules.recent_form    import fetch_team_game_log, save_game_logs, analyze_recent_form
from modules.injuries       import fetch_team_injuries, save_injuries, assess_injury_impact
from modules.shared_opponent import find_common_opponents, compare_vs_common
from modules.projections    import project_game
from modules.reporting      import generate_daily_report, save_report, save_report_to_db


def parse_args():
    parser = argparse.ArgumentParser(
        description="NCAAB Pregame Research Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--date",  help="Date to analyze (YYYY-MM-DD). Defaults to today.")
    parser.add_argument("--init",  action="store_true", help="Initialize DB and exit.")
    parser.add_argument("--teams", action="store_true", help="List teams in DB.")
    parser.add_argument("--game",  help="Show report for a single ESPN game ID.")
    parser.add_argument("--no-save", action="store_true", help="Don't save to DB or disk.")
    parser.add_argument("--skip-odds", action="store_true", help="Skip odds fetch (saves API quota).")
    return parser.parse_args()


def main():
    args = parse_args()

    if args.init:
        print("Database initialized.")
        return

    if args.teams:
        _list_teams()
        return

    # --- Resolve target date ---
    if args.date:
        try:
            target_date = datetime.strptime(args.date, "%Y-%m-%d").date()
        except ValueError:
            print(f"Invalid date format: {args.date}. Use YYYY-MM-DD.")
            sys.exit(1)
    else:
        target_date = date.today()

    print(f"\nNCAAB Research Bot — {target_date}")
    print("=" * 60)

    # =========================================================
    # STEP 1: Schedule
    # =========================================================
    print("\n[1/6] Fetching schedule...")
    espn_games = fetch_schedule(target_date)

    if not espn_games:
        print("No games found for this date.")
        sys.exit(0)

    if not args.no_save:
        save_games(espn_games)

    # Filter to single game if requested
    if args.game:
        espn_games = [g for g in espn_games if g["id"] == args.game]
        if not espn_games:
            print(f"Game ID {args.game} not found in today's schedule.")
            sys.exit(1)

    # =========================================================
    # STEP 2: Odds
    # =========================================================
    print("\n[2/6] Fetching odds...")
    odds_id_map = {}
    if not args.skip_odds:
        odds_data = fetch_odds()
        if odds_data:
            odds_id_map = match_odds_to_espn(odds_data, espn_games)
            if not args.no_save:
                save_odds(odds_data, odds_id_map)
            # Build a quick lookup: espn_game_id -> odds dict
            espn_to_odds = {}
            for o in odds_data:
                espn_id = odds_id_map.get(o["odds_id"])
                if espn_id:
                    espn_to_odds[espn_id] = o
    else:
        espn_to_odds = {}
        print("  Skipping odds (--skip-odds flag set)")

    # =========================================================
    # STEP 3: Team stats (Torvik)
    # =========================================================
    print("\n[3/6] Fetching team efficiency stats (Bart Torvik)...")
    all_stats = fetch_all_team_stats()
    if not args.no_save and all_stats:
        save_team_stats(all_stats)

    # =========================================================
    # STEP 4-6: Per-game analysis
    # =========================================================
    print(f"\n[4-6/6] Analyzing {len(espn_games)} game(s)...")
    game_reports = []

    for i, game in enumerate(espn_games, 1):
        home_id   = game["home_team_id"]
        away_id   = game["away_team_id"]
        home_name = game["home_team_name"]
        away_name = game["away_team_name"]
        game_id   = game["id"]
        neutral   = bool(game.get("neutral_site"))

        print(f"\n  [{i}/{len(espn_games)}] {away_name} @ {home_name}")

        # --- Recent form ---
        home_log  = fetch_team_game_log(home_id)
        away_log  = fetch_team_game_log(away_id)
        home_form = analyze_recent_form(home_log)
        away_form = analyze_recent_form(away_log)

        if not args.no_save:
            save_game_logs(home_id, home_name, home_log)
            save_game_logs(away_id, away_name, away_log)

        # --- Injuries ---
        home_injuries     = fetch_team_injuries(home_id, home_name)
        away_injuries     = fetch_team_injuries(away_id, away_name)
        home_injury_impact = assess_injury_impact(home_injuries)
        away_injury_impact = assess_injury_impact(away_injuries)

        if not args.no_save:
            save_injuries(home_injuries)
            save_injuries(away_injuries)

        # --- Efficiency stats ---
        home_stats = get_team_stats(home_name)
        away_stats = get_team_stats(away_name)

        # --- Matchup edges ---
        edges = get_matchup_edges(home_stats, away_stats)

        # --- Shared opponents ---
        common_opps = find_common_opponents(home_log, away_log)
        shared_opp  = compare_vs_common(
            home_name, away_name,
            home_log, away_log,
            common_opps
        )

        # --- Market odds ---
        current_odds = espn_to_odds.get(game_id)
        if not current_odds:
            # Fallback: check DB for any saved odds
            db_odds = get_latest_odds(game_id)
            current_odds = dict(db_odds) if db_odds else None

        line_movement = get_line_movement(game_id)

        # --- Projection ---
        projection = project_game(
            home_name=home_name,
            away_name=away_name,
            home_stats=home_stats,
            away_stats=away_stats,
            home_form=home_form,
            away_form=away_form,
            home_injury_impact=home_injury_impact,
            away_injury_impact=away_injury_impact,
            shared_opp=shared_opp,
            market_odds=current_odds,
            line_movement=line_movement,
            neutral_site=neutral,
        )

        # --- Assemble full game data dict ---
        game_data = {
            **game,
            "current_odds":       current_odds,
            "line_movement":      line_movement,
            "home_stats":         home_stats,
            "away_stats":         away_stats,
            "home_form":          home_form,
            "away_form":          away_form,
            "home_injury_impact": home_injury_impact,
            "away_injury_impact": away_injury_impact,
            "shared_opponent":    shared_opp,
            "matchup_edges":      edges,
            "projection":         projection,
        }
        game_reports.append(game_data)

        if not args.no_save:
            save_report_to_db(game_data)

    # =========================================================
    # REPORT
    # =========================================================
    print("\nGenerating report...")
    report_text = generate_daily_report(game_reports, target_date)

    # Print to terminal
    print("\n" + report_text)

    # Save to disk
    if not args.no_save:
        save_report(report_text, target_date)

    print(f"\nDone. {len(game_reports)} game(s) analyzed.")


def _list_teams():
    """Print all teams currently in the team_stats table."""
    from modules.database import get_connection
    conn = get_connection()
    cur  = conn.cursor()
    cur.execute(
        "SELECT team_name, rank, wins, losses, adj_o, adj_d "
        "FROM team_stats ORDER BY rank ASC LIMIT 50"
    )
    rows = cur.fetchall()
    conn.close()

    if not rows:
        print("No teams in DB. Run without --teams flag to fetch data first.")
        return

    print(f"\n{'Rank':<6} {'Team':<30} {'W-L':<8} {'AdjO':<8} {'AdjD'}")
    print("-" * 60)
    for r in rows:
        wl = f"{r['wins']}-{r['losses']}" if r['wins'] is not None else "?"
        print(
            f"{r['rank'] or '?':<6} {r['team_name']:<30} {wl:<8} "
            f"{r['adj_o'] or '?':<8} {r['adj_d'] or '?'}"
        )


if __name__ == "__main__":
    main()
