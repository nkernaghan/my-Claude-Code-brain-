"""
Projection and confidence scoring engine.

Combines team efficiency, recent form, injuries, situational factors,
and shared-opponent data to generate a projected spread and total.

Design philosophy:
  - Transparent, explainable math — no black box
  - All inputs are explicitly weighted and logged
  - Confidence score reflects data completeness, not just model certainty
  - Never projects without disclosing what data was and wasn't available

Projection method:
  Spread: efficiency-based expected margin, adjusted for HCA, injuries, trend
  Total:  sum of expected scores from each team's offensive and defensive efficiency
"""
from typing import Optional


# --- Constants ---

HOME_COURT_ADVANTAGE = 3.5   # points — standard NCAA home court edge
INJURY_ADJUSTMENTS = {
    "high":     -4.0,    # losing multiple key players
    "moderate": -2.5,
    "low":      -1.0,
    "minimal":   0.0,
    "unknown":   0.0,    # we don't penalize for unknown — flag it instead
}
TREND_ADJUSTMENTS = {
    "improving":         +1.5,
    "declining":         -1.5,
    "inconsistent":       0.0,
    "stable":             0.0,
    "insufficient data":  0.0,
}

# Confidence score weights (sum = 100)
CONFIDENCE_WEIGHTS = {
    "efficiency_data":   30,   # Torvik adj_o / adj_d available
    "recent_form":       20,   # last-N game log available
    "injuries":          15,   # injury data available and reliable
    "shared_opponents":  15,   # common opponent comparison possible
    "odds_available":    10,   # market line for comparison
    "line_movement":      5,   # multiple line snapshots
    "no_data_gaps":       5,   # no major unknowns
}


def project_game(
    home_name: str,
    away_name: str,
    home_stats: Optional[dict],
    away_stats: Optional[dict],
    home_form: Optional[dict],
    away_form: Optional[dict],
    home_injury_impact: Optional[dict],
    away_injury_impact: Optional[dict],
    shared_opp: Optional[dict],
    market_odds: Optional[dict],
    line_movement: Optional[dict],
    neutral_site: bool = False,
) -> dict:
    """
    Generate a full game projection.

    Returns a dict with:
      - projected_spread (home perspective, negative = home favored)
      - projected_total
      - confidence_score (0-100)
      - confidence_label
      - lean (direction + magnitude)
      - value_flag (True if model differs from market by >= 2 pts)
      - factor_log (list of factors applied and their adjustments)
      - data_gaps (list of missing data sources)
    """
    factor_log = []
    data_gaps  = []

    # --- Step 1: Base margin from efficiency ---
    projected_margin, eff_available = _efficiency_margin(
        home_stats, away_stats, factor_log, data_gaps
    )

    # --- Step 2: Home court adjustment ---
    if not neutral_site:
        projected_margin -= HOME_COURT_ADVANTAGE
        factor_log.append(f"Home court advantage: {home_name} -{HOME_COURT_ADVANTAGE} pts")
    else:
        factor_log.append("Neutral site: no home court adjustment")

    # --- Step 3: Injury adjustments ---
    home_inj_adj = _injury_adjustment(home_name, home_injury_impact, factor_log, data_gaps, side="home")
    away_inj_adj = _injury_adjustment(away_name, away_injury_impact, factor_log, data_gaps, side="away")
    projected_margin += (home_inj_adj - away_inj_adj)

    # --- Step 4: Recent form / trend adjustments ---
    home_trend_adj = _trend_adjustment(home_name, home_form, factor_log)
    away_trend_adj = _trend_adjustment(away_name, away_form, factor_log)
    projected_margin += (home_trend_adj - away_trend_adj)

    # --- Step 5: Shared-opponent edge ---
    so_adj = _shared_opp_adjustment(home_name, away_name, shared_opp, factor_log)
    projected_margin += so_adj

    # --- Step 6: Projected total ---
    projected_total = _project_total(home_stats, away_stats, home_form, away_form, data_gaps)
    factor_log.append(f"Projected total: {projected_total:.1f}")

    # --- Step 7: Confidence score ---
    confidence = _confidence_score(
        eff_available, home_form, away_form,
        home_injury_impact, away_injury_impact,
        shared_opp, market_odds, line_movement, data_gaps
    )
    confidence_label = _confidence_label(confidence)

    # --- Step 8: Market comparison ---
    value_flag    = False
    market_spread = None
    market_total  = None
    market_diff   = None

    if market_odds:
        market_spread = market_odds.get("spread")
        market_total  = market_odds.get("total")

        if market_spread is not None:
            market_diff = round(projected_margin - market_spread, 1)
            if abs(market_diff) >= 2.0:
                value_flag = True
                direction = "above" if market_diff > 0 else "below"
                factor_log.append(
                    f"Market spread: {market_spread:+.1f} | Model: {projected_margin:+.1f} "
                    f"({abs(market_diff):.1f} pts {direction} market — VALUE FLAG)"
                )

    # --- Lean ---
    lean = _compute_lean(
        home_name, away_name, projected_margin,
        market_spread, value_flag, confidence
    )

    return {
        "home_name":        home_name,
        "away_name":        away_name,
        "projected_spread": round(projected_margin, 1),
        "projected_total":  round(projected_total, 1),
        "market_spread":    market_spread,
        "market_total":     market_total,
        "market_diff":      market_diff,
        "confidence_score": confidence,
        "confidence_label": confidence_label,
        "lean":             lean,
        "value_flag":       value_flag,
        "factor_log":       factor_log,
        "data_gaps":        data_gaps,
    }


# --- Component functions ---

def _efficiency_margin(
    home_stats: Optional[dict],
    away_stats: Optional[dict],
    factor_log: list,
    data_gaps: list,
) -> tuple[float, bool]:
    """
    Estimate expected margin from Torvik adj_o and adj_d.
    Formula: (home_o - away_d) - (away_o - home_d) / 2
    Scaled from per-100-possession to per-game (avg ~70 possessions).
    """
    if not home_stats or not away_stats:
        data_gaps.append("Efficiency data (Torvik) unavailable for one or both teams")
        factor_log.append("Efficiency: using form-based fallback (no Torvik data)")
        return 0.0, False

    home_o = home_stats.get("adj_o") or 100.0
    home_d = home_stats.get("adj_d")           # may be None for Sports-Reference data
    away_o = away_stats.get("adj_o") or 100.0
    away_d = away_stats.get("adj_d")

    if home_d is not None and away_d is not None:
        # Full model using both offensive and defensive efficiency
        home_exp = ((home_o - away_d) / 2) * 0.70
        away_exp = ((away_o - home_d) / 2) * 0.70
    else:
        # Offense-only: use SRS-based differential if available, else ORtg diff
        home_srs = home_stats.get("srs") or 0
        away_srs = away_stats.get("srs") or 0
        home_exp = home_srs * 0.5
        away_exp = away_srs * 0.5

    margin = round(home_exp - away_exp, 2)

    home_d_str = f"{home_d:.1f}" if home_d is not None else "N/A"
    away_d_str = f"{away_d:.1f}" if away_d is not None else "N/A"
    factor_log.append(
        f"Efficiency margin: {home_stats['team_name']} adj_o={home_o:.1f} adj_d={home_d_str} | "
        f"{away_stats['team_name']} adj_o={away_o:.1f} adj_d={away_d_str} → raw margin={margin:+.1f}"
    )
    return margin, True


def _injury_adjustment(
    team_name: str,
    impact: Optional[dict],
    factor_log: list,
    data_gaps: list,
    side: str = "home",
) -> float:
    """Return a point adjustment for injury impact (positive = team is weakened)."""
    if not impact:
        data_gaps.append(f"Injury data missing for {team_name}")
        return 0.0

    level = impact.get("impact_level", "unknown")
    adj   = INJURY_ADJUSTMENTS.get(level, 0.0)

    if level == "unknown":
        data_gaps.append(f"Injury data unreliable for {team_name} — verify manually")
    elif adj != 0.0:
        factor_log.append(
            f"Injury adjustment ({team_name}, {side}): "
            f"{level} impact → {adj:+.1f} pts"
        )

    return adj


def _trend_adjustment(
    team_name: str, form: Optional[dict], factor_log: list
) -> float:
    """Return a trend-based adjustment (positive = team is improving)."""
    if not form or "trend" not in form:
        return 0.0

    trend = form["trend"]
    adj   = TREND_ADJUSTMENTS.get(trend, 0.0)

    if adj != 0.0:
        factor_log.append(
            f"Trend adjustment ({team_name}): {trend} → {adj:+.1f} pts"
        )
    return adj


def _shared_opp_adjustment(
    home_name: str, away_name: str,
    shared_opp: Optional[dict],
    factor_log: list,
) -> float:
    """
    Nudge the projection based on shared-opponent performance gap.
    Capped at ±3 pts to avoid over-weighting small samples.
    """
    if not shared_opp or not shared_opp.get("found"):
        return 0.0

    a_avg = shared_opp.get("team_a_avg_margin", 0)  # team_a = home in caller context
    b_avg = shared_opp.get("team_b_avg_margin", 0)

    raw_adj = (a_avg - b_avg) * 0.20   # 20% weight on shared-opp gap
    adj = max(-3.0, min(3.0, raw_adj))  # cap at ±3

    if abs(adj) >= 0.5:
        factor_log.append(
            f"Shared-opponent adjustment: {home_name} avg {a_avg:+.1f} vs "
            f"{away_name} avg {b_avg:+.1f} → {adj:+.1f} pts"
        )
    return adj


def _project_total(
    home_stats: Optional[dict],
    away_stats: Optional[dict],
    home_form: Optional[dict],
    away_form: Optional[dict],
    data_gaps: list,
) -> float:
    """
    Project the game total (combined score).
    Prefers efficiency-based projection; falls back to recent scoring averages.
    """
    # Efficiency-based: use avg tempo and offensive efficiency
    if home_stats and away_stats:
        home_o = home_stats.get("adj_o") or 100.0
        home_d = home_stats.get("adj_d")          # may be None (Sports-Reference doesn't provide DRtg directly)
        away_o = away_stats.get("adj_o") or 100.0
        away_d = away_stats.get("adj_d")
        avg_tempo = ((home_stats.get("adj_t") or 68) + (away_stats.get("adj_t") or 68)) / 2

        poss = avg_tempo * 0.95   # possessions per game

        if home_d is not None and away_d is not None:
            # Full two-way model: blend each team's offense against opponent defense
            home_pts = (poss * home_o / 100 + poss * (200 - away_d) / 100) / 2
            away_pts = (poss * away_o / 100 + poss * (200 - home_d) / 100) / 2
        else:
            # Offense-only model when defensive rating is unavailable
            home_pts = poss * home_o / 100
            away_pts = poss * away_o / 100

        return round(home_pts + away_pts, 1)

    # Form-based fallback
    if home_form and away_form and "avg_scored" in home_form and "avg_scored" in away_form:
        return round(
            home_form["avg_scored"] + away_form["avg_scored"] +
            home_form["avg_allowed"] + away_form["avg_allowed"]
        ) / 2

    data_gaps.append("Cannot project total — missing efficiency and form data")
    return 140.0   # D-I average fallback


def _confidence_score(
    eff_available: bool,
    home_form: Optional[dict],
    away_form: Optional[dict],
    home_injury: Optional[dict],
    away_injury: Optional[dict],
    shared_opp: Optional[dict],
    market_odds: Optional[dict],
    line_movement: Optional[dict],
    data_gaps: list,
) -> int:
    """
    Score 0-100 reflecting how much real data backs this projection.
    NOT a win probability — purely a data-completeness measure.
    """
    score = 0

    if eff_available:
        score += CONFIDENCE_WEIGHTS["efficiency_data"]

    form_ok = (home_form and "record" in home_form) and (away_form and "record" in away_form)
    if form_ok:
        score += CONFIDENCE_WEIGHTS["recent_form"]

    injuries_ok = (
        home_injury and home_injury.get("impact_level") != "unknown" and
        away_injury and away_injury.get("impact_level") != "unknown"
    )
    if injuries_ok:
        score += CONFIDENCE_WEIGHTS["injuries"]

    if shared_opp and shared_opp.get("found") and shared_opp.get("games_compared", 0) >= 2:
        score += CONFIDENCE_WEIGHTS["shared_opponents"]

    if market_odds and market_odds.get("spread") is not None:
        score += CONFIDENCE_WEIGHTS["odds_available"]

    if line_movement and line_movement.get("fetches", 1) > 1:
        score += CONFIDENCE_WEIGHTS["line_movement"]

    if not data_gaps:
        score += CONFIDENCE_WEIGHTS["no_data_gaps"]

    return min(100, score)


def _confidence_label(score: int) -> str:
    if score >= 80:
        return "HIGH — Multiple data sources align"
    elif score >= 60:
        return "MODERATE — Good data, some gaps"
    elif score >= 40:
        return "LOW — Limited data, use caution"
    else:
        return "VERY LOW — Major data gaps, do not act"


def _compute_lean(
    home_name: str, away_name: str,
    projected_margin: float,
    market_spread: Optional[float],
    value_flag: bool,
    confidence: int,
) -> str:
    """Return a plain-English lean string."""
    if confidence < 40:
        return "No lean — insufficient data"

    if abs(projected_margin) < 1.0:
        return "Pick'em — model sees a near-even game"

    if projected_margin < 0:
        favored = home_name
        dog     = away_name
        margin  = abs(projected_margin)
    else:
        favored = away_name
        dog     = home_name
        margin  = projected_margin

    lean = f"Model favors {favored} by {margin:.1f}"

    if value_flag and market_spread is not None:
        mkt_fav = home_name if market_spread < 0 else away_name
        if mkt_fav == favored:
            lean += f" (line is {abs(market_spread):.1f}, model suggests {favored} is underpriced)"
        else:
            lean += f" (market has {mkt_fav} favored — model disagrees)"

    return lean
