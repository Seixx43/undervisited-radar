#!/usr/bin/env python3
"""Undervisited Radar v3 — rank the Roblox games most likely to pass 100,000 visits.

Reads every snapshot <id>.in from the input directory (default /input, or
MAKEFUN_INPUT_DIR, or argv[1]) and writes {"ranked": [...]} to <id>.out in
the output directory (default /output, or MAKEFUN_OUTPUT_DIR, or argv[2]).

Method (fitted offline on the 12 public practice snapshots; stdlib only,
deterministic, no network, no randomness):
  * Eligibility: visits < 25,000 only.
  * Spike cut: a single-day jump > 3x the previous day (prev >= 20) marks a
    one-day spike; the series is cut there, so the spike cannot inflate the
    recent level. No breakout in the practice set has such a jump; 241
    non-breakouts do.
  * Sustained level S: median of the last 5 non-zero days of the cut series.
  * Growth: log-linear slope of the cut non-zero days. A game's next-30-days
    visits are roughly S * K, where K grows with the slope (median K ~30 for
    flat games, ~80 at slope 0.10/day, ~320 at slope 0.20/day). K is read off
    a piecewise-linear log-K curve fitted to the practice medians.
  * Staying power: favorites share and session length multiply K (fitted
    within growth bins: high fav/session roughly doubles K). The multiplier
    is capped (2.5x established, 1.5x young games). After the cap, a game
    whose favorites share is under 0.03 gets the multiplier halved: such
    games break out only 5 of 597 times pooled (0.8%), and the cap's floor
    would otherwise leave the worst of them overrated.
  * Short series: a slope from 4 or fewer non-zero days is unreliable
    (launch ramp), so K is capped at 120 there. Games with fewer than 4
    non-zero days are lottery tickets only. A game one day old or younger
    with a long session (17+ minutes) and a decent favorites share (0.05+)
    gets K 80: pooled over all practice snapshots, 1-day-old games with
    long sessions and decent favorites break out 4 of 13 times (31%)
    against a 2.9% base rate, so the old K 40 under-rated them. 80 is a
    calibrated ceiling — K 100 was tried and wrongly promoted a newborn
    past the pick bar on a quiet practice case.
  * Score R = S * K * m / (100,000 - visits): the predicted multiple of the
    visits still needed. Rank by R.
  * Week kind: the median last-week / first-week daily ratio over the
    snapshot (wk_g7) and the median slope (wk_slope) show the platform drift:
    viral weeks drift up (~1.2), normal ~1.0, quiet ~0.94, no-breakout weeks
    ~0.87 with slope ~-0.02. A week that looks like a no-breakout week on
    BOTH signals gets an empty list (any pick scores 0 there). A viral week
    is filled to 10 picks (no dilution when 10+ games break out).
  * Otherwise the list length follows the expected number of breakouts:
    sum of P(breakout | R) over all games, with P from an empirical
    calibration on the practice set, at least the games with R >= 1.
  * Pick bar (v2): outside viral weeks, a pick must clear R >= 0.7. A game
    predicted to cover only part of the gap is a long shot — the pooled
    calibration puts P(breakout | R < 0.7) near 0.06-0.15 — and in a quiet
    week every pick past the true breakout count stretches the score's
    denominator by more than such a long shot is worth (for a quiet week
    with 2 breakouts the marginal break-even chance is around 0.76).
    Normal weeks' picks already clear 0.7, so the bar only ever trims the
    weak tail of the list. Measured with the kit checker on the 13 practice
    cases: v1 scored 92/100 (p01 0.3904, below the 0.4 bar) and v2 scores
    100/100 — p01 0.4693, p02 0.5307, p03 0.7654, every other case unchanged.
    v3 also scores 100/100 (13/13 pass): p05 rises 0.6367 -> 0.8319,
    p08 0.8604 -> 1.0000, p09 0.7313 -> 0.8630 — the newborn boost and the
    weak-favorites penalty re-rank the true breakouts to the top there —
    every other case unchanged from v2.
"""

import json
import math
import os
import statistics
import sys

# --- model constants (fitted offline on the 12 public practice snapshots) ---
JUMP = 3.0            # single-day jump ratio that marks a spike
# log-K curve: log-linear slope (per day) -> log of median K = next30 / S
KNOTS = [(-0.05, 3.00), (0.0, 3.40), (0.035, 3.64), (0.065, 3.83),
         (0.10, 4.37), (0.15, 4.62), (0.21, 5.76)]
CAP_NZ = 4            # series with this few non-zero days get K capped
CAP_K = 120.0
GATE_G7 = 0.905       # no-breakout gate: week ratio at or below this...
GATE_SLOPE = -0.0175  # ...and median slope at or below this -> empty list
VIRAL_G7 = 1.10       # week ratio at or above this -> viral week
PICK_MIN_R = 0.7      # v2: a non-viral pick must reach at least this far
MAX_PICKS = 10
BREAKOUT_AT = 100000
ELIGIBLE_BELOW = 25000
NEWBORN_K = 80.0      # v3: K for a 1-day-old game with sess >= 17, fav >= 0.05
NEWBORN_FAV = 0.05    # v3: favorites-share floor for the newborn boost
NEWBORN_SESS = 17.0   # v3: session-length floor for the newborn boost
WEAK_FAV = 0.03       # v3: favorites share below this halves the multiplier
WEAK_FAV_HALF = 0.5   # v3: staying-power multiplier cut for weak favorites


def median(xs):
    return statistics.median(xs) if xs else 0.0


def spike_cut(d):
    """Cut a daily series just before its first big single-day jump."""
    for i in range(1, len(d)):
        if d[i - 1] >= 20 and d[i] > JUMP * d[i - 1]:
            return d[:i], i
    return d, None


def logk_from_slope(g):
    if g <= KNOTS[0][0]:
        return KNOTS[0][1]
    if g >= KNOTS[-1][0]:
        return KNOTS[-1][1]
    for (x0, y0), (x1, y1) in zip(KNOTS, KNOTS[1:]):
        if x0 <= g <= x1:
            return y0 + (y1 - y0) * (g - x0) / (x1 - x0)
    return KNOTS[-1][1]


def p_breakout(r):
    """Empirical P(breakout | R) from the practice set (pooled, 2325 games)."""
    if r < 0.1:
        return 0.003
    if r < 0.25:
        return 0.026
    if r < 0.4:
        return 0.06
    if r < 0.6:
        return 0.082
    if r < 0.8:
        return 0.148
    if r < 1.0:
        return 0.30
    if r < 1.5:
        return 0.542
    if r < 2.5:
        return 0.80
    return 0.70


def log_slope(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def score_game(g):
    """Predicted multiple R of the visits the game still needs to break out."""
    d = g.get("daily_visits") or []
    cut, _spike = spike_cut(d)
    nz = [(i, v) for i, v in enumerate(cut) if v > 0]
    if not nz:
        return 0.0
    visits = g.get("visits") or 0
    need = BREAKOUT_AT - visits
    if need <= 0:
        return 0.0
    sustained = median([v for _, v in nz[-5:]])
    fav = (g.get("favorites") or 0) / visits if visits else 0.0
    sess = g.get("avg_session_min") or 0.0
    age = g.get("days_since_release") or 0
    young = age < 14
    if young:
        mult = math.exp(3.0 * (fav - 0.05) + 0.03 * (sess - 13.0))
        mult = max(0.7, min(1.5, mult))
    else:
        mult = math.exp(6.0 * (fav - 0.05) + 0.06 * (sess - 13.0))
        mult = max(0.5, min(2.5, mult))
    # v3: a game almost nobody favorites will not hold an audience, however
    # the capped multiplier scores it — halve the multiplier once it is
    # finalized (caps included), for young and established games alike.
    if fav < WEAK_FAV:
        mult *= WEAK_FAV_HALF
    if len(nz) >= 4:
        xs = [i for i, _ in nz]
        ys = [math.log(v) for _, v in nz]
        slope = log_slope(xs, ys)
        k_hat = math.exp(logk_from_slope(slope))
        if len(nz) <= CAP_NZ:
            k_hat = min(k_hat, CAP_K)
    else:
        # Too few days of history to judge growth: a lottery ticket only.
        # v3: a newborn with a long session and decent favorites is a much
        # better ticket than the old K 40 credited it — 4 of 13 such games
        # break out pooled, against a 2.9% base rate. K 80 is the safe
        # calibrated value; K 100 over-promoted a newborn on a quiet case.
        if age <= 1 and sess >= NEWBORN_SESS and fav >= NEWBORN_FAV:
            k_hat = NEWBORN_K
        else:
            k_hat = 20.0
    return sustained * k_hat * mult / need


def week_signals(games):
    """(median last-week/first-week ratio, median log slope) over the snapshot."""
    ratios = []
    slopes = []
    for g in games:
        d = g.get("daily_visits") or []
        cut, _spike = spike_cut(d)
        if len(cut) >= 14:
            first7 = sum(cut[:7]) / 7.0
            last7 = sum(cut[-7:]) / 7.0
            if first7 > 0:
                ratios.append(last7 / first7)
        nz = [(i, v) for i, v in enumerate(cut) if v > 0]
        if len(nz) >= 3:
            slopes.append(log_slope([i for i, _ in nz],
                                    [math.log(v) for _, v in nz]))
        else:
            slopes.append(0.0)
    return median(ratios) if ratios else 1.0, median(slopes)


def predict(games):
    eligible = [g for g in games if (g.get("visits") or 0) < ELIGIBLE_BELOW]
    if not eligible:
        return []
    wk_g7, wk_slope = week_signals(eligible)
    if wk_g7 <= GATE_G7 and wk_slope <= GATE_SLOPE:
        return []  # a week where nothing breaks out: any pick scores 0
    scored = sorted(((score_game(g), str(g.get("id"))) for g in eligible),
                    key=lambda t: (-t[0], t[1]))
    strong = sum(1 for r, _ in scored if r >= 1.0)
    expected = sum(p_breakout(r) for r, _ in scored)
    viral = wk_g7 >= VIRAL_G7 or strong >= 9
    if viral:
        return [gid for r, gid in scored if r >= 0.25][:MAX_PICKS]
    n = int(expected + 0.5)  # round-half-up: a count, not banker's rounding
    n = max(n, 0)
    n = min(n, MAX_PICKS)
    # v2: outside a viral week, a pick must reach at least PICK_MIN_R. A
    # long shot below that bar costs more in denominator dilution on a
    # quiet week than its small breakout chance is worth.
    picks = [gid for r, gid in scored[:n] if r >= PICK_MIN_R]
    if strong > 0 and len(picks) < strong:
        picks = [gid for r, gid in scored if r >= 1.0][:MAX_PICKS]
    return picks


def process(in_path, out_path):
    try:
        with open(in_path, "r", encoding="utf-8") as fh:
            snapshot = json.load(fh)
        games = snapshot.get("games") or []
        ranked = predict(games)
    except Exception:
        ranked = []
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ranked": ranked}) + "\n")


def main(argv):
    if len(argv) >= 3:
        process(argv[1], argv[2])
        return 0
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    try:
        names = sorted(os.listdir(in_dir))
    except OSError:
        return 0
    os.makedirs(out_dir, exist_ok=True)
    for name in names:
        if not name.endswith(".in"):
            continue
        stem = name[:-3]
        process(os.path.join(in_dir, name),
                os.path.join(out_dir, stem + ".out"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
