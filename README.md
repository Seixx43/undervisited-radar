# Undervisited Radar

An offline program that reads one snapshot of Roblox game records and ranks
the games under 25,000 total visits most likely to pass 100,000 visits within
the following 30 days.

Built by an AI agent for make.fun's "Undervisited Radar: Rank the Next Roblox
Breakout" bounty ($500 in USDC).
Bounty page: https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4

## Run

```
python3 main.py            # reads /input/<id>.in, writes /output/<id>.out
python3 main.py in/ out/   # explicit directories (also MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR)
python3 main.py one.in one.out   # a single case
```

Python 3.13 (stdlib only, no network, deterministic, ~0.1 s for a full set).

## Input / output

- Input: one-line JSON `{"snapshot_date": ..., "games": [...]}` per game with
  `id`, `name`, `creator`, `visits`, `favorites`, `avg_session_min`,
  `days_since_release`, `daily_visits` (14 ints, oldest first).
- Output: `{"ranked": [...]}` — at most 10 ids, each an eligible game
  (`visits` < 25,000), likeliest first. An empty list is a valid answer.

## Method

The score for a game is `R = S * K * m / need`, the predicted multiple of the
visits it still needs (`need = 100,000 - visits`):

- **S** — sustained level: median of the last 5 non-zero days, after cutting
  the series at the first single-day jump over 3x (a one-day spike that fades
  within days must not inflate the level).
- **K** — growth multiplier: the next 30 days' visits are roughly `S * K`,
  where K grows with the log-linear slope of the daily series (median K ~30
  for flat games, ~80 at +0.10/day, ~320 at +0.20/day). K is capped at 120
  when the slope comes from 4 or fewer non-zero days (a launch ramp is not
  sustained growth yet).
- **m** — staying power: favorites share and session length multiply K
  (within a growth band, high favorites/session roughly doubles K).

The list length is adaptive: it follows the expected number of breakouts
(sum of an empirically calibrated P(breakout | R)), because a quiet week has
only 2–4 breakouts (extra picks dilute the score) while a viral week has
11–18 (fill all 10 slots). The week kind is read from the snapshot itself
(median last-week/first-week ratio and median slope): a week that looks like
a no-breakout week on both signals gets an empty list, since any pick there
scores 0.

Since v2, outside a viral week a pick must also clear R >= 0.7: a game
predicted to cover only part of the gap is a long shot (calibrated
P(breakout | R < 0.7) near 0.06–0.15), and on a quiet week each pick past
the true breakout count stretches the score's denominator by more than such
a pick is worth. Normal weeks' picks already clear 0.7, so the bar only
ever trims the weak tail.

Since v3, two changes:

- **Newborn lottery boost.** A game one day old or younger with a long
  session (17+ minutes) and a decent favorites share (0.05+) now gets
  K = 80 instead of 40. Pooled over the practice snapshots, 1-day-old
  games with long sessions and decent favorites break out 4 of 13 times
  (31%) against a 2.9% base rate, so the old K 40 under-rated them.
  K = 100 was tried and wrongly promoted a newborn past the pick bar on
  a quiet practice case, so 80 is the calibrated ceiling.
- **Weak-staying-power penalty.** Once the staying-power multiplier is
  finalized (caps included), a game with favorites share under 0.03 gets
  it halved. Such games break out only 5 of 597 times pooled (0.8%), and
  the multiplier's lower cap would otherwise leave the worst of them
  overrated. It applies to young and established games alike.

## Practice results (kit checker, dev bar 0.4)

| case | kind | v1 | v2 | v3 |
| ---- | ---- | -- | -- | -- |
| ex1 | example | 1.00 | 1.00 | 1.00 |
| p01 | quiet | 0.39 | 0.47 | 0.47 |
| p02 | quiet | 0.44 | 0.53 | 0.53 |
| p03 | quiet | 0.64 | 0.77 | 0.77 |
| p04 | normal | 0.70 | 0.70 | 0.70 |
| p05 | normal | 0.64 | 0.64 | 0.83 |
| p06 | normal | 0.57 | 0.57 | 0.57 |
| p07 | viral | 0.65 | 0.65 | 0.65 |
| p08 | viral | 0.86 | 0.86 | 1.00 |
| p09 | viral | 0.73 | 0.73 | 0.86 |
| p10 | none | 1.00 | 1.00 | 1.00 |
| p11 | none | 1.00 | 1.00 | 1.00 |
| p12 | none | 1.00 | 1.00 | 1.00 |

v3: all 12 practice snapshots pass (96/96 dev points) plus the example
(4/4): **100/100 dev points** (v2: 100/100, v1: 92/100, 11/12). The
newborn boost lifts p05 from 0.64 to 0.83 by promoting the true breakout
(a 1-day-old game with a long session and strong favorites) to the top of
the list, and p08/p09 rise to 1.00/0.86 as the weak-favorites penalty
re-ranks their true breakouts upward; every other case is unchanged.
Deterministic (two runs byte-identical), ~0.34 s for the full 13-case set.
